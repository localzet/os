#!/usr/bin/env python3
"""Live-only serial readiness probe; never enable on installed systems."""
import os
import pwd
from pathlib import Path
import subprocess
import time

MARKER = b"LOCALZET_LIVE_READY\n"


def run(*args):
    try:
        result = subprocess.run(args, capture_output=True, text=True,
                                timeout=5, check=True)
        return result.stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return ""


def session_shell_ready():
    try:
        uid = pwd.getpwnam("localzet").pw_uid
        runtime = Path(f"/run/user/{uid}")
        bus = runtime / "bus"
        if not bus.is_socket() or not any(path.is_socket() for path in runtime.glob("wayland-*")):
            return False
        address = f"unix:path={bus}"
        result = subprocess.run(
            ["runuser", "-u", "localzet", "--", "env",
             f"XDG_RUNTIME_DIR={runtime}", f"DBUS_SESSION_BUS_ADDRESS={address}",
             "gdbus", "call", "--session", "--dest", "org.gnome.Shell",
             "--object-path", "/org/gnome/Shell",
             "--method", "org.freedesktop.DBus.Peer.Ping"],
            capture_output=True, text=True, timeout=5, check=False
        )
        return result.returncode == 0 and result.stdout.strip() == "()"
    except (KeyError, OSError, subprocess.SubprocessError):
        return False


def readiness():
    if "boot=casper" not in Path("/proc/cmdline").read_text().split():
        return "not-casper"
    if run("findmnt", "-n", "-o", "FSTYPE", "/") != "overlay":
        return "root-not-overlay"
    identity = Path("/etc/os-release").read_text().splitlines()
    if not any(line in ("ID=localzet", 'ID="localzet"') for line in identity):
        return "os-identity-mismatch"
    if run("systemctl", "is-active", "display-manager.service") != "active":
        return "display-manager-inactive"
    observations = []
    shell_running = bool(run("pgrep", "-u", "localzet", "-x", "gnome-shell"))
    shell_bus = session_shell_ready() if shell_running else False
    for row in run("loginctl", "list-sessions", "--no-legend", "--no-pager").splitlines():
        session = row.split()[0] if row.split() else ""
        if not session:
            continue
        props = dict(line.split("=", 1) for line in run(
            "loginctl", "show-session", session, "-p", "Name", "-p", "Active",
            "-p", "Type", "-p", "Class", "-p", "Remote", "-p", "Desktop",
            "-p", "Seat", "-p", "State"
        ).splitlines() if "=" in line)
        observations.append({key: props.get(key, "") for key in
                             ("Name", "Type", "Class", "Seat", "Active", "Desktop", "State", "Remote")})
        # GNOME Shell is the actual compositor. Desktop is informational:
        # logind may leave Desktop blank or report a distribution-specific name.
        if (props.get("Name") == "localzet" and props.get("Active") == "yes"
                and props.get("Type") == "wayland" and props.get("Class") == "user"
                and props.get("Remote") == "no" and props.get("Seat") == "seat0"
                and shell_running and shell_bus):
            return None
    import json
    return "active-gnome-wayland-session-not-found " + json.dumps(
        {"sessions": observations, "gnome_shell": shell_running, "shell_bus": shell_bus},
        ensure_ascii=True, sort_keys=True, separators=(",", ":")
    )



def serial_write(message: bytes) -> bool:
    try:
        fd = os.open("/dev/ttyS0", os.O_WRONLY | os.O_NOCTTY | os.O_NONBLOCK)
        try:
            return os.write(fd, message) == len(message)
        finally:
            os.close(fd)
    except OSError:
        return False


def main():
    deadline = time.monotonic() + 240
    previous = None
    ready_since = None
    while time.monotonic() < deadline:
        reason = readiness()
        if reason is None:
            if ready_since is None:
                ready_since = time.monotonic()
                print("GNOME Shell D-Bus and Wayland are responsive; stabilizing compositor", flush=True)
            elif time.monotonic() - ready_since >= 10:
                if readiness() is None:
                    return 0 if serial_write(MARKER) else 1
                ready_since = None
            time.sleep(2)
            continue
        ready_since = None
        if reason != previous:
            print(f"Live readiness: {reason}", flush=True)
            serial_write(f"LOCALZET_LIVE_WAIT {reason}\n".encode())
            previous = reason
        time.sleep(2)
    for unit in ("gdm.service", "systemd-logind.service"):
        output = run("journalctl", "-b", "-u", unit, "-n", "40", "--no-pager", "-o", "short-monotonic")
        serial_write((f"LOCALZET_LIVE_JOURNAL {unit}\n" + output + "\n").encode())
    serial_write(f"LOCALZET_LIVE_TIMEOUT {previous}\n".encode())
    return 1


if __name__ == "__main__":
    raise SystemExit(main())

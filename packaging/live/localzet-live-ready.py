#!/usr/bin/env python3
"""Live-only serial readiness probe; never enable on installed systems."""
import os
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


def active_vt_number() -> int | None:
    try:
        active = Path("/sys/class/tty/tty0/active").read_text().strip()
    except OSError:
        return None
    if not active.startswith("tty") or not active[3:].isdigit():
        return None
    return int(active[3:])


def readiness() -> int | str:
    cmdline = Path("/proc/cmdline").read_text().split()
    if "boot=casper" not in cmdline:
        return "not-casper"
    if "localzet.visual-test=1" not in cmdline:
        return "not-visual-test"
    if run("findmnt", "-n", "-o", "FSTYPE", "/") != "overlay":
        return "root-not-overlay"
    identity = Path("/etc/os-release").read_text().splitlines()
    if not any(line in ("ID=localzet", 'ID="localzet"') for line in identity):
        return "os-identity-mismatch"
    if run("systemctl", "is-active", "display-manager.service") != "active":
        return "display-manager-inactive"
    observations = []
    shell_running = bool(run("pgrep", "-u", "localzet", "-x", "gnome-shell"))
    for row in run("loginctl", "list-sessions", "--no-legend", "--no-pager").splitlines():
        session = row.split()[0] if row.split() else ""
        if not session:
            continue
        props = dict(line.split("=", 1) for line in run(
            "loginctl", "show-session", session, "-p", "Name", "-p", "Active",
            "-p", "Type", "-p", "Class", "-p", "Remote", "-p", "Desktop",
            "-p", "Seat", "-p", "State", "-p", "VTNr"
        ).splitlines() if "=" in line)
        observations.append({key: props.get(key, "") for key in
                             ("Name", "Type", "Class", "Seat", "Active", "Desktop", "State", "Remote", "VTNr")})
        # GNOME Shell is the actual compositor. Desktop is informational:
        # logind may leave Desktop blank or report a distribution-specific name.
        if (props.get("Name") == "localzet" and props.get("Active") == "yes"
                and props.get("Type") == "wayland" and props.get("Class") == "user"
                and props.get("Remote") == "no" and props.get("Seat") == "seat0"
                and shell_running):
            try:
                vt_number = int(props.get("VTNr", ""))
            except ValueError:
                return "active-gnome-wayland-session-vtnr-unavailable"
            if vt_number <= 0:
                return "active-gnome-wayland-session-vtnr-unavailable"
            if active_vt_number() != vt_number:
                run("loginctl", "activate", session)
                deadline = time.monotonic() + 3
                while time.monotonic() < deadline:
                    if active_vt_number() == vt_number:
                        return vt_number
                    time.sleep(0.1)
                return "active-gnome-wayland-session-vt-not-foreground"
            return vt_number
    import json
    return "active-gnome-wayland-session-not-found " + json.dumps(
        {"sessions": observations, "gnome_shell": shell_running},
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


def serial_ready_messages(vt_number: int) -> tuple[bytes, bytes]:
    # A serial getty may leave its login prompt unterminated on the console.
    return (
        b"\n" + f"LOCALZET_LIVE_GRAPHICAL_VT={vt_number}\n".encode(),
        MARKER,
    )


def main():
    deadline = time.monotonic() + 240
    previous = None
    while time.monotonic() < deadline:
        reason = readiness()
        if isinstance(reason, int):
            vt_marker, ready_marker = serial_ready_messages(reason)
            return 0 if serial_write(vt_marker) and serial_write(ready_marker) else 1
        if reason != previous:
            print(f"Live readiness: {reason}", flush=True)
            serial_write(f"LOCALZET_LIVE_WAIT {reason}\n".encode())
            previous = reason
        time.sleep(2)
    # Distinguish a missing Casper account from GDM ignoring an existing
    # account. Never emit /etc/shadow or change the greeter to pass CI.
    account = run("getent", "passwd", "localzet")
    fields = account.split(":")
    if len(fields) == 7:
        serial_write(("LOCALZET_LIVE_ACCOUNT " + repr({
            "name": fields[0], "uid": fields[2], "gid": fields[3],
            "home": fields[5], "shell": fields[6],
        }) + "\n").encode())
    else:
        serial_write(b"LOCALZET_LIVE_ACCOUNT missing\n")
    for config in (Path("/etc/gdm3/custom.conf"), Path("/run/gdm/custom.conf"),
                   Path("/run/gdm3/custom.conf")):
        try:
            settings = [line.strip() for line in config.read_text().splitlines()
                        if line.strip().split("=", 1)[0].strip().casefold() in
                        {"automaticloginenable", "automaticlogin", "initialsetupenable",
                         "timedloginenable", "timedlogin", "waylandenable"}]
        except OSError:
            settings = []
        serial_write((f"LOCALZET_LIVE_GDM {config} {settings!r}\n").encode())
    snap = run("snap", "list", "ubuntu-desktop-bootstrap")
    serial_write((f"LOCALZET_LIVE_BOOTSTRAP_SNAP {snap!r}\n").encode())
    for unit in ("gdm.service", "systemd-logind.service"):
        output = run("journalctl", "-b", "-u", unit, "-n", "40", "--no-pager", "-o", "short-monotonic")
        serial_write((f"LOCALZET_LIVE_JOURNAL {unit}\n" + output + "\n").encode())
    serial_write(f"LOCALZET_LIVE_TIMEOUT {previous}\n".encode())
    return 1


if __name__ == "__main__":
    raise SystemExit(main())

#!/usr/bin/env python3
"""CI-only, read-only snapshot of the real Desktop Bootstrap storage API.

The output channel is one-way. No host requests, no arbitrary endpoint or
command, and no POST/PUT/DELETE. Never runs in an ordinary installed system.
"""
import http.client
import json
from pathlib import Path
import socket
import subprocess
import sys
import time

# The Live profile carries the same root-owned source as the launcher.
live_source = Path("/opt/localzet-os/src")
if live_source.is_dir():
    sys.path.insert(0, str(live_source))
else:
    sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))
from localzet.installer.udev_serial import SerialBindingError, bind_serial, disk_serials

PORT = Path("/dev/virtio-ports/org.localzet.installer-evidence")
SOCKET = "/run/subiquity/socket"
SNAP_SOCKET = "/run/snapd.socket"
SNAP_ENDPOINT = "/v2/snaps/ubuntu-desktop-bootstrap"
ENDPOINTS = {"/storage/v2?wait=false", "/storage/v2/guided?wait=false"}
STATUS_ENDPOINT = "/meta/status"
ENDPOINTS.add(STATUS_ENDPOINT)
READONLY_ENDPOINTS = {SOCKET: ENDPOINTS, SNAP_SOCKET: {SNAP_ENDPOINT}}
MAX_RESPONSE = 1024 * 1024
TARGET_SERIAL = "LZ_UI_TARGET"
SERIALS = {TARGET_SERIAL, "LZ_UI_KEEP", "LZ_UI_READONLY", "LZ_UI_LUKS"}
AUTOINSTALL_PATH = Path("/autoinstall.yaml")
AUTOINSTALL_MARKER = "# Localzet OS installer handoff v1"


class UnixHTTPConnection(http.client.HTTPConnection):
    def __init__(self, path, *, timeout=10):
        super().__init__("localhost", timeout=timeout)
        self.path = path

    def connect(self):
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.sock.settimeout(self.timeout)
        self.sock.connect(self.path)


def get_json(endpoint, *, path=SOCKET):
    if endpoint not in READONLY_ENDPOINTS.get(path, set()):
        raise ValueError("unapproved read-only endpoint")
    conn = UnixHTTPConnection(path, timeout=10)
    try:
        conn.request("GET", endpoint, headers={"Accept": "application/json",
                                               "Content-Type": "application/json"})
        response = conn.getresponse()
        if response.status != 200:
            raise RuntimeError(f"{endpoint}: HTTP {response.status}")
        raw = response.read(MAX_RESPONSE + 1)
        if len(raw) > MAX_RESPONSE:
            raise RuntimeError("local API response exceeds evidence limit")
        value = json.loads(raw)
        if not isinstance(value, dict):
            raise RuntimeError("unexpected local API response type")
        return value
    finally:
        conn.close()


def installer_snap():
    # The snap CLI attempts to read /root/.snap/auth.json, which must stay
    # inaccessible under ProtectHome. Local GET needs no stored credentials.
    response = get_json(SNAP_ENDPOINT, path=SNAP_SOCKET)
    result = response.get("result")
    if (response.get("type") != "sync" or response.get("status-code") != 200
            or not isinstance(result, dict)
            or result.get("name") != "ubuntu-desktop-bootstrap"
            or result.get("status") != "active"
            or not isinstance(result.get("revision"), str)
            or not result["revision"].isdigit()):
        raise RuntimeError("installer snap is not an active asserted revision")
    # Export only the fields needed to identify the active seed.
    return {"name": result["name"], "status": result["status"],
            "revision": result["revision"], "version": result.get("version")}


def run(*args):
    return subprocess.run(args, check=True, capture_output=True, text=True,
                          timeout=15).stdout.strip()


def inventory():
    return json.loads(run("lsblk", "--json", "--bytes", "--output",
                          "NAME,PATH,MAJ:MIN,TYPE,SIZE,RO,RM,ROTA,MODEL,SERIAL,WWN,TRAN,"
                          "MOUNTPOINTS,FSTYPE,PTTYPE,PARTUUID,UUID,START"))


def boot_state():
    tokens = Path("/proc/cmdline").read_text().split()
    if not {"boot=casper", "localzet.visual-test=1"}.issubset(tokens):
        raise RuntimeError("not a CI visual Casper boot")
    if any(t == "autoinstall" or t.startswith(("ds=nocloud", "autoinstall="))
           for t in tokens):
        raise RuntimeError("NoCloud/autoinstall is not permitted")
    if run("findmnt", "-n", "-o", "FSTYPE", "/") != "overlay":
        raise RuntimeError("not an overlay Live root")
    if run("systemd-detect-virt") not in {"kvm", "qemu"}:
        raise RuntimeError("not a disposable QEMU guest")
    if AUTOINSTALL_PATH.exists():
        raise RuntimeError("unexpected pre-existing autoinstall configuration")
    return {"casper": True, "visual_test": True, "autoinstall": False}


def autoinstall_summary(devices, *, read_properties=None):
    """Validate the Localzet handoff without exporting password material."""
    raw = AUTOINSTALL_PATH.read_text(encoding="utf-8")
    marker, separator, body = raw.partition("\n")
    if marker != AUTOINSTALL_MARKER or not separator:
        raise RuntimeError("Localzet autoinstall marker is missing")
    if not raw.endswith("\n"):
        raise RuntimeError("Localzet autoinstall file is incomplete")
    config = json.loads(body)
    if not isinstance(config, dict):
        raise RuntimeError("Localzet autoinstall config is not an object")
    if "interactive-sections" in config:
        raise RuntimeError("autoinstall interactive-sections could ignore serial matching")
    source = config.get("source")
    storage = config.get("storage")
    identity = config.get("identity")
    layout = storage.get("layout") if isinstance(storage, dict) else None
    match = layout.get("match") if isinstance(layout, dict) else None
    serial = match.get("serial") if isinstance(match, dict) else None
    password_hash = identity.get("password") if isinstance(identity, dict) else None
    username = identity.get("username") if isinstance(identity, dict) else None
    if (config.get("version") != 1
            or not isinstance(source, dict)
            or source.get("id") != "localzet-desktop"
            or not isinstance(serial, str)
            or not isinstance(match, dict) or set(match) != {"serial"}
            or not isinstance(layout, dict)
            or layout.get("name") != "direct"
            or not isinstance(username, str)
            or not username
            or not isinstance(password_hash, str)
            or not password_hash.startswith("$6$")):
        raise RuntimeError("autoinstall config does not match the Localzet serial-bound contract")
    try:
        binding = bind_serial(disk_serials(devices, read_properties), TARGET_SERIAL)
    except SerialBindingError as exc:
        raise RuntimeError("Fixed disposable target has no unique canonical udev identity") from exc
    if serial != binding.canonical:
        raise RuntimeError("autoinstall config does not match the Localzet serial-bound contract")
    return {"target_serial": binding.observed, "source_id": source["id"],
            "layout": layout["name"], "password_hash_present": True,
            "interactive_sections": False}


PUBLIC_BACKEND_STATES = {
    "STARTING_UP", "CLOUD_INIT_WAIT", "EARLY_COMMANDS", "WAITING", "NEEDS_CONFIRMATION",
    "RUNNING", "POST_WAIT", "POST_RUNNING", "UU_RUNNING", "DONE", "ERROR", "EXITED",
}


def public_handoff_state(status, guided):
    """Expose only fixed enums/booleans, not backend messages or account data."""
    state = status.get("state")
    interactive = status.get("interactive")
    return {
        "type": "handoff-state",
        "installer_state": state if isinstance(state, str) and state in PUBLIC_BACKEND_STATES
            else "UNRECOGNIZED",
        "interactive": interactive if isinstance(interactive, bool) else None,
        "guided_configured": isinstance(guided.get("configured"), dict),
    }


def configured_disk_ids(value):
    found = []
    if isinstance(value, dict):
        disk_id = value.get("disk_id")
        if isinstance(disk_id, str):
            found.append(disk_id)
        for child in value.values():
            found.extend(configured_disk_ids(child))
    elif isinstance(value, list):
        for child in value:
            found.extend(configured_disk_ids(child))
    return found


def post_handoff_storage_summary(inventory_data, storage, guided, target_serial):
    configured = guided.get("configured")
    disk_ids = configured_disk_ids(configured)
    if not disk_ids or len(set(disk_ids)) != 1:
        raise RuntimeError("post-handoff storage plan does not select exactly one disk")
    disk_id = disk_ids[0]
    matches = [disk for disk in storage.get("disks", [])
               if isinstance(disk, dict) and disk.get("id") == disk_id]
    if len(matches) != 1 or not isinstance(matches[0].get("path"), str):
        raise RuntimeError("configured storage target does not resolve to one disk")
    path = matches[0]["path"]
    devices = [disk for disk in inventory_data.get("blockdevices", [])
               if isinstance(disk, dict) and disk.get("type") == "disk"
               and disk.get("path") == path]
    if len(devices) != 1 or devices[0].get("serial") != target_serial:
        raise RuntimeError("configured storage plan does not bind to the selected serial")
    return {"configured_disk_id": disk_id, "target_serial": target_serial,
            "configured_target_count": 1}


def emit(channel, data):
    channel.write(json.dumps(data, ensure_ascii=False, separators=(",", ":")) + "\n")
    channel.flush()


def main():
    state = boot_state()
    with PORT.open("w", buffering=1, encoding="utf-8") as channel:
        emit(channel, {"type": "boot", **state})
        deadline = time.monotonic() + 540
        last_error = "not ready"
        snap_reported = False
        initial_storage_reported = False
        last_handoff_state = None
        while time.monotonic() < deadline:
            try:
                devices = inventory()
                serials = [d.get("serial") for d in devices["blockdevices"]
                           if d.get("type") == "disk"]
                if set(serials) != SERIALS or len(serials) != len(SERIALS):
                    raise RuntimeError("unexpected physical disk inventory")
                snap = installer_snap()
                if not snap_reported:
                    emit(channel, {"type": "snap-ready", "snap": snap})
                    snap_reported = True
                try:
                    media = run("findmnt", "-n", "-o", "SOURCE", "/cdrom")
                except subprocess.SubprocessError:
                    media = None
                if not Path(SOCKET).is_socket():
                    raise RuntimeError("Subiquity socket not available")
                storage = get_json("/storage/v2?wait=false")
                guided = get_json("/storage/v2/guided?wait=false")
                if storage.get("status") != "DONE" or guided.get("status") != "DONE":
                    raise RuntimeError("storage probe not complete")
                if not initial_storage_reported:
                    # Preserve the pre-handoff baseline; it is not acceptance.
                    emit(channel, {"type": "storage", "phase": "pre-handoff",
                                   "snap": snap, "inventory": devices,
                                   "live_source": media,
                                   "storage": {key: storage.get(key) for key in
                                               ("status", "disks", "install_minimum_size")},
                                   "guided": {"status": guided["status"],
                                              "configured_present": guided.get("configured") is not None,
                                              "targets": guided.get("targets")}})
                    initial_storage_reported = True
                if AUTOINSTALL_PATH.is_file():
                    config = autoinstall_summary(devices)
                    status = get_json(STATUS_ENDPOINT)
                    observation = public_handoff_state(status, guided)
                    if observation != last_handoff_state:
                        emit(channel, observation)
                        last_handoff_state = observation
                    state = status.get("state")
                    if state != "NEEDS_CONFIRMATION":
                        raise RuntimeError("Subiquity has not reached final confirmation state")
                    target = post_handoff_storage_summary(
                        devices, storage, guided, config["target_serial"]
                    )
                    emit(channel, {"type": "storage", "phase": "post-handoff",
                                   "snap": snap, "installer_state": state,
                                   "autoinstall": config, "target": target,
                                   "inventory": devices, "live_source": media,
                                   "storage": {key: storage.get(key) for key in
                                               ("status", "disks", "install_minimum_size")},
                                   "guided": {"status": guided["status"],
                                              "configured_present": guided.get("configured") is not None,
                                              "targets": guided.get("targets")}})
                    return
                last_error = "waiting for Localzet serial-bound handoff"
                time.sleep(3)
            except (OSError, ValueError, RuntimeError, subprocess.SubprocessError,
                    http.client.HTTPException) as error:
                message = str(error)
                if isinstance(error, subprocess.CalledProcessError) and error.stderr:
                    message += ": " + str(error.stderr).strip()
                message = message[:500]
                if message != last_error:
                    emit(channel, {"type": "waiting", "reason": message})
                    last_error = message
                time.sleep(3)
        emit(channel, {"type": "error", "reason": last_error})
        raise RuntimeError("real storage evidence not available: " + last_error)


if __name__ == "__main__":
    main()

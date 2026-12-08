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
import time

PORT = Path("/dev/virtio-ports/org.localzet.installer-evidence")
SOCKET = "/run/subiquity/socket"
SNAP_SOCKET = "/run/snapd.socket"
SNAP_ENDPOINT = "/v2/snaps/ubuntu-desktop-bootstrap"
ENDPOINTS = {"/storage/v2?wait=false", "/storage/v2/guided?wait=false"}
READONLY_ENDPOINTS = {SOCKET: ENDPOINTS, SNAP_SOCKET: {SNAP_ENDPOINT}}
MAX_RESPONSE = 1024 * 1024
SERIALS = {"LZ_UI_TARGET", "LZ_UI_KEEP", "LZ_UI_READONLY", "LZ_UI_LUKS"}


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
                          "NAME,PATH,TYPE,SIZE,RO,RM,ROTA,MODEL,SERIAL,WWN,TRAN,"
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
    return {"casper": True, "visual_test": True, "autoinstall": False}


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
        while time.monotonic() < deadline:
            try:
                devices = inventory()
                serials = {d.get("serial") for d in devices["blockdevices"]
                           if d.get("type") == "disk"}
                if serials != SERIALS:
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
                # Do not export configured choices (which may contain secrets).
                emit(channel, {"type": "storage", "snap": snap,
                               "inventory": devices, "live_source": media,
                               "storage": {key: storage.get(key) for key in
                                           ("status", "disks", "install_minimum_size")},
                               "guided": {"status": guided["status"],
                                          "configured_present": guided.get("configured") is not None,
                                          "targets": guided.get("targets")}})
                return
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

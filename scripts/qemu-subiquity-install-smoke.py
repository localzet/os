#!/usr/bin/env python3
"""Exercise Ubuntu Desktop Subiquity in a disposable, two-disk QEMU VM."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import socket
import subprocess
import tempfile
import time

from qemu_accel import (
    choose_acceleration, ensure_kvm_access_for_user, validate_kvm_acl_user,
)
from qemu_serial import has_serial_marker, installed_evidence_args, installed_failure
from subiquity_autoinstall import KEEP_SERIAL, TARGET_SERIAL, prepare_autoinstall_iso

TARGET_SIZE = 32 * 1024**3
KEEP_SIZE = 64 * 1024**2
EARLY_COMMANDS_MARKER = b"LOCALZET_AUTOINSTALL_EARLY_COMMANDS_STARTED"
DIAGNOSTICS_START = b"=== LOCALZET AUTOINSTALL DIAGNOSTICS ==="
DIAGNOSTICS_END = b"=== END LOCALZET AUTOINSTALL DIAGNOSTICS ==="
INSTALL_NIC_MAC = "52:54:00:12:34:56"


def install_timeout_stage(elapsed: float, early_seen: bool, late_seen: bool,
                          early_timeout: int, install_timeout: int,
                          late_stage: str = "required guest marker") -> str | None:
    if not early_seen and elapsed >= early_timeout:
        return f"autoinstall early-commands marker ({early_timeout}s)"
    if not late_seen and elapsed >= install_timeout:
        return f"{late_stage} ({install_timeout}s)"
    return None


def extract_autoinstall_diagnostics(serial: bytes) -> bytes | None:
    start = serial.rfind(DIAGNOSTICS_START)
    if start < 0:
        return None
    end = serial.find(DIAGNOSTICS_END, start)
    if end < 0:
        return None
    return serial[start:end + len(DIAGNOSTICS_END)]


def sha256(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def select_acceleration(requested: str, kvm_acl_user: str | None) -> str:
    if kvm_acl_user is not None and requested != "tcg":
        ensure_kvm_access_for_user(kvm_acl_user)
    return choose_acceleration(requested)


def vm_command(args, iso: Path, target: Path, keep: Path | None,
               scratch: Path, label: str, seed: Path | None = None,
               network: str = "none") -> list[str]:
    if network not in {"none", "nat", "isolated"}:
        raise ValueError(f"Unsupported network mode: {network}")
    nic = "none"
    if network == "nat":
        nic = f"user,model=virtio-net-pci,mac={INSTALL_NIC_MAC}"
    elif network == "isolated":
        # Keep the installed system's recorded interface present without Internet access.
        nic = f"user,restrict=on,model=virtio-net-pci,mac={INSTALL_NIC_MAC}"
    cmd = ["qemu-system-x86_64", "-machine", "q35", "-accel", args.accel,
           "-cpu", "host" if args.accel == "kvm" else "max", "-m", "6144",
           "-smp", "2", "-nic", nic,
           "-vga", "virtio", "-display", "none",
           "-monitor", "none", "-no-reboot", "-serial", f"file:{args.logs / (label + '.serial.log')}"]
    qmp_socket = args.logs / f"{label}.qmp.sock"
    qmp_socket.unlink(missing_ok=True)
    cmd += ["-qmp", f"unix:{qmp_socket},server=on,wait=off"]
    if args.firmware == "uefi":
        vars_path = scratch / f"{label}.vars.fd"
        shutil.copyfile(args.ovmf_vars, vars_path)
        cmd += ["-drive", f"if=pflash,format=raw,readonly=on,file={args.ovmf_code}",
                "-drive", f"if=pflash,format=raw,file={vars_path}"]
    if seed is not None:
        cmd += ["-drive", f"if=none,id=seed,file={seed},format=raw,readonly=on",
                "-device", "virtio-blk-pci,drive=seed"]
    target_device = f"virtio-blk-pci,drive=target,serial={TARGET_SERIAL}"
    if keep is None:
        target_device += ",bootindex=1"
        cmd += installed_evidence_args(args.logs / f"{label}.evidence.log")
    cmd += ["-drive", f"if=none,id=target,file={target},format=raw",
            "-device", target_device]
    if keep is not None:
        cmd += ["-drive", f"if=none,id=keep,file={keep},format=raw",
                "-device", f"virtio-blk-pci,drive=keep,serial={KEEP_SERIAL}",
                "-cdrom", str(iso), "-boot", "order=d"]
    return cmd


def capture_framebuffer(destination: Path, qmp_path: Path) -> None:
    deadline = time.monotonic() + 5
    while not qmp_path.exists() and time.monotonic() < deadline:
        time.sleep(0.1)
    if not qmp_path.exists():
        raise TimeoutError("QMP socket did not appear")
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as client:
        client.settimeout(3)
        client.connect(str(qmp_path))
        stream = client.makefile("rwb", buffering=0)
        greeting = stream.readline()
        if b"QMP" not in greeting:
            raise RuntimeError(f"unexpected QMP greeting: {greeting!r}")
        stream.write(b'{"execute":"qmp_capabilities"}\r\n')
        while True:
            response = stream.readline()
            if b'"return"' in response:
                break
            if b'"error"' in response:
                raise RuntimeError(f"QMP capabilities failed: {response!r}")
        command = json.dumps({
            "execute": "screendump",
            "arguments": {"filename": str(destination)},
        }).encode() + b"\r\n"
        stream.write(command)
        while True:
            response = stream.readline()
            if b'"return"' in response:
                break
            if b'"error"' in response:
                raise RuntimeError(f"QMP screendump failed: {response!r}")
    if not destination.is_file() or destination.stat().st_size < 4096:
        raise RuntimeError("QMP framebuffer capture is missing or unexpectedly small")


def run_guest(args, cmd: list[str], serial_path: Path, marker: bytes | None,
              label: str, timeout: int, wait_for_shutdown: bool = False,
              early_marker: bytes | None = None, early_timeout: int = 300,
              timeout_label: str = "required guest marker",
              marker_path: Path | None = None) -> None:
    failure = None
    with (args.logs / f"{label}.qemu.log").open("wb") as errors:
        if args.accel == "kvm" and args.kvm_acl_user:
            ensure_kvm_access_for_user(args.kvm_acl_user)
        proc = subprocess.Popen(cmd, stdout=errors, stderr=errors)
        started = time.monotonic()
        deadline = started + timeout
        early_seen = early_marker is None
        diagnostics_reported = False
        try:
            while time.monotonic() < deadline:
                serial = serial_path.read_bytes() if serial_path.exists() else b""
                if not diagnostics_reported:
                    diagnostics = extract_autoinstall_diagnostics(serial)
                    if diagnostics is not None:
                        print("[guest serial diagnostics]\n" +
                              diagnostics.decode(errors="replace"), flush=True)
                        diagnostics_reported = True
                if early_marker is not None and has_serial_marker(serial, early_marker):
                    print(f"PASS: {label}: {early_marker.decode()}", flush=True)
                    early_marker = None
                    early_seen = True
                marker_data = serial
                if marker_path is not None:
                    marker_data = marker_path.read_bytes() if marker_path.is_file() else b""
                    failure_line = installed_failure(marker_data)
                    if failure_line is not None:
                        raise RuntimeError(f"{label}: {failure_line.decode(errors='replace')}")
                if marker is not None and has_serial_marker(marker_data, marker):
                    if not wait_for_shutdown:
                        print(f"PASS: {label}: {marker.decode()}", flush=True)
                        return
                    marker = None
                    print(f"PASS: {label}: installation late commands completed", flush=True)
                elapsed = time.monotonic() - started
                timeout_reason = install_timeout_stage(
                    elapsed, early_seen, marker is None, early_timeout, timeout,
                    timeout_label,
                )
                if timeout_reason is not None:
                    raise TimeoutError(f"{label}: timed out waiting for {timeout_reason}")
                if proc.poll() is not None:
                    if marker is not None or not early_seen:
                        raise RuntimeError(f"{label}: QEMU exited before the required marker")
                    if wait_for_shutdown and proc.returncode != 0:
                        raise RuntimeError(f"{label}: QEMU exited {proc.returncode} after installer shutdown")
                    return
                time.sleep(1)
            elapsed = max(time.monotonic() - started, timeout)
            timeout_reason = install_timeout_stage(
                elapsed, early_seen, marker is None, early_timeout, timeout,
                timeout_label,
            )
            if timeout_reason is None:
                timeout_reason = "guest shutdown" if wait_for_shutdown else timeout_label
            failure = TimeoutError(f"{label}: timed out waiting for {timeout_reason}")
        except Exception as error:
            failure = error
        finally:
            if failure is not None and proc.poll() is None:
                try:
                    capture_framebuffer(args.logs / f"{label}.failure.ppm",
                                        args.logs / f"{label}.qmp.sock")
                except (OSError, RuntimeError, TimeoutError) as error:
                    (args.logs / f"{label}.framebuffer-error.txt").write_text(str(error))
            if proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(timeout=15)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait()
    if failure is not None:
        excerpt = serial_path.read_bytes()[-30000:].decode(errors="replace") if serial_path.exists() else ""
        qemu_output = (args.logs / f"{label}.qemu.log").read_text(errors="replace")
        evidence = (marker_path.read_bytes()[-30000:].decode(errors="replace")
                    if marker_path is not None and marker_path.is_file() else "")
        raise RuntimeError(f"{failure}\nEvidence tail:\n{evidence}\nSerial tail:\n{excerpt}\nQEMU tail:\n{qemu_output[-12000:]}") from failure


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("iso", type=Path)
    parser.add_argument("--firmware", choices=("bios", "uefi"), required=True)
    parser.add_argument("--accel", choices=("auto", "kvm", "tcg"), default="auto")
    parser.add_argument("--ovmf-code", type=Path)
    parser.add_argument("--ovmf-vars", type=Path)
    parser.add_argument("--logs", type=Path, required=True)
    parser.add_argument("--install-timeout", type=int, default=1800)
    parser.add_argument("--boot-timeout", type=int, default=480)
    parser.add_argument(
        "--kvm-acl-user",
        help="reapply /dev/kvm access for this user before every KVM boot (CI only)",
    )
    args = parser.parse_args()
    if args.kvm_acl_user is not None:
        try:
            args.kvm_acl_user = validate_kvm_acl_user(args.kvm_acl_user)
        except ValueError as error:
            parser.error(str(error))
    args.iso = args.iso.resolve(strict=True)
    if not args.iso.is_file():
        parser.error("ISO must be a regular file")
    if args.firmware == "uefi":
        if not args.ovmf_code or not args.ovmf_vars:
            parser.error("UEFI requires OVMF code and variable images")
        args.ovmf_code = args.ovmf_code.resolve(strict=True)
        args.ovmf_vars = args.ovmf_vars.resolve(strict=True)
    elif args.ovmf_code or args.ovmf_vars:
        parser.error("BIOS does not accept OVMF images")
    args.logs = args.logs.resolve()
    args.logs.mkdir(parents=True, exist_ok=False)
    args.accel = select_acceleration(args.accel, args.kvm_acl_user)
    with tempfile.TemporaryDirectory(prefix="localzet-subiquity-") as temp:
        scratch = Path(temp)
        autoinstall_iso = scratch / "localzet-autoinstall-test.iso"
        seed_iso = scratch / "localzet-nocloud-seed.iso"
        prepare_autoinstall_iso(args.iso, autoinstall_iso, seed_iso, scratch)
        target = scratch / "install-target.raw"
        keep = scratch / "must-remain-unchanged.raw"
        with target.open("xb") as stream:
            stream.truncate(TARGET_SIZE)
        with keep.open("xb") as stream:
            for _ in range(KEEP_SIZE // (1024**2)):
                stream.write(os.urandom(1024**2))
        before = sha256(keep)
        serial_path = args.logs / "subiquity-install.serial.log"
        run_guest(args, vm_command(args, autoinstall_iso, target, keep, scratch,
                                   "subiquity-install", seed_iso, network="nat"),
                  serial_path, b"LOCALZET_AUTOINSTALL_LATE_COMMANDS_DONE", "subiquity-install",
                  args.install_timeout, wait_for_shutdown=True,
                  early_marker=EARLY_COMMANDS_MARKER,
                  timeout_label="autoinstall late-commands marker")
        after = sha256(keep)
        (args.logs / "control-disk.sha256").write_text(f"before {before}\nafter  {after}\n")
        if before != after:
            raise RuntimeError("Subiquity modified the non-target disk")
        print("PASS: non-target disk SHA-256 unchanged", flush=True)
        boot_serial = args.logs / "installed-boot.serial.log"
        run_guest(args, vm_command(args, args.iso, target, None, scratch, "installed-boot",
                                   network="isolated"),
                  boot_serial, b"LOCALZET_INSTALLED_READY", "installed-boot", args.boot_timeout,
                  timeout_label="installed boot-ready marker",
                  marker_path=args.logs / "installed-boot.evidence.log")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

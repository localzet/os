#!/usr/bin/env python3
"""Boot an ISO in an isolated QEMU guest and require a serial readiness marker."""
import argparse
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time
from qemu_accel import choose_acceleration
from qemu_serial import has_serial_marker


def build_command(
    qemu: str,
    accel: str,
    cpu: str,
    iso: Path,
    serial: Path,
    display: Path,
    firmware: str,
    ovmf_code: Path | None,
    vars_copy: Path | None,
) -> list[str]:
    command = [
        qemu, "-machine", "q35", "-accel", accel, "-cpu", cpu,
        "-m", "4096", "-smp", "2", "-nic", "none", "-vga", "virtio",
        "-display", f"vnc=unix:{display},share=force-shared",
        "-monitor", "none", "-no-reboot", "-boot", "order=d", "-cdrom",
        str(iso.resolve()), "-serial", f"file:{serial}",
    ]
    if firmware == "uefi":
        if not ovmf_code or not vars_copy:
            raise ValueError("UEFI requires matching OVMF code and vars images")
        command += [
            "-drive", f"if=pflash,format=raw,readonly=on,file={ovmf_code.resolve()}",
            "-drive", f"if=pflash,format=raw,file={vars_copy.resolve()}",
        ]
    return command


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("iso", type=Path)
    parser.add_argument("--firmware", choices=("bios", "uefi"), required=True)
    parser.add_argument("--accel", choices=("auto", "kvm", "tcg"), default="auto")
    parser.add_argument("--ovmf-code", type=Path)
    parser.add_argument("--ovmf-vars", type=Path)
    parser.add_argument("--marker", required=True,
                        help="Exact guest serial marker emitted after readiness checks")
    parser.add_argument("--timeout", type=int, default=300)
    parser.add_argument("--log", type=Path, required=True)
    args = parser.parse_args()
    if not args.marker.strip() or args.timeout <= 0:
        parser.error("nonempty marker and positive timeout required")
    if not args.iso.is_file():
        parser.error("ISO does not exist")
    qemu = shutil.which("qemu-system-x86_64")
    if not qemu:
        parser.error("qemu-system-x86_64 is required")
    if args.firmware == "uefi" and not all(
        p and p.is_file() for p in (args.ovmf_code, args.ovmf_vars)
    ):
        parser.error("UEFI requires matching OVMF code and vars images")
    try:
        accel = choose_acceleration(args.accel)
    except ValueError as error:
        parser.error(str(error))
    args.log.parent.mkdir(parents=True, exist_ok=True)
    marker = args.marker.encode()
    with tempfile.TemporaryDirectory(prefix="localzet-qemu-") as tmp:
        serial = Path(tmp) / "serial.log"
        cpu = "host" if accel == "kvm" else "max"
        display = Path(tmp) / "display.sock"
        if args.firmware == "uefi":
            vars_copy = Path(tmp) / "vars.fd"
            shutil.copyfile(args.ovmf_vars, vars_copy)
        else:
            vars_copy = None
        cmd = build_command(
            qemu, accel, cpu, args.iso, serial, display, args.firmware,
            args.ovmf_code, vars_copy,
        )
        print(f"QEMU firmware={args.firmware} accel={accel} cpu={cpu}", flush=True)
        with tempfile.TemporaryFile() as errors:
            proc = subprocess.Popen(cmd, stdout=errors, stderr=errors)
            found = False
            try:
                deadline = time.monotonic() + args.timeout
                while time.monotonic() < deadline:
                    if serial.exists() and has_serial_marker(serial.read_bytes(), marker):
                        found = True
                        break
                    if proc.poll() is not None:
                        break
                    time.sleep(0.5)
            finally:
                if proc.poll() is None:
                    proc.terminate()
                    try:
                        proc.wait(timeout=10)
                    except subprocess.TimeoutExpired:
                        proc.kill()
                        proc.wait()
                errors.seek(0)
                with args.log.open("wb") as log:
                    if serial.exists():
                        log.write(serial.read_bytes())
                    log.write(b"\n--- QEMU diagnostics ---\n")
                    log.write(errors.read())
        if not found:
            print(f"FAIL: readiness marker not observed; see {args.log}", file=sys.stderr)
            return 1
        print(f"PASS: {args.firmware} ({accel}) guest readiness marker observed; see {args.log}")
        return 0


if __name__ == "__main__":
    raise SystemExit(main())

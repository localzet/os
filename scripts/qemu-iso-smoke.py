#!/usr/bin/env python3
"""Boot an ISO in an isolated QEMU guest and require a serial readiness marker."""
import argparse
import json
import socket
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time


def choose_accel(requested: str, kvm_available: bool) -> str:
    """Choose deterministic QEMU acceleration without silently ignoring a request."""
    if requested not in ("auto", "kvm", "tcg"):
        raise ValueError("acceleration must be auto, kvm or tcg")
    if requested == "kvm" and not kvm_available:
        raise ValueError("KVM requested but unavailable")
    return ("kvm" if kvm_available else "tcg") if requested == "auto" else requested


def capture_screen(monitor: Path, output: Path) -> None:
    """Best-effort screenshot; never changes the readiness result."""
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as connection:
        connection.settimeout(5)
        connection.connect(str(monitor))
        with connection.makefile("rwb") as stream:
            def read_response(request_id):
                while True:
                    line = stream.readline()
                    if not line:
                        raise OSError("QMP disconnected")
                    message = json.loads(line)
                    if message.get("id") == request_id:
                        if "error" in message:
                            raise OSError(str(message["error"]))
                        return message
            greeting = json.loads(stream.readline())
            if "QMP" not in greeting:
                raise OSError("Invalid QMP greeting")
            for request_id, command, arguments in (
                (1, "qmp_capabilities", {}),
                (2, "screendump", {"filename": str(output)}),
            ):
                stream.write((json.dumps({"execute": command, "arguments": arguments,
                                          "id": request_id}) + "\n").encode())
                stream.flush()
                read_response(request_id)


def ppm_info(path: Path) -> dict:
    """Return dimensions and sampled unique RGB colors from a binary P6 PPM."""
    with path.open("rb") as stream:
        def token():
            while True:
                char = stream.read(1)
                if not char:
                    raise ValueError("truncated PPM header")
                if char == b"#":
                    stream.readline()
                    continue
                if char.isspace():
                    continue
                break
            value = bytearray(char)
            while True:
                char = stream.read(1)
                if not char:
                    raise ValueError("truncated PPM header token")
                if char.isspace():
                    if char == b"\r":
                        position = stream.tell()
                        if stream.read(1) != b"\n":
                            stream.seek(position)
                    break
                value.extend(char)
            return bytes(value)
        magic = token()
        width = int(token())
        height = int(token())
        maximum = int(token())
        if magic != b"P6" or maximum != 255 or width <= 0 or height <= 0:
            raise ValueError("unsupported PPM screen format")
        pixels = stream.read()
    expected = width * height * 3
    if len(pixels) != expected:
        raise ValueError("PPM pixel payload length mismatch")
    colors = len({pixels[offset:offset + 3] for offset in range(0, expected, 12)})
    return {"width": width, "height": height, "sampled_unique_colors": colors}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("iso", type=Path)
    parser.add_argument("--firmware", choices=("bios", "uefi"), required=True)
    parser.add_argument("--ovmf-code", type=Path)
    parser.add_argument("--ovmf-vars", type=Path)
    parser.add_argument("--marker", required=True,
                        help="Exact guest serial marker emitted after readiness checks")
    parser.add_argument("--timeout", type=int, default=600)
    parser.add_argument("--accel", choices=("auto", "kvm", "tcg"), default="auto",
                        help="Use KVM when available, or explicitly exercise TCG")
    parser.add_argument("--screen-min-colors", type=int, default=1000,
                        help="Minimum sampled colors required to reject a Plymouth-only frame")
    parser.add_argument("--log", type=Path, required=True)
    args = parser.parse_args()
    if not args.marker.strip() or args.timeout <= 0 or args.screen_min_colors <= 0:
        parser.error("nonempty marker, positive timeout and positive screen threshold required")
    if not args.iso.is_file():
        parser.error("ISO does not exist")
    qemu = shutil.which("qemu-system-x86_64")
    if not qemu:
        parser.error("qemu-system-x86_64 is required")
    if args.firmware == "uefi" and not all(
        p and p.is_file() for p in (args.ovmf_code, args.ovmf_vars)
    ):
        parser.error("UEFI requires matching OVMF code and vars images")
    args.log.parent.mkdir(parents=True, exist_ok=True)
    marker = args.marker.encode()
    with tempfile.TemporaryDirectory(prefix="localzet-qemu-") as tmp:
        serial = Path(tmp) / "serial.log"
        monitor = Path(tmp) / "qmp.sock"
        screen = Path(tmp) / "screen.ppm"
        kvm_available = os.access("/dev/kvm", os.R_OK | os.W_OK)
        try:
            accel = choose_accel(args.accel, kvm_available)
        except ValueError as exc:
            parser.error(str(exc))
        cpu = "host" if accel == "kvm" else "max"
        cmd = [qemu, "-machine", "q35", "-accel", accel, "-cpu", cpu,
               "-m", "6144", "-smp", "4", "-nic", "none",
               "-vga", "virtio", "-display", "none", "-monitor", "none",
               "-qmp", f"unix:{monitor},server=on,wait=off",
               "-no-reboot", "-boot", "order=d", "-cdrom",
               str(args.iso.resolve()), "-serial", f"file:{serial}"]
        if args.firmware == "uefi":
            vars_copy = Path(tmp) / "vars.fd"
            shutil.copyfile(args.ovmf_vars, vars_copy)
            cmd += ["-drive", f"if=pflash,format=raw,readonly=on,file={args.ovmf_code.resolve()}",
                    "-drive", f"if=pflash,format=raw,file={vars_copy}"]
        print(f"QEMU firmware={args.firmware} accel={accel} cpu={cpu} memory=6144MiB vcpus=4", flush=True)
        with tempfile.TemporaryFile() as errors:
            proc = subprocess.Popen(cmd, stdout=errors, stderr=errors)
            found = False
            try:
                deadline = time.monotonic() + args.timeout
                while time.monotonic() < deadline:
                    if serial.exists() and marker in serial.read_bytes().splitlines():
                        found = True
                        break
                    if proc.poll() is not None:
                        break
                    time.sleep(0.5)
            finally:
                if found and proc.poll() is None:
                    # The serial probe confirms a live GNOME session; allow
                    # GDM/Plymouth hand-off and at least one compositor frame.
                    time.sleep(8)
                    try:
                        capture_screen(monitor, screen)
                    except (OSError, ValueError) as exc:
                        print(f"QMP screenshot unavailable: {exc}", file=sys.stderr)
                if proc.poll() is None:
                    if not screen.is_file():
                        try:
                            capture_screen(monitor, screen)
                        except (OSError, ValueError) as exc:
                            print(f"QMP diagnostic screenshot unavailable: {exc}", file=sys.stderr)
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
        screen_ok = False
        if screen.is_file():
            shutil.copyfile(screen, args.log.with_suffix(".ppm"))
            try:
                info = ppm_info(screen)
                print(f"QEMU visible-screen probe: {info}", flush=True)
                screen_ok = info["width"] >= 1024 and info["height"] >= 600 and info["sampled_unique_colors"] >= args.screen_min_colors
            except (OSError, ValueError) as exc:
                print(f"QEMU visible-screen probe failed: {exc}", file=sys.stderr)
        if not found:
            print(f"FAIL: readiness marker not observed; see {args.log}", file=sys.stderr)
            return 1
        if not screen_ok:
            print(f"FAIL: GNOME session marker arrived but a visible desktop frame was not verified (minimum colors={args.screen_min_colors}); see {args.log}", file=sys.stderr)
            return 1
        print(f"PASS: {args.firmware} ({accel}) GNOME session and visible desktop frame verified; see {args.log}")
        return 0


if __name__ == "__main__":
    raise SystemExit(main())

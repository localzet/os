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


def validate_grub_screenshot(path: Path) -> dict[str, float | int]:
    """Require the rendered Aurora GRUB theme, not a firmware or text screen."""
    if not path.is_file() or path.is_symlink() or path.stat().st_size < 4096:
        raise RuntimeError("GRUB screenshot is missing or unexpectedly small")
    try:
        from PIL import Image
        with Image.open(path) as source:
            image = source.convert("RGB")
            width, height = image.size
            if width < 640 or height < 480:
                raise RuntimeError(f"GRUB screenshot resolution is too small: {width}x{height}")
            pixels = list(image.getdata())
    except (OSError, ValueError) as exc:
        raise RuntimeError(f"Cannot decode GRUB screenshot: {exc}") from exc
    total = len(pixels)
    dark = sum(1 for r, g, b in pixels if r < 70 and g < 48 and b < 105)
    orange = sum(1 for r, g, b in pixels
                 if r >= 125 and g >= 35 and g <= 150 and b <= 80 and r > g * 1.35)
    dark_ratio = dark / total
    metrics = {"width": width, "height": height,
               "dark_violet_ratio": round(dark_ratio, 4),
               "orange_accent_pixels": orange}
    print("Aurora GRUB visual evidence:", metrics, flush=True)
    # The canonical theme has a deep-violet full-screen field and an orange
    # selected entry. A black firmware screen or GRUB text fallback is not a
    # graphical-theme pass, even if the machine subsequently boots.
    if dark_ratio < 0.72 or orange < 24:
        raise RuntimeError("Aurora graphical GRUB theme was not visibly rendered")
    return metrics

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("iso", type=Path)
    parser.add_argument("--firmware", choices=("bios", "uefi"), required=True)
    parser.add_argument("--ovmf-code", type=Path)
    parser.add_argument("--ovmf-vars", type=Path)
    parser.add_argument("--marker", required=True,
                        help="Exact guest serial marker emitted after readiness checks")
    parser.add_argument("--timeout", type=int, default=300)
    parser.add_argument("--accel", choices=("auto", "kvm", "tcg"), default="auto",
                        help="Explicitly exercise software emulation or hardware acceleration")
    parser.add_argument("--log", type=Path, required=True)
    parser.add_argument("--grub-screenshot", type=Path,
                        help="Require and save the actual GRUB menu before the guest boots")
    parser.add_argument("--grub-capture-delay", type=float, default=2.5)
    args = parser.parse_args()
    if not args.marker.strip() or args.timeout <= 0 or args.grub_capture_delay < 0:
        parser.error("nonempty marker, positive timeout and nonnegative GRUB capture delay required")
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
        if args.accel == "kvm" and not kvm_available:
            parser.error("KVM requested but unavailable")
        accel = ("kvm" if kvm_available else "tcg") if args.accel == "auto" else args.accel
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
                if args.grub_screenshot is not None:
                    time.sleep(args.grub_capture_delay)
                    args.grub_screenshot.parent.mkdir(parents=True, exist_ok=True)
                    deadline = time.monotonic() + 8.0
                    last_error = None
                    while time.monotonic() < deadline:
                        if proc.poll() is not None:
                            raise RuntimeError("QEMU exited before the GRUB menu could be captured")
                        try:
                            capture_screen(monitor, args.grub_screenshot)
                            validate_grub_screenshot(args.grub_screenshot)
                            break
                        except (OSError, RuntimeError) as exc:
                            last_error = exc
                            time.sleep(0.25)
                    else:
                        raise RuntimeError(f"Unable to capture the graphical GRUB menu: {last_error}")
                deadline = time.monotonic() + args.timeout
                while time.monotonic() < deadline:
                    if serial.exists() and marker in serial.read_bytes().splitlines():
                        found = True
                        break
                    if proc.poll() is not None:
                        break
                    time.sleep(0.5)
            finally:
                if proc.poll() is None:
                    try:
                        capture_screen(monitor, screen)
                        if screen.is_file():
                            shutil.copyfile(screen, args.log.with_suffix(".ppm"))
                    except (OSError, ValueError) as exc:
                        print(f"QMP screenshot unavailable: {exc}", file=sys.stderr)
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

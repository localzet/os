#!/usr/bin/env python3
"""Boot an ISO in an isolated QEMU guest and require a serial readiness marker."""
import argparse
import json
import math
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
    """Capture the current QEMU display through QMP."""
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



def read_ppm(path: Path) -> tuple[int, int, bytes]:
    """Parse a bounded binary P6 PPM and return its exact RGB payload."""
    with path.open("rb") as stream:
        def token() -> bytes:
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
                    if char == b"\\r":
                        position = stream.tell()
                        if stream.read(1) != b"\\n":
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
        if width > 8192 or height > 8192:
            raise ValueError("PPM screen dimensions exceed the safety limit")
        pixels = stream.read()
    expected = width * height * 3
    if len(pixels) != expected:
        raise ValueError("PPM pixel payload length mismatch")
    return width, height, pixels


def ppm_info(path: Path) -> dict[str, int]:
    """Count sampled distinct RGB colors in a bounded binary P6 PPM."""
    width, height, pixels = read_ppm(path)
    colors = len({pixels[offset:offset + 3] for offset in range(0, len(pixels), 12)})
    return {"width": width, "height": height, "sampled_unique_colors": colors}


def validate_grub_screenshot(path: Path) -> dict[str, float | int]:
    """Require the rendered Aurora GRUB theme and orange selection inside the menu."""
    if not path.is_file() or path.is_symlink() or path.stat().st_size < 4096:
        raise RuntimeError("GRUB screenshot is missing or unexpectedly small")
    try:
        from PIL import Image
        with Image.open(path) as source:
            image = source.convert("RGB")
            width, height = image.size
            if width < 640 or height < 480:
                raise RuntimeError(f"GRUB screenshot resolution is too small: {width}x{height}")
            # Match the actual Aurora SVG palette, not merely any dark
            # framebuffer. A black GRUB text fallback with an orange menu
            # selection must never satisfy the graphical-theme gate.
            deep_violet = sum(
                1 for r, g, b in image.getdata()
                if r - g >= 3 and b - r >= 5 and r <= 75 and g <= 55 and b <= 110
            )
            # packaging/grub/theme.txt places the boot menu inside this
            # central rectangle. Orange branding elsewhere is not a selection.
            left, right = int(width * 0.12), int(width * 0.88)
            top, bottom = int(height * 0.36), int(height * 0.74)
            menu = image.crop((left, top, right, bottom))
            orange_menu = sum(
                1 for r, g, b in menu.getdata()
                if r >= 125 and 35 <= g <= 150 and b <= 80 and r > g * 1.35
            )
    except (ImportError, OSError, ValueError) as exc:
        raise RuntimeError(f"Cannot decode GRUB screenshot: {exc}") from exc
    total = width * height
    dark_ratio = deep_violet / total
    metrics = {
        "width": width,
        "height": height,
        "dark_violet_ratio": round(dark_ratio, 4),
        "deep_violet_pixels": deep_violet,
        "orange_menu_pixels": orange_menu,
    }
    print("Aurora GRUB visual evidence:", metrics, flush=True)
    if dark_ratio < 0.72 or orange_menu < 24:
        raise RuntimeError("Aurora graphical GRUB theme was not visibly rendered")
    return metrics


def validate_plymouth_screenshot(path: Path) -> dict[str, float | int]:
    """Require the actual Aurora Plymouth frame, not GRUB, black or desktop output."""
    if not path.is_file() or path.is_symlink() or path.stat().st_size < 4096:
        raise RuntimeError("Plymouth screenshot is missing or unexpectedly small")
    try:
        width, height, pixels = read_ppm(path)
    except (OSError, ValueError) as exc:
        raise RuntimeError(f"Cannot decode Plymouth screenshot: {exc}") from exc
    if width < 640 or height < 480:
        raise RuntimeError(f"Plymouth screenshot resolution is too small: {width}x{height}")
    total = width * height
    violet = white = orange = 0
    for offset in range(0, len(pixels), 3):
        r, g, b = pixels[offset], pixels[offset + 1], pixels[offset + 2]
        violet += r <= 65 and g <= 45 and b <= 100 and b > r
        white += r >= 190 and g >= 190 and b >= 190
        orange += r >= 160 and 45 <= g <= 170 and b <= 90 and r > g * 1.35
    colors = len({pixels[offset:offset + 3] for offset in range(0, len(pixels), 12)})
    metrics = {
        "width": width,
        "height": height,
        "aurora_violet_ratio": round(violet / total, 4),
        "white_logo_pixels": white,
        "orange_brand_pixels": orange,
        "sampled_unique_colors": colors,
    }
    print("Aurora Plymouth visual evidence:", metrics, flush=True)
    if violet / total < 0.60 or white < 40 or colors < 32:
        raise RuntimeError("Aurora Plymouth splash was not visibly rendered")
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
    parser.add_argument("--screen-min-colors", type=int, default=1000,
                        help="Minimum sampled colors required to reject a Plymouth-only frame")
    parser.add_argument("--log", type=Path, required=True)
    parser.add_argument("--grub-screenshot", type=Path,
                        help="Require and save the actual GRUB menu before the guest boots")
    parser.add_argument("--grub-capture-delay", type=float, default=2.5)
    parser.add_argument("--plymouth-screenshot", type=Path,
                        help="Capture and validate the actual Aurora splash before GDM takes over")
    args = parser.parse_args()
    if (not args.marker.strip() or args.timeout <= 0 or args.screen_min_colors <= 0
            or not math.isfinite(args.grub_capture_delay) or args.grub_capture_delay < 0):
        parser.error("nonempty marker, positive timeout, positive screen threshold and finite nonnegative GRUB delay required")
    if not args.iso.is_file():
        parser.error("ISO does not exist")
    qemu = shutil.which("qemu-system-x86_64")
    if not qemu:
        parser.error("qemu-system-x86_64 is required")
    if args.firmware == "uefi" and not all(
        p and p.is_file() for p in (args.ovmf_code, args.ovmf_vars)
    ):
        parser.error("UEFI requires matching OVMF code and vars images")
    if args.plymouth_screenshot is not None and args.plymouth_screenshot.resolve() in {
        args.log.resolve(),
        args.iso.resolve(),
        args.grub_screenshot.resolve() if args.grub_screenshot else Path("/__no_grub_screenshot__"),
    }:
        parser.error("Plymouth screenshot must use a distinct output path")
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
        if args.plymouth_screenshot is not None:
            probe = Path(tmp) / "plymouth-probe"
            probe.write_text("localzet-plymouth-probe", encoding="ascii")
            cmd += ["-fw_cfg", f"name=opt/localzet/plymouth-probe,file={probe}"]
        if args.firmware == "uefi":
            vars_copy = Path(tmp) / "vars.fd"
            shutil.copyfile(args.ovmf_vars, vars_copy)
            cmd += ["-drive", f"if=pflash,format=raw,readonly=on,file={args.ovmf_code.resolve()}",
                    "-drive", f"if=pflash,format=raw,file={vars_copy}"]
        print(f"QEMU firmware={args.firmware} accel={accel} cpu={cpu} memory=6144MiB vcpus=4", flush=True)
        screen_error = None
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
                if args.plymouth_screenshot is not None:
                    args.plymouth_screenshot.parent.mkdir(parents=True, exist_ok=True)
                    plymouth_marker = b"LOCALZET_PLYMOUTH_READY"
                    plymouth_deadline = time.monotonic() + min(args.timeout, 90)
                    while time.monotonic() < plymouth_deadline:
                        if serial.exists() and plymouth_marker in serial.read_bytes().splitlines():
                            capture_screen(monitor, args.plymouth_screenshot)
                            validate_plymouth_screenshot(args.plymouth_screenshot)
                            break
                        if proc.poll() is not None:
                            raise RuntimeError("QEMU exited before the Aurora Plymouth splash could be captured")
                        time.sleep(0.1)
                    else:
                        raise RuntimeError("Aurora Plymouth handoff marker was not observed")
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
                    # After the serial readiness marker, allow GDM/Plymouth to
                    # hand off and the compositor to paint a real desktop frame.
                    if found:
                        time.sleep(8)
                    try:
                        capture_screen(monitor, screen)
                    except (OSError, ValueError) as exc:
                        screen_error = exc
                        if not found:
                            print(f"QMP diagnostic screenshot unavailable: {exc}", file=sys.stderr)
                    if screen.is_file():
                        shutil.copyfile(screen, args.log.with_suffix(".ppm"))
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
        screen_ok = False
        if screen_error is not None:
            print(f"FAIL: desktop screenshot capture failed: {screen_error}", file=sys.stderr)
        elif screen.is_file():
            try:
                info = ppm_info(screen)
                print(f"QEMU visible-screen probe: {info}", flush=True)
                screen_ok = (info["width"] >= 1024 and info["height"] >= 600
                             and info["sampled_unique_colors"] >= args.screen_min_colors)
            except (OSError, ValueError) as exc:
                print(f"QEMU visible-screen probe failed: {exc}", file=sys.stderr)
        if not screen_ok:
            print(f"FAIL: GNOME readiness marker arrived but a visible desktop frame was not verified (minimum colors={args.screen_min_colors}); see {args.log}", file=sys.stderr)
            return 1
        print(f"PASS: {args.firmware} ({accel}) GNOME session and visible desktop frame verified; see {args.log}")
        return 0


if __name__ == "__main__":
    raise SystemExit(main())

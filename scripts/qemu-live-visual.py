#!/usr/bin/env python3
"""Capture a GNOME 50 Wayland session from a live ISO or disposable disk using QMP."""
import argparse
from collections import Counter
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import select
import shutil
import socket
import subprocess
import tempfile
import time
from qemu_accel import choose_acceleration
from qemu_serial import has_serial_marker, serial_integer


WIDTH = 1536
HEIGHT = 1024
SETTINGS_WINDOW_ALPHA = 0.94
GTK_SURFACE_ALPHA = 0.94
GTK_WINDOW_ALPHA = 0.94
GLASS_BLUR_RADIUS = 14
GLASS_ATTACH_TIMEOUT = 5.0
GLASS_BLUR_MIN_MARGIN = 1.0
GLASS_BLUR_MIN_IMPROVEMENT = 0.10
TERMINAL_MIN_DOMINANT_RATIO = 0.20
TERMINAL_MAX_COLOR_ERROR = 8
SETTINGS_SAMPLE_MAX_ERROR = 5
SUPPORTED_RESOLUTIONS = {
    (1536, 1024),
    (1920, 1080),
    (2560, 1440),
}
READY_MARKER = b"LOCALZET_LIVE_READY"
GRAPHICAL_VT_KEY = b"LOCALZET_LIVE_GRAPHICAL_VT"
GUEST_AGENT_READY_TIMEOUT = 30
QCODE_ALIASES = {"enter": "ret"}
TERMINAL_PALETTE_BACKGROUNDS = {
    "blue": "#0a1120",
    "purple": "#20112e",
    "black": "#0c0c0f",
}
ICON_THEMES = {
    "blue": "Localzet",
    "purple": "Localzet-Purple",
    "black": "Localzet-Black",
}
SETTINGS_SURFACE_RGB = {
    "blue": (9, 22, 42),
    "purple": (32, 17, 46),
    "black": (12, 12, 15),
}
GTK_GLASS_SAMPLE_SIZE = 20
GTK_GLASS_HORIZONTAL_FRACTION = 0.80
GTK_GLASS_VERTICAL_FRACTION = 0.32
GTK_VIEW_RGB = {
    "blue": (16, 35, 61),
    "purple": (47, 26, 62),
    "black": (19, 19, 24),
}
GTK_WINDOW_RGB = {
    "blue": (9, 22, 42),
    "purple": (32, 17, 46),
    "black": (12, 12, 15),
}
GTK_VIEW_ALPHA = 0.94
GLASS_BLUR_REFERENCE_VIEW_ALPHA = 0.90
GLASS_BLUR_REFERENCE_SURFACE_ALPHA = 0.90


def glass_backdrop_transmission_ratio() -> float:
    reference = 1 - GLASS_BLUR_REFERENCE_SURFACE_ALPHA * (
        GLASS_BLUR_REFERENCE_VIEW_ALPHA
        + (1 - GLASS_BLUR_REFERENCE_VIEW_ALPHA) * GTK_WINDOW_ALPHA
    )
    current = 1 - GTK_SURFACE_ALPHA * (
        GTK_VIEW_ALPHA + (1 - GTK_VIEW_ALPHA) * GTK_WINDOW_ALPHA
    )
    return current / reference


def parse_resolution(value: str) -> tuple[int, int]:
    try:
        width, height = (int(part) for part in value.lower().split("x", maxsplit=1))
    except (ValueError, TypeError) as error:
        raise argparse.ArgumentTypeError(
            "resolution must be WIDTHxHEIGHT"
        ) from error
    resolution = (width, height)
    if resolution not in SUPPORTED_RESOLUTIONS:
        choices = ", ".join(f"{w}x{h}" for w, h in sorted(SUPPORTED_RESOLUTIONS))
        raise argparse.ArgumentTypeError(
            f"unsupported resolution; choose one of: {choices}"
        )
    return resolution


def boot_media_arguments(iso: Path | None, disk_image: Path | None) -> list[str]:
    if (iso is None) == (disk_image is None):
        raise ValueError("provide exactly one of a Live ISO or a disk image")
    if disk_image is not None:
        return [
            "-boot", "order=c",
            "-drive", f"file={disk_image.resolve()},format=qcow2,if=virtio,snapshot=on",
        ]
    return ["-boot", "order=d", "-cdrom", str(iso.resolve())]


class QMP:
    def __init__(self, path: Path, timeout: int):
        deadline = time.monotonic() + timeout
        self.connection = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.connection.settimeout(5)
        while True:
            try:
                self.connection.connect(str(path))
                break
            except OSError:
                if time.monotonic() >= deadline:
                    raise
                time.sleep(0.25)
        self.stream = self.connection.makefile("rwb")
        greeting = json.loads(self.stream.readline())
        if "QMP" not in greeting:
            raise RuntimeError("QMP returned an invalid greeting")
        self.sequence = 0
        self.execute("qmp_capabilities")

    def execute(self, command: str, arguments: dict | None = None):
        self.sequence += 1
        request_id = self.sequence
        request = {"execute": command, "id": request_id}
        if arguments is not None:
            request["arguments"] = arguments
        self.stream.write((json.dumps(request) + "\n").encode())
        self.stream.flush()
        while True:
            line = self.stream.readline()
            if not line:
                raise OSError("QMP disconnected")
            response = json.loads(line)
            if response.get("id") != request_id:
                continue
            if "error" in response:
                raise RuntimeError(f"QMP {command} failed: {response['error']}")
            return response.get("return")

    def close(self):
        self.stream.close()
        self.connection.close()


class GuestControl:
    def __init__(self, path: Path, timeout: int):
        deadline = time.monotonic() + timeout
        self.connection = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.buffer = bytearray()
        self.sequence = 0
        while True:
            try:
                self.connection.connect(str(path))
                break
            except OSError:
                if time.monotonic() >= deadline:
                    raise
                time.sleep(0.25)

    def _read_line(self, timeout: float) -> dict:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            newline = self.buffer.find(b"\n")
            if newline >= 0:
                line = bytes(self.buffer[:newline])
                del self.buffer[:newline + 1]
                return json.loads(line)
            readable, _, _ = select.select(
                [self.connection], [], [], max(0, deadline - time.monotonic())
            )
            if not readable:
                break
            chunk = self.connection.recv(65536)
            if not chunk:
                raise OSError("guest visual control channel disconnected")
            self.buffer.extend(chunk)
            if len(self.buffer) > 1024 * 1024:
                raise RuntimeError("guest visual control response exceeds 1 MiB")
        raise TimeoutError("guest visual control response timed out")

    def wait_ready(self, timeout: int = 120) -> dict:
        greeting = self._read_line(timeout)
        if greeting.get("event") != "ready" or greeting.get("protocol") != 1:
            raise RuntimeError(f"invalid guest visual control greeting: {greeting}")
        if not greeting.get("wayland"):
            raise RuntimeError("guest visual test agent did not start in Wayland")
        return greeting

    def call(self, operation: str, arguments: dict | None = None, timeout: int = 45) -> dict:
        self.sequence += 1
        request_id = self.sequence
        request = {
            "id": request_id,
            "op": operation,
            "args": arguments or {},
        }
        self.connection.sendall(
            json.dumps(request, ensure_ascii=False, separators=(",", ":")).encode()
            + b"\n"
        )
        response = self._read_line(timeout)
        if response.get("id") != request_id:
            raise RuntimeError("guest visual control response ID mismatch")
        if not response.get("ok"):
            raise RuntimeError(
                f"guest operation {operation} failed: {response.get('error', 'unknown error')}"
            )
        result = response.get("result")
        if not isinstance(result, dict):
            raise RuntimeError(f"guest operation {operation} returned no structured result")
        return result

    def close(self):
        self.connection.close()


def wait_for_ready(
    serial: Path,
    process: subprocess.Popen,
    timeout: int,
    stderr_log: Path,
) -> int:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if serial.is_file():
            data = serial.read_bytes()
            if has_serial_marker(data, READY_MARKER):
                vt_number = serial_integer(data, GRAPHICAL_VT_KEY)
                if vt_number is None or vt_number <= 0:
                    raise RuntimeError(
                        "GNOME readiness marker appeared without an active graphical VT"
                    )
                return vt_number
        if process.poll() is not None:
            details = stderr_log.read_text(encoding="utf-8", errors="replace").strip()
            raise RuntimeError(
                f"QEMU exited before the GNOME readiness marker ({process.returncode})"
                + (f": {details[-4000:]}" if details else "")
            )
        time.sleep(0.5)
    raise TimeoutError("GNOME Wayland guest did not become ready")


def pause(seconds: float = 1.0) -> None:
    time.sleep(seconds)


def press(qmp: QMP, *keys: str) -> None:
    qmp.execute("send-key", {
        "keys": [
            {"type": "qcode", "data": QCODE_ALIASES.get(key, key)}
            for key in keys
        ],
        "hold-time": 100,
    })


def inspect_frame(path: Path) -> str:
    if not shutil.which("tesseract"):
        raise RuntimeError("tesseract-ocr is required to validate framebuffer content")
    result = subprocess.run(
        ["tesseract", str(path), "stdout", "--psm", "11"],
        check=True,
        capture_output=True,
        text=True,
        timeout=30,
    )
    text = " ".join(result.stdout.casefold().split())
    if not text:
        raise RuntimeError(f"Framebuffer has no readable GNOME UI text: {path.name}")
    if "display output is not active" in text:
        raise RuntimeError(f"Framebuffer has no active display output: {path.name}")
    if re.search(r"systemd\s*\[\s*1\s*\]|gnu grub|kernel panic|\btty\d+\b|login:", text):
        raise RuntimeError(f"Framebuffer shows a boot or login console: {path.name}")
    return text


def capture(
    qmp: QMP,
    output: Path,
    name: str,
    theme: str,
    records: list[dict],
    readiness: dict,
) -> dict:
    from PIL import Image, ImageStat

    window = validate_capture_readiness(readiness, name)
    time.sleep(0.4)
    raw = output / f".{name}.ppm"
    png = output / f"{name}.png"
    qmp.execute("screendump", {"filename": str(raw)})
    deadline = time.monotonic() + 10
    while not raw.is_file() and time.monotonic() < deadline:
        time.sleep(0.1)
    if not raw.is_file():
        raise RuntimeError(f"QMP did not write framebuffer capture {name}")
    with Image.open(raw) as image:
        rgb = image.convert("RGB")
        stats = ImageStat.Stat(rgb)
        rgb.save(png, optimize=True)
        size = list(rgb.size)
        mean = [round(value, 2) for value in stats.mean]
        stddev = [round(value, 2) for value in stats.stddev]
    raw.unlink()
    if size != [WIDTH, HEIGHT]:
        raise RuntimeError(
            f"Unexpected guest resolution for {name}: {size[0]}x{size[1]}"
        )
    try:
        ocr_text = inspect_frame(png)
    except RuntimeError as error:
        raise RuntimeError(
            f"{error}; mean={mean}, stddev={stddev}; "
            f"diagnostic frame saved to {png}"
        ) from error
    validate_icon_gallery_capture(window, name, ocr_text)
    if max(stddev) < 3 or max(mean) < 8:
        raise RuntimeError(
            f"Framebuffer is black or inactive: {name}; mean={mean}, stddev={stddev}; "
            f"diagnostic frame saved to {png}"
        )
    records.append({
        "file": png.name,
        "theme": theme,
        "scene": name.removeprefix(f"{theme}-"),
        "window_readiness": readiness,
        "captured_window": window,
        "resolution": size,
        "sha256": hashlib.sha256(png.read_bytes()).hexdigest(),
        "ocr_text": ocr_text,
    })
    print(f"Captured {theme} {records[-1]['scene']}: {size[0]}x{size[1]}", flush=True)
    return records[-1]


def validate_capture_readiness(readiness: dict, scene: str) -> dict | None:
    if not readiness.get("ready"):
        raise RuntimeError(
            f"Guest did not confirm scene readiness for {scene}: {readiness}"
        )

    window = readiness if readiness.get("source") == "gnome-shell" else readiness.get("window")
    if not isinstance(window, dict) or window.get("source") != "gnome-shell":
        return None

    required = ("visible", "focused", "workspace_visible")
    missing = [key for key in required if window.get(key) is not True]
    if missing:
        raise RuntimeError(
            f"GNOME did not confirm the intended {scene} window is visible and focused: "
            f"missing {', '.join(missing)}; window={window}"
        )
    return window


def validate_icon_gallery_capture(
    window: dict | None,
    scene: str,
    ocr_text: str,
) -> None:
    if not window or not window.get("icon_gallery"):
        return

    required = ("documents", "aurora sample")
    missing = [label for label in required if label not in ocr_text]
    if missing:
        raise RuntimeError(
            f"Nautilus QMP frame is missing its standard folder/file entries "
            f"for {scene}: {', '.join(missing)}"
        )


def verify_popup_render(desktop: Path, popup_frame: Path, popup: str) -> dict:
    from PIL import Image, ImageChops

    if popup not in {"launcher", "quick_settings", "notification"}:
        raise ValueError(f"unsupported popup render check: {popup}")
    with Image.open(desktop) as base, Image.open(popup_frame) as opened:
        base_rgb = base.convert("RGB")
        opened_rgb = opened.convert("RGB")
        if base_rgb.size != opened_rgb.size:
            raise RuntimeError("popup and desktop framebuffer sizes do not match")
        width, height = base_rgb.size
        if popup == "launcher":
            region = (0, 32, min(width, 600), min(height, 900))
        elif popup == "quick_settings":
            region = (max(0, width - 600), 32, width, min(height, 700))
        else:
            center = width // 2
            region = (
                max(0, center - 360), 32,
                min(width, center + 360), min(height, 260),
            )
        difference = ImageChops.difference(
            base_rgb.crop(region), opened_rgb.crop(region),
        )
        red, green, blue = difference.split()
        max_channel_difference = ImageChops.lighter(
            ImageChops.lighter(red, green), blue,
        )
        changed_pixels = sum(max_channel_difference.histogram()[13:])
        total_pixels = max_channel_difference.width * max_channel_difference.height
    ratio = changed_pixels / total_pixels if total_pixels else 0.0
    if ratio < 0.05:
        raise RuntimeError(
            f"GNOME {popup} popup is absent from the QMP framebuffer "
            f"({ratio:.1%} changed pixels in its panel region)"
        )
    return {
        "popup": popup,
        "region": list(region),
        "changed_pixel_ratio": round(ratio, 4),
        "ready": True,
    }


def capture_notification_scene(
    qmp: QMP,
    agent: GuestControl,
    output: Path,
    theme: str,
    name: str,
    desktop_frame: Path,
    records: list[dict],
) -> dict:
    # Dismiss unrelated startup banners before checking this notification.
    press(qmp, "esc")
    time.sleep(0.4)
    agent.call("notify")
    ready = agent.call("wait_popup", {"popup": "notification"})
    record = capture(qmp, output, name, theme, records, ready)
    record["popup_render"] = verify_popup_render(
        desktop_frame, output / f"{name}.png", "notification",
    )
    press(qmp, "esc")
    agent.call("desktop_ready")
    return record


def verify_terminal_palette_sample(
    theme: str,
    color: tuple[int, int, int],
    count: int,
    total: int,
    frame: Path | None = None,
) -> dict:
    expected_hex = TERMINAL_PALETTE_BACKGROUNDS[theme]
    expected = tuple(
        int(expected_hex[index:index + 2], 16)
        for index in (1, 3, 5)
    )
    ratio = count / total
    color_error = max(
        abs(actual - wanted) for actual, wanted in zip(color, expected)
    )
    if (ratio < TERMINAL_MIN_DOMINANT_RATIO
            or color_error > TERMINAL_MAX_COLOR_ERROR):
        frame_info = f"; frame={frame}" if frame else ""
        raise RuntimeError(
            f"Ptyxis framebuffer does not render Aurora {theme.title()}: "
            f"expected {expected_hex}, got #{color[0]:02x}{color[1]:02x}{color[2]:02x} "
            f"({ratio:.1%} dominant pixels){frame_info}"
        )
    return {
        "palette": f"Aurora {theme.title()}",
        "expected_background": expected_hex,
        "sampled_background": "#%02x%02x%02x" % color,
        "dominant_ratio": round(ratio, 4),
    }


def verify_terminal_palette(path: Path, theme: str) -> dict:
    from PIL import Image

    with Image.open(path) as image:
        if image.size != (WIDTH, HEIGHT):
            raise RuntimeError(f"Unexpected terminal framebuffer size: {image.size}")
        sample = image.convert("RGB").crop((
            WIDTH // 2 - 32, HEIGHT // 2 - 32,
            WIDTH // 2 + 32, HEIGHT // 2 + 32,
        ))
        pixels = sample.tobytes()
        colors = Counter(zip(pixels[0::3], pixels[1::3], pixels[2::3]))
        color, count = colors.most_common(1)[0]
        total = sample.width * sample.height
    return verify_terminal_palette_sample(theme, color, count, total, path)


def gtk_glass_sample_region(
    window_bounds: dict, image_size: tuple[int, int] = (WIDTH, HEIGHT),
    stage_size: tuple[float, float] | None = None,
) -> tuple[int, int, int, int]:
    """Select a blank sample patch inside the window's right content margin."""
    import math

    try:
        x, y = float(window_bounds["x"]), float(window_bounds["y"])
        width, height = float(window_bounds["width"]), float(window_bounds["height"])
    except (KeyError, TypeError, ValueError) as error:
        raise RuntimeError(f"Nautilus window bounds are missing or invalid: {window_bounds}") from error
    if not all(math.isfinite(value) for value in (x, y, width, height)) or width < 160 or height < 160:
        raise RuntimeError(f"Nautilus window bounds are invalid: {window_bounds}")

    try:
        stage_width, stage_height = map(float, stage_size or image_size)
    except (TypeError, ValueError) as error:
        raise RuntimeError(f"GNOME stage size is invalid: {stage_size}") from error
    if (not math.isfinite(stage_width) or not math.isfinite(stage_height)
            or stage_width <= 0 or stage_height <= 0):
        raise RuntimeError(f"GNOME stage size is invalid: {stage_size}")
    scale_x = image_size[0] / stage_width
    scale_y = image_size[1] / stage_height
    x, width = x * scale_x, width * scale_x
    y, height = y * scale_y, height * scale_y

    x1 = math.floor(x + width * GTK_GLASS_HORIZONTAL_FRACTION)
    x2 = x1 + GTK_GLASS_SAMPLE_SIZE
    y1 = math.floor(y + height * GTK_GLASS_VERTICAL_FRACTION)
    y2 = y1 + GTK_GLASS_SAMPLE_SIZE
    image_width, image_height = image_size
    if x1 < 0 or y1 < 0 or x2 > image_width or y2 > image_height:
        raise RuntimeError(
            f"Nautilus glass sample is outside the framebuffer: "
            f"{(x1, y1, x2, y2)} in {image_size} from {window_bounds}"
        )
    return x1, y1, x2, y2


def verify_gtk_glass_sample(
    theme: str, channel_stddev: tuple[float, float, float],
    sample_region: tuple[int, int, int, int],
) -> dict:
    if theme not in TERMINAL_PALETTE_BACKGROUNDS:
        raise RuntimeError(f"Unknown Aurora theme for GTK glass check: {theme}")
    spread = max(channel_stddev)
    if spread > 8.0:
        raise RuntimeError(
            f"Nautilus glass is outside the Aurora {theme.title()} range: "
            f"surface spread is {spread:.2f} (maximum 8.00)"
        )
    return {
        "surface": "Nautilus",
        "theme": theme,
        "sample_region": list(sample_region),
        "wallpaper_detail_stddev": [round(value, 2) for value in channel_stddev],
    }


def verify_gtk_theme_sample(
    theme: str, sampled_rgb: tuple[int, int, int],
    backdrop_rgb: tuple[float, float, float] | None = None,
) -> dict:
    if theme not in GTK_VIEW_RGB:
        raise RuntimeError(f"Unknown Aurora theme for GTK theme check: {theme}")
    expected_view = GTK_VIEW_RGB[theme]
    expected_rgb = expected_view
    if backdrop_rgb is not None:
        inner_surface = tuple(
            view * GTK_VIEW_ALPHA + window * (1 - GTK_VIEW_ALPHA)
            for view, window in zip(expected_view, GTK_WINDOW_RGB[theme])
        )
        expected_rgb = tuple(
            int(round(surface * GTK_SURFACE_ALPHA + background * (1 - GTK_SURFACE_ALPHA)))
            for surface, background in zip(inner_surface, backdrop_rgb)
        )
    error = max(abs(actual - expected) for actual, expected in zip(sampled_rgb, expected_rgb))
    if error > 8:
        raise RuntimeError(
            f"Nautilus surface is not Aurora {theme.title()}: "
            f"expected around {expected_rgb}, got {sampled_rgb} (maximum error 8)"
        )
    return {
        "expected_view_rgb": list(expected_view),
        "expected_composite_rgb": list(expected_rgb),
        "sampled_view_rgb": list(sampled_rgb),
        "theme_pixel_error": error,
    }


def verify_glass_window_state(state: dict, theme: str) -> dict:
    surface = state.get("surface")
    blur = state.get("blur")
    bounds = state.get("window_bounds")
    stage_size = state.get("stage_size")
    if (not state.get("ready") or not state.get("attached")
            or not surface or not blur or not blur.get("visible")
            or not blur.get("mapped")
            or blur.get("mode") is None or blur.get("background_mode") is None
            or blur.get("mode") != blur.get("background_mode")
            or blur.get("radius") != GLASS_BLUR_RADIUS
            or surface.get("original_opacity") is None or not bounds or not stage_size):
        raise RuntimeError(f"GNOME did not attach the expected GTK glass actors: {state}")
    expected_gtk_theme = f"Localzet-Aurora-{theme.title()}"
    if state.get("gtk_theme") != expected_gtk_theme:
        raise RuntimeError(f"Nautilus uses the wrong GTK theme: {state}")
    expected_opacity = round(surface["original_opacity"] * GTK_SURFACE_ALPHA)
    if abs(surface["opacity"] - expected_opacity) > 1:
        raise RuntimeError(f"Nautilus surface opacity was not applied: {state}")
    return {
        "gtk_theme": state["gtk_theme"],
        "window_bounds": bounds,
        "stage_size": stage_size,
        "surface_opacity": surface["opacity"],
        "surface_original_opacity": surface["original_opacity"],
        "blur_mode": blur["mode"],
        "blur_radius": blur["radius"],
        "blur_mapped": blur["mapped"],
    }


def backdrop_pattern_rmse(actual, expected) -> float:
    import numpy as np

    actual_gradient = np.concatenate((
        np.diff(actual, axis=0).ravel(),
        np.diff(actual, axis=1).ravel(),
    ))
    expected_gradient = np.concatenate((
        np.diff(expected, axis=0).ravel(),
        np.diff(expected, axis=1).ravel(),
    ))
    return float(np.sqrt(np.mean((actual_gradient - expected_gradient) ** 2)))


def wait_for_glass_window_state(agent: GuestControl, app: str, theme: str) -> tuple[dict, dict]:
    deadline = time.monotonic() + GLASS_ATTACH_TIMEOUT
    last_state = None
    while True:
        try:
            last_state = agent.call("glass_state", {"app": app})
        except RuntimeError as error:
            try:
                shell_logs = agent.call("shell_logs", timeout=15)
            except RuntimeError as log_error:
                shell_logs = {"error": str(log_error)}
            raise RuntimeError(
                f"GNOME glass-state query failed: {error}; "
                f"Shell diagnostics: {shell_logs}"
            ) from error
        if last_state.get("attached"):
            return last_state, verify_glass_window_state(last_state, theme)
        if time.monotonic() >= deadline:
            raise RuntimeError(
                f"GNOME did not attach glass to {app} within "
                f"{GLASS_ATTACH_TIMEOUT:.1f}s: {last_state}"
            )
        time.sleep(0.1)


def verify_blur_model_margin(
    blur_error: float, sharp_error: float, transmission_ratio: float = 1.0,
) -> dict:
    margin = sharp_error - blur_error
    minimum = max(
        GLASS_BLUR_MIN_MARGIN * transmission_ratio,
        sharp_error * GLASS_BLUR_MIN_IMPROVEMENT,
    )
    if margin < minimum:
        raise RuntimeError(
            "Nautilus glass did not render a clearly blurred backdrop pattern "
            f"(blur pattern RMSE {blur_error:.2f}, sharp pattern RMSE {sharp_error:.2f}, "
            f"margin {margin:.2f}, required {minimum:.2f})"
        )
    return {
        "backdrop_blur_pattern_margin": round(margin, 2),
        "backdrop_transmission_ratio": round(transmission_ratio, 3),
        "backdrop_blur_pattern_improvement_percent": round(
            100 * margin / sharp_error, 1,
        ) if sharp_error else 0,
    }


def verify_gtk_glass_surface(
    path: Path, theme: str, backdrop_path: Path, glass_state: dict,
) -> dict:
    from PIL import Image, ImageFilter, ImageStat
    import numpy as np

    with Image.open(path) as image:
        if image.size != (WIDTH, HEIGHT):
            raise RuntimeError(f"Unexpected Nautilus framebuffer size: {image.size}")
        sample_region = gtk_glass_sample_region(
            glass_state.get("window_bounds", {}), image.size,
            glass_state.get("stage_size"),
        )
        region = image.convert("RGB").crop(sample_region)
        actual = np.asarray(region, dtype=np.float64)
        channel_stddev = tuple(ImageStat.Stat(region).stddev)
    result = verify_gtk_glass_sample(theme, channel_stddev, sample_region)
    sampled_rgb = tuple(
        int(value) for value in np.rint(np.median(actual, axis=(0, 1)))
    )
    with Image.open(backdrop_path) as backdrop:
        if backdrop.size != (WIDTH, HEIGHT):
            raise RuntimeError("Nautilus and desktop framebuffer sizes do not match")
        stage_width, stage_height = map(float, glass_state["stage_size"])
        blur_radius = GLASS_BLUR_RADIUS * max(
            backdrop.width / stage_width, backdrop.height / stage_height,
        )
        raw = np.asarray(
            backdrop.convert("RGB").crop(sample_region),
            dtype=np.float64,
        )
        blurred = np.asarray(
            backdrop.convert("RGB").filter(
                ImageFilter.GaussianBlur(radius=blur_radius),
            ).crop(sample_region),
            dtype=np.float64,
        )
    view = np.asarray(GTK_VIEW_RGB[theme], dtype=np.float64)
    inner_view = view * GTK_VIEW_ALPHA + np.asarray(GTK_WINDOW_RGB[theme]) * (1 - GTK_VIEW_ALPHA)
    expected_blur = inner_view * GTK_SURFACE_ALPHA + blurred * (1 - GTK_SURFACE_ALPHA)
    expected_raw = inner_view * GTK_SURFACE_ALPHA + raw * (1 - GTK_SURFACE_ALPHA)
    expected_view_background = tuple(
        float(value) for value in np.median(blurred, axis=(0, 1))
    )
    result.update(verify_gtk_theme_sample(
        theme, sampled_rgb, expected_view_background,
    ))
    result.update(verify_blur_model_margin(
        backdrop_pattern_rmse(actual, expected_blur),
        backdrop_pattern_rmse(actual, expected_raw),
        glass_backdrop_transmission_ratio(),
    ))
    result["blur_radius_px"] = round(blur_radius, 2)
    result["blur_composite_rmse"] = round(
        float(np.sqrt(np.mean((actual - expected_blur) ** 2))), 2,
    )
    result["sharp_composite_rmse"] = round(
        float(np.sqrt(np.mean((actual - expected_raw) ** 2))), 2,
    )
    result["frame"] = path.name
    return result


def verify_settings_surface_sample(
    theme: str,
    sampled_rgb: tuple[int, int, int],
    backdrop_rgb: tuple[int, int, int] | None = None,
) -> dict:
    if theme not in SETTINGS_SURFACE_RGB:
        raise RuntimeError(f"Unknown Aurora theme for Settings surface check: {theme}")
    surface_rgb = SETTINGS_SURFACE_RGB[theme]
    expected_rgb = surface_rgb
    if backdrop_rgb is not None:
        effective_alpha = SETTINGS_WINDOW_ALPHA * GTK_SURFACE_ALPHA
        expected_rgb = tuple(
            round(surface * effective_alpha + backdrop * (1 - effective_alpha))
            for surface, backdrop in zip(surface_rgb, backdrop_rgb)
        )
    difference = max(
        abs(actual - expected)
        for actual, expected in zip(sampled_rgb, expected_rgb)
    )
    maximum_difference = SETTINGS_SAMPLE_MAX_ERROR if backdrop_rgb is not None else 2
    if difference > maximum_difference:
        actual = "#" + "".join(f"{channel:02x}" for channel in sampled_rgb)
        expected = "#" + "".join(f"{channel:02x}" for channel in expected_rgb)
        raise RuntimeError(
            f"Localzet Settings surface expected {expected}, got {actual} "
            f"for Aurora {theme.title()} (maximum channel error "
            f"{maximum_difference}, got {difference})"
        )
    return {
        "surface": "Localzet Settings",
        "theme": theme,
        "expected_color": "#" + "".join(f"{channel:02x}" for channel in surface_rgb),
        "expected_composite_rgb": list(expected_rgb),
        "sampled_rgb": list(sampled_rgb),
        "maximum_channel_error": difference,
        "background_blur_radius": GLASS_BLUR_RADIUS if backdrop_rgb is not None else None,
    }


def verify_settings_surface(
    path: Path,
    theme: str,
    scale_percent: int = 100,
    backdrop_path: Path | None = None,
) -> dict:
    from PIL import Image
    from PIL import ImageFilter

    scale = scale_percent / 100
    panel_height = round(32 * scale)
    window_width = round(930 * scale)
    window_height = round(650 * scale)
    window_left = (WIDTH - window_width) // 2
    window_top = panel_height + (HEIGHT - panel_height - window_height) // 2
    sample_x = window_left + round(25 * scale)
    sample_y = window_top + round(100 * scale)

    with Image.open(path) as image:
        if image.size != (WIDTH, HEIGHT):
            raise RuntimeError(f"Unexpected Settings framebuffer size: {image.size}")
        sampled_rgb = image.convert("RGB").getpixel((sample_x, sample_y))
    backdrop_rgb = None
    if backdrop_path is not None:
        with Image.open(backdrop_path) as backdrop:
            if backdrop.size != (WIDTH, HEIGHT):
                raise RuntimeError(f"Unexpected desktop framebuffer size: {backdrop.size}")
            blur_radius = GLASS_BLUR_RADIUS * scale
            backdrop_rgb = backdrop.convert("RGB").filter(
                ImageFilter.GaussianBlur(radius=blur_radius),
            ).getpixel((sample_x, sample_y))
    result = verify_settings_surface_sample(theme, sampled_rgb, backdrop_rgb)
    result["frame"] = path.name
    result["sample_region"] = [sample_x, sample_y, sample_x + 1, sample_y + 1]
    result["backdrop_frame"] = backdrop_path.name if backdrop_path else None
    result["backdrop_rgb"] = list(backdrop_rgb) if backdrop_rgb else None
    return result


def capture_shell_scenes(
    qmp: QMP,
    agent: GuestControl,
    output: Path,
    theme: str,
    records: list[dict],
    *,
    desktop_captured: bool = False,
) -> None:
    if not desktop_captured:
        ready = agent.call("desktop_ready")
        capture(qmp, output, f"{theme}-desktop", theme, records, ready)

    ready = agent.call("open_popup", {"popup": "launcher"})
    record = capture(qmp, output, f"{theme}-launcher", theme, records, ready)
    record["popup_render"] = verify_popup_render(
        output / f"{theme}-desktop.png", output / f"{theme}-launcher.png",
        "launcher",
    )
    press(qmp, "esc")
    agent.call("desktop_ready")

    agent.call("start_test_media")
    try:
        ready = agent.call("wait_test_media")
        capture(qmp, output, f"{theme}-media-capsule", theme, records, ready)

        ready = agent.call("open_popup", {"popup": "media"})
        agent.call("wait_popup", {"popup": "media"})
        agent.call("wait_media_control_state", {"state": "enabled"})
        capture(qmp, output, f"{theme}-media-controls", theme, records, ready)

        result = agent.call("media_control", {"control": "pause"})
        if not result.get("requested"):
            raise RuntimeError("Aurora media pause control was not activated")
        ready = agent.call("wait_media_paused")
        capture(qmp, output, f"{theme}-media-paused", theme, records, ready)

        result = agent.call("media_control", {"control": "play"})
        if not result.get("requested"):
            raise RuntimeError("Aurora media play control was not activated")
        agent.call("wait_media_playing")
        result = agent.call("media_control", {"control": "next"})
        if not result.get("requested"):
            raise RuntimeError("Aurora media next control was not activated")
        agent.call("wait_media_next_track")
        result = agent.call("media_control", {"control": "previous"})
        if not result.get("requested"):
            raise RuntimeError("Aurora media previous control was not activated")
        agent.call("wait_test_media")
        agent.call("stop_test_media")
        agent.call("wait_media_gone")

        agent.call("start_test_media_uncontrollable")
        agent.call("wait_test_media")
        ready = agent.call("open_popup", {"popup": "media"})
        agent.call("wait_popup", {"popup": "media"})
        state = agent.call("wait_media_control_state", {"state": "disabled"})
        result = agent.call("media_control", {"control": "next"})
        if result.get("requested"):
            raise RuntimeError("Aurora media control activated for a non-controllable player")
        state = agent.call("wait_media_control_state", {"state": "disabled"})
        if state["controls"].get("title") != "Aurora Visual Track 1":
            raise RuntimeError("non-controllable player changed tracks")
        ready["media_controls"] = state["controls"]
        capture(qmp, output, f"{theme}-media-disabled", theme, records, ready)
    finally:
        agent.call("stop_test_media")
    agent.call("wait_media_gone")
    agent.call("desktop_ready")

    ready = agent.call("open_popup", {"popup": "quick_settings"})
    record = capture(qmp, output, f"{theme}-quick-settings", theme, records, ready)
    record["popup_render"] = verify_popup_render(
        output / f"{theme}-desktop.png", output / f"{theme}-quick-settings.png",
        "quick_settings",
    )
    press(qmp, "esc")
    agent.call("desktop_ready")

    ready = agent.call("open_app", {"app": "files"})
    record = capture(qmp, output, f"{theme}-nautilus", theme, records, ready)
    glass_state, glass_render_state = wait_for_glass_window_state(
        agent, "files", theme,
    )
    record["glass_state"] = glass_state
    record["glass_render_state"] = glass_render_state
    record["gtk_glass_render"] = verify_gtk_glass_surface(
        output / f"{theme}-nautilus.png", theme,
        output / f"{theme}-desktop.png",
        glass_state,
    )
    agent.call("close_app", {"app": "files"})
    agent.call("desktop_ready")

    ready = agent.call("open_app", {"app": "terminal"})
    expected_palette = f"Aurora {theme.title()}"
    if ready.get("profile_palette") != expected_palette:
        raise RuntimeError(
            f"Ptyxis opened with the wrong profile palette: "
            f"expected {expected_palette}, got {ready}"
        )
    expected_background = TERMINAL_PALETTE_BACKGROUNDS[theme]
    palette = ready.get("palette") or {}
    palette_background = palette.get("background")
    if (palette.get("id") != expected_palette
            or palette.get("name") != expected_palette
            or not isinstance(palette_background, str)
            or palette_background.casefold() != expected_background):
        raise RuntimeError(
            f"Ptyxis palette file does not match Aurora {theme.title()}: {ready}"
        )
    print(
        "PTYXIS_WINDOW_READY="
        + json.dumps(ready, ensure_ascii=False, sort_keys=True),
        flush=True,
    )
    record = capture(qmp, output, f"{theme}-terminal", theme, records, ready)
    record["terminal_palette_render"] = verify_terminal_palette(
        output / f"{theme}-terminal.png", theme,
    )
    agent.call("close_app", {"app": "terminal"})
    agent.call("desktop_ready")

    capture_notification_scene(
        qmp, agent, output, theme, f"{theme}-notifications",
        output / f"{theme}-desktop.png", records,
    )


def capture_display_scale_scenes(
    qmp: QMP,
    agent: GuestControl,
    output: Path,
    scale_percent: str,
    records: list[dict],
) -> tuple[dict, dict]:
    scale_state = agent.call(
        "set_display_scale", {"scale": scale_percent}, timeout=30,
    )
    expected_scale = int(scale_percent) / 100
    if (not scale_state.get("ready")
            or abs(scale_state.get("scale", 0) - expected_scale) >= 0.01):
        raise RuntimeError(f"Guest did not apply display scale: {scale_state}")

    prefix = f"blue-scale-{scale_percent}"
    try:
        ready = agent.call("desktop_ready")
        capture(qmp, output, f"{prefix}-desktop", "blue", records, ready)

        agent.call("open_app", {"app": "settings"})
        ready = agent.call("open_page", {"page": "appearance"})
        capture(qmp, output, f"{prefix}-appearance", "blue", records, ready)
        ready = agent.call("open_page", {"page": "system"})
        capture(qmp, output, f"{prefix}-settings", "blue", records, ready)
        agent.call("close_app", {"app": "settings"})
        agent.call("desktop_ready")

        ready = agent.call("open_popup", {"popup": "launcher"})
        record = capture(qmp, output, f"{prefix}-launcher", "blue", records, ready)
        record["popup_render"] = verify_popup_render(
            output / f"{prefix}-desktop.png", output / f"{prefix}-launcher.png",
            "launcher",
        )
        press(qmp, "esc")
        agent.call("desktop_ready")

        ready = agent.call("open_popup", {"popup": "quick_settings"})
        record = capture(
            qmp, output, f"{prefix}-quick-settings", "blue", records, ready,
        )
        record["popup_render"] = verify_popup_render(
            output / f"{prefix}-desktop.png",
            output / f"{prefix}-quick-settings.png", "quick_settings",
        )
        press(qmp, "esc")
        agent.call("desktop_ready")

        ready = agent.call("open_app", {"app": "files"})
        record = capture(qmp, output, f"{prefix}-nautilus", "blue", records, ready)
        glass_state, glass_render_state = wait_for_glass_window_state(
            agent, "files", "blue",
        )
        record["glass_state"] = glass_state
        record["glass_render_state"] = glass_render_state
        record["gtk_glass_render"] = verify_gtk_glass_surface(
            output / f"{prefix}-nautilus.png", "blue",
            output / f"{prefix}-desktop.png",
            glass_state,
        )
        agent.call("close_app", {"app": "files"})
        agent.call("desktop_ready")

        ready = agent.call("open_app", {"app": "terminal"})
        if ready.get("profile_palette") != "Aurora Blue":
            raise RuntimeError(f"Ptyxis did not retain Aurora Blue at scale: {ready}")
        record = capture(qmp, output, f"{prefix}-terminal", "blue", records, ready)
        record["terminal_palette_render"] = verify_terminal_palette(
            output / f"{prefix}-terminal.png", "blue",
        )
        agent.call("close_app", {"app": "terminal"})
        agent.call("desktop_ready")

        capture_notification_scene(
            qmp, agent, output, "blue", f"{prefix}-notifications",
            output / f"{prefix}-desktop.png", records,
        )
    finally:
        restored = agent.call("restore_display_scale", timeout=30)

    if (not restored.get("restored")
            or abs(restored.get("scale", 0) - 1.0) >= 0.01):
        raise RuntimeError(f"Guest did not restore its original display scale: {restored}")
    ready = agent.call("desktop_ready")
    record = capture(
        qmp, output, f"{prefix}-restored-desktop", "blue", records, ready,
    )
    record["display_scale_percent"] = 100
    for record in records:
        if record["file"].startswith(f"{prefix}-"):
            record["display_scale_percent"] = int(scale_percent)
    return scale_state, restored


def check_installed_icons(agent: GuestControl, output: Path) -> None:
    report = agent.call("icon_resolution", timeout=45)
    (output / "icon-resolution.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )


def check_shell_logs(agent: GuestControl, output: Path) -> None:
    report = agent.call("shell_logs", timeout=25)
    (output / "shell-log-report.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    if not report.get("passed"):
        raise RuntimeError(f"GNOME Shell logged JS errors: {report.get('js_errors')}")


def refresh_appearance_page(agent: GuestControl) -> dict:
    agent.call("open_page", {"page": "home"})
    return agent.call("open_page", {"page": "appearance"})


def main() -> int:
    global WIDTH, HEIGHT
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("iso", type=Path, nargs="?")
    parser.add_argument(
        "--disk-image", type=Path,
        help="boot a disposable Ubuntu qcow2 image; guest writes are discarded",
    )
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--timeout", type=int, default=480)
    parser.add_argument("--accel", choices=("auto", "kvm", "tcg"), default="auto")
    parser.add_argument(
        "--resolution", type=parse_resolution, default=(WIDTH, HEIGHT),
        metavar="WIDTHxHEIGHT",
        help="QEMU framebuffer size (default: 1536x1024)",
    )
    parser.add_argument(
        "--display-scale", choices=("125", "150", "200"),
        help="capture scale-specific UI scenes and restore the guest display",
    )
    args = parser.parse_args()
    WIDTH, HEIGHT = args.resolution
    try:
        media_args = boot_media_arguments(args.iso, args.disk_image)
    except ValueError as error:
        parser.error(str(error))
    image = args.iso or args.disk_image
    if not image.is_file():
        parser.error(f"guest image does not exist: {image}")
    qemu = shutil.which("qemu-system-x86_64")
    if not qemu:
        parser.error("qemu-system-x86_64 is required")
    if args.timeout <= 0:
        parser.error("timeout must be positive")
    try:
        accel = choose_acceleration(args.accel)
    except ValueError as error:
        parser.error(str(error))

    args.out.mkdir(parents=True, exist_ok=True)
    records: list[dict] = []
    qemu_version = subprocess.run(
        [qemu, "--version"], check=True, capture_output=True, text=True
    ).stdout.splitlines()[0]

    with tempfile.TemporaryDirectory(prefix="localzet-gnome-visual-") as temporary:
        tmp = Path(temporary)
        serial = tmp / "serial.log"
        qemu_stderr = tmp / "qemu-stderr.log"
        monitor = tmp / "qmp.sock"
        control_socket = tmp / "visual-control.sock"
        vnc_socket = tmp / "display.sock"
        cpu = "host" if accel == "kvm" else "max"
        command = [
            qemu, "-machine", "q35", "-accel", accel, "-cpu", cpu,
            "-m", "4096", "-smp", "2", "-nic", "none",
            "-device", f"virtio-vga,xres={WIDTH},yres={HEIGHT},edid=on",
            "-device", "qemu-xhci,id=xhci", "-device", "usb-tablet,bus=xhci.0",
            "-device", "virtio-serial-pci,id=visual-serial",
            "-chardev", f"socket,id=visual-control,path={control_socket},server=on,wait=off",
            "-device", "virtserialport,chardev=visual-control,name=org.localzet.visual-test",
            "-display", f"vnc=unix:{vnc_socket},share=force-shared", "-monitor", "none",
            "-qmp", f"unix:{monitor},server=on,wait=off",
            "-no-reboot", *media_args,
            "-serial", f"file:{serial}",
        ]
        guest_kind = "Live ISO" if args.iso else "disposable disk image"
        print(
            f"Starting real GNOME 50 guest from {guest_kind} with {accel} "
            f"(requested {args.accel})",
            flush=True,
        )
        stderr_stream = qemu_stderr.open("w", encoding="utf-8")
        process = subprocess.Popen(
            command, stdout=subprocess.DEVNULL, stderr=stderr_stream,
        )
        qmp = None
        agent = None
        try:
            qmp = QMP(monitor, timeout=20)
            agent = GuestControl(control_socket, timeout=20)
            graphical_vt = wait_for_ready(serial, process, args.timeout, qemu_stderr)
            try:
                greeting = agent.wait_ready(
                    timeout=min(args.timeout, GUEST_AGENT_READY_TIMEOUT)
                )
            except TimeoutError as error:
                channels = qmp.execute("query-chardev")
                raise RuntimeError(
                    "guest visual test agent did not open its virtio-serial port; "
                    f"QEMU channel state: {channels}"
                ) from error
            print(f"Guest control ready: {greeting}", flush=True)
            pause(3.0)

            press(qmp, "esc")
            pause(1.0)
            if args.display_scale:
                scale_state, scale_restore = capture_display_scale_scenes(
                    qmp, agent, args.out, args.display_scale, records,
                )
                check_shell_logs(agent, args.out)
                (args.out / "manifest.json").write_text(json.dumps({
                    "captured_at_utc": datetime.now(timezone.utc).isoformat(),
                    "capture_method": "QEMU QMP screendump from the Ubuntu 26.04 GNOME 50 Wayland session",
                    "guest_image": "live-iso" if args.iso else "disposable-qcow2",
                    "qemu": qemu_version,
                    "guest_resolution": [WIDTH, HEIGHT],
                    "active_graphical_vt": graphical_vt,
                    "guest_control_protocol": greeting,
                    "display_scale_percent": int(args.display_scale),
                    "display_scale_result": scale_state,
                    "display_scale_restore": scale_restore,
                    "records": records,
                }, indent=2) + "\n", encoding="utf-8")
                print(
                    f"Captured {len(records)} real GNOME framebuffer screens at "
                    f"{args.display_scale}% scale in {args.out}",
                    flush=True,
                )
                return 0

            first_login = agent.call("state")
            expected_blue = "file:///usr/share/backgrounds/localzet/aurora-blue.webp"
            if (first_login["icon_theme"] != "Localzet"
                    or first_login["gtk_theme"] != "Localzet-Aurora-Blue"
                    or first_login["picture_uri"] != expected_blue
                    or first_login["picture_uri_dark"] != expected_blue
                    or first_login["appearance"] != "blue"):
                raise RuntimeError(f"first-login Blue defaults are wrong: {first_login}")
            ready = agent.call("desktop_ready")
            capture(qmp, args.out, "first-login-defaults", "blue", records, ready)
            ready = agent.call("open_app", {"app": "files"})
            record = capture(
                qmp, args.out, "first-login-nautilus", "blue", records, ready,
            )
            glass_state, glass_render_state = wait_for_glass_window_state(
                agent, "files", "blue",
            )
            record["glass_state"] = glass_state
            record["glass_render_state"] = glass_render_state
            record["gtk_glass_render"] = verify_gtk_glass_surface(
                args.out / "first-login-nautilus.png", "blue",
                args.out / "first-login-defaults.png",
                glass_state,
            )
            agent.call("close_app", {"app": "files"})
            agent.call("desktop_ready")
            check_installed_icons(agent, args.out)

            source = agent.call("prime_restore_source")["state"]
            expected_black = "file:///usr/share/backgrounds/localzet/aurora-black.webp"
            if (source["icon_theme"] != "Adwaita"
                    or source["picture_uri"] != expected_black
                    or source["appearance"] != "purple"):
                raise RuntimeError(f"could not prepare restore source: {source}")
            ready = agent.call("desktop_ready")
            capture(qmp, args.out, "restore-source-desktop", "restore-source", records, ready)

            appearance_results = {}
            icon_resolution_results = {}
            for theme in ("blue", "purple", "black"):
                agent.call("open_app", {"app": "settings"})
                appearance_page = agent.call("open_page", {"page": "appearance"})
                capture(
                    qmp, args.out, f"{theme}-appearance-page",
                    theme, records, appearance_page,
                )
                applied = agent.call("select_theme", {"theme": theme}, timeout=45)
                state = applied["state"]
                expected_wallpaper = f"file:///usr/share/backgrounds/localzet/aurora-{theme}.webp"
                expected_accent = "blue" if theme == "blue" else "purple"
                if (state["appearance"] != theme
                        or state["icon_theme"] != ICON_THEMES[theme]
                        or state["gtk_theme"] != f"Localzet-Aurora-{theme.title()}"
                        or state["picture_uri"] != expected_wallpaper
                        or state["picture_uri_dark"] != expected_wallpaper
                        or state["accent_color"] != expected_accent
                        or state["color_scheme"] != "prefer-dark"):
                    raise RuntimeError(f"Aurora {theme} settings did not apply: {state}")
                if state["ptyxis_palette"] not in (None, f"Aurora {theme.title()}"):
                    raise RuntimeError(f"Aurora {theme} terminal palette did not apply: {state}")
                appearance_results[theme] = state
                icon_report = agent.call("icon_resolution", timeout=45)
                icon_resolution_results[theme] = icon_report
                if (icon_report.get("theme") != ICON_THEMES[theme]
                        or icon_report.get("appearance") != theme
                        or any(not item.get("uses_expected_upstream")
                               for item in icon_report.get("places", []))):
                    raise RuntimeError(
                        f"Aurora {theme} did not resolve its upstream icon variant: "
                        f"{icon_report}"
                    )
                (args.out / f"icon-resolution-{theme}.json").write_text(
                    json.dumps(icon_report, ensure_ascii=False, indent=2) + "\n",
                    encoding="utf-8",
                )
                agent.call("close_app", {"app": "settings"})
                backdrop_ready = agent.call("desktop_ready")
                capture(
                    qmp, args.out, f"{theme}-desktop",
                    theme, records, backdrop_ready,
                )
                agent.call("open_app", {"app": "settings"})
                appearance_ready = agent.call("open_page", {"page": "appearance"})
                appearance_record = capture(
                    qmp, args.out, f"{theme}-appearance",
                    theme, records, appearance_ready,
                )
                appearance_record["settings_surface_render"] = verify_settings_surface(
                    args.out / appearance_record["file"],
                    theme,
                    args.display_scale or 100,
                    args.out / f"{theme}-desktop.png",
                )
                settings_ready = agent.call("open_page", {"page": "system"})
                capture(qmp, args.out, f"{theme}-settings", theme, records, settings_ready)
                agent.call("close_app", {"app": "settings"})
                agent.call("desktop_ready")
                capture_shell_scenes(
                    qmp, agent, args.out, theme, records,
                    desktop_captured=True,
                )

            agent.call("open_app", {"app": "settings"})
            agent.call("open_page", {"page": "appearance"})
            restored = agent.call("restore", timeout=45)
            restored_state = restored["state"]
            if (restored_state["appearance"] != "purple"
                    or restored_state["icon_theme"] != "Adwaita"
                    or restored_state["gtk_theme"] != "Yaru-dark"
                    or restored_state["picture_uri"] != expected_black
                    or restored_state["picture_uri_dark"] != expected_black
                    or restored_state["accent_color"] != "blue"
                    or restored_state["color_scheme"] != "default"
                    or restored_state["ptyxis_palette"] != "Aurora Blue"
                    or restored_state["restore_point"]):
                raise RuntimeError(f"Appearance did not restore the source state: {restored_state}")
            capture(qmp, args.out, "restored-appearance", "restored", records, restored)
            agent.call("close_app", {"app": "settings"})
            ready = agent.call("desktop_ready")
            capture(qmp, args.out, "restored-desktop", "restored", records, ready)
            check_shell_logs(agent, args.out)

            from PIL import Image, ImageChops

            desktops = {
                theme: Image.open(args.out / f"{theme}-desktop.png").convert("RGB")
                for theme in ("blue", "purple", "black")
            }
            theme_differences = {}
            for left, right in (("blue", "purple"), ("blue", "black"), ("purple", "black")):
                difference = ImageChops.difference(desktops[left], desktops[right])
                max_channel = ImageChops.lighter(
                    ImageChops.lighter(difference.getchannel(0), difference.getchannel(1)),
                    difference.getchannel(2),
                )
                changed = sum(max_channel.histogram()[16:])
                ratio = changed / (WIDTH * HEIGHT)
                theme_differences[f"{left}-{right}"] = ratio
                if ratio < 0.10:
                    raise RuntimeError(
                        f"Aurora {left} and {right} desktops are visually indistinguishable "
                        f"({ratio:.2%} changed pixels)"
                    )

            (args.out / "manifest.json").write_text(json.dumps({
                "captured_at_utc": datetime.now(timezone.utc).isoformat(),
                "capture_method": "QEMU QMP screendump from the Ubuntu 26.04 GNOME 50 Wayland session",
                "guest_image": "live-iso" if args.iso else "disposable-qcow2",
                "qemu": qemu_version,
                "guest_resolution": [WIDTH, HEIGHT],
                "active_graphical_vt": graphical_vt,
                "guest_control_protocol": greeting,
                "appearance_states": appearance_results,
                "icon_resolution_by_theme": icon_resolution_results,
                "restored_state": restored_state,
                "desktop_theme_changed_pixel_ratios": theme_differences,
                "records": records,
            }, indent=2) + "\n", encoding="utf-8")
            print(f"Captured {len(records)} real GNOME framebuffer screens in {args.out}", flush=True)
        finally:
            if agent:
                agent.close()
            if qmp:
                qmp.close()
            if process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait()
            stderr_stream.flush()
            stderr_stream.close()
            if qemu_stderr.is_file():
                shutil.copyfile(qemu_stderr, args.out / "qemu-stderr.log")
            if serial.is_file():
                shutil.copyfile(serial, args.out / "guest-serial.log")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

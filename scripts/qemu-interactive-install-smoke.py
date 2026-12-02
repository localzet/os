#!/usr/bin/env python3
"""QEMU-only test of the exact interactive installation candidate.

All writable disks are newly created temporary files. Test commands are
injected through a QEMU firmware data item and a local desktop terminal; the
candidate ISO contains no automatic test installer or credentials.
"""
from __future__ import annotations

import argparse
import base64
import importlib.util
import json
import os
from pathlib import Path
import secrets
import shutil
import socket
import subprocess
import tempfile
import time

LIVE = b"LOCALZET_LIVE_READY"
INSTALL = b"LOCALZET_CANDIDATE_INSTALLED"
READY = b"LOCALZET_CANDIDATE_DESKTOP"
WINE_READY = b"LOCALZET_CANDIDATE_WINE_READY"
WINDOWS_PREFIX_ARCHIVE_READY = b"LOCALZET_CANDIDATE_WINDOWS_PREFIX_ARCHIVE_READY"
LOCK_READY = b"LOCALZET_CANDIDATE_LOCKED"
FAIL = b"LOCALZET_CANDIDATE_FAILED"


def should_retry_with_tcg(accel: str, qemu_log: str) -> bool:
    """Retry only the known host KVM device-permission failure, never guest/QEMU errors."""
    return (
        accel == "kvm"
        and "Could not access KVM kernel module: Permission denied" in qemu_log
        and "failed to initialize kvm: Permission denied" in qemu_log
    )


def ensure_ci_kvm_access(device: Path = Path("/dev/kvm")) -> bool:
    """Refresh only this disposable GitHub runner's KVM ACL between guest boots."""
    if not device.exists():
        return False
    if os.access(device, os.R_OK | os.W_OK):
        return True
    if os.environ.get("GITHUB_ACTIONS") != "true":
        return False
    try:
        subprocess.run(
            ["sudo", "setfacl", "-m", f"u:{os.getuid()}:rw", str(device)],
            check=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            timeout=10,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        print(f"KVM ACL refresh failed: {exc}", flush=True)
        return False
    if os.access(device, os.R_OK | os.W_OK):
        print("PASS: refreshed CI /dev/kvm ACL before next guest", flush=True)
        return True
    print("KVM remains unavailable after ACL refresh; this guest will use TCG", flush=True)
    return False
LOCK_RECHECK = b"LOCALZET_CANDIDATE_STILL_LOCKED"
GLASS_BASE_READY = b"LOCALZET_CANDIDATE_GLASS_BASE_READY"
GLASS_READY = b"LOCALZET_CANDIDATE_GLASS_CAPTURE_READY"
GLASS_HIGH_CONTRAST_READY = b"LOCALZET_CANDIDATE_GLASS_HIGH_CONTRAST_READY"
GLASS_RESTORED = b"LOCALZET_CANDIDATE_GLASS_RESTORED"
PANEL_OPAQUE_READY = b"LOCALZET_CANDIDATE_PANEL_OPAQUE_WITH_WINDOW"
PANEL_RESTORED = b"LOCALZET_CANDIDATE_PANEL_RESTORED"


def foreign_fixture_module():
    spec = importlib.util.spec_from_file_location("foreign_fixture", Path(__file__).with_name("qemu-install-smoke.py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def evidence_module():
    spec = importlib.util.spec_from_file_location('visual_evidence', Path(__file__).with_name('visual-evidence.py'))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def parse_serial_geometry(line: bytes, marker: bytes) -> tuple[int, int, int, int]:
    """Parse a Shell geometry receipt in either legacy whitespace or CSV form."""
    prefix = marker + b" "
    if not line.startswith(prefix):
        raise ValueError("Geometry receipt has an unexpected marker")
    payload = line[len(prefix):].strip()
    parts = [part.strip() for part in payload.split(b",")] if b"," in payload else payload.split()
    if len(parts) != 4:
        raise ValueError("Geometry receipt must contain exactly four coordinates")
    try:
        return tuple(int(part) for part in parts)
    except ValueError as error:
        raise ValueError("Geometry receipt contains a non-integer coordinate") from error

def installed_glass_optical_region(x: int, y: int, width: int, height: int) -> tuple[int, int, int, int]:
    """Sample a quiet launcher strip, excluding app icons and text from the blur metric."""
    size = min(60, width // 10, height // 8)
    if size < 48:
        raise RuntimeError("Installed launcher is too small for the glass optical patch")
    left = x + round(width * 0.492)
    top = y + round(height * 0.857)
    right, bottom = left + size, top + size
    if left < x or top < y or right > x + width or bottom > y + height:
        raise RuntimeError("Installed glass optical patch falls outside launcher bounds")
    return left, top, right, bottom



def compact_ocr_alnum(text: str) -> str:
    """Normalize OCR separator loss without relaxing the required fixture token."""
    return "".join(character for character in text.casefold() if character.isalnum())


class Guest:
    def __init__(self, args, directory: Path, disk: Path, script: Path, label: str, live: bool, foreign: Path | None = None):
        self.serial = args.logs / f"{label}.serial.log"
        self.errors = args.logs / f"{label}.qemu.log"
        self.screen = args.logs / f"{label}.ppm"
        self.socket = directory / f"{label}.sock"
        variables = directory / f"{label}.fd"
        self.variables = variables
        self.ovmf_vars = Path(args.ovmf_vars)
        shutil.copyfile(self.ovmf_vars, variables)
        ensure_ci_kvm_access()
        self.accel = "kvm" if os.access("/dev/kvm", os.R_OK | os.W_OK) else "tcg"
        # The runner can lose /dev/kvm between boots; retain evidence.
        try:
            device = os.stat("/dev/kvm")
            kvm_state = f"mode={device.st_mode & 0o777:o} uid={device.st_uid} gid={device.st_gid}"
        except OSError as exc:
            kvm_state = f"unavailable: {exc}"
        print(f"{label}: QEMU accelerator={self.accel}; /dev/kvm {kvm_state}", flush=True)
        with (args.logs / "accelerators.tsv").open("a", encoding="utf-8") as stream:
            stream.write(f"{label}\t{self.accel}\t{kvm_state}\n")
        cpu = "host" if self.accel == "kvm" else "max"
        command = [
            "qemu-system-x86_64", "-machine", "q35,smm=on,usb=on", "-accel", self.accel,
            "-global", "driver=cfi.pflash01,property=secure,value=on",
            "-cpu", cpu, "-m", "6144", "-smp", "4", "-nic", "none",
            "-vga", "virtio", "-device", "usb-tablet", "-display", "none", "-monitor", "none", "-no-reboot",
            "-qmp", f"unix:{self.socket},server=on,wait=off",
            "-serial", f"file:{self.serial}",
            "-drive", f"if=pflash,format=raw,readonly=on,file={args.ovmf_code}",
            "-drive", f"if=pflash,format=raw,file={variables}",
            "-drive", f"if=none,id=target,file={disk},format=raw",
            "-device", "nvme,drive=target,serial=LZ_TEST_NVME",
            "-fw_cfg", f"name=opt/localzet/test,file={script}",
            "-fw_cfg", f"name=opt/localzet/fixture,file={args.fixture}",
            "-fw_cfg", f"name=opt/localzet/glassprobe,file={args.glass_fixture}",
        ]
        if not live and args.fixture32 is not None:
            command += ["-fw_cfg", f"name=opt/localzet/fixture32,file={args.fixture32}",
                        "-fw_cfg", f"name=opt/localzet/msi,file={args.msi_fixture}"]
        if live and foreign is not None:
            command += foreign_fixture_module().drive(foreign, "foreign", "LZ_KEEP_DISK")
        if live and args.boot_media == "usb":
            # Attach the unmodified hybrid ISO as a read-only USB mass-storage
            # device, not as a CD-ROM. This exercises the real USB source
            # exclusion path in the privileged installer.
            command += [
                "-device", "qemu-xhci,id=installusb",
                "-drive", f"if=none,id=installmedia,format=raw,readonly=on,file={args.iso}",
                "-device", "usb-storage,bus=installusb.0,drive=installmedia,removable=on,bootindex=1",
            ]
        elif live:
            command += ["-boot", "order=d", "-cdrom", str(args.iso)]
        else:
            command += ["-boot", "order=c"]
        self.command = command
        self.error_stream = self.errors.open("wb")
        self.process = subprocess.Popen(self.command, stdout=self.error_stream, stderr=self.error_stream)
        self.connection = None
        self.stream = None
        self.sequence = 0

    def _restart_with_tcg(self):
        """Retry the same disposable guest only after an explicit host KVM permission failure."""
        if self.stream:
            self.stream.close()
            self.stream = None
        if self.connection:
            self.connection.close()
            self.connection = None
        if self.process.poll() is None:
            self.process.terminate()
            try:
                self.process.wait(timeout=15)
            except subprocess.TimeoutExpired:
                self.process.kill()
                self.process.wait()
        self.error_stream.flush()
        self.error_stream.close()
        self.socket.unlink(missing_ok=True)
        # KVM failed before guest execution. Start from the original firmware
        # variables so the TCG retry is deterministic and isolated.
        shutil.copyfile(self.ovmf_vars, self.variables)
        self.accel = "tcg"
        self.command[self.command.index("-accel") + 1] = "tcg"
        self.command[self.command.index("-cpu") + 1] = "max"
        self.error_stream = self.errors.open("ab")
        self.process = subprocess.Popen(self.command, stdout=self.error_stream, stderr=self.error_stream)
        self.sequence = 0
        print("WARN: host denied KVM access; retrying the same disposable guest with TCG", flush=True)

    def connect(self):
        for attempt in range(2):
            deadline = time.monotonic() + 30
            while time.monotonic() < deadline:
                if self.process.poll() is not None:
                    break
                connection = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
                try:
                    connection.settimeout(10)
                    connection.connect(str(self.socket))
                    self.connection = connection
                    self.stream = connection.makefile("rwb")
                    if "QMP" not in json.loads(self.stream.readline()):
                        raise RuntimeError("Invalid QMP greeting")
                    self.qmp("qmp_capabilities")
                    return
                except OSError:
                    connection.close()
                    if self.connection is connection:
                        self.connection = None
                        self.stream = None
                    if self.process.poll() is None:
                        time.sleep(0.5)
            if self.process.poll() is not None:
                log = self.errors.read_text(encoding="utf-8", errors="replace")
                if should_retry_with_tcg(self.accel, log):
                    self._restart_with_tcg()
                    continue
                raise RuntimeError(
                    f"QEMU exited before QMP (status {self.process.returncode}): {log[-2000:]}"
                )
            raise RuntimeError("QMP unavailable while QEMU remained running; refusing to mask the failure")
        raise RuntimeError("QMP unavailable after the bounded KVM-to-TCG retry")

    def qmp(self, execute, arguments=None):
        self.sequence += 1
        self.stream.write((json.dumps({"execute": execute, "arguments": arguments or {},
                                       "id": self.sequence}) + "\n").encode())
        self.stream.flush()
        while True:
            line = self.stream.readline()
            if not line:
                raise RuntimeError("QMP disconnected")
            reply = json.loads(line)
            if reply.get("id") == self.sequence:
                if "error" in reply:
                    raise RuntimeError(str(reply["error"]))
                return reply.get("return")

    def key(self, name):
        self.qmp("human-monitor-command", {"command-line": f"sendkey {name} 40"})
        time.sleep(0.22 if self.accel == "kvm" else 0.35)

    def text(self, value):
        keys = {" ": "spc", "-": "minus", "_": "shift-minus", "/": "slash",
                ".": "dot", ";": "semicolon", "|": "shift-backslash",
                "'": "apostrophe", "=": "equal", ":": "shift-semicolon"}
        for char in value:
            if char in keys:
                self.key(keys[char])
            elif char.isascii() and char.isalnum():
                self.key("shift-" + char.lower() if char.isupper() else char)
            else:
                raise ValueError(f"Unsupported keyboard character {char!r}")

    def click(self, x, y):
        # Keep the button-down and button-up in separate QMP transactions.
        # Some tablet-backed guests coalesce a same-batch click into motion.
        self.qmp("input-send-event", {"events": [
            {"type": "abs", "data": {"axis": "x", "value": x}},
            {"type": "abs", "data": {"axis": "y", "value": y}},
            {"type": "btn", "data": {"down": True, "button": "left"}},
        ]})
        time.sleep(0.12)
        self.qmp("input-send-event", {"events": [
            {"type": "btn", "data": {"down": False, "button": "left"}},
        ]})
        time.sleep(1)

    def wake_display(self, reveal_lock=False):
        # Pointer motion only for normal captures. A locked GNOME session may
        # power down the virtual output even with idle blanking disabled; a
        # harmless modifier key wakes the greeter without typing a character,
        # submitting a password or unlocking the session.
        self.qmp("input-send-event", {"events": [
            {"type": "abs", "data": {"axis": "x", "value": 16384}},
            {"type": "abs", "data": {"axis": "y", "value": 16384}},
        ]})
        if reveal_lock:
            self.key("shift")

    def visual_capture(self, stage, region=None, wake=False, attempts=8):
        evidence = evidence_module()
        path = self.screen.with_name(f"{self.screen.stem}-{stage}.ppm")
        for attempt in range(attempts):
            if wake:
                self.wake_display(reveal_lock=True)
            time.sleep(2)
            self.capture(stage)
            if not path.is_file():
                continue
            metrics = evidence.visual_metrics(path, region)
            print(stage, "visual evidence", metrics, flush=True)
            if evidence.meaningful(metrics):
                return
        raise RuntimeError(f"{stage}: blank or insufficient screenshot evidence")

    def office_document(self):
        # The guest captures the editor's own X11 drawable, not the host
        # screen region. Transfer only this synthetic test document window.
        prefix = b"LOCALZET_CANDIDATE_OFFICE_PNG "
        lines = self.serial.read_bytes().splitlines()
        matches = [line[len(prefix):] for line in lines if line.startswith(prefix)]
        if len(matches) != 1 or len(matches[0]) > 2 * 1024**2:
            raise RuntimeError("Missing, duplicate or oversized Office window evidence")
        image = base64.b64decode(matches[0], validate=True)
        if not image.startswith(b"\x89PNG\r\n\x1a\n"):
            raise RuntimeError("Invalid Office PNG evidence")
        path = self.screen.with_name(f"{self.screen.stem}-office-document.png")
        path.write_bytes(image)
        evidence = evidence_module()
        metrics = evidence.visual_metrics(path)
        ink = evidence.document_ink(path)
        print("Office document drawable:", metrics, "blue fixture ink:", ink, flush=True)
        if not evidence.meaningful(metrics) or ink < 250:
            raise RuntimeError("Office document pixels missing")
        return path

    def office_region(self):
        lines = self.serial.read_text(errors="replace").splitlines()
        line = next(line for line in reversed(lines)
                    if line.startswith("LOCALZET_CANDIDATE_OFFICE_GEOMETRY "))
        x, y, w, h = map(int, line.split()[1:])
        # Exclude titlebar and outer wallpaper; inspect central app content.
        return (x + w//10, y + h//10, w*8//10, h*8//10)

    def _glass_detail_ratio(self, image_path):
        from PIL import Image, ImageChops, ImageFilter, ImageStat
        base_path = self.screen.with_name(f"{self.screen.stem}-glass-base.ppm")
        region = self._glass_region
        with Image.open(base_path) as base_source, Image.open(image_path) as glass_source:
            base = base_source.convert("L").crop(region)
            glass = glass_source.convert("L").crop(region)
        base_low = base.filter(ImageFilter.GaussianBlur(radius=6))
        glass_low = glass.filter(ImageFilter.GaussianBlur(radius=6))
        base_high = ImageChops.difference(base, base_low)
        glass_high = ImageChops.difference(glass, glass_low)
        sigma = lambda image: ImageStat.Stat(image).stddev[0]
        return sigma(glass_high) / sigma(base_high), sigma(glass_low) / sigma(base_low)

    def _glass_field_ratio(self, image_path):
        """Measure broad wallpaper color contrast, not borders or footer separators."""
        from PIL import Image, ImageFilter, ImageStat
        base_path = self.screen.with_name(f"{self.screen.stem}-glass-base.ppm")
        region = self._glass_region
        with Image.open(base_path) as base_source, Image.open(image_path) as glass_source:
            screen_width, screen_height = base_source.size
            if glass_source.size != base_source.size or abs(screen_width / screen_height - 1.6) > .02:
                raise RuntimeError("Installed glass probe screenshot geometry changed")
            base = base_source.convert("L").crop(region).filter(ImageFilter.GaussianBlur(radius=6))
            glass = glass_source.convert("L").crop(region).filter(ImageFilter.GaussianBlur(radius=6))
        split = round(screen_width * 189 / 360)
        left_width = split - region[0]
        if not 8 <= left_width <= base.width - 8:
            raise RuntimeError("Installed glass ROI no longer crosses the wallpaper field boundary")
        def field_means(image):
            left = image.crop((0, 0, left_width, image.height))
            right = image.crop((left_width, 0, image.width, image.height))
            return ImageStat.Stat(left).mean[0], ImageStat.Stat(right).mean[0]
        base_left, base_right = field_means(base)
        glass_left, glass_right = field_means(glass)
        baseline = abs(base_right - base_left)
        if baseline < 10:
            raise RuntimeError("Installed wallpaper probe lost its independent color fields")
        return abs(glass_right - glass_left) / baseline

    def launch(self, app):
        self.key("alt-f2")
        time.sleep(1)
        self.text(app)
        self.key("ret")
        time.sleep(6)

    def wait(self, marker, timeout):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            lines = self.serial.read_bytes().splitlines() if self.serial.exists() else []
            glass_failures = [line for line in lines
                              if line.startswith(b"LOCALZET_GLASS_DIAG_FAILURE ")]
            if glass_failures:
                raise RuntimeError("Installed compositor glass diagnostic failed: " +
                                   glass_failures[-1].decode("utf-8", "replace"))
            if b"LOCALZET_CANDIDATE_FILES_CAPTURE_READY" in lines and not getattr(self, "_files_drawable_captured", False):
                # The guest already verified the real Nautilus drawable is active.
                # Do not move the pointer: that could change hover/focus state in the captured window.
                prefix = b"LOCALZET_CANDIDATE_FILES_PNG "
                matches = [line[len(prefix):] for line in lines if line.startswith(prefix)]
                if len(matches) != 1 or len(matches[0]) > 2 * 1024**2:
                    raise RuntimeError("Missing, duplicate or oversized installed Files drawable")
                image = base64.b64decode(matches[0], validate=True)
                if not image.startswith(b"\x89PNG\r\n\x1a\n"):
                    raise RuntimeError("Invalid installed Files PNG evidence")
                path = self.screen.with_name(f"{self.screen.stem}-files.png")
                path.write_bytes(image)
                title_lines = [line for line in lines
                               if line.startswith(b"LOCALZET_CANDIDATE_FILES_TITLE ")]
                if len(title_lines) != 1 or b"Localzet Visual Fixture" not in title_lines[0]:
                    raise RuntimeError("Missing or incorrect GNOME Files fixture title receipt")
                geometry_lines = [line for line in lines
                                  if line.startswith(b"LOCALZET_CANDIDATE_FILES_GEOMETRY ")]
                if len(geometry_lines) != 1:
                    raise RuntimeError("Missing or duplicate GNOME Files window geometry")
                values = geometry_lines[0].split()
                if len(values) != 5:
                    raise RuntimeError("Invalid GNOME Files window geometry")
                _, _, width, height = map(int, values[1:])
                if width < 600 or height < 400:
                    raise RuntimeError("GNOME Files window is too small for visual acceptance")
                from PIL import Image
                with Image.open(path) as screenshot:
                    if screenshot.width < 600 or screenshot.height < 400:
                        raise RuntimeError(f"GNOME Files drawable is too small: {screenshot.size}")
                metrics = evidence_module().visual_metrics(path)
                print("GNOME Files drawable visual evidence:", metrics, flush=True)
                if not evidence_module().meaningful(metrics):
                    raise RuntimeError("GNOME Files drawable is blank or visually insufficient")
                ocr = subprocess.run(
                    ["tesseract", str(path), "stdout", "-l", "eng"],
                    check=True, capture_output=True, text=True, timeout=30,
                ).stdout.casefold()
                required = ("localzet visual fixture", "metrics.csv", "readme.md")
                missing = [token for token in required if token not in ocr]
                if missing or "localzet-test@" in ocr:
                    raise RuntimeError(
                        f"Installed Files drawable is not the populated Nautilus window; "
                        f"missing={missing}, OCR={ocr[:1000]}"
                    )
                print("PASS: OCR confirms the actual populated GNOME Files drawable", flush=True)
                self._files_drawable_captured = True
            if b"LOCALZET_CANDIDATE_ABOUT_CAPTURE_READY" in lines and not getattr(self, "_about_qmp_captured", False):
                # The guest stopped the test-owned Components and Windows
                # Runtime services before launching About. Dismiss only Shell
                # overlays here: Alt+F4 could close the About page being tested.
                self.key("esc")
                self.wake_display()
                time.sleep(2)
                self.capture("about")
                path = self.screen.with_name(f"{self.screen.stem}-about.ppm")
                metrics = evidence_module().visual_metrics(path)
                print("Installed About page visual evidence:", metrics, flush=True)
                if not evidence_module().meaningful(metrics):
                    raise RuntimeError("Installed Control Center About page is blank or visually insufficient")
                about_ocr = subprocess.run(
                    ["tesseract", str(path), "stdout", "-l", "eng"],
                    check=True, capture_output=True, text=True, timeout=30,
                ).stdout.casefold()
                if "localzet" not in compact_ocr_alnum(about_ocr):
                    raise RuntimeError("Installed About page does not identify Localzet OS: " + repr(about_ocr[:700]))
                if not any(token in about_ocr for token in ("version", "gnome", "memory")):
                    raise RuntimeError("Installed About page is missing system details: " + repr(about_ocr[:700]))
                print("PASS: actual installed Control Center About page identifies Localzet OS", flush=True)
                self._about_qmp_captured = True
            if b"LOCALZET_CANDIDATE_APPEARANCE_CAPTURE_READY" in lines and not getattr(self, "_appearance_qmp_captured", False):
                self.wake_display()
                time.sleep(2)
                self.capture("appearance")
                path = self.screen.with_name(f"{self.screen.stem}-appearance.ppm")
                metrics = evidence_module().visual_metrics(path)
                print("Installed Appearance settings visual evidence:", metrics, flush=True)
                if not evidence_module().meaningful(metrics):
                    raise RuntimeError("Installed Appearance settings page is blank or visually insufficient")
                appearance_ocr = subprocess.run(
                    ["tesseract", str(path), "stdout", "-l", "eng"],
                    check=True, capture_output=True, text=True, timeout=30,
                ).stdout.casefold()
                if "appearance" not in appearance_ocr or "dark" not in appearance_ocr:
                    raise RuntimeError("Installed Appearance page does not show the dark-style controls: " +
                                       repr(appearance_ocr[:700]))
                print("PASS: actual installed Appearance settings page shows dark-style controls", flush=True)
                self._appearance_qmp_captured = True
            if b"LOCALZET_CANDIDATE_CONTAINERS_CAPTURE_READY" in lines and not getattr(self, "_containers_qmp_captured", False):
                # Earlier first-session probes can leave the GNOME Shell
                # application launcher above the newly activated window. Close
                # that transient surface before taking evidence; do not weaken
                # the foreground OCR or resource-interaction assertions.
                self.key("esc")
                time.sleep(0.5)
                self.wake_display()
                time.sleep(2)
                self.capture("containers-installed")
                path = self.screen.with_name(f"{self.screen.stem}-containers-installed.ppm")
                metrics = evidence_module().visual_metrics(path, (0, 0, 1280, 800))
                print("Installed Containers full-screen evidence:", metrics, flush=True)
                if not evidence_module().meaningful(metrics):
                    raise RuntimeError("Installed Containers compositor capture is blank or visually insufficient")
                ocr = subprocess.run(
                    ["tesseract", str(path), "stdout", "-l", "eng"],
                    check=True, capture_output=True, text=True, timeout=30,
                ).stdout.casefold()
                # The foreground title is checked in its own enlarged crop below.
                # Full-frame OCR can miss the centered title even when it is visible.
                required = (
                    "localzet",
                    "localzet-candidate-visual-fixture",
                    "localzet-installed-rootless-fixture:ci",
                    "running",
                )
                missing = [token for token in required if token not in ocr]

                # OCR on the full 1280x800 Wayland frame can split a centered
                # two-line title or a small sidebar label. Inspect enlarged,
                # independent crops instead of weakening the foreground check.
                from PIL import Image
                title_path = path.with_name(f"{path.stem}-title.png")
                sidebar_path = path.with_name(f"{path.stem}-sidebar.png")
                with Image.open(path) as screenshot:
                    if screenshot.size != (1280, 800):
                        raise RuntimeError(f"Unexpected installed Containers frame size: {screenshot.size}")
                    title_crop = screenshot.crop((200, 30, 850, 85)).resize(
                        (1300, 110), Image.Resampling.LANCZOS)
                    sidebar_crop = screenshot.crop((0, 70, 220, 360)).resize(
                        (660, 870), Image.Resampling.LANCZOS)
                    title_crop.save(title_path)
                    sidebar_crop.save(sidebar_path)
                title_ocr = subprocess.run(
                    ["tesseract", str(title_path), "stdout", "-l", "eng", "--psm", "6"],
                    check=True, capture_output=True, text=True, timeout=30,
                ).stdout.casefold()
                sidebar_ocr = subprocess.run(
                    ["tesseract", str(sidebar_path), "stdout", "-l", "eng", "--psm", "6"],
                    check=True, capture_output=True, text=True, timeout=30,
                ).stdout.casefold()
                if "containers" not in title_ocr or "localzet os" not in title_ocr:
                    missing.append("foreground Containers title and Localzet OS brand")
                if "compose" not in sidebar_ocr:
                    missing.append("Compose navigation entry")
                if missing:
                    raise RuntimeError(
                        f"Installed Containers foreground OCR mismatch; missing={missing}; "
                        f"title={title_ocr[:300]!r}; sidebar={sidebar_ocr[:500]!r}; full={ocr[:1200]!r}"
                    )
                print("PASS: OCR confirms the actual populated rootless Containers window", flush=True)

                # Exercise the installed native Wayland UI, not only its title.
                # This fixed 1280x800 guest has a stable first-row and detail-toolbar
                # layout; QMP clicks use normalized absolute coordinates.
                self.click(round(600 / 1279 * 32767), round(260 / 799 * 32767))
                time.sleep(2)
                self.capture("containers-selected")
                selected_path = self.screen.with_name(f"{self.screen.stem}-containers-selected.ppm")
                selected_crop_path = selected_path.with_name(f"{selected_path.stem}-detail.png")
                with Image.open(selected_path) as screenshot:
                    screenshot.crop((230, 480, 1265, 690)).resize(
                        (2070, 420), Image.Resampling.LANCZOS).save(selected_crop_path)
                selected_ocr = subprocess.run(
                    ["tesseract", str(selected_crop_path), "stdout", "-l", "eng", "--psm", "6"],
                    check=True, capture_output=True, text=True, timeout=30,
                ).stdout.casefold()
                if ("localzet-candidate-visual-fixture" not in selected_ocr or
                        "localzet-installed-rootless-fixture:ci" not in selected_ocr):
                    raise RuntimeError(
                        "Selecting the installed rootless fixture did not populate the detail pane: "
                        + repr(selected_ocr[:500])
                    )

                # Metrics and logs must come from the selected, running Docker
                # container. The log fixture emits one unique line and then stays
                # alive, so the UI can fetch it without racing container exit.
                self.click(round(297 / 1279 * 32767), round(541 / 799 * 32767))
                metrics_ocr = ""
                metrics_crop_path = selected_path.with_name(f"{selected_path.stem}-metrics.png")
                for attempt in range(10):
                    time.sleep(1)
                    self.capture("containers-metrics")
                    metrics_path = self.screen.with_name(f"{self.screen.stem}-containers-metrics.ppm")
                    with Image.open(metrics_path) as screenshot:
                        screenshot.crop((230, 480, 1265, 690)).resize(
                            (2070, 420), Image.Resampling.LANCZOS).save(metrics_crop_path)
                    metrics_ocr = subprocess.run(
                        ["tesseract", str(metrics_crop_path), "stdout", "-l", "eng", "--psm", "6"],
                        check=True, capture_output=True, text=True, timeout=30,
                    ).stdout.casefold()
                    if "cpu" in metrics_ocr and "%" in metrics_ocr:
                        break
                if "cpu" not in metrics_ocr or "%" not in metrics_ocr:
                    raise RuntimeError("Installed Containers Metrics action returned no CPU snapshot: " +
                                       repr(metrics_ocr[:500]))

                self.click(round(391 / 1279 * 32767), round(541 / 799 * 32767))
                logs_ocr = ""
                normalized_logs_ocr = ""
                logs_crop_path = selected_path.with_name(f"{selected_path.stem}-logs.png")
                for attempt in range(10):
                    time.sleep(1)
                    self.capture("containers-logs")
                    logs_path = self.screen.with_name(f"{self.screen.stem}-containers-logs.ppm")
                    with Image.open(logs_path) as screenshot:
                        screenshot.crop((230, 480, 1265, 690)).resize(
                            (2070, 420), Image.Resampling.LANCZOS).save(logs_crop_path)
                    logs_ocr = subprocess.run(
                        ["tesseract", str(logs_crop_path), "stdout", "-l", "eng", "--psm", "6"],
                        check=True, capture_output=True, text=True, timeout=30,
                    ).stdout.casefold()
                    # Tesseract rendered the visible underscores as spaces in
                    # the real guest capture. Normalize separators only; keep
                    # every letter of the unique fixture token mandatory.
                    normalized_logs_ocr = compact_ocr_alnum(logs_ocr)
                    if "localzetlogfixture" in normalized_logs_ocr:
                        break
                if "localzetlogfixture" not in normalized_logs_ocr:
                    raise RuntimeError("Installed Containers Logs action did not show the live Docker log fixture: " +
                                       repr(logs_ocr[:500]))
                print("PASS: installed Containers row selection, live CPU metrics and Docker logs", flush=True)
                self._containers_qmp_captured = True
            if b"LOCALZET_CANDIDATE_OFFICE_CAPTURE_READY" in lines and not getattr(self, "_office_qmp_captured", False):
                self.wake_display()
                time.sleep(2)
                self.capture("office-compositor")
                self._office_qmp_captured = True
            if GLASS_BASE_READY in lines and not getattr(self, "_glass_base_captured", False):
                self.wake_display()
                time.sleep(2)
                self.capture("glass-base")
                base_path = self.screen.with_name(f"{self.screen.stem}-glass-base.ppm")
                if not base_path.is_file() or base_path.stat().st_size == 0:
                    raise RuntimeError("Missing installed-session glass baseline")
                from PIL import Image
                with Image.open(base_path) as base_image:
                    width, height = base_image.size
                if width < 600 or height < 400:
                    raise RuntimeError("Installed-session glass baseline is too small")
                button_lines = [line for line in lines
                                if line.startswith(b"LOCALZET_CANDIDATE_GLASS_BUTTON ")]
                if len(button_lines) != 1:
                    raise RuntimeError("Missing or duplicate measured Localzet launcher button")
                button = parse_serial_geometry(button_lines[0], b"LOCALZET_CANDIDATE_GLASS_BUTTON")
                if len(button) != 4:
                    raise RuntimeError("Invalid measured Localzet launcher button")
                bx, by, bw, bh = button
                if (bx < 0 or by < 0 or bw < 16 or bh < 16 or
                        bx + bw > width or by + bh > height):
                    raise RuntimeError("Measured Localzet launcher button is outside the installed screen")
                # Click the actual Shell-reported dock button, not a guessed
                # panel coordinate. Scale its center to QMP's absolute range.
                self.click(round((bx + bw / 2) / (width - 1) * 32767),
                           round((by + bh / 2) / (height - 1) * 32767))
                self._glass_base_captured = True
            if GLASS_READY in lines and not getattr(self, "_glass_qmp_captured", False):
                self.wake_display()
                time.sleep(2)
                self.capture("glass-compositor")
                path = self.screen.with_name(f"{self.screen.stem}-glass-compositor.ppm")
                base_path = self.screen.with_name(f"{self.screen.stem}-glass-base.ppm")
                geometry_lines = [line for line in lines
                                  if line.startswith(b"LOCALZET_CANDIDATE_GLASS_GEOMETRY ")]
                if len(geometry_lines) != 1:
                    raise RuntimeError("Missing or duplicate installed glass geometry")
                x, y, width, height = parse_serial_geometry(geometry_lines[0], b"LOCALZET_CANDIDATE_GLASS_GEOMETRY")
                if width < 400 or height < 300:
                    raise RuntimeError("Installed launcher is too small for optical acceptance")
                if not path.is_file() or not base_path.is_file():
                    raise RuntimeError("Missing installed compositor glass screenshots")
                from PIL import Image, ImageChops, ImageFilter, ImageStat
                region = installed_glass_optical_region(x, y, width, height)
                self._glass_region = region
                with Image.open(base_path) as base_source:
                    base = base_source.convert("L").crop(region)
                from PIL import ImageStat
                base_low = base.filter(ImageFilter.GaussianBlur(radius=6))
                base_high = ImageChops.difference(base, base_low)
                base_high_sigma = ImageStat.Stat(base_high).stddev[0]
                base_low_sigma = ImageStat.Stat(base_low).stddev[0]
                if base_high_sigma < 10 or base_low_sigma < 10:
                    raise RuntimeError("Installed wallpaper probe lacks independent high- and low-frequency detail")
                high_ratio, low_ratio = self._glass_detail_ratio(path)
                field_ratio = self._glass_field_ratio(path)
                print("Installed QEMU glass high-frequency ratio:", round(high_ratio, 3),
                      "low-frequency retention:", round(low_ratio, 3),
                      "broad-field retention:", round(field_ratio, 3), flush=True)
                if high_ratio >= .15:
                    raise RuntimeError("Installed Shell.BlurEffect BACKGROUND retained checkerboard detail")
                if low_ratio <= .20 or field_ratio <= .18:
                    raise RuntimeError("Installed glass is too opaque; broad wallpaper color was lost")
                self._glass_qmp_captured = True
            if GLASS_HIGH_CONTRAST_READY in lines and not getattr(self, "_glass_high_contrast_captured", False):
                self.wake_display()
                time.sleep(2)
                self.capture("glass-high-contrast")
                path = self.screen.with_name(f"{self.screen.stem}-glass-high-contrast.ppm")
                if not path.is_file():
                    raise RuntimeError("Missing installed high-contrast fallback screenshot")
                high_ratio, low_ratio = self._glass_detail_ratio(path)
                field_ratio = self._glass_field_ratio(path)
                print("Installed high-contrast fallback high-frequency ratio:",
                      round(high_ratio, 3), "low-frequency retention:", round(low_ratio, 3),
                      "broad-field retention:", round(field_ratio, 3), flush=True)
                if low_ratio > .15 or field_ratio > .15:
                    raise RuntimeError("High-contrast mode retained wallpaper color")
                self._glass_high_contrast_captured = True
            if GLASS_RESTORED in lines and not getattr(self, "_glass_restored_captured", False):
                self.wake_display()
                time.sleep(2)
                self.capture("glass-restored")
                path = self.screen.with_name(f"{self.screen.stem}-glass-restored.ppm")
                if not path.is_file():
                    raise RuntimeError("Missing restored compositor glass screenshot")
                high_ratio, low_ratio = self._glass_detail_ratio(path)
                field_ratio = self._glass_field_ratio(path)
                print("Restored compositor glass high-frequency ratio:",
                      round(high_ratio, 3), "low-frequency retention:", round(low_ratio, 3),
                      "broad-field retention:", round(field_ratio, 3), flush=True)
                if high_ratio >= .15 or low_ratio <= .20 or field_ratio <= .18:
                    raise RuntimeError("Compositor glass did not restore after high-contrast mode")
                self._glass_restored_captured = True
            if PANEL_OPAQUE_READY in lines and not getattr(self, "_panel_opaque_captured", False):
                self.wake_display()
                time.sleep(2)
                self.capture("panel-window-opaque")
                self._panel_opaque_captured = True
            if PANEL_RESTORED in lines and not getattr(self, "_panel_restored_captured", False):
                self.wake_display()
                time.sleep(2)
                self.capture("panel-glass-restored")
                self._panel_restored_captured = True
            if marker in lines:
                print(f"PASS: {marker.decode()}", flush=True)
                return
            if any(line.startswith(FAIL) for line in lines) or self.process.poll() is not None:
                break
            time.sleep(1)
        if self.serial.exists():
            lines = self.serial.read_bytes().splitlines()
            # Do not dump megabytes of base64 screenshot data into CI logs.
            filtered = b"\n".join(line for line in lines
                                  if not line.startswith((b"LOCALZET_CANDIDATE_OFFICE_PNG ", b"LOCALZET_CANDIDATE_OFFICE_FAILED_PNG ")))
            print(filtered[-30000:].decode(errors="replace"), flush=True)
        self.capture()
        raise RuntimeError(f"Missing {marker.decode()}")

    def capture(self, stage=None):
        try:
            self.qmp("screendump", {"filename": str(self.screen.with_name(f"{self.screen.stem}-{stage}.ppm") if stage else self.screen)})
        except (OSError, RuntimeError, ValueError) as error:
            print(f"QMP capture unavailable: {error}", flush=True)

    def close(self):
        if self.stream:
            self.stream.close()
        if self.connection:
            self.connection.close()
        if self.process.poll() is None:
            self.process.terminate()
            try:
                self.process.wait(timeout=15)
            except subprocess.TimeoutExpired:
                self.process.kill()
                self.process.wait()
        self.error_stream.close()


def installation_script(password, boot_media, expect_foreign=False):
    return """#!/bin/bash
set -Eeuo pipefail
exec >/dev/ttyS0 2>&1
# Preserve the failing command in CI so installed-session failures are actionable.
trap 'status=$?; failed_command=$BASH_COMMAND; failed_line=\${BASH_LINENO[0]:-$LINENO}; printf "\nLOCALZET_CANDIDATE_FAILED line=%s status=%s command=%q\n" "$failed_line" "$status" "$failed_command"' ERR
printf '\\nLOCALZET_CANDIDATE_INSTALL_STARTED\\n'
pgrep -u localzet -f /usr/bin/localzet-installer >/dev/null
findmnt --mountpoint /sys/firmware/efi/efivars || true
for flag in /sys/firmware/efi/efivars/SecureBoot-* /sys/firmware/efi/efivars/SetupMode-*; do
    if test -f "$flag"; then printf '%s: ' "$flag"; od -An -t u1 "$flag"; fi
done
export PYTHONPATH=/opt/localzet-os/src
python3 - <<'PY' | /usr/lib/localzet/installer-backend
import json
from localzet.installer.interactive import eligible_plan, live_source_disk, confirmation_for
from localzet.installer.preflight import read_lsblk
from localzet.installer.target import identity
payload = read_lsblk()
target = next(d for d in payload["blockdevices"] if d.get("serial") == "LZ_TEST_NVME")
if """ + repr(expect_foreign) + """:
    foreign = next(d for d in payload["blockdevices"] if d.get("serial") == "LZ_KEEP_DISK")
    assert foreign.get("path") != target.get("path")
    assert len(foreign.get("children", [])) == 2, "Existing GPT fixture must be visible"
    print("PASS: existing foreign GPT disk present", file=__import__("sys").stderr)
source_disk = live_source_disk()
expected_media = """ + repr(boot_media) + """
if expected_media == "usb":
    assert source_disk is not None, "USB boot source must resolve to a physical device"
    source = next(d for d in payload["blockdevices"] if d.get("path") == source_disk)
    assert source.get("tran") == "usb", "Boot source must be a USB mass-storage disk"
    assert source_disk != target.get("path")
    print("PASS: USB media excluded from installation target", file=__import__("sys").stderr)
else:
    assert source_disk is None, "Expected an optical boot source"
plan = eligible_plan(payload, identity(target), source_disk)
print(json.dumps({"plan": plan, "confirmation": confirmation_for(plan),
                  "backup_acknowledged": True, "username": "localzet-test",
                  "password": """ + repr(password) + """}))
PY
sync
printf '\\nLOCALZET_CANDIDATE_INSTALLED\\n'
"""



def foreign_refusal_script(password, boot_media):
    """Exercise the privileged backend's existing multiple-disk refusal."""
    return """#!/bin/bash
set -Eeuo pipefail
exec >/dev/ttyS0 2>&1
trap 'printf "\\nLOCALZET_CANDIDATE_FAILED\\n"' ERR
printf '\\nLOCALZET_CANDIDATE_INSTALL_STARTED\\n'
pgrep -u localzet -f /usr/bin/localzet-installer >/dev/null
export PYTHONPATH=/opt/localzet-os/src
python3 - <<'PY'
import json
import subprocess
from localzet.installer.interactive import live_source_disk, confirmation_for
from localzet.installer.preflight import read_lsblk
from localzet.installer.target import identity, read_only_target_plan
payload = read_lsblk()
target = next(d for d in payload["blockdevices"] if d.get("serial") == "LZ_TEST_NVME")
foreign = next(d for d in payload["blockdevices"] if d.get("serial") == "LZ_KEEP_DISK")
assert target["path"] != foreign["path"]
assert len(foreign.get("children", [])) == 2
source = live_source_disk()
if """ + repr(boot_media) + """ == "usb":
    assert source is not None and source not in (target["path"], foreign["path"])
    assert next(d for d in payload["blockdevices"] if d.get("path") == source)["tran"] == "usb"
else:
    assert source is None
plan = read_only_target_plan(payload, identity(target))
request = {"plan": plan, "confirmation": confirmation_for(plan),
           "backup_acknowledged": True, "username": "localzet-test",
           "password": """ + repr(password) + """}
result = subprocess.run(["/usr/lib/localzet/installer-backend"],
                        input=json.dumps(request), text=True, capture_output=True, timeout=60)
assert result.returncode == 2, result.returncode
assert "Для первой версии отключите все остальные диски" in result.stderr, result.stderr
fresh = read_lsblk()
target_after = next(d for d in fresh["blockdevices"] if d.get("serial") == "LZ_TEST_NVME")
assert not target_after.get("children") and not target_after.get("pttype") and not target_after.get("fstype")
assert not subprocess.check_output(["wipefs", "--no-act", "--noheadings", "--output", "TYPE", target_after["path"]], text=True).strip()
print("PASS: privileged backend refused additional disk; target still blank")
PY
printf '\\nLOCALZET_CANDIDATE_FOREIGN_REFUSED\\n'
"""


def installed_script(archive_profile=None, containers=False, office=False, executive_review=False, native_files=False, office_render_mode="default", branded_control_center=False, windows_matrix=False, telegram=False, network_preload=False, windows_prefix_archive=False):
    if windows_prefix_archive and not windows_matrix:
        raise ValueError("Wine prefix archive acceptance requires the installed x86/MSI matrix")
    if office_render_mode not in ("default", "software-disable-gpu", "fresh-profile", "isolated-x11"):
        raise ValueError("Invalid Office render mode")
    if office_render_mode != "default" and not (office and executive_review):
        raise ValueError("Office rendering diagnostics require executive office review")
    script = r"""#!/bin/bash
set -Eeuo pipefail
exec >/dev/ttyS0 2>&1
trap 'printf "\nLOCALZET_CANDIDATE_FAILED line=%s status=%s\n" "$LINENO" "$?"' ERR
[[ "$(findmnt -n -o FSTYPE /)" == ext4 ]]
[[ "$(findmnt -n -o FSTYPE /boot/efi)" == vfat ]]
for point in / /boot/efi; do
    parent="$(lsblk -dn -o PKNAME "$(findmnt -n -o SOURCE "$point")")"
    [[ "$(lsblk -dn -o SERIAL "/dev/$parent")" == LZ_TEST_NVME ]]
done
if grep -qw boot=casper /proc/cmdline; then exit 2; fi
PYTHONPATH=/opt/localzet-os/src python3 -m localzet.installer.audit /
test -x /usr/bin/localzet-recovery
/usr/bin/localzet-recovery > /run/localzet-recovery-check.json
python3 - <<'PY'
import json
from pathlib import Path
report = json.loads(Path("/run/localzet-recovery-check.json").read_text())
assert report["live_session"] is False, report
assert report["package_audit"] == "clean", report
assert report["kernel"]["running_pair_present"], report
assert report["grub"]["running_normal_entry"], report
assert report["grub"]["running_recovery_entry"], report
assert report["root_filesystem"] == "ext4" and report["esp_filesystem"] == "vfat", report
assert report["writes_performed"] is False and report["rollback_verified"] is False, report
print(json.dumps(report, sort_keys=True))
print("PASS: installed recovery diagnostic and kernel menu entries")
PY
[[ "$(passwd -S localzet-test | cut -d ' ' -f2)" == P ]]
pgrep -u localzet-test -x gnome-shell >/dev/null
[[ -x /usr/lib/localzet/install-nectarlink ]]
[[ -x /usr/bin/wine ]]
[[ -f /usr/share/polkit-1/actions/org.localzet.install-nectarlink.policy ]]
# The validation console is a separate authenticated TTY. Find the actual
# Wayland session, return to its VT, then require it to be active.
session=""
while read -r candidate _; do
    if [[ "$(loginctl show-session "$candidate" -p Name --value)" == localzet-test &&
          "$(loginctl show-session "$candidate" -p Seat --value)" == seat0 &&
          "$(loginctl show-session "$candidate" -p Type --value)" == wayland ]]; then
        session="$candidate"
        break
    fi
done < <(loginctl list-sessions --no-legend)
[[ -n "$session" ]]
vt="$(loginctl show-session "$session" -p VTNr --value)"
[[ "$vt" =~ ^[1-9][0-9]*$ ]]
chvt "$vt"
for attempt in $(seq 1 20); do
    [[ "$(loginctl show-session "$session" -p Active --value)" == yes ]] && break
    sleep 1
done
[[ "$(loginctl show-session "$session" -p Active --value)" == yes ]]
uid="$(id -u localzet-test)"
home="$(getent passwd localzet-test | cut -d: -f6)"
[[ -n "$home" && -d "$home" ]]
# The installed smoke runs from a serial TTY, not the graphical session.
# Export the authenticated session's actual XWayland display into transient
# user units instead of assuming systemd --user imported DISPLAY/XAUTHORITY.
gnome_shell_pid="$(pgrep -u "$uid" -x gnome-shell | head -n 1)"
[[ -n "$gnome_shell_pid" ]]
gnome_shell_env="$(tr '\0' '\n' < "/proc/$gnome_shell_pid/environ")"
x11_display="$(sed -n 's/^DISPLAY=//p' <<< "$gnome_shell_env" | head -n 1)"
x11_authority="$(sed -n 's/^XAUTHORITY=//p' <<< "$gnome_shell_env" | head -n 1)"
if [[ -z "$x11_display" ]]; then
    # Mutter may expose an XWayland socket without importing DISPLAY into the
    # compositor environment. Use only a socket that already exists.
    for socket in /tmp/.X11-unix/X*; do
        [[ -S "$socket" ]] || continue
        x11_display=":${socket##*X}"
        break
    done
fi
if [[ -z "$x11_display" ]]; then
    echo "Authenticated GNOME session has no XWayland display/socket" >&2
    printf 'Session type: %s\\n' "$(loginctl show-session "$session" -p Type --value)" >&2
    pgrep -a Xwayland >&2 || true
    find /tmp/.X11-unix -maxdepth 1 -type s -printf '%f\\n' >&2 || true
    journalctl -b --no-pager -o cat | grep -i Xwayland | tail -n 40 >&2 || true
    exit 1
fi
if [[ -z "$x11_authority" ]]; then
    for candidate in "$home/.Xauthority" /run/user/"$uid"/.mutter-Xwaylandauth.*; do
        [[ -f "$candidate" ]] || continue
        x11_authority="$candidate"
        break
    done
fi
x11_env=(--setenv=GDK_BACKEND=x11 --setenv=GSK_RENDERER=cairo --setenv=GTK_A11Y=none --setenv=WAYLAND_DISPLAY= --setenv=XDG_CURRENT_DESKTOP=GNOME --setenv="DISPLAY=$x11_display")
if [[ -n "$x11_authority" ]]; then
    x11_env+=(--setenv="XAUTHORITY=$x11_authority")
fi
printf 'PASS: captured authenticated XWayland environment DISPLAY=%s\n' "$x11_display"
# Launch from the real authenticated GNOME user manager, not a burst of
# Alt+F2 keystrokes that can race the compositor and TTY switch.
launch_app() {
    local app="$1" pattern="$2"
    runuser -u localzet-test -- env XDG_RUNTIME_DIR="/run/user/$uid" \
        DBUS_SESSION_BUS_ADDRESS="unix:path=/run/user/$uid/bus" \
        systemd-run --user --collect --unit="localzet-candidate-$app" "/usr/bin/$app"
    for attempt in $(seq 1 45); do
        if pgrep -u localzet-test -f "$pattern" >/dev/null; then return 0; fi
        sleep 1
    done
    echo "Application did not launch: $app" >&2
    unit="localzet-candidate-$app.service"
    runuser -u localzet-test -- env XDG_RUNTIME_DIR="/run/user/$uid" \
        DBUS_SESSION_BUS_ADDRESS="unix:path=/run/user/$uid/bus" \
        systemctl --user status "$unit" --no-pager -l >&2 || true
    runuser -u localzet-test -- env XDG_RUNTIME_DIR="/run/user/$uid" \
        DBUS_SESSION_BUS_ADDRESS="unix:path=/run/user/$uid/bus" \
        journalctl --user -u "$unit" --no-pager -n 100 -o cat >&2 || true
    return 1
}
launch_app_x11() {
    local unit="$1" process_name="$2"
    process_name="${process_name##*/}"
    shift 2
    runuser -u localzet-test -- env XDG_RUNTIME_DIR="/run/user/$uid" \
        DBUS_SESSION_BUS_ADDRESS="unix:path=/run/user/$uid/bus" \
        systemd-run --user --collect --unit="$unit" "${x11_env[@]}" "$@"
    for attempt in $(seq 1 45); do
        if pgrep -u localzet-test -x "$process_name" >/dev/null; then return 0; fi
        sleep 1
    done
    echo "X11 application did not launch: $unit" >&2
    runuser -u localzet-test -- env XDG_RUNTIME_DIR="/run/user/$uid" \
        DBUS_SESSION_BUS_ADDRESS="unix:path=/run/user/$uid/bus" \
        systemctl --user status "$unit.service" --no-pager -l >&2 || true
    runuser -u localzet-test -- env XDG_RUNTIME_DIR="/run/user/$uid" \
        DBUS_SESSION_BUS_ADDRESS="unix:path=/run/user/$uid/bus" \
        journalctl --user -u "$unit.service" --no-pager -n 80 -o cat >&2 || true
    return 1
}
test -s "$home/.local/share/org.gnome.Ptyxis/palettes/aurora.palette"
test "$(runuser -u localzet-test -- env XDG_RUNTIME_DIR="/run/user/$uid" DBUS_SESSION_BUS_ADDRESS="unix:path=/run/user/$uid/bus" gsettings get org.gnome.Ptyxis default-profile-uuid)" = "'4e6f25d9af1244aa896f5b028bf7a020'"
test "$(runuser -u localzet-test -- env XDG_RUNTIME_DIR="/run/user/$uid" DBUS_SESSION_BUS_ADDRESS="unix:path=/run/user/$uid/bus" gsettings get org.gnome.Ptyxis.Profile:/org/gnome/Ptyxis/Profiles/4e6f25d9af1244aa896f5b028bf7a020/ palette)" = "'xterm'"
launch_app ptyxis /usr/bin/ptyxis
launch_app localzet-settings /usr/bin/localzet-settings
launch_app localzet-windows /usr/bin/localzet-windows
launch_app localzet-connect /usr/bin/localzet-connect
runuser -u localzet-test -- env XDG_RUNTIME_DIR="/run/user/$uid" \
    DBUS_SESSION_BUS_ADDRESS="unix:path=/run/user/$uid/bus" \
    gnome-extensions list --active | grep -Fx localzet-shell@localzet.com
runuser -u localzet-test -- env XDG_RUNTIME_DIR="/run/user/$uid" \
    DBUS_SESSION_BUS_ADDRESS="unix:path=/run/user/$uid/bus" \
    gnome-extensions list --active | grep -Fx ubuntu-appindicators@ubuntu.com
runuser -u localzet-test -- env XDG_RUNTIME_DIR="/run/user/$uid" \
    DBUS_SESSION_BUS_ADDRESS="unix:path=/run/user/$uid/bus" \
    gdbus call --session --dest org.kde.StatusNotifierWatcher --object-path /StatusNotifierWatcher \
    --method org.freedesktop.DBus.Properties.Get org.kde.StatusNotifierWatcher IsStatusNotifierHostRegistered | grep -F true
# Stage host-built test data outside the installed image. No credentials
# or testing service are baked into the distribution.
install -d -m 0755 /run/localzet-candidate-check
printf '\nLOCALZET_CANDIDATE_FIXTURE_COPY\n'
install -m 0644 /sys/firmware/qemu_fw_cfg/by_name/opt/localzet/fixture/raw \
    /run/localzet-candidate-check/smoke.exe
test -s /run/localzet-candidate-check/smoke.exe
runuser -u localzet-test -- env PYTHONPATH=/opt/localzet-os/src /usr/bin/python3 - <<'SHORTCUTTEST'
from pathlib import Path
from localzet.windows_shortcuts import ShortcutStore
store = ShortcutStore()
fixture = Path("/run/localzet-candidate-check/smoke.exe")
key = store.save(fixture, "ci-smoke", "Localzet original test application")
try:
    assert store.load(key)["profile"] == "ci-smoke"
    assert store.load(key)["file"] == str(fixture)
    desktop = store.apps / ("com.localzet.WindowsApp." + key + ".desktop")
    assert "Exec=/usr/bin/localzet-windows --shortcut " + key in desktop.read_text()
finally:
    store.remove(key)
assert fixture.is_file()
print("PASS: installed Windows menu shortcut roundtrip; EXE preserved")
SHORTCUTTEST
sha256sum /run/localzet-candidate-check/smoke.exe
printf '\nLOCALZET_CANDIDATE_FIXTURE_READY\n'
cat > /run/localzet-candidate-check/run-wine.sh <<'USERTEST'
#!/bin/bash
set -Eeuo pipefail
[[ $EUID != 0 ]]
data="$(mktemp -d "$HOME/.localzet-wine-ci.XXXXXXXX")"
printf 'Wine fixture filesystem:\n'
df -h "$data"
df -i "$data"
cleanup_wine() {
    local result=$?
    trap - EXIT
    if [[ -n "${WINESERVER:-}" && -x "$WINESERVER" ]]; then
        for prefix in "$data/localzet/windows/prefixes/"*; do
            [[ -d "$prefix" ]] || continue
            if ! WINEPREFIX="$prefix" timeout 30 "$WINESERVER" -w; then
                printf 'Wine server still active; retaining test prefix: %s\n' "$prefix" >&2
                exit 1
            fi
        done
    fi
    rm -rf -- "$data"
    exit "$result"
}
trap cleanup_wine EXIT
export XDG_DATA_HOME="$data" WINEDLLOVERRIDES="mscoree,mshtml=" WINEDEBUG=-all
export WINEPREFIX="$data/localzet/windows/prefixes/ci-smoke"
mkdir -p "$WINEPREFIX"
wineboot --init
server="$(command -v wineserver || true)"
if [[ -z "$server" ]]; then
    while IFS= read -r path; do
        case "$path" in
            */wineserver|*/wineserver64)
                if [[ -x "$path" && -f "$path" ]]; then server="$path"; break; fi ;;
        esac
    done < <(dpkg -L wine64 libwine wine-common)
fi
[[ -x "$server" ]]
export WINESERVER="$server"
"$WINESERVER" -w
set +e
timeout 240 python3 /opt/localzet-os/src/localzet/windows_runtime.py /run/localzet-candidate-check/smoke.exe --profile ci-smoke --run
status=$?
set -e
printf 'Installed Wine fixture exit code: %s\n' "$status"
"$WINESERVER" -w
test "$status" -eq 42
test -s "$WINEPREFIX/system.reg"
USERTEST
chmod 0755 /run/localzet-candidate-check/run-wine.sh
printf '\nLOCALZET_CANDIDATE_DESKTOP\n'
# Use the GNOME user's systemd manager, which inherits the real graphical
# environment. The fixture remains unprivileged, with no console focus needed.
printf '\nLOCALZET_CANDIDATE_WINE_START\n'
runuser -u localzet-test -- env XDG_RUNTIME_DIR="/run/user/$uid" \
    DBUS_SESSION_BUS_ADDRESS="unix:path=/run/user/$uid/bus" \
    systemd-run --user --wait --pipe --collect /usr/bin/timeout 300 /bin/bash /run/localzet-candidate-check/run-wine.sh
printf '\nLOCALZET_CANDIDATE_WINE_READY\n'
"""

    if windows_matrix:
        matrix_copy = r"""
install -m 0644 /sys/firmware/qemu_fw_cfg/by_name/opt/localzet/fixture32/raw \
    /run/localzet-candidate-check/smoke32.exe
install -m 0644 /sys/firmware/qemu_fw_cfg/by_name/opt/localzet/msi/raw \
    /run/localzet-candidate-check/fixture.msi
test -s /run/localzet-candidate-check/smoke32.exe
test -s /run/localzet-candidate-check/fixture.msi
"""
        copy_marker = "test -s /run/localzet-candidate-check/smoke.exe\n"
        assert script.count(copy_marker) == 1
        script = script.replace(copy_marker, copy_marker + matrix_copy)
        matrix_run = r"""
set +e
timeout 240 python3 /opt/localzet-os/src/localzet/windows_runtime.py /run/localzet-candidate-check/smoke32.exe --profile ci-smoke --run
status=$?
set -e
printf 'Installed Wine x86 fixture exit code: %s\n' "$status"
"$WINESERVER" -w
test "$status" -eq 42
original="$WINEPREFIX"
export WINEPREFIX="$data/localzet/windows/prefixes/ci-msi"
mkdir -p "$WINEPREFIX"
wineboot --init
"$WINESERVER" -w
set +e
WINEDEBUG=+msi timeout 240 python3 /opt/localzet-os/src/localzet/windows_runtime.py /run/localzet-candidate-check/fixture.msi --profile ci-msi --run > "$data/msi.log" 2>&1
status=$?
set -e
printf 'Installed Wine MSI fixture exit code: %s\n' "$status"
"$WINESERVER" -w
if [[ "$status" -ne 0 ]]; then
    tail -n 120 "$data/msi.log" >&2
    exit "$status"
fi
test -s "$WINEPREFIX/system.reg"
found="$(find "$WINEPREFIX/drive_c/users" -type f -path "*/LocalzetFixture/payload.txt")"
test -n "$found"
printf 'Localzet original MSI fixture\n' | cmp - "$found"
test -z "$(find "$original/drive_c" -type f -path "*/LocalzetFixture/payload.txt")"
printf 'PASS: installed Wine x86 and original MSI verified in distinct prefixes\n'
"""
        if windows_prefix_archive:
            matrix_run += r"""
export WINEPREFIX="$data/localzet/windows/prefixes/ci-smoke"
"$WINESERVER" -w
PYTHONPATH=/opt/localzet-os/src python3 - <<'PY'
import hashlib
import json
import os
from pathlib import Path
import re
import tarfile

from localzet.windows_prefix_archive import backup_prefix, prefix_exists, restore_prefix

def digest(path):
    value = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            value.update(chunk)
    return value.hexdigest()

data_home = Path(os.environ["XDG_DATA_HOME"])
source = data_home / "localzet/windows/prefixes/ci-smoke"
assert source.is_dir()
assert (source / "system.reg").is_file() and (source / "user.reg").is_file()
assert os.readlink(source / "dosdevices/c:") == "../drive_c"
assert os.readlink(source / "dosdevices/z:") == "/"
optical_mapping = source / "dosdevices/d::"
assert optical_mapping.is_symlink(), "Wine prefix is missing its host optical-drive mapping"
optical_target = os.readlink(optical_mapping)
assert re.fullmatch(r"/dev/(?:sr[0-9]{1,3}|cdrom|dvd|cdrw|dvdrw)", optical_target), optical_target

backup_dir = data_home / "localzet/windows/backups"
backup_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
archive = backup_dir / "ci-smoke.tar.gz"
saved = backup_prefix(data_home, "ci-smoke", archive)
assert archive.is_file() and archive.stat().st_size > 0
with tarfile.open(archive, "r:gz") as bundle:
    manifest = json.load(bundle.extractfile("manifest.json"))
assert manifest["schema"] == 2
assert {"path": "dosdevices/d::", "target": optical_target} in manifest["omitted_device_links"]
assert saved["omitted_device_links"] >= 1
assert saved["entries"] == len(manifest["entries"])
files = [entry for entry in manifest["entries"] if entry["type"] == "file"]
assert files, "Wine prefix backup contains no regular files"

restored = restore_prefix(data_home, archive, "ci-smoke-restored")
target = Path(restored["path"])
assert prefix_exists(data_home, "ci-smoke-restored")
for entry in files:
    path = target / entry["path"]
    assert path.is_file(), entry["path"]
    assert digest(path) == entry["sha256"], entry["path"]
assert os.readlink(target / "dosdevices/c:") == "../drive_c"
assert os.readlink(target / "dosdevices/z:") == "/"

archive_hash = digest(archive)
try:
    backup_prefix(data_home, "ci-smoke", archive)
except FileExistsError:
    pass
else:
    raise AssertionError("Wine prefix backup overwrote an existing archive")
assert digest(archive) == archive_hash

user_reg = target / "user.reg"
user_reg_hash = digest(user_reg)
try:
    restore_prefix(data_home, archive, "ci-smoke-restored")
except FileExistsError:
    pass
else:
    raise AssertionError("Wine prefix restore overwrote an existing profile")
assert digest(user_reg) == user_reg_hash

print("PASS: installed Wine prefix backup/restore with per-file SHA-256 and no-overwrite")
print("LOCALZET_CANDIDATE_WINDOWS_PREFIX_ARCHIVE_READY")
PY
"""
        run_marker = 'test -s "$WINEPREFIX/system.reg"\nUSERTEST'
        assert script.count(run_marker) == 1
        script = script.replace(run_marker, 'test -s "$WINEPREFIX/system.reg"\n' + matrix_run + "USERTEST")
        script = script.replace("/usr/bin/timeout 300 /bin/bash /run/localzet-candidate-check/run-wine.sh",
                                f"/usr/bin/timeout {1020 if windows_prefix_archive else 840} /bin/bash /run/localzet-candidate-check/run-wine.sh")
    if archive_profile:
        check = r"""
PYTHONPATH=/opt/localzet-os/src python3 - <<'PY'
import json
from pathlib import Path
import subprocess
from localzet.profiles import load_manifest, plan
receipt = json.loads(Path("/usr/share/localzet/archive-profile-plan.json").read_text())
expected = plan(load_manifest(Path("/opt/localzet-os/config/profiles.json")), ARCHIVE_PROFILE)
assert receipt == expected
packages = expected["ubuntu_package_candidates"]
output = subprocess.check_output(["dpkg-query", "-W", "-f=${Package}\\t${db:Status-Abbrev}\\n", *packages], text=True)
assert set(output.splitlines()) == {name + "\tii " for name in packages}, output
assert not expected["install_ready"]
print("PASS: installed archive profile package inventory; external components remain pending")
PY
test -x /usr/bin/flatpak
test -x /usr/bin/localzet-apps
test -x /usr/lib/localzet/install-netbird
test -x /usr/lib/localzet/install-usernet
test -f /usr/share/polkit-1/actions/org.localzet.install-network.policy
launch_app localzet-apps /usr/bin/localzet-apps
test -x /usr/bin/localzet-ai
test -x /usr/bin/localzet-ai-install
test -x /usr/bin/localzet-ai-workspace
test -x /usr/bin/localzet-mcp
test -x /usr/bin/gpg
test -s /usr/share/icons/Aurora/scalable/apps/com.localzet.AIWorkspace.svg
launch_app localzet-ai-workspace /usr/bin/localzet-ai-workspace
launch_app vlc /usr/bin/vlc
launch_app qbittorrent /usr/bin/qbittorrent
pgrep -u localzet-test -x vlc >/dev/null
pgrep -u localzet-test -x qbittorrent >/dev/null
"""
        # Constant, allowlisted profile name; no arbitrary shell interpolation.
        assert archive_profile in ("standard", "complete")
        check = check.replace("ARCHIVE_PROFILE", repr(archive_profile))
        script = script.replace("printf '\\nLOCALZET_CANDIDATE_DESKTOP\\n'", check + "printf '\\nLOCALZET_CANDIDATE_DESKTOP\\n'")
        assert "installed archive profile package inventory" in script
    if telegram:
        if archive_profile not in ("standard", "complete"):
            raise ValueError("Telegram preinstall requires an archive profile")
        check = r"""
test -s /usr/share/localzet/telegram-review/refs.tsv
test -s /var/lib/flatpak/exports/share/applications/org.telegram.desktop.desktop
test "$(flatpak info --system --show-commit org.telegram.desktop)" = "$(cat /usr/share/localzet/telegram-review/app-commit)"
test "$(flatpak info --system --show-origin org.telegram.desktop)" = flathub
runuser -u localzet-test -- env XDG_RUNTIME_DIR="/run/user/$uid" DBUS_SESSION_BUS_ADDRESS="unix:path=/run/user/$uid/bus" \
    /usr/bin/python3 -c 'import sys; sys.path.insert(0, "/opt/localzet-os/src"); from localzet.app_catalog import action, flatpak_installed; assert action("telegram", flatpak_installed())[0] == "launch"'
runuser -u localzet-test -- env XDG_RUNTIME_DIR="/run/user/$uid" DBUS_SESSION_BUS_ADDRESS="unix:path=/run/user/$uid/bus" \
    systemd-run --user --collect --unit=localzet-candidate-telegram /usr/bin/flatpak run --system org.telegram.desktop
telegram_ready=0
for attempt in $(seq 1 90); do
    if runuser -u localzet-test -- env XDG_RUNTIME_DIR="/run/user/$uid" /usr/bin/flatpak ps --columns=application | grep -Fx org.telegram.desktop; then
        sleep 5
        if runuser -u localzet-test -- env XDG_RUNTIME_DIR="/run/user/$uid" /usr/bin/flatpak ps --columns=application | grep -Fx org.telegram.desktop; then
            telegram_ready=1; break
        fi
    fi
    sleep 1
done
if [[ "$telegram_ready" != 1 ]]; then
    runuser -u localzet-test -- env XDG_RUNTIME_DIR="/run/user/$uid" journalctl --user -u localzet-candidate-telegram --no-pager -n 80 || true
    exit 2
fi
printf 'PASS: preloaded system Telegram app and signed runtime launched offline as desktop user\n'
runuser -u localzet-test -- env XDG_RUNTIME_DIR="/run/user/$uid" DBUS_SESSION_BUS_ADDRESS="unix:path=/run/user/$uid/bus" \
    systemctl --user stop localzet-candidate-telegram.service
"""
        script = script.replace("printf '\\nLOCALZET_CANDIDATE_DESKTOP\\n'", check + "printf '\\nLOCALZET_CANDIDATE_DESKTOP\\n'")
    if network_preload:
        if archive_profile != "complete":
            raise ValueError("Network preload requires Complete")
        check = r"""
test "$(dpkg-query -W -f='${Version}' usernet)" = 0.5.12.2026110805
test -x /opt/UserNet/UserNet
test -s /usr/share/applications/com.localzet.usernet.desktop
test -s /usr/share/localzet/network-preload/netbird/netbird_0.83.1_linux_amd64.deb
test -s /usr/share/localzet/network-preload/netbird/netbird-ui_0.83.1_linux_amd64.deb
if systemctl is-enabled --quiet usernet-helper.service || systemctl is-active --quiet usernet-helper.service || ip link show wt0 >/dev/null 2>&1; then
    echo "Unexpected UserNet helper or NetBird tunnel" >&2
    exit 2
fi
ip -j route show table main > /run/localzet-candidate-check/network-before.json
# Exercise the exact production installer in an authenticated, isolated
# guest. No internet NIC, so any attempted download cannot succeed.
PKEXEC_UID="$uid" /usr/bin/python3 -I /usr/lib/localzet/install-network-client.py netbird
test "$(dpkg-query -W -f='${Version}' netbird)" = 0.83.1
test "$(dpkg-query -W -f='${Version}' netbird-ui)" = 0.83.1
systemctl is-active --quiet netbird.service
runuser -u localzet-test -- env PYTHONPATH=/opt/localzet-os/src /usr/bin/python3 - <<'NETWORKTEST'
import time
from localzet.netbird import status
for attempt in range(30):
    report = status()
    if report["state"] in ("NeedsLogin", "Idle"):
        break
    time.sleep(1)
assert report["state"] in ("NeedsLogin", "Idle"), report
assert report.get("total", 0) == report.get("connected", 0) == 0, report
print("PASS: cached NetBird installed offline and unregistered daemon responded")
NETWORKTEST
launch_app localzet-network /usr/bin/localzet-network
runuser -u localzet-test -- env XDG_RUNTIME_DIR="/run/user/$uid" DBUS_SESSION_BUS_ADDRESS="unix:path=/run/user/$uid/bus" \
    systemd-run --user --collect --unit=localzet-candidate-usernet --setenv=LIBGL_ALWAYS_SOFTWARE=1 /opt/UserNet/UserNet
for attempt in $(seq 1 45); do
    if pgrep -u localzet-test -f '/opt/UserNet/UserNet' >/dev/null; then break; fi
    sleep 1
done
sleep 5
pgrep -u localzet-test -f '/opt/UserNet/UserNet' >/dev/null
if systemctl is-enabled --quiet usernet-helper.service || systemctl is-active --quiet usernet-helper.service || ip link show wt0 >/dev/null 2>&1; then
    echo "Unexpected UserNet helper or NetBird tunnel" >&2
    exit 2
fi
ip -j route show table main > /run/localzet-candidate-check/network-after.json
python3 - <<'ROUTES'
import json
from pathlib import Path
def defaults(name):
    return [r for r in json.loads(Path("/run/localzet-candidate-check/network-" + name + ".json").read_text()) if r.get("dst") == "default"]
assert defaults("before") == defaults("after")
ROUTES
printf 'PASS: preinstalled UserNet launched unprivileged without helper or default route changes\n'
runuser -u localzet-test -- env XDG_RUNTIME_DIR="/run/user/$uid" DBUS_SESSION_BUS_ADDRESS="unix:path=/run/user/$uid/bus" \
    systemctl --user stop localzet-candidate-usernet.service
"""
        script = script.replace("printf '\\nLOCALZET_CANDIDATE_DESKTOP\\n'", check + "printf '\\nLOCALZET_CANDIDATE_DESKTOP\\n'")
    if containers:
        check = r"""
test -x /usr/bin/localzet-hardware-manager
test -x /usr/sbin/localzet-install-drivers
test -f /usr/lib/systemd/system/localzet-hardware-firstboot.timer
test ! -e /etc/localzet/hardware-auto
test ! -e /usr/lib/localzet/hardware-auto-enabled
if systemctl is-enabled --quiet localzet-hardware-firstboot.timer; then
    echo "Unexpected automatic hardware setup without consent"; exit 2
fi
test -s /usr/share/icons/Aurora/index.theme
for icon in com.localzet.Settings com.localzet.Hardware com.localzet.Containers org.gnome.Nautilus org.gnome.Ptyxis; do
    test -s "/usr/share/icons/Aurora/scalable/apps/$icon.svg"
done
test "$(runuser -u localzet-test -- env XDG_RUNTIME_DIR="/run/user/$uid" DBUS_SESSION_BUS_ADDRESS="unix:path=/run/user/$uid/bus" gsettings get org.gnome.desktop.interface icon-theme)" = "'Aurora'"
for glyph in launcher browser files terminal settings; do
    test -s "/usr/share/gnome-shell/extensions/localzet-shell@localzet.com/icons/$glyph.svg"
done
launch_app localzet-hardware-manager /usr/bin/localzet-hardware-manager
test -x /usr/bin/localzet-containers
dpkg-query -W docker.io docker-compose-v2 gir1.2-vte-3.91
/usr/bin/docker compose version
for unit in docker.service docker.socket containerd.service; do
    if systemctl is-enabled --quiet "$unit" || systemctl is-active --quiet "$unit"; then
        echo "Unexpected enabled or active Docker unit: $unit"; exit 2
    fi
done
if id -nG localzet-test | tr ' ' '\n' | grep -Fxq docker; then
    echo "Unexpected docker group access"; exit 2
fi
test -f /usr/lib/systemd/user/localzet-rootless-docker.service
test -s /usr/share/localzet/docker-rootless.json
# Earlier GUI checks have already verified these test-owned processes.
# Close only their explicit transient units, not arbitrary user processes.
# Keep GNOME alive; start Containers after the rootless engine fixture is ready.
for app in ptyxis localzet-settings localzet-windows localzet-connect localzet-apps localzet-ai-workspace vlc qbittorrent localzet-hardware-manager nautilus gnome-control-center localzet-network localzet-containers; do
    unit="localzet-candidate-$app.service"
    if runuser -u localzet-test -- env XDG_RUNTIME_DIR="/run/user/$uid" DBUS_SESSION_BUS_ADDRESS="unix:path=/run/user/$uid/bus" systemctl --user is-active --quiet "$unit"; then
        runuser -u localzet-test -- env XDG_RUNTIME_DIR="/run/user/$uid" DBUS_SESSION_BUS_ADDRESS="unix:path=/run/user/$uid/bus" systemctl --user stop "$unit"
    fi
done
if pgrep -u localzet-test -f /usr/bin/localzet-containers >/dev/null; then
    echo "Unexpected stale Localzet Containers process before rootless fixture" >&2
    exit 2
fi
echo "Rootless guest prerequisites:"
uname -r
free -m
df -h "$home"
cat /proc/loadavg
systemd-detect-virt || true
dpkg-query -W rootlesskit uidmap slirp4netns fuse-overlayfs docker.io busybox-static
/usr/bin/busybox true
grep -E '^(localzet-test|1000):' /etc/subuid /etc/subgid || true
for key in kernel.unprivileged_userns_clone kernel.apparmor_restrict_unprivileged_userns user.max_user_namespaces; do
    sysctl "$key" || true
done
if ! runuser -u localzet-test -- env XDG_RUNTIME_DIR="/run/user/$uid" DBUS_SESSION_BUS_ADDRESS="unix:path=/run/user/$uid/bus" \
    systemd-run --user --wait --pipe --collect --setenv=PYTHONPATH=/opt/localzet-os/src /usr/bin/python3 -c '
import os
from pathlib import Path
import subprocess
import tarfile
import tempfile
from localzet.rootless_docker import change
from localzet.containers import Engine
docker = ["/usr/bin/docker", "--host", "unix:///run/user/" + str(os.getuid()) + "/docker.sock"]
tag = "localzet-installed-rootless-fixture:ci"
fixture_name = "localzet-candidate-visual-fixture"
success = False
def run(*args):
    return subprocess.check_output(docker + list(args), text=True, timeout=150).strip()
try:
    assert change("start") == "rootless подтверждён"
    assert Engine().inventory() == ()
    print("PASS: installed managed rootless Docker responded to real inventory", flush=True)
    with tempfile.TemporaryDirectory(prefix=".localzet-rootless-ci-", dir=Path.home()) as directory:
        archive = Path(directory) / "fixture.tar"
        with tarfile.open(archive, "w") as output:
            output.add("/usr/bin/busybox", arcname="bin/busybox", recursive=False)
        run("import", str(archive), tag)
    assert run("run", "--rm", "--network", "none", tag, "/bin/busybox", "echo", "ROOTLESS_OK") == "ROOTLESS_OK"
    print("PASS: installed unprivileged container executed offline", flush=True)
    change("stop")
    assert change("start") == "rootless подтверждён"
    run("image", "inspect", tag)
    assert run("run", "--rm", "--network", "none", tag, "/bin/busybox", "echo", "PERSISTENCE_OK") == "PERSISTENCE_OK"
    run("run", "-d", "--name", fixture_name, "--network", "none", tag,
        "/bin/busybox", "sh", "-c", "echo LOCALZET_LOG_FIXTURE; sleep 600")
    assert fixture_name in run("ps", "--format", "{{.Names}}").splitlines()
    assert any(fixture_name in row.name for row in Engine().inventory())
    print("PASS: installed rootless fixture is visible for the Containers UI", flush=True)
    success = True
finally:
    if not success:
        change("stop")
'; then
    echo "Installed rootless Docker failure diagnostics:"
    runuser -u localzet-test -- env XDG_RUNTIME_DIR="/run/user/$uid" DBUS_SESSION_BUS_ADDRESS="unix:path=/run/user/$uid/bus" \
        journalctl --user -u localzet-rootless-docker.service --no-pager -n 150 || true
    journalctl -k --no-pager -b -n 200 | grep -Ei 'apparmor|audit|denied|rootless|overlay|netfilter|namespace' || true
    lsmod || true
    exit 2
fi
for unit in docker.service docker.socket containerd.service; do
    if systemctl is-enabled --quiet "$unit" || systemctl is-active --quiet "$unit"; then
        echo "Rootless test changed system Docker: $unit"; exit 2
    fi
done
# Close only the transient applications launched by this disposable guest.
# The privacy/onboarding and Hardware Manager windows must not obscure the
# actual Containers surface used by the installed-image visual assertion.
runuser -u localzet-test -- env XDG_RUNTIME_DIR="/run/user/$uid" DBUS_SESSION_BUS_ADDRESS="unix:path=/run/user/$uid/bus" \
    systemctl --user stop \
        localzet-candidate-ptyxis.service \
        localzet-candidate-localzet-settings.service \
        localzet-candidate-localzet-windows.service \
        localzet-candidate-localzet-connect.service \
        localzet-candidate-localzet-apps.service \
        localzet-candidate-localzet-ai-workspace.service \
        localzet-candidate-vlc.service \
        localzet-candidate-qbittorrent.service \
        localzet-candidate-localzet-network.service \
        localzet-candidate-localzet-hardware-manager.service \
        localzet-candidate-onlyoffice-desktopeditors.service >/dev/null 2>&1 || true
sleep 2
launch_app localzet-containers /usr/bin/localzet-containers
cat > /run/localzet-candidate-check/containers-window.sh <<'CONTAINERSWINDOW'
#!/bin/bash
set -Eeuo pipefail
[[ $EUID != 0 ]]
# GTK4 uses the authenticated GNOME Wayland session. Do not force XWayland:
# native Wayland surfaces are intentionally absent from the X11 window tree.
owner_pid=""
unit_pid=""
for attempt in $(seq 1 45); do
    owner_pid="$(busctl --user call org.freedesktop.DBus /org/freedesktop/DBus \
        org.freedesktop.DBus GetConnectionUnixProcessID s com.localzet.Containers 2>/dev/null | awk '{print $2}' || true)"
    unit_pid="$(systemctl --user show -p MainPID --value localzet-candidate-localzet-containers.service)"
    if [[ "$owner_pid" =~ ^[1-9][0-9]*$ && "$unit_pid" == "$owner_pid" ]]; then break; fi
    sleep 1
done
[[ "$owner_pid" =~ ^[1-9][0-9]*$ && "$unit_pid" == "$owner_pid" ]]
ps -p "$owner_pid" -o args= | grep -Fq '/usr/bin/localzet-containers'
gdbus introspect --session --dest com.localzet.Containers --object-path /com/localzet/Containers |
    grep -Fq 'org.freedesktop.Application'
gdbus call --session --dest com.localzet.Containers --object-path /com/localzet/Containers \
    --method org.freedesktop.Application.Activate '{}' >/dev/null
sleep 5
systemctl --user is-active --quiet localzet-candidate-localzet-containers.service
[[ "$(systemctl --user show -p MainPID --value localzet-candidate-localzet-containers.service)" == "$owner_pid" ]]
printf 'LOCALZET_CANDIDATE_CONTAINERS_GEOMETRY 0 0 1280 800\nLOCALZET_CANDIDATE_CONTAINERS_CAPTURE_READY\n'
sleep 60
CONTAINERSWINDOW
chmod 0755 /run/localzet-candidate-check/containers-window.sh
sleep 5
runuser -u localzet-test -- env XDG_RUNTIME_DIR="/run/user/$uid" DBUS_SESSION_BUS_ADDRESS="unix:path=/run/user/$uid/bus" \
    systemd-run --user --wait --pipe --collect /bin/bash /run/localzet-candidate-check/containers-window.sh
runuser -u localzet-test -- env XDG_RUNTIME_DIR="/run/user/$uid" DBUS_SESSION_BUS_ADDRESS="unix:path=/run/user/$uid/bus" \
    systemctl --user stop localzet-candidate-localzet-containers.service || true
runuser -u localzet-test -- env XDG_RUNTIME_DIR="/run/user/$uid" DBUS_SESSION_BUS_ADDRESS="unix:path=/run/user/$uid/bus" \
    systemd-run --user --wait --pipe --collect --setenv=PYTHONPATH=/opt/localzet-os/src /usr/bin/python3 -c '
import os
import subprocess
from localzet.rootless_docker import change
docker = ["/usr/bin/docker", "--host", "unix:///run/user/" + str(os.getuid()) + "/docker.sock"]
for args in (["rm", "-f", "localzet-candidate-visual-fixture"],
             ["image", "rm", "localzet-installed-rootless-fixture:ci"]):
    subprocess.run(docker + list(args), check=False, stdout=subprocess.DEVNULL,
                   stderr=subprocess.DEVNULL, timeout=60)
change("stop")
'
printf 'PASS: installed native Wayland Containers window OCR-verified with a live rootless fixture; system daemon disabled\\n'
"""
        script = script.replace("printf '\\nLOCALZET_CANDIDATE_DESKTOP\\n'", check + "printf '\\nLOCALZET_CANDIDATE_DESKTOP\\n'")
        assert "installed native Wayland Containers window OCR-verified" in script
    if office:
        check = r"""
test "$(dpkg-query -W -f='${Version}' onlyoffice-desktopeditors)" = 10.0.0-169
test -s /opt/onlyoffice/desktopeditors/LICENSE.txt
test -s /usr/share/localzet/office-review/upstream.json
test -x /usr/bin/onlyoffice-desktopeditors
test -x /usr/bin/localzet-office
mapfile -t office_entries < <(dpkg-query -L onlyoffice-desktopeditors | grep -E '^/usr/share/applications/[^/]+\.desktop$')
((${#office_entries[@]} > 0))
for entry in "${office_entries[@]}"; do
    test -s "/usr/local/share/applications/${entry##*/}"
    grep -Eq '^Exec=/usr/bin/localzet-office([[:space:]]|$)' "/usr/local/share/applications/${entry##*/}"
done
# Do not prelaunch ONLYOFFICE without the fixture: it is single-instance, so a later
# wrapper invocation could only forward the document to a renderer started with
# a different GPU policy.
# The real wrapper launch happens below with the DOCX.
cat > /run/localzet-candidate-check/office-window.sh <<'OFFICETEST'
#!/bin/bash
set -Eeuo pipefail
[[ $EUID != 0 ]]
window=""
for attempt in $(seq 1 90); do
    # Enumerate managed clients directly, including windows obscured by
    # earlier applications. Match identity before requesting activation.
    clients="$(xprop -root _NET_CLIENT_LIST 2>/dev/null || true)"
    for hex in $(grep -Eo '0x[0-9a-fA-F]+' <<< "$clients" || true); do
        candidate="$((hex))"
        identity="$(xprop -id "$hex" WM_CLASS _NET_WM_NAME WM_NAME 2>/dev/null)" || continue
        grep -Eiq 'DesktopEditors|ONLYOFFICE|Desktop Editors' <<< "$identity" || continue
        geometry="$(xdotool getwindowgeometry --shell "$candidate" 2>/dev/null)" || continue
        width="$(sed -n 's/^WIDTH=//p' <<< "$geometry")"
        height="$(sed -n 's/^HEIGHT=//p' <<< "$geometry")"
        [[ "$width" =~ ^[0-9]+$ && "$height" =~ ^[0-9]+$ ]] || continue
        (( width >= 400 && height >= 300 )) || continue
        # Avoid xdotool's synchronous desktop-switch wait on Mutter.
        # The active-window check below remains mandatory.
        timeout 2 xdotool windowactivate "$candidate" || continue
        for poll in $(seq 1 5); do
            if [[ "$(xdotool getactivewindow 2>/dev/null || true)" == "$candidate" ]]; then
                window="$candidate"
                break
            fi
            sleep 0.2
        done
        [[ -n "$window" ]] && break
    done
    [[ -n "$window" ]] && break
    sleep 1
done
if [[ -z "$window" ]]; then
    echo "No activatable managed ONLYOFFICE window" >&2
    xprop -root _NET_CLIENT_LIST _NET_ACTIVE_WINDOW >&2 || true
    xwininfo -root -tree >&2 || true
    exit 1
fi
xdotool getwindowname "$window"
geometry="$(xdotool getwindowgeometry --shell "$window")"
width="$(sed -n 's/^WIDTH=//p' <<< "$geometry")"
height="$(sed -n 's/^HEIGHT=//p' <<< "$geometry")"
[[ "$width" =~ ^[0-9]+$ && "$height" =~ ^[0-9]+$ ]]
(( width >= 400 && height >= 300 ))
x="$(sed -n 's/^X=//p' <<< "$geometry")"
y="$(sed -n 's/^Y=//p' <<< "$geometry")"
[[ "$x" =~ ^-?[0-9]+$ && "$y" =~ ^-?[0-9]+$ ]]
test "$(xdotool getactivewindow)" = "$window"
printf 'LOCALZET_CANDIDATE_OFFICE_GEOMETRY %s %s %s %s\n' "$x" "$y" "$width" "$height"
printf 'PASS: visible ONLYOFFICE window %s x %s\n' "$width" "$height"
OFFICETEST
chmod 0755 /run/localzet-candidate-check/office-window.sh
runuser -u localzet-test -- env XDG_RUNTIME_DIR="/run/user/$uid" \
    DBUS_SESSION_BUS_ADDRESS="unix:path=/run/user/$uid/bus" \
    systemd-run --user --wait --pipe --collect /bin/bash /run/localzet-candidate-check/office-window.sh
printf 'PASS: installed native ONLYOFFICE launched in authenticated offline user session\n'
"""
        script = script.replace("printf '\\nLOCALZET_CANDIDATE_DESKTOP\\n'", check + "printf '\\nLOCALZET_CANDIDATE_DESKTOP\\n'")
        assert "installed native ONLYOFFICE launched" in script
    if executive_review and office:
        # Use exactly the same original DOCX as the successful offline matrix.
        spec = importlib.util.spec_from_file_location("office_fixture", Path(__file__).with_name("ci") / "office-fixture.py")
        fixture_module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(fixture_module)
        with tempfile.TemporaryDirectory() as directory:
            fixture = Path(directory) / "Localzet-offline-review.docx"
            fixture_module.build(fixture)
            encoded = base64.b64encode(fixture.read_bytes()).decode("ascii")
        launch = r"""
# Avoid late activation by earlier test applications; stop only transient
# units created by this disposable validation session.
for app in ptyxis localzet-settings localzet-windows localzet-connect vlc qbittorrent localzet-hardware-manager localzet-containers nautilus gnome-control-center localzet-apps localzet-ai-workspace; do
    runuser -u localzet-test -- env XDG_RUNTIME_DIR="/run/user/$uid" \
        DBUS_SESSION_BUS_ADDRESS="unix:path=/run/user/$uid/bus" \
        systemctl --user stop "localzet-candidate-$app.service" || true
done
# The test document must live in a writable directory of the authenticated
# user, just like a real local file. The earlier root-owned /run fixture
# did not allow the editor to create a sibling lock or temporary file.
office_dir="$(runuser -u localzet-test -- mktemp -d "$home/.localzet-office-review.XXXXXXXX")"
printf '%s' 'FIXTURE_BASE64' | base64 -d | runuser -u localzet-test -- tee "$office_dir/Localzet-offline-review.docx" >/dev/null
runuser -u localzet-test -- test -w "$office_dir/Localzet-offline-review.docx"
runuser -u localzet-test -- test -w "$office_dir"
printf 'Office diagnostic mode: RENDER_MODE (explicit X11 toolkit backend; C.UTF-8 editor locale)\n'
free -m
# Only the disposable test user's session is changed.
runuser -u localzet-test -- env XDG_RUNTIME_DIR="/run/user/$uid" \
    DBUS_SESSION_BUS_ADDRESS="unix:path=/run/user/$uid/bus" \
    gsettings set org.gnome.desktop.session idle-delay 0
df -h "$home" /dev/shm
echo "Office local runtime prerequisites:"
ip -brief address show dev lo || true
runuser -u localzet-test -- timeout 15 fc-match sans-serif || true
runuser -u localzet-test -- timeout 15 fc-match Calibri || true
for binary in /opt/onlyoffice/desktopeditors/DesktopEditors /opt/onlyoffice/desktopeditors/converter/x2t; do
    if [[ -x "$binary" ]]; then
        echo "Dynamic dependencies: $binary"
        ldd "$binary" | grep -E 'not found|libcef|libstdc\+\+' || true
    fi
done
printf 'Office shared memory and GPU:\n'
ls -ld /dev/shm /dev/dri || true
runuser -u localzet-test -- env XDG_RUNTIME_DIR="/run/user/$uid" \
    DBUS_SESSION_BUS_ADDRESS="unix:path=/run/user/$uid/bus" \
    systemd-run --user --unit=localzet-candidate-onlyoffice-desktopeditors \
    --property=StandardOutput=journal --property=StandardError=journal \
    --setenv=QT_QPA_PLATFORM=xcb --setenv=GDK_BACKEND=x11 RENDER_ENV \
    /usr/bin/localzet-office RENDER_FLAGS "$office_dir/Localzet-offline-review.docx"
"""
        marker = "# The real wrapper launch happens below with the DOCX."
        assert script.count(marker) == 1
        render_env = ""
        render_flags = "--disable-gpu" if office_render_mode == "software-disable-gpu" else ""
        if office_render_mode == "fresh-profile":
            # Same actual Mutter/Xwayland session, fresh editor settings.
            render_env = ('--setenv=HOME="$office_dir/profile/home" '
                          '--setenv=XDG_CONFIG_HOME="$office_dir/profile/config" '
                          '--setenv=XDG_DATA_HOME="$office_dir/profile/data" '
                          '--setenv=XDG_CACHE_HOME="$office_dir/profile/cache"')
            launch = launch.replace("free -m", 'runuser -u localzet-test -- mkdir -p "$office_dir/profile/"{home,config,data,cache}\nfree -m')
        launch = (launch.replace("FIXTURE_BASE64", encoded)
                  .replace("RENDER_MODE", office_render_mode)
                  .replace("RENDER_ENV", render_env)
                  .replace("RENDER_FLAGS", render_flags))
        if office_render_mode == "isolated-x11":
            # Same installed package and fixture, separate X server and
            # fresh user-local profile. Do not change the default session.
            launch = launch[:launch.index('runuser -u localzet-test -- env XDG_RUNTIME_DIR=', launch.index('Office shared memory and GPU:'))]
            launch += r"""
cat > /run/localzet-candidate-check/office-isolated.sh <<'ISOLATEDOFFICE'
#!/bin/bash
set -Eeuo pipefail
[[ $EUID != 0 ]]
work="$(mktemp -d)"
wm=""
editor=""
cleanup() {
    if [[ -n "$editor" ]]; then kill -TERM -- "-$editor" 2>/dev/null || true; fi
    if [[ -n "$wm" ]]; then kill "$wm" 2>/dev/null || true; fi
    rm -rf -- "$work"
}
trap cleanup EXIT
export HOME="$work/home" XDG_CONFIG_HOME="$work/config" XDG_DATA_HOME="$work/data" XDG_CACHE_HOME="$work/cache"
export QT_QPA_PLATFORM=xcb GDK_BACKEND=x11 LANG=C.UTF-8
unset WAYLAND_DISPLAY
mkdir -p "$HOME" "$XDG_CONFIG_HOME" "$XDG_DATA_HOME" "$XDG_CACHE_HOME"
cp "$1" "$HOME/Localzet-offline-review.docx"
openbox > "$work/openbox.log" 2>&1 &
wm=$!
sleep 2
setsid /usr/bin/onlyoffice-desktopeditors "$HOME/Localzet-offline-review.docx" > "$work/editor.log" 2>&1 &
editor=$!
if ! /bin/bash /run/localzet-candidate-check/office-window.sh; then
    tail -n 100 "$work/editor.log" "$work/openbox.log" >&2 || true
    exit 1
fi
ISOLATEDOFFICE
chmod 0755 /run/localzet-candidate-check/office-isolated.sh
"""
        script = script.replace(marker, launch)
        first = script.index("window=\"\"\n", script.index("<<'OFFICETEST'"))
        last = script.index("\nOFFICETEST", first)
        script = script[:first] + r"""window=""
mode=""
if (( $# > 0 )); then mode="$1"; fi
for attempt in $(seq 1 90); do
    window="$(xdotool search --onlyvisible --name 'Localzet-offline-review' 2>/dev/null | tail -n1 || true)"
    [[ -n "$window" ]] && break
    sleep 1
done
test -n "$window"
xdotool getwindowname "$window" | grep -F Localzet-offline-review
work="$(mktemp -d)"
trap 'rm -rf -- "$work"' EXIT
for attempt in $(seq 1 45); do
    timeout 4 xdotool windowactivate --sync "$window" || continue
    sleep 2
    [[ "$(xdotool getactivewindow)" == "$window" ]] || continue
    import -window "$window" "$work/document.png" || continue
    [[ "$(xdotool getactivewindow)" == "$window" ]] || continue
    if python3 - "$work/document.png" <<'PY'
from PIL import Image
import sys
im = Image.open(sys.argv[1]).convert("RGB")
w, h = im.size
assert w >= 400 and h >= 300
# Restrict the ink check to the document page, not the ribbon or titlebar.
page = im.crop((w//8, h//3, w*7//8, h*4//5))
ink = sum(20 <= r <= 65 and 65 <= g <= 125 and 130 <= b <= 205
          and b > g+35 and g > r+25 for r,g,b in page.getdata())
print("Fixture heading ink:", ink)
assert ink >= 250
PY
    then
        test "$(stat -c %s "$work/document.png")" -lt 1572864
        if [[ "$mode" == "--check-virtio-policy" ]]; then
            virtio_gpu=0
            for pci_device in /sys/bus/pci/devices/*; do
                [[ -r "$pci_device/vendor" && -r "$pci_device/class" ]] || continue
                vendor="$(cat "$pci_device/vendor")"
                pci_class="$(cat "$pci_device/class")"
                if [[ "$vendor" == 0x1af4 && "$pci_class" == 0x03* ]]; then
                    virtio_gpu=1
                    break
                fi
            done
            office_pid="$(pgrep -u "$(id -u)" -x DesktopEditors | head -n 1)"
            test -n "$office_pid"
            office_cmdline="$(ps -p "$office_pid" -o args=)"
            if [[ "$virtio_gpu" == 1 ]]; then
                grep -Fq -- '--disable-gpu' <<< "$office_cmdline"
                echo "PASS: virtio GPU fallback is scoped to the ONLYOFFICE process"
            else
                ! grep -Fq -- '--disable-gpu' <<< "$office_cmdline"
                echo "PASS: non-virtio GPU retains the upstream acceleration path"
            fi
        fi
        printf 'LOCALZET_CANDIDATE_OFFICE_PNG '
        base64 -w0 "$work/document.png"
        printf '\nPASS: actual ONLYOFFICE document drawable captured\n'
        exit 0
    fi
done
# Leave the active document visible for an independent host QMP capture.
printf 'LOCALZET_CANDIDATE_OFFICE_CAPTURE_READY\n'
sleep 8
echo "No rendered fixture heading in named document window" >&2
xdotool getwindowgeometry --shell "$window" >&2 || true
xdotool getwindowname "$window" >&2 || true
if [[ -s "$work/document.png" ]]; then
    stat -c "Failed drawable bytes: %s" "$work/document.png" >&2
fi
if [[ -s "$work/document.png" && "$(stat -c %s "$work/document.png")" -lt 1572864 ]]; then
    printf 'LOCALZET_CANDIDATE_OFFICE_FAILED_PNG '
    base64 -w0 "$work/document.png"
    printf '\n'
fi
exit 1""" + script[last:]
        check_marker = "systemd-run --user --wait --pipe --collect /bin/bash /run/localzet-candidate-check/office-window.sh"
        if office_render_mode != "isolated-x11":
            script = script.replace(check_marker, check_marker + " --check-virtio-policy")
            check_marker += " --check-virtio-policy"
        assert script.count(check_marker) == 1
        if office_render_mode == "isolated-x11":
            script = script.replace(check_marker, 'systemd-run --user --wait --pipe --collect /usr/bin/xvfb-run -a -s "-screen 0 1440x900x24" /usr/bin/dbus-run-session -- /bin/bash /run/localzet-candidate-check/office-isolated.sh "$office_dir/Localzet-offline-review.docx"')
            check_marker = 'systemd-run --user --wait --pipe --collect /usr/bin/xvfb-run -a -s "-screen 0 1440x900x24" /usr/bin/dbus-run-session -- /bin/bash /run/localzet-candidate-check/office-isolated.sh "$office_dir/Localzet-offline-review.docx"'
            assert script.count(check_marker) == 1
        script = script.replace(check_marker, check_marker + r""" || {
    echo "Office user-service diagnostics:"
    journalctl -b "_UID=$uid" --user-unit=localzet-candidate-onlyoffice-desktopeditors.service --no-pager -n 150 -o cat || true
    journalctl -k -b --no-pager -o cat | grep -Ei 'apparmor|segfault|oom|out of memory|virtio_gpu' | tail -n 80 || true
    ps -u localzet-test -o pid,ppid,stat,pcpu,rss,comm
    echo "Office local sockets:"
    ss -lntp || true
    echo "Office profile diagnostic files (synthetic user only):"
    for directory in "$home/.local/share/onlyoffice" "$home/.config/onlyoffice" "$home/.cache/onlyoffice"; do
        [[ -d "$directory" ]] || continue
        find "$directory" -maxdepth 5 -type f \( -iname '*.log' -o -iname '*font*' -o -iname '*error*' \) -printf '%s %p\n' | head -n 60 || true
        while IFS= read -r -d '' logfile; do
            printf 'Office log: %s\n' "$logfile"
            tail -c 8192 -- "$logfile" || true
            printf '\n'
        done < <(find "$directory" -maxdepth 5 -type f -iname '*.log' -print0 | head -z -n 8)
    done
    free -m
    exit 2
}""")
    if native_files:
        check = r"""
for package in nautilus nautilus-data libnautilus-extension4; do
    [[ "$(dpkg-query -W -f='${Version}' "$package")" == *+localzet1 ]]
done
test -s /usr/share/doc/localzet-desktop/nautilus.BUILD-COMMIT
files_fixture="$home/Localzet Visual Fixture"
install -d -o localzet-test -g localzet-test "$files_fixture"
printf 'Aurora Professional installed Files visual fixture\n' > "$files_fixture/README.md"
printf 'metric,value\ncpu,17\nmemory,42\n' > "$files_fixture/metrics.csv"
# Close the terminal used by the earlier launch smoke. All processes under
# localzet-test belong to this disposable guest test, never the host user.
runuser -u localzet-test -- env XDG_RUNTIME_DIR="/run/user/$uid" \
    DBUS_SESSION_BUS_ADDRESS="unix:path=/run/user/$uid/bus" \
    systemctl --user stop localzet-candidate-ptyxis.service >/dev/null 2>&1 || true
runuser -u localzet-test -- pkill -x ptyxis >/dev/null 2>&1 || true
runuser -u localzet-test -- pkill -x nautilus >/dev/null 2>&1 || true
launch_app_x11 localzet-candidate-nautilus nautilus \
    /usr/bin/nautilus --new-window "$files_fixture"
nautilus_bus=0
for attempt in $(seq 1 45); do
    if runuser -u localzet-test -- env XDG_RUNTIME_DIR="/run/user/$uid" \
        DBUS_SESSION_BUS_ADDRESS="unix:path=/run/user/$uid/bus" \
        busctl --user list --no-pager | awk '$1 == "org.gnome.Nautilus" { found = 1 } END { exit !found }'; then
        nautilus_bus=1
        break
    fi
    sleep 1
done
[[ "$nautilus_bus" == 1 ]]
cat > /run/localzet-candidate-check/files-window.sh <<'FILESWINDOW'
#!/bin/bash
set -Eeuo pipefail
[[ $EUID != 0 ]]
window=""
for attempt in $(seq 1 45); do
    clients="$(xprop -root _NET_CLIENT_LIST 2>/dev/null || true)"
    for hex in $(grep -Eo '0x[0-9a-fA-F]+' <<< "$clients" || true); do
        candidate="$((hex))"
        identity="$(xprop -id "$hex" WM_CLASS _NET_WM_NAME WM_NAME 2>/dev/null)" || continue
        grep -Eiq 'org\.gnome\.Nautilus|nautilus' <<< "$identity" || continue
        # Nautilus may retain Home while opening the requested folder in another tab.
        title="$(xdotool getwindowname "$candidate" 2>/dev/null)" || continue
        grep -Fq 'Localzet Visual Fixture' <<< "$title" || continue
        geometry="$(xdotool getwindowgeometry --shell "$candidate" 2>/dev/null)" || continue
        x="$(sed -n 's/^X=//p' <<< "$geometry")"
        y="$(sed -n 's/^Y=//p' <<< "$geometry")"
        width="$(sed -n 's/^WIDTH=//p' <<< "$geometry")"
        height="$(sed -n 's/^HEIGHT=//p' <<< "$geometry")"
        [[ "$x" =~ ^-?[0-9]+$ && "$y" =~ ^-?[0-9]+$ &&
           "$width" =~ ^[0-9]+$ && "$height" =~ ^[0-9]+$ ]] || continue
        (( width >= 600 && height >= 400 )) || continue
        # Raise Files before moving the pointer into its own client area.
        # This is important in Mutter sessions using focus-follows-mouse: the
        # pointer must never remain over the earlier Ptyxis window.
        center_x=$((x + width / 2))
        center_y=$((y + height / 2))
        timeout 2 xdotool windowraise "$candidate" || continue
        timeout 2 xdotool mousemove --sync "$center_x" "$center_y" || continue
        # A real click is required for Mutter/Wayland to grant focus to the
        # XWayland client; EWMH activation alone can be ignored without input.
        timeout 2 xdotool click --clearmodifiers 1 || continue
        timeout 2 xdotool windowactivate --sync "$candidate" || continue
        timeout 2 xdotool windowfocus --sync "$candidate" || continue
        for poll in $(seq 1 10); do
            if [[ "$(xdotool getactivewindow 2>/dev/null || true)" == "$candidate" ]]; then
                window="$candidate"
                break
            fi
            sleep 0.2
        done
        [[ -n "$window" ]] && break
    done
    [[ -n "$window" ]] && break
    sleep 1
done
if [[ -z "$window" ]]; then
    echo "No visible, activatable GNOME Files fixture window" >&2
    xprop -root _NET_CLIENT_LIST _NET_ACTIVE_WINDOW >&2 || true
    xwininfo -root -tree >&2 || true
    xdotool search --onlyvisible --name '.*' 2>/dev/null | while read -r candidate; do
        printf 'Window %s: ' "$candidate"
        xdotool getwindowname "$candidate" 2>/dev/null || true
    done
    exit 2
fi
title="$(xdotool getwindowname "$window")"
grep -Fq 'Localzet Visual Fixture' <<< "$title"
geometry="$(xdotool getwindowgeometry --shell "$window")"
x="$(sed -n 's/^X=//p' <<< "$geometry")"
y="$(sed -n 's/^Y=//p' <<< "$geometry")"
width="$(sed -n 's/^WIDTH=//p' <<< "$geometry")"
height="$(sed -n 's/^HEIGHT=//p' <<< "$geometry")"
[[ "$x" =~ ^-?[0-9]+$ && "$y" =~ ^-?[0-9]+$ && "$width" =~ ^[0-9]+$ && "$height" =~ ^[0-9]+$ ]]
(( width >= 600 && height >= 400 ))
test "$(xdotool getactivewindow)" = "$window"
work="$(mktemp -d)"
trap 'rm -rf -- "$work"' EXIT
captured=0
for attempt in $(seq 1 12); do
    timeout 3 xdotool windowactivate --sync "$window" || continue
    timeout 3 xdotool windowfocus --sync "$window" || continue
    [[ "$(xdotool getactivewindow 2>/dev/null || true)" == "$window" ]] || continue
    import -window "$window" "$work/files.png" || continue
    [[ -s "$work/files.png" ]] || continue
    size="$(stat -c %s "$work/files.png")"
    (( size > 0 && size <= 2097152 )) || continue
    printf 'LOCALZET_CANDIDATE_FILES_GEOMETRY %s %s %s %s\n' "$x" "$y" "$width" "$height"
    printf 'LOCALZET_CANDIDATE_FILES_TITLE %s\n' "$title"
    printf 'LOCALZET_CANDIDATE_FILES_PNG '
    base64 -w0 "$work/files.png"
    printf '\nLOCALZET_CANDIDATE_FILES_CAPTURE_READY\n'
    captured=1
    break
done
if [[ "$captured" != 1 ]]; then
    echo "Unable to capture the actual Nautilus client drawable" >&2
    exit 3
fi
sleep 3
FILESWINDOW
chmod 0755 /run/localzet-candidate-check/files-window.sh
if ! runuser -u localzet-test -- env XDG_RUNTIME_DIR="/run/user/$uid" \
    DBUS_SESSION_BUS_ADDRESS="unix:path=/run/user/$uid/bus" \
    systemd-run --user --unit=localzet-candidate-files-window --wait --pipe --collect \
    "${x11_env[@]}" /bin/bash /run/localzet-candidate-check/files-window.sh; then
    echo "Installed Files activation/capture failed; preserving user-unit diagnostics" >&2
    runuser -u localzet-test -- env XDG_RUNTIME_DIR="/run/user/$uid" \
        DBUS_SESSION_BUS_ADDRESS="unix:path=/run/user/$uid/bus" \
        journalctl --user -u localzet-candidate-files-window.service --no-pager -n 120 -o cat >&2 || true
    runuser -u localzet-test -- env XDG_RUNTIME_DIR="/run/user/$uid" \
        DBUS_SESSION_BUS_ADDRESS="unix:path=/run/user/$uid/bus" \
        systemctl --user status localzet-candidate-files-window.service --no-pager -l >&2 || true
    xprop -root _NET_CLIENT_LIST _NET_ACTIVE_WINDOW >&2 || true
    xwininfo -root -tree >&2 || true
    exit 1
fi
runuser -u localzet-test -- env XDG_RUNTIME_DIR="/run/user/$uid" \
    DBUS_SESSION_BUS_ADDRESS="unix:path=/run/user/$uid/bus" nautilus --quit || true
printf 'PASS: installed Executive Files window was active over a populated user fixture\n'
"""
        marker = r"printf '\nLOCALZET_CANDIDATE_FIXTURE_COPY\n'"
        if script.count(marker) != 1:
            raise ValueError("Missing or duplicated installed Files insertion marker")
        script = script.replace(marker, check + marker)
        assert "installed Executive Files window was active" in script
    if branded_control_center:
        check = r"""
for package in gnome-control-center gnome-control-center-data; do
    [[ "$(dpkg-query -W -f='${Version}' "$package")" == *+localzet3 ]]
done
test -s /usr/share/doc/localzet-desktop/control-center.BUILD-COMMIT
test -s /usr/share/localzet/brand/localzet-about.svg
test -s /usr/share/localzet/brand/localzet-about-dark.svg
control_center_pids() {
    local executable process_dir owner target pid
    for executable in /proc/[0-9]*/exe; do
        [[ -e "$executable" ]] || continue
        process_dir="${executable%/exe}"
        owner="$(stat -c '%u' "$process_dir" 2>/dev/null)" || continue
        [[ "$owner" == "$uid" ]] || continue
        target="$(readlink "$executable" 2>/dev/null)" || continue
        [[ "${target##*/}" == gnome-control-center ]] || continue
        pid="${process_dir##*/}"
        [[ "$pid" =~ ^[0-9]+$ ]] || continue
        printf '%s\n' "$pid"
    done
}
control_center_running() {
    [[ -n "$(control_center_pids)" ]]
}
stop_control_center() {
    local pid
    while IFS= read -r pid; do
        [[ "$pid" =~ ^[0-9]+$ ]] || continue
        kill "$pid" 2>/dev/null || true
    done < <(control_center_pids)
}
launch_app_args() {
    local unit="$1"
    shift
    runuser -u localzet-test -- env XDG_CURRENT_DESKTOP=GNOME \
        XDG_RUNTIME_DIR="/run/user/$uid" \
        DBUS_SESSION_BUS_ADDRESS="unix:path=/run/user/$uid/bus" \
        systemd-run --user --collect --unit="localzet-candidate-$unit" \
        --setenv=XDG_CURRENT_DESKTOP=GNOME "$@"
    for attempt in $(seq 1 30); do
        control_center_running && return 0
        sleep 1
    done
    echo "Control Center page did not launch: $unit" >&2
    return 1
}
# The installed test deliberately exercised Localzet Components and
# Windows Runtime earlier. Stop only those two test-owned user services before
# launching About: their GTK windows (including a modal Remote Desktop dialog)
# can remain above a newly launched Control Center window in Mutter.
for app in localzet-settings localzet-windows; do
    runuser -u localzet-test -- env XDG_RUNTIME_DIR="/run/user/$uid" \
        DBUS_SESSION_BUS_ADDRESS="unix:path=/run/user/$uid/bus" \
        systemctl --user stop "localzet-candidate-$app.service" >/dev/null 2>&1 || true
    if runuser -u localzet-test -- env XDG_RUNTIME_DIR="/run/user/$uid" \
        DBUS_SESSION_BUS_ADDRESS="unix:path=/run/user/$uid/bus" \
        systemctl --user is-active --quiet "localzet-candidate-$app.service"; then
        echo "First-session application remained active before About capture: $app" >&2
        exit 1
    fi
done
# A first-session Control Center process may separately own a stale page.
# Restart it only after the two app windows above have been stopped.
stop_control_center
for attempt in $(seq 1 15); do
    ! control_center_running && break
    sleep 1
done
if control_center_running; then
    echo "Pre-existing Control Center did not exit before About capture" >&2
    exit 1
fi
# Use GNOME 50's canonical nested System → About route; `info` is not a panel ID.
launch_app_args about /usr/bin/gnome-control-center system about
sleep 5
if ! control_center_running; then
    echo "Fresh About Control Center process exited before capture" >&2
    exit 1
fi
printf 'LOCALZET_CANDIDATE_ABOUT_CAPTURE_READY\n'
sleep 8
# GNOME 50 exposes theme/background controls through the `background` panel.
launch_app_args appearance /usr/bin/gnome-control-center background
sleep 5
printf 'LOCALZET_CANDIDATE_APPEARANCE_CAPTURE_READY\n'
sleep 8
stop_control_center
printf '\nPASS: installed branded Control Center About and Appearance pages launched\n'
"""
        if native_files:
            check += r"""
cmp /usr/share/doc/localzet-desktop/control-center.BUILD-COMMIT /usr/share/doc/localzet-desktop/nautilus.BUILD-COMMIT
"""
        marker = r"printf '\nLOCALZET_CANDIDATE_FIXTURE_COPY\n'"
        if script.count(marker) != 1:
            raise ValueError("Missing or duplicated installed Control Center insertion marker")
        script = script.replace(marker, check + marker)
    if executive_review and office:
        # Keep the foreground editor available while the host checks actual
        # content. This is a test delay, not a change to shipped software.
        marker = r"printf '\nLOCALZET_CANDIDATE_WINE_START\n'"
        if script.count(marker) != 1:
            raise ValueError("Missing or duplicated office visual wait marker")
        script = script.replace(marker, "sleep 30\n" + marker)
    if executive_review:
        glass_script = r"""
# Verify real compositor glass in the clean installed Wayland session before
# opening application fixtures. This keeps the wallpaper-only optical probe
# independent from application lifecycle and stale X11 surfaces.
# Trace only this disposable optical probe so an early shell failure is actionable.
set -x
printf 'LOCALZET_GLASS_DIAG_STEP wallpaper-preflight\n'
test -s /usr/share/backgrounds/localzet/executive-dusk.jpg
printf 'LOCALZET_GLASS_DIAG_STEP wallpaper-present\n'
test "$(runuser -u localzet-test -- env XDG_RUNTIME_DIR="/run/user/$uid" DBUS_SESSION_BUS_ADDRESS="unix:path=/run/user/$uid/bus" gsettings get org.gnome.desktop.background picture-uri-dark)" = "'file:///usr/share/backgrounds/localzet/executive-dusk.jpg'"
test "$(runuser -u localzet-test -- env XDG_RUNTIME_DIR="/run/user/$uid" DBUS_SESSION_BUS_ADDRESS="unix:path=/run/user/$uid/bus" gsettings get org.gnome.desktop.interface color-scheme)" = "'prefer-dark'"
runuser -u localzet-test -- env XDG_RUNTIME_DIR="/run/user/$uid" DBUS_SESSION_BUS_ADDRESS="unix:path=/run/user/$uid/bus" gsettings set org.gnome.desktop.session idle-delay 0
runuser -u localzet-test -- env XDG_RUNTIME_DIR="/run/user/$uid" DBUS_SESSION_BUS_ADDRESS="unix:path=/run/user/$uid/bus" gsettings set org.gnome.desktop.screensaver idle-activation-enabled false
runuser -u localzet-test -- env XDG_RUNTIME_DIR="/run/user/$uid" DBUS_SESSION_BUS_ADDRESS="unix:path=/run/user/$uid/bus" gsettings set org.gnome.settings-daemon.plugins.power idle-dim false
runuser -u localzet-test -- env XDG_RUNTIME_DIR="/run/user/$uid" DBUS_SESSION_BUS_ADDRESS="unix:path=/run/user/$uid/bus" gsettings set org.gnome.settings-daemon.plugins.power sleep-inactive-ac-timeout 0
test "$(runuser -u localzet-test -- env XDG_RUNTIME_DIR="/run/user/$uid" DBUS_SESSION_BUS_ADDRESS="unix:path=/run/user/$uid/bus" gsettings get org.gnome.desktop.session idle-delay)" = "uint32 0"
# Verify actual Mutter BACKGROUND blur in the installed Wayland session.
# Only this disposable QEMU rootfs is modified; the branded wallpaper is restored
# before the lock-screen test and before the guest is shut down.
# The installed kernel may not auto-load the QEMU firmware configuration driver.
modprobe qemu_fw_cfg
glass_probe_dir=/sys/firmware/qemu_fw_cfg/by_name/opt/localzet/glassprobe
glass_probe_raw="$glass_probe_dir/raw"
glass_probe_size_file="$glass_probe_dir/size"
printf 'LOCALZET_GLASS_DIAG_STEP fwcfg-list\n'
find -L /sys/firmware/qemu_fw_cfg/by_name/opt/localzet -maxdepth 2 -type f -printf '%p\n' 2>&1 || true
# sysfs binary "raw" attributes report st_size=0 even when readable. The
# sibling "size" attribute is authoritative; never use test -s on raw.
if [[ ! -r "$glass_probe_raw" || ! -r "$glass_probe_size_file" ]]; then
    printf 'LOCALZET_GLASS_DIAG_FAILURE missing-fwcfg-glass-probe\n'
    exit 1
fi
glass_probe_size="$(tr -d '[:space:]' < "$glass_probe_size_file")"
if [[ ! "$glass_probe_size" =~ ^[1-9][0-9]{0,6}$ ]] || (( glass_probe_size > 1048576 )); then
    printf 'LOCALZET_GLASS_DIAG_FAILURE invalid-fwcfg-glass-probe-size value=%s\n' "$glass_probe_size"
    exit 1
fi
install -d -m 0700 /run/localzet-candidate-check
glass_probe=/run/localzet-candidate-check/glass-probe.jpg
if ! timeout 10s head -c "$glass_probe_size" "$glass_probe_raw" > "$glass_probe"; then
    printf 'LOCALZET_GLASS_DIAG_FAILURE fwcfg-glass-probe-read-timeout\n'
    exit 1
fi
chown root:root "$glass_probe"
chmod 0644 "$glass_probe"
glass_probe_actual_size="$(stat -c %s "$glass_probe")"
if [[ "$glass_probe_actual_size" != "$glass_probe_size" ]]; then
    printf 'LOCALZET_GLASS_DIAG_FAILURE fwcfg-glass-probe-size-mismatch expected=%s actual=%s\n' "$glass_probe_size" "$glass_probe_actual_size"
    exit 1
fi
glass_probe_magic="$(od -An -tx1 -N3 "$glass_probe" | tr -d '[:space:]')"
if [[ "$glass_probe_magic" != ffd8ff ]]; then
    printf 'LOCALZET_GLASS_DIAG_FAILURE invalid-fwcfg-glass-probe-jpeg\n'
    exit 1
fi
printf 'LOCALZET_GLASS_DIAG_STEP fwcfg-present size=%s verified\n' "$glass_probe_actual_size"
wallpaper=/usr/share/backgrounds/localzet/executive-dusk.jpg
wallpaper_backup=/run/localzet-candidate-check/executive-dusk.original
cp -- "$wallpaper" "$wallpaper_backup"
test -s "$wallpaper_backup"
gsettings_user() {
    runuser -u localzet-test -- env XDG_RUNTIME_DIR="/run/user/$uid" \
        DBUS_SESSION_BUS_ADDRESS="unix:path=/run/user/$uid/bus" gsettings "$@"
}
restore_glass_wallpaper() {
    install -o root -g root -m 0644 "$wallpaper_backup" "$wallpaper"
    gsettings_user set org.gnome.desktop.background picture-uri 'file:///usr/share/backgrounds/budgie/mt_shuksan_by_ezspain.jpg'
    gsettings_user set org.gnome.desktop.background picture-uri-dark 'file:///usr/share/backgrounds/budgie/mt_shuksan_by_ezspain.jpg'
    sleep 1
    gsettings_user set org.gnome.desktop.background picture-uri "file://$wallpaper"
    gsettings_user set org.gnome.desktop.background picture-uri-dark "file://$wallpaper"
}
trap restore_glass_wallpaper EXIT
glass_started="$(date --iso-8601=seconds)"
install -o root -g root -m 0644 "$glass_probe" "$wallpaper"
gsettings_user set org.gnome.desktop.background picture-uri 'file:///usr/share/backgrounds/budgie/mt_shuksan_by_ezspain.jpg'
gsettings_user set org.gnome.desktop.background picture-uri-dark 'file:///usr/share/backgrounds/budgie/mt_shuksan_by_ezspain.jpg'
sleep 1
gsettings_user set org.gnome.desktop.background picture-uri "file://$wallpaper"
gsettings_user set org.gnome.desktop.background picture-uri-dark "file://$wallpaper"
test "$(gsettings_user get org.gnome.desktop.background picture-uri-dark)" = "'file://$wallpaper'"
test "$(gsettings_user get org.gnome.desktop.background picture-options)" = "'zoom'"
sleep 3
# Require a fresh compositor transition in the clean session. A stale startup
# log must not hide an unexpected application window.
for attempt in $(seq 1 30); do
    journal_after_probe="$(journalctl -b "_UID=$uid" --since "$glass_started" --no-pager -o cat)"
    dock_state="$(grep -E 'Localzet Dock: (material=compositor|opaque fallback)' <<< "$journal_after_probe" | tail -n 1 || true)"
    panel_state="$(grep -E 'Localzet Glass: panel (background effect active|opaque fallback)' <<< "$journal_after_probe" | tail -n 1 || true)"
    if [[ "$dock_state" == *'material=compositor'* && "$panel_state" == *'background effect active'* ]]; then break; fi
    sleep 1
done
if [[ "$dock_state" != *'material=compositor'* || "$panel_state" != *'background effect active'* ]]; then
    printf 'LOCALZET_GLASS_DIAG_FAILURE compositor-did-not-return-to-wallpaper-only-state\n'
    printf 'LOCALZET_GLASS_DIAG_DOCK %s\n' "${dock_state:-missing}"
    printf 'LOCALZET_GLASS_DIAG_PANEL %s\n' "${panel_state:-missing}"
    exit 1
fi
active_extensions="$(runuser -u localzet-test -- env XDG_RUNTIME_DIR="/run/user/$uid" \
    DBUS_SESSION_BUS_ADDRESS="unix:path=/run/user/$uid/bus" \
    gnome-extensions list --active 2>&1 || true)"
printf 'LOCALZET_GLASS_DIAG_EXTENSIONS %s\n' "$(tr '\n' ',' <<< "$active_extensions")"
journal="$(journalctl -b "_UID=$uid" --no-pager -o cat)"
button_bounds="$(sed -n 's/.*Localzet Launcher: button=\([0-9,]*\).*/\1/p' <<< "$journal" | tail -n 1)"
printf 'LOCALZET_GLASS_DIAG_BUTTON %s\n' "${button_bounds:-missing}"
if [[ -z "$button_bounds" ]]; then
    printf 'LOCALZET_GLASS_DIAG_FAILURE no-anchor-geometry\n'
    diagnostics="$(grep -E 'Localzet (Launcher: button=|Glass:|Dock: opaque fallback|Dock: material=)' <<< "$journal" | tail -n 40 || true)"
    while IFS= read -r line; do
        printf 'LOCALZET_GLASS_DIAG %s\n' "${line:0:240}"
    done <<< "$diagnostics"
    exit 1
fi
printf 'LOCALZET_CANDIDATE_GLASS_BUTTON %s\n' "$button_bounds"
printf '\nLOCALZET_CANDIDATE_GLASS_BASE_READY\n'
# The QMP host captures the untouched checkerboard and clicks the measured
# dock button. The launcher must then report a mapped Mutter blur effect.
sleep 12
journal="$(journalctl -b "_UID=$uid" --no-pager -o cat)"
bounds="$(sed -n 's/.*Localzet Glass: wallpaper compositor effect active launcher .* bounds=\([0-9,]*\).*/\1/p' <<< "$journal" | tail -n 1)"
if [[ -z "$bounds" ]] || ! grep -Fq "Localzet Glass: wallpaper compositor effect active launcher mode=1" <<< "$journal"; then
    printf 'LOCALZET_GLASS_DIAG_FAILURE effect-not-active-or-geometry-missing\n'
    diagnostics="$(grep -E 'Localzet (Launcher: opened|Launcher: button=|Glass:|Dock: opaque fallback|Dock: material=)' <<< "$journal" | tail -n 40 || true)"
    while IFS= read -r line; do printf 'LOCALZET_GLASS_DIAG %s\n' "${line:0:240}"; done <<< "$diagnostics"
    printf 'LOCALZET_GLASS_DIAG_SETTINGS uri=%s dark=%s crop=%s scheme=%s contrast=%s locked=%s\n' "$(gsettings_user get org.gnome.desktop.background picture-uri)" "$(gsettings_user get org.gnome.desktop.background picture-uri-dark)" "$(gsettings_user get org.gnome.desktop.background picture-options)" "$(gsettings_user get org.gnome.desktop.interface color-scheme)" "$(gsettings_user get org.gnome.desktop.a11y.interface high-contrast)" "$(loginctl show-session "$session" -p LockedHint --value)"
    exit 1
fi
printf 'LOCALZET_CANDIDATE_GLASS_GEOMETRY %s\n' "$bounds"
printf '\nLOCALZET_CANDIDATE_GLASS_CAPTURE_READY\n'
sleep 10
# High contrast must remove wallpaper blur immediately and restore it when disabled.
gsettings_user set org.gnome.desktop.a11y.interface high-contrast true
sleep 2
journal="$(journalctl -b "_UID=$uid" --no-pager -o cat)"
if ! grep -Fq "Localzet Glass: opaque fallback launcher reason=high-contrast" <<< "$journal"; then
    printf 'LOCALZET_GLASS_DIAG_FAILURE high-contrast-fallback-not-active\n'
    diagnostics="$(grep -E 'Localzet Glass:|Localzet Launcher:' <<< "$journal" | tail -n 40 || true)"
    while IFS= read -r line; do printf 'LOCALZET_GLASS_DIAG %s\n' "${line:0:240}"; done <<< "$diagnostics"
    exit 1
fi
printf '\nLOCALZET_CANDIDATE_GLASS_HIGH_CONTRAST_READY\n'
sleep 3
gsettings_user set org.gnome.desktop.a11y.interface high-contrast false
sleep 2
journal="$(journalctl -b "_UID=$uid" --no-pager -o cat)"
if ! grep -Fq "Localzet Glass: wallpaper compositor effect active launcher mode=1" <<< "$journal"; then
    printf 'LOCALZET_GLASS_DIAG_FAILURE glass-not-restored-after-high-contrast\n'
    diagnostics="$(grep -E 'Localzet Glass:|Localzet Launcher:' <<< "$journal" | tail -n 40 || true)"
    while IFS= read -r line; do printf 'LOCALZET_GLASS_DIAG %s\n' "${line:0:240}"; done <<< "$diagnostics"
    exit 1
fi
printf '\nLOCALZET_CANDIDATE_GLASS_RESTORED\n'
set +x
sleep 3
restore_glass_wallpaper
trap - EXIT
# A mapped application window must disable BOTH dock and panel wallpaper-only blur.
launch_app_x11 localzet-candidate-panel-window /usr/bin/nautilus \
    /usr/bin/nautilus --new-window "$home"
for attempt in $(seq 1 20); do
    journal="$(journalctl -b "_UID=$uid" --no-pager -o cat)"
    dock_opaque_state="$(grep -F 'Localzet Dock: opaque fallback reason=visible-windows:' <<< "$journal" | tail -n 1 || true)"
    panel_opaque_state="$(grep -F 'Localzet Glass: panel opaque fallback reason=visible-windows:' <<< "$journal" | tail -n 1 || true)"
    if [[ -n "$dock_opaque_state" && -n "$panel_opaque_state" ]]; then break; fi
    sleep 1
done
if [[ -z "$dock_opaque_state" || -z "$panel_opaque_state" ]]; then
    printf 'LOCALZET_GLASS_DIAG_FAILURE dock-or-panel-blur-remained-over-application-window\n'
    printf 'LOCALZET_GLASS_DIAG_DOCK %s\n' "\${dock_opaque_state:-missing}"
    printf 'LOCALZET_GLASS_DIAG_PANEL %s\n' "\${panel_opaque_state:-missing}"
    diagnostics="$(grep -E 'Localzet Dock:|Localzet Glass: panel|Localzet Glass: wallpaper' <<< "$journal" | tail -n 30 || true)"
    while IFS= read -r line; do printf 'LOCALZET_GLASS_DIAG %s\n' "\${line:0:240}"; done <<< "$diagnostics"
    exit 1
fi
printf '\nLOCALZET_CANDIDATE_PANEL_OPAQUE_WITH_WINDOW\n'
runuser -u localzet-test -- env XDG_RUNTIME_DIR="/run/user/$uid" \
    DBUS_SESSION_BUS_ADDRESS="unix:path=/run/user/$uid/bus" nautilus --quit || true
for attempt in $(seq 1 20); do
    journal="$(journalctl -b "_UID=$uid" --no-pager -o cat)"
    dock_restored_state="$(grep -F 'Localzet Dock: material=compositor' <<< "$journal" | tail -n 1 || true)"
    panel_restored_state="$(grep -F 'Localzet Glass: panel background effect restored' <<< "$journal" | tail -n 1 || true)"
    if [[ -n "$dock_restored_state" && -n "$panel_restored_state" ]]; then break; fi
    sleep 1
done
if [[ -z "$dock_restored_state" || -z "$panel_restored_state" ]]; then
    printf 'LOCALZET_GLASS_DIAG_FAILURE dock-or-panel-blur-did-not-restore-after-window-close\n'
    printf 'LOCALZET_GLASS_DIAG_DOCK %s\n' "\${dock_restored_state:-missing}"
    printf 'LOCALZET_GLASS_DIAG_PANEL %s\n' "\${panel_restored_state:-missing}"
    diagnostics="$(grep -E 'Localzet Dock:|Localzet Glass: panel' <<< "$journal" | tail -n 30 || true)"
    while IFS= read -r line; do printf 'LOCALZET_GLASS_DIAG %s\n' "\${line:0:240}"; done <<< "$diagnostics"
    exit 1
fi
printf '\nLOCALZET_CANDIDATE_PANEL_RESTORED\n'
"""
        lock_script = r"""# Verify the native lock in the installed, authenticated Wayland session.
# No unlock bypass, no fake login UI and no password entered on camera.
loginctl lock-session "$session"
for attempt in $(seq 1 30); do
    [[ "$(loginctl show-session "$session" -p LockedHint --value)" == yes ]] && break
    sleep 1
done
[[ "$(loginctl show-session "$session" -p LockedHint --value)" == yes ]]
runuser -u localzet-test -- env XDG_RUNTIME_DIR="/run/user/$uid" \
    DBUS_SESSION_BUS_ADDRESS="unix:path=/run/user/$uid/bus" \
    gnome-extensions list --active | grep -Fx localzet-lock@localzet.com
# The user-session shell extension must not be active on the lock screen.
if runuser -u localzet-test -- env XDG_RUNTIME_DIR="/run/user/$uid" \
    DBUS_SESSION_BUS_ADDRESS="unix:path=/run/user/$uid/bus" \
    gnome-extensions list --active | grep -Fx localzet-shell@localzet.com; then
    echo "Desktop extension unexpectedly active on lock screen"
    exit 2
fi
journalctl -b "_UID=$uid" --no-pager -o cat | grep -F "Localzet Lock: visual stylesheet active"


printf '\nLOCALZET_CANDIDATE_LOCKED\n'
# Keep the validation session alive for the host to wake the display.
sleep 25
[[ "$(loginctl show-session "$session" -p LockedHint --value)" == yes ]]
printf '\nLOCALZET_CANDIDATE_STILL_LOCKED\n'"""
        marker = 'test -s "$home/.local/share/org.gnome.Ptyxis/palettes/aurora.palette"'
        if script.count(marker) != 1:
            raise ValueError("Missing or duplicated clean-session glass insertion marker")
        script = script.replace(marker, glass_script + marker)
        script += lock_script
    return script


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("iso", type=Path)
    parser.add_argument("--ovmf-code", type=Path, required=True)
    parser.add_argument("--ovmf-vars", type=Path, required=True)
    parser.add_argument("--logs", type=Path, required=True)
    parser.add_argument("--fixture", type=Path, required=True)
    parser.add_argument("--fixture32", type=Path)
    parser.add_argument("--msi-fixture", type=Path)
    parser.add_argument("--boot-media", choices=("optical", "usb"), default="optical")
    parser.add_argument("--expect-archive-profile", choices=("standard", "complete"))
    parser.add_argument("--expect-containers", action="store_true")
    parser.add_argument("--expect-office", action="store_true")
    parser.add_argument("--expect-preloaded-telegram", action="store_true")
    parser.add_argument("--expect-network-preload", action="store_true")
    parser.add_argument("--expect-executive-review", action="store_true")
    parser.add_argument("--expect-native-files", action="store_true")
    parser.add_argument("--expect-branded-control-center", action="store_true")
    parser.add_argument("--expect-windows-prefix-archive", action="store_true",
                        help="Back up and restore the installed Wine prefix with per-file checksums and no-overwrite checks")
    parser.add_argument("--expect-foreign-disk", action="store_true", help="Verify privileged refusal with a second GPT disk, then install with that disk disconnected")
    parser.add_argument("--office-render-mode", choices=("default", "software-disable-gpu", "fresh-profile", "isolated-x11"), default="default",
                        help="Non-default modes are explicit diagnostics, not release acceptance.")
    args = parser.parse_args()
    if args.expect_windows_prefix_archive and (args.fixture32 is None or args.msi_fixture is None):
        parser.error("Wine prefix archive acceptance requires the x86 and MSI fixtures")
    if args.expect_office and not args.expect_archive_profile:
        parser.error("Office candidate requires Standard or Complete archive profile")
    if args.expect_containers and args.expect_archive_profile != "complete":
        parser.error("Containers candidate requires complete archive profile")
    for name in ("iso", "ovmf_code", "ovmf_vars"):
        path = getattr(args, name).resolve(strict=True)
        if not path.is_file():
            parser.error(f"{name} must be a regular file")
        setattr(args, name, path)
    args.logs = args.logs.resolve()
    args.logs.mkdir(parents=True, exist_ok=False)
    from PIL import Image
    args.glass_fixture = args.logs / "glass-probe.jpg"
    # Preserve the same screen-space optical fixture while reducing firmware
    # transfer cost. The 360x225 image zooms by 1280/360 = 3.56 on the
    # installed 1280x800 desktop; its 1 px checkerboard therefore remains
    # approximately 3.56 screen px, matching the old 4 px pattern at 0.89x.
    # No optical threshold or screenshot ROI is relaxed.
    probe = Image.new("RGB", (360, 225))
    pixels = probe.load()
    for y in range(225):
        for x in range(360):
            base = (46, 36, 112) if x < 189 else (230, 120, 35)
            detail = (x + y) % 2
            pixels[x, y] = (255, 255, 255) if detail else base
    probe.save(args.glass_fixture, format="JPEG", quality=90, subsampling=0)
    glass_probe_size = args.glass_fixture.stat().st_size
    if not 0 < glass_probe_size <= 128 * 1024:
        parser.error("glass probe must fit in the fw_cfg 128 KiB diagnostic budget")
    print(f"Installed-session glass probe: {glass_probe_size} bytes", flush=True)
    args.fixture = args.fixture.resolve(strict=True)
    if not args.fixture.is_file():
        parser.error("fixture must be a regular file")
    fixture = args.fixture.read_bytes()
    if not fixture.startswith(b"MZ") or len(fixture) > 2 * 1024**2:
        parser.error("expected a small original PE fixture")
    if (args.fixture32 is None) != (args.msi_fixture is None):
        parser.error("32-bit EXE and MSI fixtures must be supplied together")
    if args.fixture32 is not None:
        for name, magic in (("fixture32", b"MZ"), ("msi_fixture", bytes.fromhex("d0cf11e0a1b11ae1"))):
            path = getattr(args, name).resolve(strict=True)
            if not path.is_file() or not 0 < path.stat().st_size <= 2 * 1024**2:
                parser.error("expected a small original Windows fixture")
            with path.open("rb") as stream:
                if stream.read(len(magic)) != magic:
                    parser.error("invalid Windows fixture header")
            setattr(args, name, path)
    password = secrets.token_hex(12)
    with tempfile.TemporaryDirectory(prefix="lz-candidate-") as temp:
        directory = Path(temp)
        disk = directory / "target.raw"
        with disk.open("xb") as stream:
            stream.truncate(32 * 1024**3)
        script = directory / "install.sh"
        foreign = directory / "foreign.raw" if args.expect_foreign_disk else None
        fixture_tools = foreign_fixture_module() if foreign is not None else None
        before = None
        if foreign is not None:
            fixture_tools.foreign_disk(directory, foreign)
            before = fixture_tools.digest(foreign)
        if foreign is not None:
            script.write_text(foreign_refusal_script(password, args.boot_media))
            script.chmod(0o600)
            refusal_guest = Guest(args, directory, disk, script, "candidate-foreign-refusal", True, foreign)
            try:
                refusal_guest.connect()
                refusal_guest.wait(LIVE, 480)
                refusal_guest.launch("localzet-installer")
                refusal_guest.launch("sudo -n bash -c 'modprobe qemu_fw_cfg; cp /sys/firmware/qemu_fw_cfg/by_name/opt/localzet/test/raw /run/localzet-test.sh; bash /run/localzet-test.sh'")
                refusal_guest.wait(b"LOCALZET_CANDIDATE_FOREIGN_REFUSED", 180)
                refusal_guest.capture("refused")
            finally:
                refusal_guest.close()
                after = fixture_tools.digest(foreign)
                (args.logs / "foreign-disk.sha256").write_text(f"before {before}\nafter  {after}\n")
                if after != before:
                    raise RuntimeError("Non-target GPT disk was modified during refusal test")
            print("PASS: foreign GPT disk unchanged after explicit refusal", flush=True)
            # The current installer intentionally requires disconnected foreign
            # disks. Boot the exact ISO again with only the blank target.
            # Do not represent this as successful multi-disk installation.
        script.write_text(installation_script(password, args.boot_media))
        script.chmod(0o600)
        live = Guest(args, directory, disk, script, "candidate-live", True)
        try:
            live.connect()
            live.wait(LIVE, 480)
            live.launch("localzet-installer")
            live.capture("installer-launched")
            live.launch("sudo -n bash -c 'modprobe qemu_fw_cfg; cp /sys/firmware/qemu_fw_cfg/by_name/opt/localzet/test/raw /run/localzet-test.sh; bash /run/localzet-test.sh'")
            live.wait(b"LOCALZET_CANDIDATE_INSTALL_STARTED", 90)
            live.wait(INSTALL, 1200)
        finally:
            live.close()
        script.write_text(installed_script(args.expect_archive_profile, args.expect_containers, args.expect_office, args.expect_executive_review, args.expect_native_files, args.office_render_mode, args.expect_branded_control_center, args.fixture32 is not None, args.expect_preloaded_telegram, args.expect_network_preload, args.expect_windows_prefix_archive))
        installed = Guest(args, directory, disk, script, "candidate-installed", False)
        try:
            installed.connect()
            # Installed image has no test service or automatic login.
            # Drive the actual GDM greeter using the ephemeral account.
            time.sleep(45 if installed.accel == "kvm" else 120)
            installed.visual_capture("gdm-greeter", wake=True)
            gdm_screen = installed.screen.with_name(f"{installed.screen.stem}-gdm-greeter.ppm")
            gdm_ocr = subprocess.run(
                ["tesseract", str(gdm_screen), "stdout", "-l", "eng"],
                check=True, capture_output=True, text=True, timeout=30,
            ).stdout
            if "localzet" not in compact_ocr_alnum(gdm_ocr):
                raise RuntimeError("Pre-authentication GDM greeter did not expose the Localzet test account: " +
                                   repr(gdm_ocr[:700]))
            from PIL import Image, ImageFilter, ImageStat
            background_regions = {
                "top-left": (0.03, 0.12, 0.28, 0.34),
                "top-right": (0.72, 0.12, 0.97, 0.34),
                "bottom-left": (0.03, 0.66, 0.28, 0.84),
                "bottom-right": (0.72, 0.66, 0.97, 0.84),
            }
            photographic_regions = []
            wallpaper_metrics = {}
            with Image.open(gdm_screen) as greeter:
                rgb = greeter.convert("RGB")
                width, height = rgb.size
                for name, (left, top, right, bottom) in background_regions.items():
                    region = rgb.crop((
                        round(width * left), round(height * top),
                        round(width * right), round(height * bottom),
                    )).resize((48, 48))
                    stats = ImageStat.Stat(region)
                    edge_mean = sum(ImageStat.Stat(
                        region.filter(ImageFilter.FIND_EDGES)).mean) / 3
                    unique_colors = len(region.getcolors(maxcolors=48 * 48) or [])
                    metric = {
                        "stddev_max": round(max(stats.stddev), 2),
                        "edge_mean": round(edge_mean, 2),
                        "unique_colors": unique_colors,
                    }
                    wallpaper_metrics[name] = metric
                    if metric["stddev_max"] >= 8 and metric["edge_mean"] >= 8 and unique_colors >= 200:
                        photographic_regions.append(name)
            if len(photographic_regions) < 3:
                raise RuntimeError(
                    "Installed GDM greeter does not show the photographic Aurora wallpaper "
                    "in at least three unobstructed background regions: " + repr(wallpaper_metrics)
                )
            print("PASS: actual installed GDM greeter shows photographic Aurora wallpaper",
                  wallpaper_metrics, flush=True)
            print("PASS: captured the actual installed GDM greeter before authentication", flush=True)
            installed.key("ret")
            time.sleep(4)
            installed.text(password)
            installed.key("ret")
            time.sleep(25 if installed.accel == "kvm" else 60)
            # Dismiss GNOME Overview before capturing the actual clean desktop;
            # keep the screenshot before switching to the real TTY.
            installed.key("esc")
            time.sleep(2)
            installed.capture("desktop-before-console")
            desktop_screen = installed.screen.with_name(f"{installed.screen.stem}-desktop-before-console.ppm")
            if gdm_screen.read_bytes() == desktop_screen.read_bytes():
                raise RuntimeError("GDM greeter screenshot is identical to the authenticated desktop")
            installed.key("ctrl-alt-f3")
            time.sleep(20 if installed.accel == "kvm" else 45)
            installed.capture("tty-login")
            installed.text("localzet-test")
            installed.key("ret")
            time.sleep(8)
            installed.text(password)
            installed.key("ret")
            time.sleep(12)
            # Do not capture authentication screens: an unexpected prompt
            # can echo the ephemeral password as a username.
            installed.text("sudo -k; sudo -v")
            installed.key("ret")
            time.sleep(3)
            installed.text(password)
            installed.key("ret")
            time.sleep(3)
            installed.text("sudo -n modprobe qemu_fw_cfg; sudo -n cp /sys/firmware/qemu_fw_cfg/by_name/opt/localzet/test/raw /run/localzet-test.sh; sudo -n bash /run/localzet-test.sh")
            installed.key("ret")
            try:
                installed.wait(READY, (600 if args.expect_office and args.expect_executive_review else 300) + (600 if args.expect_containers else 0))
            except RuntimeError:
                if args.expect_office and args.expect_executive_review and installed.serial.exists():
                    prefix = b"LOCALZET_CANDIDATE_OFFICE_FAILED_PNG "
                    matches = [line[len(prefix):] for line in installed.serial.read_bytes().splitlines()
                               if line.startswith(prefix)]
                    if len(matches) == 1 and len(matches[0]) <= 2 * 1024**2:
                        image = base64.b64decode(matches[0], validate=True)
                        if image.startswith(b"\x89PNG\r\n\x1a\n"):
                            installed.screen.with_name("candidate-installed-office-failed.png").write_bytes(image)
                raise
            if args.expect_native_files:
                files_screen = installed.screen.with_name(f"{installed.screen.stem}-files.png")
                if not files_screen.is_file() or files_screen.stat().st_size == 0:
                    raise RuntimeError("Missing installed GNOME Files screenshot")
                geometry_lines = [line for line in installed.serial.read_bytes().splitlines()
                                  if line.startswith(b"LOCALZET_CANDIDATE_FILES_GEOMETRY ")]
                if len(geometry_lines) != 1:
                    raise RuntimeError("Missing or duplicate GNOME Files geometry receipt")
                x, y, width, height = map(int, geometry_lines[0].split()[1:])
                metrics = evidence_module().visual_metrics(files_screen, (x, y, width, height))
                if not evidence_module().meaningful(metrics):
                    raise RuntimeError("Installed GNOME Files window is blank or visually insufficient")
                print("Installed Files window evidence:", metrics, flush=True)
            installed.capture("desktop-verified")
            if args.expect_office:
                if args.expect_executive_review:
                    installed.office_document()
                installed.capture("post-install-window")
                if args.expect_native_files:
                    files_screen = installed.screen.with_name(f"{installed.screen.stem}-files.png")
                    office_screen = installed.screen.with_name(f"{installed.screen.stem}-post-install-window.ppm")
                    if not files_screen.is_file() or not office_screen.is_file():
                        raise RuntimeError("Missing distinct GNOME Files or ONLYOFFICE installed desktop screenshot")
                    if files_screen.read_bytes() == office_screen.read_bytes():
                        raise RuntimeError("GNOME Files and ONLYOFFICE screenshots are identical; refusing false visual evidence")
                if args.expect_containers:
                    containers_screen = installed.screen.with_name(f"{installed.screen.stem}-containers-installed.ppm")
                    if not containers_screen.is_file() or containers_screen.stat().st_size == 0:
                        raise RuntimeError("Missing actual Localzet Containers installed-image screenshot")
                    if containers_screen.read_bytes() == office_screen.read_bytes():
                        raise RuntimeError("Containers screenshot is the ONLYOFFICE window; refusing mislabeled evidence")
                    if args.expect_native_files and containers_screen.read_bytes() == files_screen.read_bytes():
                        raise RuntimeError("Containers screenshot is the GNOME Files window; refusing mislabeled evidence")
            installed.wait(WINE_READY, 1100 if args.expect_windows_prefix_archive else 900 if args.fixture32 is not None else 360)
            if args.expect_windows_prefix_archive:
                installed.wait(WINDOWS_PREFIX_ARCHIVE_READY, 60)
            if args.expect_executive_review:
                installed.wait(GLASS_READY, 60)
                installed.wait(GLASS_HIGH_CONTRAST_READY, 45)
                installed.wait(GLASS_RESTORED, 45)
                installed.wait(PANEL_OPAQUE_READY, 45)
                installed.wait(PANEL_RESTORED, 45)
                installed.wait(LOCK_READY, 45)
                installed.visual_capture("native-lock", wake=True)
                installed.wait(LOCK_RECHECK, 45)
        finally:
            installed.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

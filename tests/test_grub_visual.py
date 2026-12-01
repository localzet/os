import importlib.util
from pathlib import Path
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location("qemu_iso_smoke", ROOT / "scripts/qemu-iso-smoke.py")
QEMU_ISO = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(QEMU_ISO)

try:
    from PIL import Image, ImageDraw
except ImportError:
    Image = None
    ImageDraw = None


class GrubVisualAcceptanceTests(unittest.TestCase):
    def test_exact_iso_bios_and_uefi_jobs_capture_grub(self):
        workflow = (ROOT / ".github/workflows/aurora-complete-rc.yml").read_text()
        self.assertIn("--grub-screenshot dist/grub-bios.ppm", workflow)
        self.assertIn("--grub-screenshot dist/grub-uefi.ppm", workflow)
        self.assertIn("dist/grub-bios.ppm", workflow)
        self.assertIn("dist/grub-uefi.ppm", workflow)

    def test_visual_gate_is_part_of_qemu_iso_smoke(self):
        source = (ROOT / "scripts/qemu-iso-smoke.py").read_text()
        self.assertIn("def validate_grub_screenshot", source)
        self.assertIn("validate_grub_screenshot(args.grub_screenshot)", source)
        self.assertIn("args.grub_capture_delay", source)
        self.assertIn("orange_menu_pixels", source)
        self.assertIn("ppm_info", source)
        self.assertIn("--screen-min-colors", source)

    def test_grub_documentation_requires_real_firmware_screenshots(self):
        docs = (ROOT / "docs/design/GRUB.md").read_text()
        self.assertIn("actual GRUB menu before boot", docs)
        self.assertIn("orange selected-entry pixels", docs)
        self.assertIn("text fallback alone is not a graphical-theme pass", docs)

    @unittest.skipIf(Image is None, "Pillow unavailable on source-only runner")
    def test_accepts_dark_violet_theme_with_orange_selection(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "grub.png"
            image = Image.new("RGB", (1024, 768), "#10091e")
            draw = ImageDraw.Draw(image)
            draw.rectangle((300, 360, 720, 392), fill="#ff7e00")
            image.save(path)
            metrics = QEMU_ISO.validate_grub_screenshot(path)
            self.assertGreater(metrics["dark_violet_ratio"], 0.45)
            self.assertGreaterEqual(metrics["orange_menu_pixels"], 24)

    @unittest.skipIf(Image is None, "Pillow unavailable on source-only runner")
    def test_rejects_text_fallback_without_orange_theme_selection(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "fallback.png"
            image = Image.new("RGB", (1024, 768), "#000000")
            ImageDraw.Draw(image).text((300, 360), "Localzet OS", fill="#ffffff")
            image.save(path)
            with self.assertRaisesRegex(RuntimeError, "graphical GRUB theme"):
                QEMU_ISO.validate_grub_screenshot(path)

    @unittest.skipIf(Image is None, "Pillow unavailable on source-only runner")
    def test_rejects_black_text_fallback_even_with_orange_selection(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "black-with-orange-selection.png"
            image = Image.new("RGB", (1024, 768), "#000000")
            # Text-mode GRUB may still highlight the selected row in orange.
            # That is not evidence that the Aurora graphical theme loaded.
            ImageDraw.Draw(image).rectangle((300, 360, 720, 392), fill="#ff7e00")
            image.save(path)
            with self.assertRaisesRegex(RuntimeError, "graphical GRUB theme"):
                QEMU_ISO.validate_grub_screenshot(path)

    @unittest.skipIf(Image is None, "Pillow unavailable on source-only runner")
    def test_orange_logo_outside_menu_does_not_fake_a_selection(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "logo-only.png"
            image = Image.new("RGB", (1024, 768), "#10091e")
            ImageDraw.Draw(image).rectangle((420, 50, 600, 90), fill="#ff7e00")
            image.save(path)
            with self.assertRaisesRegex(RuntimeError, "graphical GRUB theme"):
                QEMU_ISO.validate_grub_screenshot(path)

    def test_gnome_visual_smoke_rejects_runtime_criticals_and_requires_accessible_fallback(self):
        smoke = (ROOT / "scripts/ci/gnome50-visual-smoke.sh").read_text()
        panel = (ROOT / "extensions/localzet-shell@localzet.com/panel.js").read_text()
        self.assertIn('session.log', smoke)
        self.assertIn('GNOME Shell started at', smoke)
        self.assertIn('Gjs-CRITICAL|JS ERROR', smoke)
        self.assertIn('Localzet Glass: high-contrast opaque fallback active', smoke)
        self.assertIn('Localzet Glass: high-contrast opaque fallback active', panel)

    def test_nested_shell_is_stopped_before_pipewire_teardown(self):
        smoke = (ROOT / "scripts/ci/gnome50-visual-smoke.sh").read_text()
        cleanup = smoke.split("cleanup() {", 1)[1].split("\n  }", 1)[0]
        self.assertLess(cleanup.index('kill -TERM "$shell_pid"'), cleanup.index('kill "$wireplumber_pid"'))
        self.assertLess(cleanup.index('kill -KILL "$shell_pid"'), cleanup.index('wait "$shell_pid"'))
        # Both audio services are terminated only after the nested shell has
        # exited; the cleanup intentionally sends one signal to both PIDs.
        audio_stop = 'kill "$wireplumber_pid" "$pipewire_pid"'
        audio_wait = 'wait "$wireplumber_pid" "$pipewire_pid"'
        self.assertLess(cleanup.index('wait "$shell_pid"'), cleanup.index(audio_stop))
        self.assertLess(cleanup.index(audio_stop), cleanup.index(audio_wait))


if __name__ == "__main__":
    unittest.main()

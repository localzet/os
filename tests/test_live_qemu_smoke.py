import importlib.util
from pathlib import Path
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts/qemu-iso-smoke.py"
SPEC = importlib.util.spec_from_file_location("qemu_iso_smoke", SCRIPT)
QEMU_ISO = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(QEMU_ISO)


class QemuVisibleDesktopTests(unittest.TestCase):
    def test_aurora_plymouth_visual_requires_violet_frame_and_logo(self):
        from PIL import Image, ImageDraw

        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "plymouth.ppm"
            image = Image.new("RGB", (800, 600))
            pixels = image.load()
            for y in range(600):
                for x in range(800):
                    pixels[x, y] = (16 + x // 40, 9 + y // 40, 30 + (x + y) // 80)
            draw = ImageDraw.Draw(image)
            draw.ellipse((360, 230, 440, 310), outline=(245, 240, 255), width=7)
            draw.line((400, 240, 420, 290), fill=(255, 126, 0), width=6)
            image.save(path, format="PPM")
            metrics = QEMU_ISO.validate_plymouth_screenshot(path)
            self.assertGreater(metrics["aurora_violet_ratio"], 0.60)
            self.assertGreater(metrics["white_logo_pixels"], 40)

            dark = Image.new("RGB", (800, 600), (0, 0, 0))
            dark_path = Path(directory) / "black.ppm"
            dark.save(dark_path, format="PPM")
            with self.assertRaisesRegex(RuntimeError, "not visibly rendered"):
                QEMU_ISO.validate_plymouth_screenshot(dark_path)

    def test_live_handoff_delays_only_for_the_explicit_qemu_probe(self):
        helper = (ROOT / "packaging/live/localzet-live-plymouth-handoff").read_text()
        unit = (ROOT / "packaging/live/localzet-live-plymouth-handoff.service").read_text()
        customize = (ROOT / "packaging/live/customize-rootfs.sh").read_text()
        self.assertIn("localzet-plymouth-probe", helper)
        self.assertIn("LOCALZET_PLYMOUTH_READY", helper)
        self.assertIn("sleep 5", helper)
        self.assertIn("modprobe qemu_fw_cfg", helper)
        self.assertIn("ExecStart=/usr/lib/localzet/live-plymouth-handoff", unit)
        self.assertIn('install -D -m 0755 "$LOCALZET_REPO/packaging/live/localzet-live-plymouth-handoff"', customize)
        subprocess.run(["bash", "-n", str(ROOT / "packaging/live/localzet-live-plymouth-handoff")], check=True)

    def test_candidate_captures_plymouth_in_both_firmware_modes(self):
        workflow = (ROOT / ".github/workflows/aurora-complete-rc.yml").read_text()
        bios = workflow.split("Boot the exact candidate in BIOS", 1)[1].split(
            "Boot the exact candidate in UEFI", 1
        )[0]
        uefi = workflow.split("Boot the exact candidate in UEFI", 1)[1].split(
            "Verify foreign-disk refusal", 1
        )[0]
        self.assertIn("--plymouth-screenshot dist/plymouth-bios.ppm", bios)
        self.assertIn("--plymouth-screenshot dist/plymouth-uefi.ppm", uefi)
        self.assertIn("dist/plymouth-bios.ppm", workflow)
        self.assertIn("dist/plymouth-uefi.ppm", workflow)
        qemu = (ROOT / "scripts/qemu-iso-smoke.py").read_text()
        self.assertIn('name=opt/localzet/plymouth-probe', qemu)
        self.assertIn("validate_plymouth_screenshot(args.plymouth_screenshot)", qemu)

    def write_ppm(self, path, width, height, pixels):
        path.write_bytes(f"P6\n{width} {height}\n255\n".encode() + pixels)

    def test_desktop_gradient_has_many_sampled_colors(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "desktop.ppm"
            pixels = bytearray()
            for y in range(64):
                for x in range(64):
                    pixels.extend((x * 4, y * 4, (x + y) * 2))
            self.write_ppm(path, 64, 64, bytes(pixels))
            info = QEMU_ISO.ppm_info(path)
            self.assertEqual((info["width"], info["height"]), (64, 64))
            self.assertGreater(info["sampled_unique_colors"], 1000)

    def test_rejects_truncated_ppm(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "bad.ppm"
            path.write_bytes(b"P6\n10 10\n255\nabc")
            with self.assertRaisesRegex(ValueError, "payload"):
                QEMU_ISO.ppm_info(path)

    def test_acceleration_selection_is_explicit(self):
        self.assertEqual(QEMU_ISO.choose_accel("auto", True), "kvm")
        self.assertEqual(QEMU_ISO.choose_accel("auto", False), "tcg")
        self.assertEqual(QEMU_ISO.choose_accel("tcg", True), "tcg")
        self.assertEqual(QEMU_ISO.choose_accel("kvm", True), "kvm")
        with self.assertRaisesRegex(ValueError, "KVM requested but unavailable"):
            QEMU_ISO.choose_accel("kvm", False)
        with self.assertRaisesRegex(ValueError, "acceleration must be"):
            QEMU_ISO.choose_accel("invalid", True)

    def test_release_candidate_uefi_uses_explicit_software_emulation(self):
        workflow = (ROOT / ".github/workflows/aurora-complete-rc.yml").read_text()
        uefi = workflow.split("Boot the exact candidate in UEFI (TCG)", 1)[1].split(
            "Verify foreign-disk refusal", 1
        )[0]
        self.assertIn("--firmware uefi --accel tcg", uefi)

    def test_candidate_pr_avoids_duplicate_full_iso_builds(self):
        condition = ("github.ref == 'refs/heads/integration/aurora-professional-candidate' "
                     "&& github.event_name == 'workflow_dispatch'")
        for path in (
            ".github/workflows/interactive-install-candidate.yml",
            ".github/workflows/live-iso.yml",
            ".github/workflows/uefi-install-smoke.yml",
        ):
            self.assertIn(condition, (ROOT / path).read_text())


if __name__ == "__main__":
    unittest.main()

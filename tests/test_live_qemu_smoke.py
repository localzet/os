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
        condition = ("github.head_ref == 'fix/aurora-candidate-visual-acceptance' "
                     "&& github.base_ref == 'integration/aurora-professional-candidate'")
        for path in (
            ".github/workflows/interactive-install-candidate.yml",
            ".github/workflows/live-iso.yml",
            ".github/workflows/uefi-install-smoke.yml",
        ):
            self.assertIn(condition, (ROOT / path).read_text())


if __name__ == "__main__":
    unittest.main()

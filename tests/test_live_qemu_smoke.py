import importlib.util
from pathlib import Path
import tempfile
import unittest

SCRIPT = Path(__file__).resolve().parents[1] / "scripts/qemu-iso-smoke.py"
SPEC = importlib.util.spec_from_file_location("qemu_iso_smoke", SCRIPT)
MODULE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MODULE)


class VisibleDesktopProbeTests(unittest.TestCase):
    def write_ppm(self, path, width, height, pixels):
        path.write_bytes(f"P6\n{width} {height}\n255\n".encode() + pixels)

    def test_splash_like_solid_frame_fails_color_threshold(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "solid.ppm"
            self.write_ppm(path, 64, 64, bytes([20, 10, 30]) * 64 * 64)
            info = MODULE.ppm_info(path)
            self.assertEqual(info["sampled_unique_colors"], 1)

    def test_desktop_gradient_has_many_sampled_colors(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "gradient.ppm"
            pixels = bytearray()
            for y in range(64):
                for x in range(64):
                    pixels.extend((x * 4, y * 4, (x + y) * 2))
            self.write_ppm(path, 64, 64, bytes(pixels))
            self.assertGreater(MODULE.ppm_info(path)["sampled_unique_colors"], 1000)

    def test_acceleration_selection_is_explicit_and_deterministic(self):
        self.assertEqual(MODULE.choose_accel("auto", True), "kvm")
        self.assertEqual(MODULE.choose_accel("auto", False), "tcg")
        self.assertEqual(MODULE.choose_accel("tcg", True), "tcg")
        self.assertEqual(MODULE.choose_accel("kvm", True), "kvm")
        with self.assertRaisesRegex(ValueError, "KVM requested but unavailable"):
            MODULE.choose_accel("kvm", False)
        with self.assertRaisesRegex(ValueError, "acceleration must be"):
            MODULE.choose_accel("invalid", True)

    def test_rejects_truncated_ppm(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "bad.ppm"
            path.write_bytes(b"P6\n10 10\n255\nabc")
            with self.assertRaisesRegex(ValueError, "payload"):
                MODULE.ppm_info(path)


    def test_live_workflow_reapplies_kvm_acl_before_uefi(self):
        root = Path(__file__).resolve().parents[1]
        workflow = (root / ".github/workflows/live-iso.yml").read_text(encoding="utf-8")
        uefi = workflow.split("      - name: UEFI smoke (KVM preferred; TCG fallback)", 1)[1].split(
            "      - name: Publish UEFI diagnostic log", 1
        )[0]
        self.assertIn("sudo setfacl -m", uefi)
        self.assertIn("getfacl /dev/kvm", uefi)
        self.assertIn("--firmware uefi --accel auto", uefi)
        self.assertNotIn("--firmware uefi --accel tcg", uefi)


if __name__ == "__main__":
    unittest.main()

import sys
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from qemu_accel import choose_acceleration


class QemuAccelerationTests(unittest.TestCase):
    def test_auto_uses_kvm_when_available(self):
        self.assertEqual(choose_acceleration("auto", kvm_available=True), "kvm")

    def test_auto_refuses_cpu_emulation_without_kvm(self):
        with self.assertRaisesRegex(ValueError, "CPU-heavy TCG"):
            choose_acceleration("auto", kvm_available=False)

    def test_tcg_requires_an_explicit_choice(self):
        self.assertEqual(choose_acceleration("tcg", kvm_available=False), "tcg")

    def test_kvm_request_fails_when_device_is_unavailable(self):
        with self.assertRaisesRegex(ValueError, "KVM is unavailable"):
            choose_acceleration("kvm", kvm_available=False)

    def test_rejects_unknown_acceleration(self):
        with self.assertRaisesRegex(ValueError, "must be auto, kvm, or tcg"):
            choose_acceleration("software", kvm_available=True)


if __name__ == "__main__":
    unittest.main()

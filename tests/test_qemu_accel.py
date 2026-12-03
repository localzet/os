import subprocess
import sys
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from unittest.mock import patch

from qemu_accel import (
    choose_acceleration, ensure_kvm_access_for_user, validate_kvm_acl_user,
)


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

    def test_kvm_acl_user_rejects_option_injection(self):
        for username in ("alice;id", "-u root", "a/b", "", "x" * 33):
            with self.subTest(username=username):
                with self.assertRaisesRegex(ValueError, "unsupported characters"):
                    validate_kvm_acl_user(username)

    def test_kvm_acl_is_reapplied_and_access_is_verified(self):
        with patch("qemu_accel.subprocess.run") as run, \
                patch("qemu_accel.os.access", return_value=True) as access:
            ensure_kvm_access_for_user("runner")

        run.assert_called_once_with(
            ["sudo", "setfacl", "-m", "u:runner:rw", "/dev/kvm"],
            check=True, timeout=15, stdout=subprocess.DEVNULL,
        )
        access.assert_called_once()

    def test_kvm_acl_fails_closed_when_device_stays_inaccessible(self):
        with patch("qemu_accel.subprocess.run"), \
                patch("qemu_accel.os.access", return_value=False):
            with self.assertRaisesRegex(RuntimeError, "remains inaccessible"):
                ensure_kvm_access_for_user("runner")


if __name__ == "__main__":
    unittest.main()

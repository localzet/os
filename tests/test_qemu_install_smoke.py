"""Firmware command construction for disposable installation tests."""
import importlib.util
from pathlib import Path
import sys
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"
sys.path.insert(0, str(SCRIPTS))
spec = importlib.util.spec_from_file_location(
    "qemu_install_smoke", SCRIPTS / "qemu-install-smoke.py",
)
assert spec and spec.loader
smoke = importlib.util.module_from_spec(spec)
spec.loader.exec_module(smoke)


class QemuInstallFirmwareTests(unittest.TestCase):
    def test_auto_acceleration_refuses_before_creating_disks_or_spawning_qemu(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            iso = root / "live.iso"
            code = root / "OVMF_CODE.fd"
            variables = root / "OVMF_VARS.fd"
            for path in (iso, code, variables):
                path.touch()
            logs = root / "logs"
            arguments = [
                "qemu-install-smoke.py", str(iso), "--firmware", "uefi",
                "--ovmf-code", str(code), "--ovmf-vars", str(variables),
                "--logs", str(logs),
            ]
            with patch.object(sys, "argv", arguments), \
                    patch.object(smoke, "choose_acceleration", side_effect=ValueError("KVM unavailable")), \
                    patch.object(smoke.subprocess, "Popen") as spawn:
                with self.assertRaises(SystemExit):
                    smoke.main()

            spawn.assert_not_called()
            self.assertFalse(logs.exists())

    def test_bios_does_not_attach_uefi_firmware(self):
        self.assertEqual(smoke.firmware_args("bios", None, None), [])

    def test_uefi_attaches_read_only_code_and_private_vars(self):
        args = smoke.firmware_args("uefi", Path("/code.fd"), Path("/vars.fd"))
        self.assertEqual(args, [
            "-drive", "if=pflash,format=raw,readonly=on,file=/code.fd",
            "-drive", "if=pflash,format=raw,file=/vars.fd",
        ])

    def test_uefi_requires_both_firmware_images(self):
        with self.assertRaisesRegex(ValueError, "requires OVMF"):
            smoke.firmware_args("uefi", Path("/code.fd"), None)

    def test_bios_rejects_uefi_firmware_images(self):
        with self.assertRaisesRegex(ValueError, "must not attach"):
            smoke.firmware_args("bios", Path("/code.fd"), None)


    def test_explicit_kvm_acl_is_restored_before_acceleration_detection(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            iso = root / "live.iso"
            iso.touch()
            events = []
            arguments = [
                "qemu-install-smoke.py", str(iso), "--firmware", "bios",
                "--accel", "kvm", "--kvm-acl-user", "runner",
                "--logs", str(root / "logs"),
            ]

            def restore(user):
                events.append(("acl", user))

            def choose(accel):
                events.append(("choose", accel))
                return "kvm"

            def skip_boot(*_args, **_kwargs):
                events.append(("boot",))

            with patch.object(sys, "argv", arguments), \
                    patch.object(smoke, "ensure_kvm_access_for_user", side_effect=restore), \
                    patch.object(smoke, "choose_acceleration", side_effect=choose), \
                    patch.object(smoke, "boot", side_effect=skip_boot), \
                    patch.object(smoke, "KEEP_SIZE", 0):
                self.assertEqual(smoke.main(), 0)

            self.assertEqual(events, [
                ("acl", "runner"), ("choose", "kvm"),
                ("boot",), ("boot",),
            ])

    def test_reapplies_kvm_acl_immediately_before_each_qemu_start(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            args = SimpleNamespace(
                logs=root, accel="kvm", firmware="bios", ovmf_code=None,
                ovmf_vars=None, iso=root / "live.iso", kvm_acl_user="runner",
            )
            events = []

            class FinishedProcess:
                @staticmethod
                def poll():
                    return 1

            def acl(user):
                events.append(("acl", user))

            def spawn(*_args, **_kwargs):
                events.append(("spawn",))
                return FinishedProcess()

            for label in ("installation", "installed-boot"):
                with patch.object(smoke, "ensure_kvm_access_for_user", side_effect=acl), \
                        patch.object(smoke.subprocess, "Popen", side_effect=spawn):
                    with self.assertRaisesRegex(RuntimeError, "missing MARK"):
                        smoke.boot(args, root, root / "target.raw", None,
                                   "MARK", label, 0)

            self.assertEqual(events, [
                ("acl", "runner"), ("spawn",),
                ("acl", "runner"), ("spawn",),
            ])


if __name__ == "__main__":
    unittest.main()

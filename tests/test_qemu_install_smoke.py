"""Firmware command construction for disposable installation tests."""
import importlib.util
from pathlib import Path
import sys
import tempfile
import unittest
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


if __name__ == "__main__":
    unittest.main()

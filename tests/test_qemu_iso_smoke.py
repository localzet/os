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
    "qemu_iso_smoke", SCRIPTS / "qemu-iso-smoke.py",
)
assert spec and spec.loader
smoke = importlib.util.module_from_spec(spec)
spec.loader.exec_module(smoke)


class QemuIsoSmokeTests(unittest.TestCase):
    def test_auto_acceleration_refuses_before_spawning_qemu(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            iso = root / "live.iso"
            iso.touch()
            log = root / "logs" / "iso.log"
            arguments = [
                "qemu-iso-smoke.py", str(iso), "--firmware", "bios",
                "--marker", "LOCALZET_LIVE_READY", "--log", str(log),
            ]
            with patch.object(sys, "argv", arguments), \
                    patch.object(smoke.shutil, "which", return_value="qemu-system-x86_64"), \
                    patch.object(smoke, "choose_acceleration", side_effect=ValueError("KVM unavailable")), \
                    patch.object(smoke.subprocess, "Popen") as spawn:
                with self.assertRaises(SystemExit):
                    smoke.main()

            spawn.assert_not_called()
            self.assertFalse(log.parent.exists())

    def test_graphical_framebuffer_is_available_without_exposing_a_network_vnc_port(self):
        command = smoke.build_command(
            "qemu-system-x86_64",
            "kvm",
            "host",
            Path("/tmp/live.iso"),
            Path("/tmp/serial.log"),
            Path("/tmp/display.sock"),
            "bios",
            None,
            None,
        )

        self.assertIn("-display", command)
        self.assertIn("vnc=unix:/tmp/display.sock,share=force-shared", command)
        self.assertNotEqual(command[command.index("-display") + 1], "none")
        self.assertIn("-nic", command)
        self.assertEqual(command[command.index("-nic") + 1], "none")

    def test_uefi_command_uses_the_copied_vars_image(self):
        command = smoke.build_command(
            "qemu-system-x86_64",
            "tcg",
            "max",
            Path("/tmp/live.iso"),
            Path("/tmp/serial.log"),
            Path("/tmp/display.sock"),
            "uefi",
            Path("/usr/share/OVMF/OVMF_CODE_4M.fd"),
            Path("/tmp/vars.fd"),
        )

        self.assertIn(
            "if=pflash,format=raw,readonly=on,file=/usr/share/OVMF/OVMF_CODE_4M.fd",
            command,
        )
        self.assertIn("if=pflash,format=raw,file=/tmp/vars.fd", command)
        self.assertIn("tcg", command)
        self.assertIn("max", command)


if __name__ == "__main__":
    unittest.main()

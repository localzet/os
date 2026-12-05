"""Contracts for the isolated Ubuntu Desktop installer smoke."""
import importlib.util
import sys
from pathlib import Path
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import patch

import yaml

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from subiquity_autoinstall import (  # noqa: E402
    KEEP_SERIAL, TARGET_SERIAL, build_cidata_seed_iso, build_user_data, contains_nocloud_seed,
    patch_grub_for_autoinstall,
)
spec = importlib.util.spec_from_file_location(
    "qemu_subiquity_install_smoke",
    Path(__file__).resolve().parents[1] / "scripts" / "qemu-subiquity-install-smoke.py",
)
assert spec and spec.loader
qemu_smoke = importlib.util.module_from_spec(spec)
spec.loader.exec_module(qemu_smoke)


HASH = "$6$testsalt$" + "a" * 86


class SubiquityAutoinstallTests(unittest.TestCase):
    def test_acceleration_reapplies_the_narrow_kvm_acl_before_selection(self):
        with patch.object(qemu_smoke, "ensure_kvm_access_for_user") as grant, \
                patch.object(qemu_smoke, "choose_acceleration", return_value="kvm") as choose:
            self.assertEqual(qemu_smoke.select_acceleration("kvm", "runner"), "kvm")

        grant.assert_called_once_with("runner")
        choose.assert_called_once_with("kvm")

    def test_explicit_tcg_does_not_request_a_kvm_acl(self):
        with patch.object(qemu_smoke, "ensure_kvm_access_for_user") as grant, \
                patch.object(qemu_smoke, "choose_acceleration", return_value="tcg") as choose:
            self.assertEqual(qemu_smoke.select_acceleration("tcg", "runner"), "tcg")

        grant.assert_not_called()
        choose.assert_called_once_with("tcg")

    def test_each_qemu_boot_refreshes_kvm_access(self):
        class ExitedGuest:
            returncode = 0

            @staticmethod
            def poll():
                return 0

        with tempfile.TemporaryDirectory() as directory:
            logs = Path(directory)
            serial = logs / "serial.log"
            args = SimpleNamespace(logs=logs, accel="kvm", kvm_acl_user="runner")
            with patch.object(qemu_smoke, "ensure_kvm_access_for_user") as grant, \
                    patch.object(qemu_smoke.subprocess, "Popen", return_value=ExitedGuest()):
                with self.assertRaisesRegex(RuntimeError, "exited before the required marker"):
                    qemu_smoke.run_guest(args, ["qemu"], serial, b"READY", "boot", 1)

        grant.assert_called_once_with("runner")

    def test_autoinstall_smoke_fails_fast_if_cloud_init_never_enters_early_commands(self):
        self.assertEqual(
            qemu_smoke.install_timeout_stage(300, False, False, 300, 1800),
            "autoinstall early-commands marker (300s)",
        )

    def test_autoinstall_smoke_waits_for_install_after_early_commands(self):
        self.assertIsNone(qemu_smoke.install_timeout_stage(299, False, False, 300, 1800))
        self.assertIsNone(qemu_smoke.install_timeout_stage(1200, True, False, 300, 1800))
        self.assertEqual(
            qemu_smoke.install_timeout_stage(
                1800, True, False, 300, 1800, "autoinstall late-commands marker",
            ),
            "autoinstall late-commands marker (1800s)",
        )
        self.assertEqual(
            qemu_smoke.install_timeout_stage(
                480, True, False, 300, 480, "installed boot-ready marker",
            ),
            "installed boot-ready marker (480s)",
        )

    def test_autoinstall_smoke_does_not_time_out_after_late_commands(self):
        self.assertIsNone(qemu_smoke.install_timeout_stage(1801, True, True, 300, 1800))

    def test_serial_diagnostics_are_reported_only_after_a_complete_block(self):
        partial = qemu_smoke.DIAGNOSTICS_START + b"\nseed probe"
        complete = partial + b"\n" + qemu_smoke.DIAGNOSTICS_END
        self.assertIsNone(qemu_smoke.extract_autoinstall_diagnostics(partial))
        self.assertEqual(qemu_smoke.extract_autoinstall_diagnostics(complete), complete)

    def test_serial_diagnostics_select_only_the_diagnostic_block(self):
        before = b"normal boot output\n"
        block = qemu_smoke.DIAGNOSTICS_START + b"\nseed probe\n" + qemu_smoke.DIAGNOSTICS_END
        after = b"later unrelated output\n"
        self.assertEqual(qemu_smoke.extract_autoinstall_diagnostics(before + block + after), block)

    def test_existing_nocloud_seed_detection_requires_the_exact_directory(self):
        self.assertTrue(contains_nocloud_seed("0 0 42 /nocloud/user-data\n"))
        self.assertFalse(contains_nocloud_seed("0 0 42 /casper/nocloud/user-data\n"))
        self.assertFalse(contains_nocloud_seed("0 0 42 /nocloud-backup/user-data\n"))
        self.assertFalse(contains_nocloud_seed(""))

    def test_autoinstall_is_pinned_to_localzet_and_target_serial(self):
        document = yaml.safe_load(build_user_data(HASH))
        config = document["autoinstall"]
        self.assertEqual(config["version"], 1)
        self.assertEqual(config["source"], {"id": "localzet-desktop"})
        self.assertEqual(config["storage"]["layout"]["match"]["serial"], TARGET_SERIAL)
        self.assertEqual(config["identity"]["username"], "localzet-test")
        self.assertEqual(config["shutdown"], "poweroff")
        self.assertIn("LOCALZET_AUTOINSTALL_EARLY_COMMANDS_STARTED",
                      " ".join(config["early-commands"]))
        self.assertTrue(any("localzet-installed-test.service" in command
                            for command in config["late-commands"]))

    def test_password_hash_must_be_sha512_crypt_not_plaintext(self):
        with self.assertRaises(ValueError):
            build_user_data("not-a-hash")

    def test_grub_forces_nocloud_autoinstall_without_path_based_seed(self):
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "source.cfg"
            target = Path(directory) / "target.cfg"
            source.write_text("menuentry 'Try' {\n linux /casper/vmlinuz boot=casper quiet ---\n}\n")
            patch_grub_for_autoinstall(source, target)
            result = target.read_text()
        self.assertIn("console=tty0 console=ttyS0,115200n8", result)
        self.assertIn("ds=nocloud", result)
        self.assertIn("autoinstall", result)
        self.assertNotIn("ds=nocloud;s=", result)

    def test_cidata_seed_iso_uses_cloud_init_discovery_label(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            seed_dir = root / "seed"
            seed_dir.mkdir()
            seed_iso = root / "seed.iso"
            with patch("subiquity_autoinstall.subprocess.run") as run:
                build_cidata_seed_iso(seed_dir, seed_iso)
        command = run.call_args.args[0]
        self.assertEqual(command[:6], [
            "xorriso", "-as", "mkisofs", "-output", str(seed_iso), "-volid",
        ])
        self.assertIn("CIDATA", command)
        self.assertIn(str(seed_dir), command)

    def test_seed_device_is_attached_read_only_only_during_install(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            args = type("Args", (), {
                "accel": "kvm", "firmware": "bios", "logs": root,
            })()
            common = (args, root / "install.iso", root / "target.raw",
                      root / "keep.raw", root, "subiquity-install")
            install = qemu_smoke.vm_command(*common, root / "seed.iso")
            boot = qemu_smoke.vm_command(
                args, root / "installed.iso", root / "target.raw", None,
                root, "installed-boot",
            )
        seed_drive = f"if=none,id=seed,file={root / 'seed.iso'},format=raw,readonly=on"
        self.assertIn(seed_drive, install)
        self.assertIn("virtio-blk-pci,drive=seed", install)
        self.assertFalse(any("id=seed" in value for value in boot))

    def test_grub_patch_rejects_double_injection_and_missing_live_entry(self):
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "source.cfg"
            target = Path(directory) / "target.cfg"
            source.write_text("linux /casper/vmlinuz boot=casper autoinstall\n")
            with self.assertRaises(ValueError):
                patch_grub_for_autoinstall(source, target)
            source.write_text("linux /vmlinuz root=/dev/sda\n")
            with self.assertRaises(ValueError):
                patch_grub_for_autoinstall(source, target)

    def test_control_disk_identity_is_distinct_from_target(self):
        self.assertNotEqual(KEEP_SERIAL, TARGET_SERIAL)


if __name__ == "__main__":
    unittest.main()

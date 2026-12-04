"""Contracts for the isolated Ubuntu Desktop installer smoke."""
import sys
from pathlib import Path
import tempfile
import unittest

import yaml

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from subiquity_autoinstall import (  # noqa: E402
    KEEP_SERIAL, TARGET_SERIAL, build_user_data, contains_nocloud_seed,
    patch_grub_for_autoinstall,
)


HASH = "$6$testsalt$" + "a" * 86


class SubiquityAutoinstallTests(unittest.TestCase):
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
        self.assertTrue(any("localzet-installed-test.service" in command
                            for command in config["late-commands"]))

    def test_password_hash_must_be_sha512_crypt_not_plaintext(self):
        with self.assertRaises(ValueError):
            build_user_data("not-a-hash")

    def test_grub_autoinstall_source_preserves_exact_cloud_init_argument(self):
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "source.cfg"
            target = Path(directory) / "target.cfg"
            source.write_text("menuentry 'Try' {\n linux /casper/vmlinuz boot=casper quiet ---\n}\n")
            patch_grub_for_autoinstall(source, target)
            result = target.read_text()
        self.assertIn("console=tty0 console=ttyS0,115200n8", result)
        self.assertIn("autoinstall 'ds=nocloud;s=/cdrom/nocloud/'", result)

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

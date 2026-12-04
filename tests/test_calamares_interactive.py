"""Source-level guardrails for the unintegrated Calamares candidate."""
from pathlib import Path
import unittest

import yaml


ROOT = Path(__file__).resolve().parents[1]
CANDIDATE = ROOT / "packaging/calamares/interactive"


def load_config(name):
    return yaml.safe_load((CANDIDATE / name).read_text())


class CalamaresInteractiveCandidateTests(unittest.TestCase):
    def test_candidate_has_configs_for_required_installer_modules(self):
        settings = load_config("settings.conf")
        exec_modules = settings["sequence"][1]["exec"]
        expected = {
            "partition", "mount", "unpackfs", "machineid", "locale",
            "keyboard", "localecfg", "fstab", "users", "displaymanager",
            "networkcfg", "hwclock", "services-systemd", "initramfs",
            "bootloader", "umount",
        }
        self.assertEqual(set(exec_modules), expected)
        for module in expected - {"localecfg", "networkcfg", "hwclock"}:
            self.assertTrue((CANDIDATE / f"{module}.conf").is_file(), module)

    def test_candidate_yaml_files_parse(self):
        for path in CANDIDATE.rglob("*"):
            if path.is_file() and path.suffix in {".conf", ".desc"}:
                with self.subTest(path=path.relative_to(CANDIDATE)):
                    self.assertIsNotNone(yaml.safe_load(path.read_text()))

    def test_partitioning_fails_closed_by_default(self):
        config = load_config("partition.conf")
        self.assertEqual(config["initialPartitioningChoice"], "none")
        self.assertFalse(config["allowManualPartitioning"])
        self.assertEqual(config["requiredPartitionTableType"], "gpt")
        self.assertEqual(config["defaultPartitionTableType"], "gpt")
        self.assertEqual(config["defaultFileSystemType"], "ext4")
        self.assertEqual(config["availableFileSystemTypes"], ["ext4"])
        self.assertEqual(config["lvm"], {"enable": False})

    def test_settings_are_explicitly_experimental_and_install_confirmed(self):
        settings_text = (CANDIDATE / "settings.conf").read_text()
        settings = load_config("settings.conf")
        self.assertIn("EXPERIMENTAL", settings_text)
        self.assertTrue(settings["prompt-install"])
        self.assertFalse(settings["dont-chroot"])
        self.assertEqual(settings["branding"], "localzet-experimental")
        self.assertIn("not wired", settings_text)

    def test_ubuntu_live_squashfs_source_is_explicit(self):
        unpack = load_config("unpackfs.conf")["unpack"]
        self.assertEqual(len(unpack), 1)
        self.assertEqual(unpack[0]["source"], "/cdrom/casper/filesystem.squashfs")
        self.assertEqual(unpack[0]["sourcefs"], "squashfs")
        self.assertEqual(unpack[0]["destination"], "")

    def test_no_custom_destructive_shell_command_is_configured(self):
        for path in CANDIDATE.rglob("*"):
            if path.is_file() and path.suffix in {".conf", ".desc"}:
                text = path.read_text().lower()
                self.assertNotIn("shellprocess", text, str(path))
                self.assertNotIn("erasecommand", text, str(path))
                self.assertNotIn("wipefs", text, str(path))

    def test_branding_uses_first_party_symbol_asset(self):
        branding = load_config("branding/branding.desc")
        image = CANDIDATE / "branding" / branding["images"]["productWelcome"]
        source = ROOT / "assets/icons/aurora/localzet-symbol.svg"
        self.assertTrue(image.is_file())
        self.assertEqual(image.read_bytes(), source.read_bytes())

    def test_candidate_is_not_referenced_by_live_build(self):
        for relative in ("scripts/build-live-iso.sh", "scripts/build-live-rootfs.sh"):
            path = ROOT / relative
            if path.exists():
                self.assertNotIn("packaging/calamares/interactive", path.read_text())

    def test_bios_gpt_limit_is_disclosed(self):
        readme = (CANDIDATE / "README.md").read_text()
        self.assertIn("BIOS", readme)
        self.assertIn("unverified", readme)
        self.assertIn("pre-write target identity guard", readme)


if __name__ == "__main__":
    unittest.main()

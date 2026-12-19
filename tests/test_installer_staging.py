"""Prevent accidental activation of incomplete installer configuration."""
from pathlib import Path
import tomllib
import unittest

import yaml


ROOT = Path(__file__).resolve().parents[1]
BASE = ROOT / "packaging/calamares/staging"


class InstallerStagingTests(unittest.TestCase):
    def test_installer_stays_disabled(self):
        policy = tomllib.loads((ROOT / "config/installer/staging.toml").read_text())
        self.assertFalse(policy["release"]["enabled"])
        self.assertFalse(policy["release"]["ready_for_physical_disks"])
        self.assertFalse(policy["safety"]["allow_unattended_erase"])
        self.assertTrue(policy["safety"]["require_explicit_disk_selection"])
        self.assertTrue(policy["safety"]["require_destructive_confirmation"])

    def test_only_example_configs_exist(self):
        for name in ("settings", "partition", "users", "unpackfs"):
            self.assertTrue((BASE / f"{name}.conf.example").is_file())
            self.assertFalse((BASE / f"{name}.conf").exists())

    def test_partition_defaults_to_no_choice(self):
        self.assertIn("initialPartitioningChoice: none",
                      (BASE / "partition.conf.example").read_text())

    def test_installed_user_must_authenticate(self):
        text = (BASE / "users.conf.example").read_text()
        self.assertIn("displayAutologin: false", text)
        self.assertIn("doAutologin: false", text)
        self.assertIn("allowWeakPasswords: false", text)

    def test_installer_is_not_shipped_in_live_iso(self):
        builder = ROOT / "scripts/build-live-iso.sh"
        if builder.exists():
            text = builder.read_text()
            self.assertNotIn("packaging/calamares/staging", text)
            self.assertNotIn("apt-get install calamares", text)

    def test_disposable_installer_has_separate_bios_and_uefi_boot_paths(self):
        installer = (ROOT / "packaging/installer/vm-install-test.sh").read_text()
        ready = (ROOT / "packaging/installer/vm-installed-ready.sh").read_text()
        self.assertIn('if [[ -d /sys/firmware/efi ]]; then firmware=uefi; else firmware=bios; fi', installer)
        self.assertIn("set 1 bios_grub on", installer)
        self.assertIn("--target=i386-pc --recheck", installer)
        self.assertIn("--target=x86_64-efi", installer)
        self.assertIn("mounts+=(/boot/efi)", ready)
        installed_service = (ROOT / "packaging/installer/localzet-installed-test.service").read_text()
        self.assertIn("After=cloud-config.service display-manager.service", installed_service)
        self.assertIn("LOCALZET_INSTALLED_CHECKS_STARTED", ready)
        self.assertIn("LOCALZET_INSTALLED_FAILED", ready)
        self.assertIn("/dev/virtio-ports/org.localzet.installed-evidence", ready)
        self.assertNotIn("exec > /dev/ttyS0", ready)
        self.assertIn("ConditionVirtualization=vm", installed_service)
        self.assertIn("ConditionKernelCommandLine=!boot=casper", installed_service)

    def test_install_test_image_contains_bios_grub_modules(self):
        builder = (ROOT / "scripts/build-live-rootfs.sh").read_text()
        self.assertIn("grub-pc-bin", builder)

    def test_live_installer_has_lvm_probe_tools(self):
        builder = (ROOT / "scripts/build-live-rootfs.sh").read_text()
        packages = next(line for line in builder.splitlines() if line.startswith('packages="'))
        self.assertIn(",lvm2,", packages)
        self.assertIn('URIs: http://archive.ubuntu.com/ubuntu', builder)
        self.assertIn('URIs: http://security.ubuntu.com/ubuntu', builder)
        self.assertIn('apt-get "${apt_options[@]}" install --yes --no-install-recommends --no-upgrade lvm2', builder)
        self.assertIn('Live installer is missing the LVM pvscan probe', builder)
        self.assertIn('cp -L /etc/resolv.conf "$build/resolv.conf.host"', builder)
        self.assertIn('restore_root_resolver', builder)

    def test_live_and_installed_initramfs_require_the_intel_vmd_module(self):
        customizer = (ROOT / "packaging/live/customize-rootfs.sh").read_text()
        installer = (ROOT / "packaging/installer/vm-install-test.sh").read_text()
        self.assertIn('printf \'vmd\\n\' >> "$initramfs_modules"', customizer)
        self.assertIn('chroot "$root" lsinitramfs', customizer)
        self.assertIn("Intel VMD driver is missing", customizer)
        self.assertIn('chroot "$root" lsinitramfs', installer)
        self.assertIn("Intel VMD driver is missing", installer)

    def test_test_only_subiquity_probe_is_never_enabled_by_live_build_default(self):
        customizer = (ROOT / "packaging/live/customize-rootfs.sh").read_text()
        self.assertIn('if [[ "${LOCALZET_AUTOINSTALL_TEST:-0}" == 1 ]]', customizer)
        self.assertIn("localzet-installed-test.service", customizer)
        self.assertIn("localzet-autoinstall-diagnostics.timer", customizer)
        diagnostics = (ROOT / "packaging/installer/autoinstall-diagnostics.sh").read_text()
        self.assertIn("display-manager.service gdm3.service", diagnostics)
        self.assertIn("/run/cloud-init/ds-identify.log", diagnostics)
        self.assertIn("cloud-init status --long", diagnostics)
        self.assertIn("snap services ubuntu-desktop-bootstrap", diagnostics)
        self.assertIn("LIVE_INSTALLER_SNAPS", diagnostics)
        self.assertIn("snap.ubuntu-desktop-bootstrap.subiquity-server", diagnostics)
        self.assertIn("ubuntu_autoinstall execution markers", diagnostics)
        self.assertIn("subiquity-server-debug.log", diagnostics)
        self.assertIn("redacted sensitive diagnostic line", diagnostics)
        self.assertIn("cached user-data: present", diagnostics)
        self.assertNotIn("cat /var/lib/cloud/instance/user-data.txt", diagnostics)
        self.assertNotIn("LOCALZET_AUTOINSTALL_TEST=1", (ROOT / ".github/workflows/live-iso.yml").read_text())

    def test_interactive_runner_apt_uses_only_the_authenticated_ubuntu_sources(self):
        workflow = (ROOT / ".github/workflows/uefi-install-smoke.yml").read_text()
        steps = yaml.safe_load(workflow)["jobs"]["interactive"]["steps"]
        commands = {step["name"]: step["run"] for step in steps if "run" in step}
        for name in ("Install visual test dependencies", "Install build dependencies"):
            with self.subTest(step=name):
                script = commands[name]
                self.assertIn("ubuntu_sources=/etc/apt/sources.list.d/ubuntu.sources", script)
                self.assertIn("ubuntu_keyring=/usr/share/keyrings/ubuntu-archive-keyring.gpg", script)
                self.assertIn('! -s "$ubuntu_sources" || ! -r "$ubuntu_keyring"', script)
                self.assertIn('Dir::Etc::sourcelist=$ubuntu_sources', script)
                self.assertIn("Dir::Etc::sourceparts=-", script)
                self.assertIn('Dir::Etc::trusted=$ubuntu_keyring', script)
                self.assertIn("Dir::Etc::trustedparts=-", script)
                self.assertIn('"${ubuntu_apt[@]}" -o APT::Update::Error-Mode=any update', script)
                self.assertIn('"${ubuntu_apt[@]}" install -y', script)
                self.assertNotIn("sudo apt-get update", script)
                self.assertNotIn("sudo apt-get install", script)
                self.assertNotIn("allow-unauthenticated", script)

    def test_installer_smoke_preserves_in_progress_diagnostic_runs(self):
        workflow = (ROOT / ".github/workflows/uefi-install-smoke.yml").read_text()
        self.assertIn("cancel-in-progress: false", workflow)
        self.assertIn("initramfs-tools-core", workflow)
        self.assertIn("Verified Ubuntu installer initramfs is missing Intel VMD", workflow)
        self.assertIn("PASS: verified Ubuntu installer initramfs includes Intel VMD", workflow)


if __name__ == "__main__":
    unittest.main()

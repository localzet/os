"""The interactive installer is shipped only in disposable test images."""
import importlib.util
from pathlib import Path
import re
import tempfile
import unittest
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[1]


def load_live_ready_probe():
    path = ROOT / "packaging/live/localzet-live-ready.py"
    spec = importlib.util.spec_from_file_location("live_ready_installer_test", path)
    assert spec and spec.loader
    probe = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(probe)
    return probe


class LiveInstallerPackagingTests(unittest.TestCase):
    def test_installer_application_and_helper_are_installed_only_in_interactive_test(self):
        customizer = (ROOT / "packaging/live/customize-rootfs.sh").read_text()
        match = re.search(
            r'# The interactive disposable fixture stages a serial-bound review for Ubuntu Bootstrap\.\n'
            r'if \[\[ "\$profile" == live && "\$installer_mode" == interactive-test \]\]; then\n'
            r'(?P<body>(?:[ \t].*\n)+?)fi', customizer
        )
        self.assertIsNotNone(match, "Explicit interactive test package block is required")
        body = match.group("body")
        for expected in (
            '"$LOCALZET_REPO/apps/localzet-installer/localzet-installer.py"',
            '"$root/usr/lib/localzet/localzet-installer.py"',
            '"$LOCALZET_REPO/apps/localzet-installer/localzet_installer_contract.py"',
            '"$root/usr/lib/localzet/localzet_installer_contract.py"',
            '"$LOCALZET_REPO/packaging/live/localzet-installer-helper.py"',
            '"$LOCALZET_REPO/packaging/live/com.localzet.installer.desktop"',
            '"$LOCALZET_REPO/packaging/live/com.localzet.installer.service"',
            '"$LOCALZET_REPO/packaging/live/localzet-installer.sudoers"',
            '"$root/usr/bin/localzet-installer"',
            '"$root/usr/lib/localzet/localzet-installer-helper"',
            '"$root/usr/share/applications/com.localzet.installer.desktop"',
            '"$root/usr/share/dbus-1/services/com.localzet.installer.service"',
            '"$root/etc/sudoers.d/localzet-installer"',
            'exec /usr/bin/python3 /usr/lib/localzet/localzet-installer.py "$@"',
        ):
            self.assertIn(expected, body)

    def test_live_installer_launcher_has_localized_name_and_no_terminal(self):
        desktop = (ROOT / "packaging/live/com.localzet.installer.desktop").read_text()
        self.assertIn("Name=Install Localzet OS", desktop)
        self.assertIn("Name[ru]=Установить Localzet OS", desktop)
        self.assertIn("Exec=localzet-installer", desktop)
        self.assertIn("DBusActivatable=true", desktop)
        self.assertIn("Icon=system-software-install", desktop)
        self.assertIn("Terminal=false", desktop)
        dbus_service = (ROOT / "packaging/live/com.localzet.installer.service").read_text()
        self.assertIn("Name=com.localzet.installer", dbus_service)
        self.assertIn("Exec=/usr/bin/localzet-installer", dbus_service)

    def test_sudoers_grants_only_the_review_staging_helper_in_interactive_test(self):
        sudoers = (ROOT / "packaging/live/localzet-installer.sudoers").read_text().strip()
        self.assertEqual(
            sudoers,
            "localzet ALL=(root) NOPASSWD: /usr/lib/localzet/localzet-installer-helper prepare",
        )
        build = (ROOT / "scripts/build-live-rootfs.sh").read_text()
        self.assertIn('if [[ "$profile" == live ]]; then\n    packages+=",sudo"', build)

    def test_default_and_disposable_workflows_select_distinct_image_purposes(self):
        preview = (ROOT / ".github/workflows/live-iso.yml").read_text()
        install = (ROOT / ".github/workflows/uefi-install-smoke.yml").read_text()
        self.assertNotIn("LOCALZET_LIVE_INSTALLER_MODE", preview)
        self.assertEqual(preview.count("--marker LOCALZET_LIVE_NO_PACKAGED_INSTALLER"), 2)
        for mode in ("interactive-test", "autoinstall-test"):
            self.assertEqual(install.count(f"LOCALZET_LIVE_INSTALLER_MODE={mode}"), 2)

    def test_runtime_preview_marker_refuses_installer_media_or_socket(self):
        probe = load_live_ready_probe()
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            self.assertIsNone(probe.preview_installer_boundary(root))
            for relative, content in (
                ("usr/lib/localzet/live-installer-mode", "none\n"),
                ("proc/cmdline", "boot=casper cloud-init=disabled"),
                ("etc/cloud/cloud-init.disabled", ""),
                ("cdrom/casper/localzet-live.squashfs", ""),
            ):
                target = root / relative
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text(content)
            self.assertTrue(probe.preview_installer_boundary(root))
            for relative in ("cdrom/casper/install-sources.yaml", "run/subiquity/socket"):
                target = root / relative
                target.parent.mkdir(parents=True, exist_ok=True)
                target.touch()
                with self.assertRaisesRegex(ValueError, "installer path present"):
                    probe.preview_installer_boundary(root)
                target.unlink()

    def test_preview_emits_no_ready_marker_if_known_services_are_active(self):
        probe = load_live_ready_probe()
        with patch.object(probe, "readiness", return_value=7), \
             patch.object(probe, "preview_installer_boundary", return_value=True), \
             patch.object(probe, "active_preview_services", return_value="cloud-init-main.service"), \
             patch.object(probe, "serial_write", return_value=True) as serial:
            self.assertEqual(probe.main(), 1)
        serial.assert_called_once_with(
            b"LOCALZET_LIVE_INSTALLER_BOUNDARY_FAILED installer or cloud-init service active in Live preview\n"
        )


if __name__ == "__main__":
    unittest.main()

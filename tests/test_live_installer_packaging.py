"""The interactive installer is shipped only in the ephemeral Live image."""
from pathlib import Path
import re
import unittest


ROOT = Path(__file__).resolve().parents[1]


class LiveInstallerPackagingTests(unittest.TestCase):
    def test_installer_application_and_helper_are_installed_only_in_live_profile(self):
        customizer = (ROOT / "packaging/live/customize-rootfs.sh").read_text()
        match = re.search(
            r'# The Live-only installer stages a serial-bound review for Ubuntu Bootstrap\.\n'
            r'if \[\[ "\$profile" == live \]\]; then\n'
            r'(?P<body>(?:[ \t].*\n)+?)fi', customizer
        )
        self.assertIsNotNone(match, "Live-only installer package block is required")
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

    def test_sudoers_grants_only_the_review_staging_helper_in_live_profile(self):
        sudoers = (ROOT / "packaging/live/localzet-installer.sudoers").read_text().strip()
        self.assertEqual(
            sudoers,
            "localzet ALL=(root) NOPASSWD: /usr/lib/localzet/localzet-installer-helper prepare",
        )
        build = (ROOT / "scripts/build-live-rootfs.sh").read_text()
        self.assertIn('if [[ "$profile" == live ]]; then\n    packages+=",sudo"', build)


if __name__ == "__main__":
    unittest.main()

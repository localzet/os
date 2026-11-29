from pathlib import Path
import unittest


ROOT = Path(__file__).resolve().parents[1]


class InstallerTestDependencyTests(unittest.TestCase):
    def test_interactive_installed_smoke_tools_are_test_only(self):
        script = (ROOT / "scripts/build-live-rootfs.sh").read_text(encoding="utf-8")
        marker = 'if [[ "${LOCALZET_INSTALL_TEST:-0}" == 1 || "${LOCALZET_INSTALLER:-0}" == 1 ]]; then'
        self.assertIn(marker, script)
        block = script.split(marker, 1)[1].split("\nfi", 1)[0]
        for package in ("x11-utils", "xdotool", "imagemagick"):
            self.assertIn(package, block)
        self.assertIn("export LOCALZET_INSTALL_TEST LOCALZET_INSTALLER", block)


if __name__ == "__main__":
    unittest.main()

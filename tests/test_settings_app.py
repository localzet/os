from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from localzet.settings.app import _desktop_app_info


class DesktopAppInfoTests(unittest.TestCase):
    def test_missing_optional_desktop_entry_uses_fallback(self):
        class DesktopAppInfo:
            @staticmethod
            def new(_desktop_id):
                raise TypeError("constructor returned NULL")

        self.assertIsNone(_desktop_app_info(DesktopAppInfo, "org.gnome.Ptyxis.desktop"))

    def test_existing_desktop_entry_is_returned(self):
        app = object()

        class DesktopAppInfo:
            @staticmethod
            def new(_desktop_id):
                return app

        self.assertIs(app, _desktop_app_info(DesktopAppInfo, "org.gnome.Nautilus.desktop"))


if __name__ == "__main__":
    unittest.main()

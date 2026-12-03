import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from localzet.settings.app import (
    _extension_info_is_healthy,
    _game_launch_option,
    _appearance_scope_summary,
    _icon_theme_fallback,
    _page_argument,
    _settings_stylesheet_path,
    _window_size,
)


class SettingsCliTests(unittest.TestCase):
    def test_appearance_scope_summary_reports_shell_availability(self):
        self.assertIn("Aurora Purple", _appearance_scope_summary("purple", True))
        self.assertIn("User Themes не требуется", _appearance_scope_summary("purple", True))
        inactive = _appearance_scope_summary("black", False)
        self.assertIn("Aurora Black", inactive)
        self.assertIn("Localzet Shell не активен", inactive)

    def test_appearance_selection_refreshes_scope_summary(self):
        app = (ROOT / "src/localzet/settings/app.py").read_text()
        self.assertIn("self._appearance_status.set_subtitle(", app)

    def test_appearance_page_keeps_restore_controls_above_the_fold(self):
        app = (ROOT / "src/localzet/settings/app.py").read_text()
        self.assertIn("picture.set_size_request(104, 58)", app)
        self.assertIn("Приложения слева; плоская верхняя панель", app)
        self.assertIn("self._refresh_restore_button()", app)
        self.assertNotIn('"Активная раскладка"', app)

    def test_icon_theme_fallback_uses_adwaita_only_when_navigation_icons_are_missing(self):
        class Theme:
            def __init__(self, names):
                self.names = set(names)

            def has_icon(self, name):
                return name in self.names

        names = {
            "go-home-symbolic",
            "preferences-desktop-appearance-symbolic",
            "application-x-addon-symbolic",
            "preferences-system-details-symbolic",
        }
        self.assertIsNone(_icon_theme_fallback(Theme(names), Theme(names)))
        self.assertEqual("Adwaita", _icon_theme_fallback(Theme(()), Theme(names)))
        self.assertIsNone(_icon_theme_fallback(Theme(()), Theme(())))

    def test_default_page_is_home(self):
        self.assertEqual(_page_argument([]), "home")

    def test_each_page_can_be_opened_directly(self):
        for page in ("home", "appearance", "modules", "system"):
            with self.subTest(page=page):
                self.assertEqual(_page_argument(["--page", page]), page)

    def test_unknown_page_or_arguments_are_rejected(self):
        for arguments in (["--page", "unknown"], ["--unexpected"], ["--page"]):
            with self.subTest(arguments=arguments):
                with self.assertRaisesRegex(ValueError, "Использование"):
                    _page_argument(arguments)

    def test_settings_navigation_uses_adwaita_symbolic_fallbacks(self):
        app = (ROOT / "src/localzet/settings/app.py").read_text()
        desktop = (ROOT / "packaging/com.localzet.Settings.desktop").read_text()
        self.assertIn('"preferences-desktop-appearance-symbolic"', app)
        self.assertIn('"preferences-system-details-symbolic"', app)
        self.assertIn("Icon=preferences-desktop-appearance-symbolic", desktop)

    def test_checkout_stylesheet_takes_precedence_over_installed_copy(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            module = root / "repo/src/localzet/settings/app.py"
            module.parent.mkdir(parents=True)
            module.touch()
            checkout_css = root / "repo/apps/localzet-settings/settings.css"
            checkout_css.parent.mkdir(parents=True)
            checkout_css.write_text("/* checkout */", encoding="utf-8")
            installed_css = root / "installed/settings.css"
            installed_css.parent.mkdir(parents=True)
            installed_css.write_text("/* installed */", encoding="utf-8")

            self.assertEqual(
                _settings_stylesheet_path(module, installed_css), checkout_css,
            )

    def test_installed_stylesheet_is_used_outside_a_checkout(self):
        with tempfile.TemporaryDirectory() as temporary:
            module = Path(temporary) / "lib/python/localzet/settings/app.py"
            module.parent.mkdir(parents=True)
            module.touch()
            installed_css = Path(temporary) / "share/localzet/settings.css"
            installed_css.parent.mkdir(parents=True)
            installed_css.touch()

            self.assertEqual(
                _settings_stylesheet_path(module, installed_css), installed_css,
            )

    def test_shell_status_requires_a_healthy_enabled_localzet_extension(self):
        self.assertTrue(_extension_info_is_healthy({"enabled": True, "error": ""}))
        self.assertFalse(_extension_info_is_healthy({}))
        self.assertFalse(_extension_info_is_healthy({"enabled": False, "error": ""}))
        self.assertFalse(_extension_info_is_healthy({"enabled": True, "error": "failed"}))

    def test_settings_window_size_respects_monitor_scale_and_small_displays(self):
        self.assertEqual(_window_size(1920, 1080), (930, 856))
        self.assertEqual(_window_size(2560, 1600, 2), (930, 576))
        self.assertEqual(_window_size(1366, 768), (930, 544))
        self.assertEqual(_window_size(800, 600), (720, 376))
        self.assertEqual(_window_size(1536, 1024), (930, 800))
        self.assertEqual(_window_size(1280, 720, 2), (640, 136))

        for screen_height, scale in ((1024, 1), (720, 2)):
            with self.subTest(screen_height=screen_height, scale=scale):
                logical_height = screen_height // scale
                height = _window_size(1536, screen_height, scale)[1]
                top_panel = 32
                dock_clearance = 96
                top = top_panel + (logical_height - top_panel - height) // 2
                self.assertLessEqual(top + height, logical_height - dock_clearance)

    def test_game_launch_option_uses_gamemode_only_when_installed(self):
        self.assertEqual(
            _game_launch_option(False),
            "localzet-game-run --profile performance -- %command%",
        )
        self.assertEqual(
            _game_launch_option(True),
            "localzet-game-run --profile performance -- gamemoderun %command%",
        )

    def test_nvidia_diagnostic_uses_async_subprocess_with_a_hard_timeout(self):
        app = (ROOT / "src/localzet/settings/app.py").read_text()
        self.assertIn("communicate_utf8_async", app)
        self.assertIn("GLib.timeout_add(2000, timed_out)", app)
        self.assertIn("process.force_exit()", app)
        self.assertIn("communicate_utf8_finish(result)", app)


if __name__ == "__main__":
    unittest.main()

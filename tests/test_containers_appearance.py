import unittest
from pathlib import Path

from localzet.appearance import MIDNIGHT_CSS
from localzet.containers_app import CONTAINERS_DARK_CSS, CONTAINERS_LAYOUT_CSS

ROOT = Path(__file__).resolve().parents[1]
APP_SOURCE = (ROOT / "src/localzet/containers_app.py").read_text(encoding="utf-8")
GTK_SMOKE = (ROOT / "scripts/ci/containers-gtk-smoke.sh").read_text(encoding="utf-8")


class ContainersAppearanceTests(unittest.TestCase):
    def test_dark_rules_use_shared_aurora_named_colors(self):
        for token in (
            b"@localzet_surface",
            b"@localzet_surface_elevated",
            b"@localzet_selection",
            b"@localzet_orange",
            b"@window_bg_color",
            b"@window_fg_color",
        ):
            with self.subTest(token=token):
                self.assertIn(token, CONTAINERS_DARK_CSS)
        for obsolete in (b"#202124", b"#292a2e", b"#343539", b"#2f3034",
                         b"#39495e", b"#45464b", b"#2874c8"):
            with self.subTest(obsolete=obsolete):
                self.assertNotIn(obsolete, CONTAINERS_DARK_CSS)

    def test_layout_rules_do_not_override_theme_colors(self):
        self.assertNotIn(b"background-color:", CONTAINERS_LAYOUT_CSS)
        self.assertNotIn(b"color:", CONTAINERS_LAYOUT_CSS)
        self.assertIn("apply_midnight(self.window, extra_css=CONTAINERS_DARK_CSS)", APP_SOURCE)
        self.assertIn('self.engine_button.add_css_class("suggested-action")', APP_SOURCE)

    def test_shared_provider_defines_tokens_before_app_rules(self):
        combined = MIDNIGHT_CSS + CONTAINERS_DARK_CSS
        self.assertIn(b"@define-color localzet_surface #28183F;", MIDNIGHT_CSS)
        self.assertLess(
            combined.index(b"@define-color localzet_surface"),
            combined.index(b"@localzet_surface"),
        )

    def test_visual_smoke_checks_dark_light_and_high_contrast(self):
        for marker in (
            "PASS: installed Aurora GTK palette and orange primary action",
            "PASS: native light appearance fallback",
            "PASS: high-contrast appearance fallback",
            "window-high-contrast.png",
        ):
            with self.subTest(marker=marker):
                self.assertIn(marker, GTK_SMOKE)


if __name__ == "__main__":
    unittest.main()

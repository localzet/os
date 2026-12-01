import json
from pathlib import Path
import re
import unittest
import xml.etree.ElementTree as ET

ROOT = Path(__file__).resolve().parents[1]


def _stylesheet_rules(stylesheet):
    rules = {}
    for selector_group, declarations in re.findall(
        r'([^{}]+)\{([^{}]*)\}', stylesheet
    ):
        for selector in selector_group.split(','):
            rules[selector.strip()] = declarations
    return rules


class AssetsTests(unittest.TestCase):
    def test_gnome_metadata(self):
        folder = ROOT / 'extensions' / 'localzet-shell@localzet.com'
        metadata = json.loads((folder / 'metadata.json').read_text())
        self.assertEqual(metadata['uuid'], folder.name)
        self.assertIn('50', metadata['shell-version'])
        self.assertTrue((folder / 'extension.js').is_file())

    def test_design_tokens(self):
        data = json.loads((ROOT / 'assets/design-tokens.json').read_text())
        self.assertIn('accent', data['colors'])
        self.assertEqual(set(data['themes']), {'blue', 'purple', 'black'})
        self.assertEqual(data['themes']['blue']['accent'], '#5799f5')
        self.assertEqual(data['themes']['purple']['accent'], '#bb84e8')
        self.assertEqual(data['themes']['black']['accent'], '#b476ed')

    def test_wallpaper_is_svg(self):
        root = ET.parse(ROOT / 'assets/wallpapers/aurora.svg').getroot()
        self.assertEqual(root.tag, '{http://www.w3.org/2000/svg}svg')

    def test_approved_wallpaper_variants_are_webp(self):
        for theme in ('blue', 'purple', 'black'):
            content = (ROOT / f'assets/wallpapers/aurora-{theme}.webp').read_bytes()
            with self.subTest(theme=theme):
                self.assertEqual(content[:4], b'RIFF')
                self.assertEqual(content[8:12], b'WEBP')

    def test_shell_settings_schema_declares_themes_and_dock_pins(self):
        schema = ET.parse(
            ROOT / 'extensions/localzet-shell@localzet.com/schemas/com.localzet.shell.gschema.xml'
        ).getroot()
        self.assertEqual(schema.find('./schema').get('id'), 'com.localzet.shell')
        keys = {item.get('name') for item in schema.findall('./schema/key')}
        self.assertEqual(keys, {'appearance', 'pinned-apps'})

    def test_shell_appearance_classes_use_styled_widget_and_qemu_capture(self):
        extension = (ROOT / 'extensions/localzet-shell@localzet.com/extension.js').read_text()
        stylesheet = (ROOT / 'extensions/localzet-shell@localzet.com/stylesheet.css').read_text()
        capture = (ROOT / 'scripts/qemu-live-visual.py').read_text()
        self.assertIn('const uiGroup = Main.layoutManager.uiGroup;', extension)
        self.assertIn('uiGroup.add_style_class_name(appearance)', extension)
        self.assertIn('uiGroup.remove_style_class_name(appearance)', extension)
        self.assertNotIn('global.stage.add_style_class_name', extension)
        self.assertIn('QEMU QMP', capture)
        self.assertIn('qmp.execute("screendump"', capture)
        self.assertIn('vnc=unix:', capture)
        self.assertIn('rgba(9, 22, 42, 0.62)', stylesheet)
        self.assertIn('icon-size: 20px', stylesheet)
        self.assertIn('icon-size: 24px', stylesheet)
        self.assertIn(
            '.window-list-workspace-indicator .workspace.active', stylesheet,
        )
        self.assertIn('localzet-quick-settings-blur', extension)
        self.assertIn(
            "add_style_class_name('localzet-quick-settings')", extension,
        )
        self.assertIn(
            "remove_style_class_name('localzet-quick-settings')", extension,
        )
        for theme, surface, edge in (
            ('blue', 'rgba(9, 22, 42, 0.79)', 'rgba(143, 176, 236, 0.43)'),
            ('purple', 'rgba(32, 17, 46, 0.80)', 'rgba(195, 145, 223, 0.44)'),
            ('black', 'rgba(12, 12, 15, 0.87)', 'rgba(139, 135, 151, 0.36)'),
        ):
            selector = f'.localzet-theme-{theme} .localzet-quick-settings'
            with self.subTest(quick_settings_theme=theme):
                self.assertIn(selector, stylesheet)
                style = stylesheet.split(selector, 1)[1].split('}', 1)[0]
                self.assertIn(surface, style)
                self.assertIn(edge, style)
        self.assertIn("'localzet-settings', 'com.localzet.settings'", extension)

    def test_quick_settings_toggles_follow_aurora_palettes(self):
        stylesheet = (ROOT / 'extensions/localzet-shell@localzet.com/stylesheet.css').read_text()
        rules = _stylesheet_rules(stylesheet)

        palettes = {
            'blue': (
                'rgba(16, 35, 61, 0.88)',
                'rgba(87, 153, 245, 0.20)',
                'rgba(87, 153, 245, 0.34)',
                'rgba(87, 153, 245, 0.82)',
                '#5799f5',
                'rgba(87, 153, 245, 0.72)',
            ),
            'purple': (
                'rgba(47, 26, 62, 0.91)',
                'rgba(187, 132, 232, 0.20)',
                'rgba(187, 132, 232, 0.34)',
                'rgba(187, 132, 232, 0.82)',
                '#bb84e8',
                'rgba(187, 132, 232, 0.72)',
            ),
            'black': (
                'rgba(19, 19, 24, 0.94)',
                'rgba(180, 118, 237, 0.17)',
                'rgba(180, 118, 237, 0.30)',
                'rgba(180, 118, 237, 0.82)',
                '#b476ed',
                'rgba(180, 118, 237, 0.72)',
            ),
        }
        for theme, palette in palettes.items():
            surface, hover, checked, focus_ring, accent, separator_color = palette
            root = f'.localzet-theme-{theme} .quick-settings'
            normal_toggle = f'{root} .quick-toggle'
            menu_toggle = f'{root} .quick-toggle-has-menu .quick-toggle-menu-button'
            checked_toggle = f'{normal_toggle}:checked'
            checked_menu_toggle = f'{menu_toggle}:checked'
            composite_toggle = f'{root} .quick-toggle-has-menu'
            with self.subTest(quick_settings_theme=theme):
                for selector in (normal_toggle, menu_toggle):
                    self.assertIn(selector, rules)
                    self.assertIn(surface, rules[selector])
                    self.assertIn('border-radius: 12px', rules[selector])
                self.assertIn(composite_toggle, rules)
                self.assertIn('border-radius: 12px', rules[composite_toggle])
                for direction, primary, menu_button in (
                    ('ltr', '12px 0 0 12px', '0 12px 12px 0'),
                    ('rtl', '0 12px 12px 0', '12px 0 0 12px'),
                ):
                    primary_selector = (
                        f'{composite_toggle} .quick-toggle:{direction}'
                    )
                    menu_selector = (
                        f'{composite_toggle} .quick-toggle-menu-button:{direction}'
                    )
                    self.assertIn(f'border-radius: {primary}', rules[primary_selector])
                    self.assertIn(f'border-radius: {menu_button}', rules[menu_selector])
                for state in ('hover', 'focus'):
                    state_selectors = (
                        f'{normal_toggle}:{state}',
                        f'{menu_toggle}:{state}',
                    )
                    for selector in state_selectors:
                        self.assertIn(selector, rules)
                        self.assertIn(hover, rules[selector])
                for selector in (
                    f'{normal_toggle}:focus',
                    f'{menu_toggle}:focus',
                ):
                    self.assertIn(
                        f'box-shadow: inset 0 0 0 2px {focus_ring} !important',
                        rules[selector],
                    )
                for selector in (checked_toggle, checked_menu_toggle):
                    self.assertIn(selector, rules)
                    self.assertIn(checked, rules[selector])
                self.assertGreater(
                    stylesheet.index(checked_toggle),
                    stylesheet.index(f'{normal_toggle}:focus'),
                )
                slider = f'{root} .quick-slider .slider'
                slider_focus = f'{root} .quick-slider .slider-bin:focus'
                self.assertIn(slider, rules)
                self.assertIn(f'-barlevel-active-background-color: {accent}', rules[slider])
                self.assertIn(slider_focus, rules)
                self.assertIn(
                    f'box-shadow: inset 0 0 0 2px {focus_ring} !important',
                    rules[slider_focus],
                )
                separator = (
                    f'{root} .quick-toggle-has-menu:checked '
                    '.quick-toggle-separator'
                )
                self.assertIn(separator, rules)
                self.assertIn(separator_color, rules[separator])

    def test_quick_settings_submenus_follow_aurora_palettes(self):
        stylesheet = (ROOT / 'extensions/localzet-shell@localzet.com/stylesheet.css').read_text()
        rules = _stylesheet_rules(stylesheet)
        palettes = {
            'blue': (
                'rgba(16, 35, 61, 0.96)',
                'rgba(143, 176, 236, 0.43)',
                'rgba(87, 153, 245, 0.20)',
                'rgba(239, 246, 255, 0.55)',
                'rgba(87, 153, 245, 0.82)',
            ),
            'purple': (
                'rgba(47, 26, 62, 0.96)',
                'rgba(195, 145, 223, 0.44)',
                'rgba(187, 132, 232, 0.20)',
                'rgba(248, 240, 255, 0.55)',
                'rgba(187, 132, 232, 0.82)',
            ),
            'black': (
                'rgba(19, 19, 24, 0.97)',
                'rgba(139, 135, 151, 0.36)',
                'rgba(180, 118, 237, 0.17)',
                'rgba(244, 244, 246, 0.55)',
                'rgba(180, 118, 237, 0.82)',
            ),
        }
        for theme, palette in palettes.items():
            surface, border, hover, insensitive, focus_ring = palette
            menu = f'.localzet-theme-{theme} .quick-toggle-menu'
            with self.subTest(quick_settings_menu_theme=theme):
                self.assertIn(menu, rules)
                self.assertIn(surface, rules[menu])
                self.assertIn(border, rules[menu])
                self.assertIn('border-radius: 14px', rules[menu])
                disabled_menu = f'{menu}:insensitive'
                self.assertIn(disabled_menu, rules)
                self.assertIn(insensitive, rules[disabled_menu])
                for state in ('hover', 'focus'):
                    item = f'{menu} .popup-menu-item:{state}'
                    self.assertIn(item, rules)
                    self.assertIn(hover, rules[item])
                item_focus = f'{menu} .popup-menu-item:focus'
                self.assertIn(
                    f'box-shadow: inset 0 0 0 2px {focus_ring} !important',
                    rules[item_focus],
                )

    def test_gtk_glass_themes_are_packaged_for_all_aurora_palettes(self):
        builder = (ROOT / 'scripts/build-desktop-deb.sh').read_text()
        self.assertIn('yaru-theme-gtk', builder)
        self.assertIn('theme/gtk/$gtk_theme/gtk-4.0/gtk.css', builder)
        for theme in ('Blue', 'Purple', 'Black'):
            name = f'Localzet-Aurora-{theme}'
            css = (ROOT / 'theme/gtk' / name / 'gtk-4.0/gtk.css').read_text()
            with self.subTest(theme=theme):
                self.assertIn('@define-color window_bg_color', css)
                self.assertIn('window.background.csd', css)
                self.assertIn('window .navigation-sidebar', css)
                self.assertIn('window .view', css)
                self.assertRegex(
                    css,
                    r'window\.background,\s*window\.background\.csd\s*'
                    r'\{[^}]*background-color:\s*transparent;',
                )
                self.assertIn('border-radius: 14px', css)

    def test_appearance_boxed_lists_follow_each_aurora_surface(self):
        css = (ROOT / 'apps/localzet-settings/settings.css').read_text()
        self.assertIn('background-color: alpha(#0a1120, 0.76)', css)
        self.assertIn('border-radius: 18px', css)
        for theme, surface in (
            ('blue', '#13203a'),
            ('purple', '#2f1a3e'),
            ('black', '#131318'),
        ):
            with self.subTest(theme=theme):
                selector = 'list.boxed-list'
                if theme != 'blue':
                    selector = f'.aurora-{theme} {selector}'
                self.assertIn(selector, css)
                self.assertIn(surface, css)

    def test_appearance_toasts_follow_each_aurora_surface(self):
        css = (ROOT / 'apps/localzet-settings/settings.css').read_text()
        for theme, surface in (
            ('blue', '#13203a'),
            ('purple', '#2f1a3e'),
            ('black', '#131318'),
        ):
            selector = 'window.localzet-settings toast'
            if theme != 'blue':
                selector = f'window.localzet-settings.aurora-{theme} toast'
            with self.subTest(theme=theme):
                self.assertIn(selector, css)
                self.assertIn(f'background-color: alpha({surface}, 0.97)', css)

    def test_live_iso_workflow_captures_screens_on_draft_pull_requests(self):
        workflow = (ROOT / '.github/workflows/live-iso.yml').read_text()
        self.assertIn('Capture real GNOME 50 Wayland scenes', workflow)
        self.assertIn('scripts/qemu-live-visual.py dist/localzet-dev.iso', workflow)
        self.assertNotIn('github.event.pull_request.draft == false', workflow)
        for path in ('extensions/**', 'apps/localzet-settings/**', 'theme/icons/**'):
            with self.subTest(path=path):
                self.assertIn(f"- '{path}'", workflow)

    def test_live_icon_resolution_uses_the_installed_gtk_theme(self):
        check = (ROOT / 'scripts/gnome-icon-resolution-smoke.py').read_text()
        self.assertIn('Gtk.IconTheme.get_for_display(display)', check)
        self.assertIn('resolved.is_relative_to(THEME_ROOT)', check)
        self.assertIn('LOCALZET_ICON_RESULT {status}', check)

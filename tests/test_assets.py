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


def _contrast_ratio(background, foreground):
    def luminance(color):
        channels = [int(color[index:index + 2], 16) / 255 for index in (1, 3, 5)]
        linear = [
            value / 12.92 if value <= 0.04045 else ((value + 0.055) / 1.055) ** 2.4
            for value in channels
        ]
        return sum(weight * channel for weight, channel in zip((0.2126, 0.7152, 0.0722), linear))

    lighter, darker = sorted((luminance(background), luminance(foreground)), reverse=True)
    return (lighter + 0.05) / (darker + 0.05)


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
        self.assertEqual(keys, {'appearance', 'desktop-layout', 'pinned-apps'})
        layout_key = schema.find('./schema/key[@name="desktop-layout"]')
        self.assertEqual(layout_key.findtext('default'), "'localzet'")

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
        self.assertIn('rgba(9, 22, 42, 0.96)', stylesheet)
        self.assertIn('.localzet-panel .system-status-icon {\n    icon-size: 18px;', stylesheet)
        self.assertIn('icon-size: 24px', stylesheet)
        for selector in ('.localzet-launcher', '.localzet-dock'):
            block = stylesheet.split(selector, 1)[1].split('}', 1)[0]
            with self.subTest(surface=selector):
                self.assertIn('border-radius: 12px', block)
        self.assertIn(
            '.window-list-workspace-indicator .workspace.active', stylesheet,
        )
        self.assertIn('localzet-quick-settings-blur', extension)
        self.assertIn('global.workspace_manager.get_active_workspace()', extension)
        self.assertIn('const focusedWindow = global.display.focus_window', extension)
        self.assertIn('focusedWindow !== window', extension)
        self.assertIn('window.minimized', extension)
        self.assertIn(
            "add_style_class_name('localzet-quick-settings')", extension,
        )
        self.assertIn(
            "remove_style_class_name('localzet-quick-settings')", extension,
        )
        for theme, surface, edge in (
            ('blue', 'rgba(9, 22, 42, 0.90)', 'rgba(143, 176, 236, 0.43)'),
            ('purple', 'rgba(32, 17, 46, 0.90)', 'rgba(195, 145, 223, 0.44)'),
            ('black', 'rgba(12, 12, 15, 0.90)', 'rgba(139, 135, 151, 0.36)'),
        ):
            selector = f'.localzet-theme-{theme} .localzet-quick-settings'
            with self.subTest(quick_settings_theme=theme):
                self.assertIn(selector, stylesheet)
                style = stylesheet.split(selector, 1)[1].split('}', 1)[0]
                self.assertIn(surface, style)
                self.assertIn(edge, style)
                self.assertIn('border-radius: 12px', style)
        for theme in ('blue', 'purple', 'black'):
            selector = f'.localzet-theme-{theme} .notification-banner'
            block = stylesheet.split(selector, 1)[1].split('}', 1)[0]
            with self.subTest(notification_theme=theme):
                self.assertIn('border-radius: 12px', block)
        self.assertIn("'localzet-settings', 'com.localzet.settings'", extension)
        self.assertIn(
            "this._addAction('Оформление', 'preferences-system-symbolic'", extension,
        )
        self.assertIn("['localzet-settings', '--page', 'appearance']", extension)

    def test_dock_layout_presets_rebuild_and_release_settings_signals(self):
        dock = (ROOT / 'extensions/localzet-shell@localzet.com/dock.js').read_text()
        extension = (ROOT / 'extensions/localzet-shell@localzet.com/extension.js').read_text()
        stylesheet = (ROOT / 'extensions/localzet-shell@localzet.com/stylesheet.css').read_text()
        settings_stylesheet = (ROOT / 'apps/localzet-settings/settings.css').read_text()
        settings_app = (ROOT / 'src/localzet/settings/app.py').read_text()
        self.assertIn("changed::desktop-layout", dock)
        self.assertIn("changed::pinned-apps", dock)
        self.assertIn("app-state-changed", dock)
        self.assertIn("windows-changed", dock)
        self.assertIn("this._appSystem.get_running()", dock)
        self.assertIn("() => this._activateApp(app)", dock)
        self.assertIn("this._layout === 'windows'", dock)
        self.assertIn("left.get_stable_sequence()", dock)
        self.assertIn("right.get_stable_sequence()", dock)
        self.assertIn("focusedIndex >= 0 && windows.length > 1", dock)
        self.assertIn(".activate(global.get_current_time())", dock)
        self.assertIn("app.activate()", dock)
        self.assertIn("const slotWidth = layout === 'macos' ? 60 : 52", dock)
        self.assertIn("const hasOverflow = apps.length > appSlots", dock)
        self.assertIn("applicationCount(hiddenCount)", dock)
        self.assertIn("Ещё ${applicationCount(hiddenCount)}, открыть обзор GNOME", dock)
        self.assertIn("localzet-dock-overflow-label", dock)
        self.assertIn(".localzet-dock-overflow-label", stylesheet)
        self.assertIn("this._appSystem.disconnect(this._appSystemStateChanged)", dock)
        self.assertIn("app.disconnect(signal)", dock)
        self.assertIn("'monitors-changed', () => this._rebuild()", dock)
        self.assertIn("this._settings.disconnect(this._layoutChanged)", dock)
        self.assertIn("this._settings.disconnect(this._pinnedAppsChanged)", dock)
        self.assertIn("localzet-dock-${layout}", dock)
        self.assertIn("localzet: {height: 64, bottom: 24}", dock)
        self.assertIn("windows: {height: 60, bottom: 12}", dock)
        self.assertIn("macos: {height: 78, bottom: 10}", dock)
        self.assertIn(".localzet-dock-windows", stylesheet)
        self.assertIn(".localzet-dock-macos", stylesheet)
        self.assertIn("changed::desktop-layout", extension)
        self.assertIn("this._applyDesktopLayout()", extension)
        self.assertIn("Main.panel.add_style_class_name(`localzet-layout-${layout}`)", extension)
        self.assertIn("Main.panel.remove_style_class_name(layout)", extension)
        self.assertIn("this._settings.disconnect(this._desktopLayoutChanged)", extension)
        self.assertIn("#panel.localzet-panel.localzet-layout-windows", stylesheet)
        self.assertIn("#panel.localzet-panel.localzet-layout-macos", stylesheet)
        self.assertIn("box-shadow: 0 12px 32px", stylesheet)
        self.assertIn("Windows-подобная панель задач", settings_app)
        self.assertIn("macOS-подобный Dock", settings_app)
        self.assertIn('title="Стиль рабочего стола"', settings_app)
        self.assertIn("Dock и панель меняются; окна и функции GNOME сохраняются.", settings_app)
        self.assertIn("Gdk.Texture.new_from_filename(str(wallpaper))", settings_app)
        self.assertIn("Gtk.ContentFit.COVER", settings_app)
        self.assertIn("_desktop_app_info(GioUnix.DesktopAppInfo, desktop_id)", settings_app)
        self.assertIn('dock.add_css_class(f"localzet-layout-preview-dock-{layout}")', settings_app)
        self.assertIn("preview.set_paintable(paintable)", settings_app)
        self.assertIn("self._refresh_layout_previews(theme)", settings_app)
        self.assertIn(".localzet-layout-preview-frame", settings_stylesheet)
        restore_handler = settings_app.split("def _restore_appearance(self):", 1)[1].split(
            "\n        def ", 1,
        )[0]
        self.assertIn("self._refresh_layout_selection()", restore_handler)
        self.assertIn("self._refresh_layout_previews(current_appearance())", restore_handler)

    def test_quick_settings_toggles_follow_aurora_palettes(self):
        stylesheet = (ROOT / 'extensions/localzet-shell@localzet.com/stylesheet.css').read_text()
        rules = _stylesheet_rules(stylesheet)

        palettes = {
            'blue': (
                'rgba(16, 35, 61, 0.96)',
                'rgba(87, 153, 245, 0.20)',
                '#24436f',
                'rgba(87, 153, 245, 0.82)',
                '#5799f5',
                'rgba(87, 153, 245, 0.72)',
            ),
            'purple': (
                'rgba(47, 26, 62, 0.96)',
                'rgba(187, 132, 232, 0.20)',
                '#55386d',
                'rgba(187, 132, 232, 0.82)',
                '#bb84e8',
                'rgba(187, 132, 232, 0.72)',
            ),
            'black': (
                'rgba(19, 19, 24, 0.96)',
                'rgba(180, 118, 237, 0.17)',
                '#3e2c52',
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
                    self.assertNotIn('rgba(', rules[selector])
                    self.assertGreaterEqual(_contrast_ratio(checked, '#ffffff'), 4.5)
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
                'rgba(19, 19, 24, 0.96)',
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
                self.assertIn('border-radius: 12px', rules[menu])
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
        live_builder = (ROOT / 'scripts/build-live-rootfs.sh').read_text()
        self.assertIn('yaru-theme-gtk', builder)
        self.assertIn('yaru-theme-icon', builder)
        self.assertIn('yaru-theme-icon', live_builder)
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
                    r'\{[^}]*background-color:\s*@window_bg_color;',
                )
                self.assertIn('border-radius: 12px', css)

    def test_gtk_surface_colors_follow_approved_aurora_tokens(self):
        tokens = json.loads((ROOT / 'assets/design-tokens.json').read_text())

        def compact(value):
            return re.sub(r'\s+', '', value)

        for theme in ('Blue', 'Purple', 'Black'):
            key = theme.lower()
            surface = tokens['themes'][key]['surface']
            surface_alpha = re.search(r',\s*([0-9.]+)\)$', surface)
            css = (ROOT / 'theme/gtk' / f'Localzet-Aurora-{theme}'
                   / 'gtk-4.0/gtk.css').read_text()
            with self.subTest(theme=theme):
                self.assertIsNotNone(surface_alpha)
                self.assertAlmostEqual(float(surface_alpha.group(1)), 0.94)
                glass_alpha = re.search(
                    r',\s*([0-9.]+)\)$', tokens['themes'][key]['glass'],
                )
                self.assertIsNotNone(glass_alpha)
                self.assertAlmostEqual(float(glass_alpha.group(1)), 0.94)
                for name, token in (
                    ('accent_fg_color', tokens['themes'][key]['accentForeground']),
                    ('window_bg_color', tokens['themes'][key]['glass']),
                    ('view_bg_color', tokens['themes'][key]['surface']),
                    ('headerbar_bg_color', tokens['themes'][key]['headerbar']),
                    ('sidebar_bg_color', tokens['themes'][key]['surface']),
                    ('card_bg_color', tokens['themes'][key]['surface']),
                ):
                    match = re.search(
                        rf'@define-color\s+{name}\s+([^;]+);', css,
                    )
                    self.assertIsNotNone(match, name)
                    self.assertEqual(compact(match.group(1)), compact(token))
                self.assertIn(
                    'background-color: @headerbar_bg_color;', css,
                )
                self.assertIn('background-color: @view_bg_color;', css)

    def test_settings_selected_theme_accent_follows_approved_tokens(self):
        tokens = json.loads((ROOT / 'assets/design-tokens.json').read_text())
        css = (ROOT / 'apps/localzet-settings/settings.css').read_text()
        rules = _stylesheet_rules(css)
        selectors = {
            'blue': 'window.localzet-settings button.suggested-action',
            'purple': 'window.localzet-settings.aurora-purple button.suggested-action',
            'black': 'window.localzet-settings.aurora-black button.suggested-action',
        }
        for theme, selector in selectors.items():
            with self.subTest(theme=theme):
                self.assertIn(selector, rules)
                self.assertIn(
                    f"background-color: {tokens['themes'][theme]['accent']};",
                    rules[selector],
                )
                self.assertIn(
                    f"color: {tokens['themes'][theme]['accentForeground']};",
                    rules[selector],
                )
                self.assertGreaterEqual(
                    _contrast_ratio(
                        tokens['themes'][theme]['accent'],
                        tokens['themes'][theme]['accentForeground'],
                    ),
                    4.5,
                )

    def test_gtk_content_windows_do_not_expose_the_wallpaper(self):
        for theme in ('Blue', 'Purple', 'Black'):
            css = (ROOT / 'theme/gtk' / f'Localzet-Aurora-{theme}'
                   / 'gtk-4.0/gtk.css').read_text()
            with self.subTest(theme=theme):
                self.assertNotRegex(
                    css,
                    r'window\.background(?:\.csd)?\s*'
                    r'\{[^}]*background-color:\s*transparent;',
                )

    def test_appearance_boxed_lists_use_balanced_aurora_glass_surfaces(self):
        css = (ROOT / 'apps/localzet-settings/settings.css').read_text()
        app = (ROOT / 'src/localzet/settings/app.py').read_text()
        self.assertNotIn('set_opacity(', app)
        self.assertIn('background-color: alpha(#09162a, 0.94)', css)
        self.assertIn('background-color: alpha(#10233d, 0.94)', css)
        self.assertIn('border-radius: 12px', css)
        self.assertNotIn('border-radius: 18px', css)
        self.assertNotIn('border-radius: 16px', css)
        self.assertNotIn('border-radius: 14px', css)
        for theme, surface in (
            ('blue', 'alpha(#10233d, 0.94)'),
            ('purple', 'alpha(#2f1a3e, 0.94)'),
            ('black', 'alpha(#131318, 0.94)'),
        ):
            with self.subTest(theme=theme):
                selector = 'list.boxed-list'
                if theme != 'blue':
                    selector = f'.aurora-{theme} {selector}'
                self.assertIn(selector, css)
                self.assertIn(surface, css)

    def test_settings_keeps_balanced_glass_surfaces(self):
        app = (ROOT / 'src/localzet/settings/app.py').read_text()
        css = (ROOT / 'apps/localzet-settings/settings.css').read_text()
        self.assertNotIn('set_opacity(', app)
        self.assertIn('background-color: alpha(#09162a, 0.94)', css)
        self.assertIn('background-color: alpha(#10233d, 0.94)', css)
        self.assertIn('Ваше пространство. Ваши правила.', app)

    def test_settings_gtk_smoke_uses_isolated_gio_cleanup(self):
        smoke = (ROOT / 'scripts/ci/settings-gtk-smoke.sh').read_text()
        self.assertIn('export GIO_USE_VFS=local', smoke)
        self.assertIn('wait "$app_pid" 2>/dev/null || true', smoke)

    def test_settings_no_shell_fallback_keeps_opaque_surface_hierarchy(self):
        css = (ROOT / 'apps/localzet-settings/settings.css').read_text()
        rules = _stylesheet_rules(css)
        for theme, root_color, surface_color in (
            ('blue', '#09162a', '#10233d'),
            ('purple', '#20112e', '#2f1a3e'),
            ('black', '#0c0c0f', '#131318'),
        ):
            selector = 'window.localzet-settings.aurora-no-shell-blur'
            if theme != 'blue':
                selector = f'window.localzet-settings.aurora-{theme}.aurora-no-shell-blur'
            with self.subTest(theme=theme):
                self.assertIn(selector, rules)
                self.assertIn(f'background-color: {root_color};', rules[selector])
                self.assertNotEqual(root_color, surface_color)
                for suffix in (' .aurora-surface',):
                    with self.subTest(surface=suffix):
                        self.assertIn(selector + suffix, rules)
                        self.assertIn(
                            f'background-color: {root_color};', rules[selector + suffix],
                        )
                for suffix in (
                    ' headerbar', ' .titlebar', ' .card',
                    ' list.boxed-list', ' toast',
                ):
                    with self.subTest(surface=suffix or 'window'):
                        self.assertIn(selector + suffix, rules)
                        self.assertIn(
                            f'background-color: {surface_color};', rules[selector + suffix],
                        )

    def test_settings_content_surface_tracks_the_selected_aurora_theme(self):
        css = (ROOT / 'apps/localzet-settings/settings.css').read_text()
        app = (ROOT / 'src/localzet/settings/app.py').read_text()
        for theme, color in (
            ('blue', '#09162a'),
            ('purple', '#20112e'),
            ('black', '#0c0c0f'),
        ):
            with self.subTest(theme=theme):
                selector = 'window.localzet-settings'
                if theme != 'blue':
                    selector += f'.aurora-{theme}'
                rule = css.split(selector, 1)[1].split('}', 1)[0]
                self.assertIn(f'background-color: alpha({color}, 0.94)', rule)
        self.assertIn('self._appearance_surfaces = (toolbar, stack)', app)
        self.assertIn('widget.add_css_class(theme_class)', app)

    def test_appearance_toasts_follow_each_aurora_surface(self):
        css = (ROOT / 'apps/localzet-settings/settings.css').read_text()
        for theme, surface in (
            ('blue', 'alpha(#10233d, 0.94)'),
            ('purple', 'alpha(#2f1a3e, 0.94)'),
            ('black', 'alpha(#131318, 0.94)'),
        ):
            selector = 'window.localzet-settings toast'
            if theme != 'blue':
                selector = f'window.localzet-settings.aurora-{theme} toast'
            with self.subTest(theme=theme):
                self.assertIn(selector, css)
                self.assertIn(f'background-color: {surface}', css)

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
        agent = (ROOT / 'scripts/gnome-visual-test-agent.py').read_text()
        self.assertIn('Gtk.IconTheme.get_for_display(display)', check)
        self.assertIn('theme = Gtk.IconTheme.new()', agent)
        self.assertIn('theme.set_search_path(["/usr/share/icons"])', agent)
        self.assertIn('theme.set_theme_name(theme_name)', agent)
        self.assertIn('"failures": failures', agent)
        self.assertIn('json.dumps(result, ensure_ascii=False, sort_keys=True)', agent)
        self.assertIn('resolved.is_relative_to(theme_root)', check)
        self.assertIn('UPSTREAM_PLACES', check)
        self.assertIn('"Localzet-Purple": Path("/usr/share/icons/Yaru-purple")', check)
        self.assertIn('"Localzet-Black": Path("/usr/share/icons/Yaru-purple-dark")', check)
        self.assertIn('"/usr/share/icons/Yaru"', check)
        self.assertIn('"/usr/share/icons/Adwaita"', check)
        self.assertIn('"places": places', agent)
        self.assertIn('UPSTREAM_ICON_ROOTS', agent)
        self.assertIn('uses_expected_upstream', agent)
        self.assertIn('icon_resolution_results[theme]', (ROOT / 'scripts/qemu-live-visual.py').read_text())
        self.assertIn('LOCALZET_ICON_RESULT {status}', check)
        for app_id in (
            'org.gnome.Epiphany.desktop',
            'org.gnome.Calculator.desktop',
            'org.gnome.TextEditor.desktop',
        ):
            with self.subTest(app_id=app_id):
                self.assertIn(app_id, check)

    def test_media_capsule_uses_mpris_capabilities_and_real_guest_state_checks(self):
        capsule = (ROOT / 'extensions/localzet-shell@localzet.com/media-capsule.js').read_text()
        shell = (ROOT / 'extensions/localzet-shell@localzet.com/extension.js').read_text()
        visual = (ROOT / 'scripts/qemu-live-visual.py').read_text()
        test_agent = (ROOT / 'scripts/gnome-visual-test-agent.py').read_text()
        player = (ROOT / 'scripts/gnome-test-mpris.py').read_text()
        self.assertIn("cached(active.proxy, 'CanControl')", capsule)
        self.assertIn('_canCall(method, active = this._activePlayer)', capsule)
        self.assertIn('const canControl = Boolean(cached(active.proxy, \'CanControl\'))', capsule)
        self.assertIn('this._previousButton.reactive = canControl', capsule)
        self.assertIn('this._nextButton.reactive = canControl', capsule)
        self.assertIn("new GLib.Variant('(ss)', [MPRIS_ROOT, 'Identity'])", capsule)
        identity_call = capsule.split('    _readPlayerIdentity(', 1)[1].split(
            '    _removePlayer(', 1,
        )[0]
        self.assertIn('Gio.DBusCallFlags.NO_AUTO_START', identity_call)
        self.assertIn("active?.displayName || 'Медиаплеер'", capsule)
        self.assertIn("controls.get(\"identity\") == \"Localzet Test Player\"", test_agent)
        self.assertIn('controlState()', capsule)
        self.assertIn('islandState()', capsule)
        self.assertIn('mediaCapsule?.controlState()', shell)
        self.assertIn('state.island = mediaCapsule?.islandState() ?? null', shell)
        self.assertIn('<method name="MediaControl">', shell)
        self.assertIn('MediaControl: control =>', shell)
        self.assertIn("button.emit('clicked', null)", capsule)
        self.assertIn('wait_media_control_state", {"state": "enabled"}', visual)
        self.assertIn('wait_media_control_state", {"state": "disabled"}', visual)
        self.assertIn('CanControl', player)
        self.assertIn('--no-control', player)

    def test_media_capsule_uses_the_installed_mpris_application_icon(self):
        capsule = (ROOT / 'extensions/localzet-shell@localzet.com/media-capsule.js').read_text()
        selection = (ROOT / 'extensions/localzet-shell@localzet.com/media-player-selection.mjs').read_text()
        visual_player = (ROOT / 'scripts/gnome-test-mpris.py').read_text()
        customize = (ROOT / 'packaging/live/customize-rootfs.sh').read_text()
        desktop_file = (ROOT / 'packaging/live/localzet-test-player.desktop').read_text()
        self.assertIn("new GLib.Variant('(ss)', [MPRIS_ROOT, 'DesktopEntry'])", capsule)
        self.assertIn('Shell.AppSystem.get_default().lookup_app(desktopId)', capsule)
        self.assertIn('app?.create_icon_texture(16)', capsule)
        self.assertIn('playerIconResolved: this._panelIconResolved', capsule)
        self.assertIn('playerDesktopId: this._panelIconDesktopId', capsule)
        self.assertIn("icon_name: 'audio-x-generic-symbolic'", capsule)
        self.assertIn('desktopEntryAppId(active.desktopEntry)', capsule)
        self.assertIn('player.desktopEntry = desktopEntry;', capsule)
        self.assertIn('export function desktopEntryAppId(desktopEntry)', selection)
        self.assertIn('DesktopEntry', visual_player)
        visual_test_block = customize.split(
            'if [[ "${LOCALZET_LIVE_VISUAL_TEST:-0}" == 1 ]]; then', 1,
        )[1].split('\nfi', 1)[0]
        self.assertIn('localzet-test-player.desktop', visual_test_block)
        self.assertIn('Icon=audio-x-generic-symbolic', desktop_file)
        icon_check = (ROOT / 'scripts/gnome-icon-resolution-smoke.py').read_text()
        self.assertIn('"media": ("audio-x-generic-symbolic",)', icon_check)

    def test_media_capsule_keeps_titleless_playback_visible_with_a_clear_fallback(self):
        capsule = (ROOT / 'extensions/localzet-shell@localzet.com/media-capsule.js').read_text()
        selection = (ROOT / 'extensions/localzet-shell@localzet.com/media-player-selection.mjs').read_text()
        self.assertIn(
            "player.title || player.artist || player.displayName || 'Воспроизведение'",
            selection,
        )
        self.assertIn('const display = mediaDisplayState(active);', capsule)
        self.assertIn('const title = display.title;', capsule)
        self.assertIn('this._artistItem.visible = display.showArtist;', capsule)
        candidates = capsule.split('.filter(player => {', 1)[1].split('\n            })', 1)[0]
        self.assertIn("status === 'Playing' || status === 'Paused'", candidates)
        self.assertNotIn('Boolean(player.title)', candidates)

    def test_media_capsule_allows_selecting_between_active_players(self):
        capsule = (ROOT / 'extensions/localzet-shell@localzet.com/media-capsule.js').read_text()
        selection = (ROOT / 'extensions/localzet-shell@localzet.com/media-player-selection.mjs').read_text()
        self.assertIn('new PopupMenu.PopupSubMenuMenuItem(\'\', false)', capsule)
        self.assertIn('this._preferredPlayerName = null;', capsule)
        self.assertIn('this._sourceItem.visible = candidates.length > 1;', capsule)
        self.assertIn('selectActivePlayer(candidates, this._preferredPlayerName)', capsule)
        self.assertIn('this._sourceItem.menu.addAction(entry.label, () => {', capsule)
        self.assertIn('this._preferredPlayerName = entry.name;', capsule)
        self.assertIn('sourceMenuEntries(candidates, active.name)', capsule)
        self.assertIn('mediaDisplayState(active)', capsule)
        self.assertIn("'g-properties-changed', () => this._refresh()", capsule)
        self.assertIn('this._titleItem.label.text = title;', capsule)
        self.assertIn('this._artistItem.visible = display.showArtist;', capsule)
        self.assertIn('this._sourceItem.menu.removeAll();', capsule)
        self.assertIn('export function selectActivePlayer(candidates, preferredName)', selection)
        self.assertIn('export function sourceMenuEntries(candidates, activeName)', selection)
        self.assertIn('export function mediaDisplayState(player)', selection)

    def test_media_capsule_is_a_centered_fullscreen_aware_shell_island(self):
        capsule = (ROOT / 'extensions/localzet-shell@localzet.com/media-capsule.js').read_text()
        stylesheet = (ROOT / 'extensions/localzet-shell@localzet.com/stylesheet.css').read_text()
        self.assertIn('Main.layoutManager.addChrome(this._button, {', capsule)
        self.assertNotIn('Main.panel.addToStatusArea', capsule)
        self.assertIn('trackFullscreen: true', capsule)
        self.assertIn("'monitors-changed', () => this._place()", capsule)
        self.assertIn('Boolean(active) && !this._inOverview', capsule)
        self.assertIn("this._inOverview = Main.overview.visible", capsule)
        self.assertIn('monitor.x + Math.round((monitor.width - width) / 2)', capsule)
        self.assertIn('monitor.y + Main.panel.height + 8', capsule)
        self.assertIn('Main.layoutManager.removeChrome(this._button)', capsule)
        self.assertIn("'localzet-media-island-blur'", capsule)
        self.assertIn('.localzet-theme-purple .localzet-media-capsule', stylesheet)
        self.assertIn('.localzet-theme-black .localzet-media-capsule', stylesheet)
        self.assertIn('background-color: rgba(16, 35, 61, 0.94)', stylesheet)

    def test_media_controls_keep_a_matte_glass_surface_in_every_palette(self):
        stylesheet = (ROOT / 'extensions/localzet-shell@localzet.com/stylesheet.css').read_text()
        rules = _stylesheet_rules(stylesheet)
        surfaces = {
            '.localzet-media-control': 'rgba(30, 49, 84, 0.92)',
            '.localzet-theme-purple .localzet-media-control': 'rgba(69, 39, 88, 0.92)',
            '.localzet-theme-black .localzet-media-control': 'rgba(32, 30, 38, 0.92)',
        }
        hover_surfaces = {
            '.localzet-media-control:hover': '#2e4e81',
            '.localzet-theme-purple .localzet-media-control:hover': '#664180',
            '.localzet-theme-black .localzet-media-control:hover': '#453458',
        }
        for selector, color in surfaces.items():
            with self.subTest(selector=selector):
                self.assertIn(selector, rules)
                self.assertIn(f'background-color: {color};', rules[selector])
                alpha = float(color.rsplit(' ', maxsplit=1)[1].rstrip(')'))
                self.assertGreaterEqual(alpha, 0.9)
        for selector, color in hover_surfaces.items():
            with self.subTest(hover_selector=selector):
                self.assertIn(selector, rules)
                self.assertIn(f'background-color: {color};', rules[selector])
                self.assertNotIn('rgba(', rules[selector])
                self.assertGreaterEqual(_contrast_ratio(color, '#eff6ff'), 4.5)

    def test_window_blur_is_inserted_under_the_native_surface_and_released(self):
        shell = (ROOT / 'extensions/localzet-shell@localzet.com/extension.js').read_text()
        stylesheet = (ROOT / 'extensions/localzet-shell@localzet.com/stylesheet.css').read_text()
        self.assertIn("actor.insert_child_at_index(blurActor, 0)", shell)
        self.assertIn("blurActor = new St.Widget({", shell)
        self.assertIn("actor.get_texture()", shell)
        self.assertIn("surface.get_position()", shell)
        self.assertIn("surface.get_size()", shell)
        self.assertIn("surface.set_opacity(Math.round(", shell)
        self.assertIn("child.set_opacity(opacity)", shell)
        self.assertIn('window.get_frame_rect()', shell)
        self.assertIn('window.get_buffer_rect()', shell)
        self.assertIn('blurActor.set_position(bounds.x, bounds.y)', shell)
        self.assertIn("actor.connect('notify::width', resize)", shell)
        self.assertIn("actor.connect('notify::height', resize)", shell)
        self.assertIn("actor.connect('child-added'", shell)
        self.assertIn('actor.connect(\'first-frame\'', shell)
        self.assertIn('setGlassSurfaceOpacity(actor, originalOpacities)', shell)
        self.assertIn('restoreGlassSurfaceOpacity(glass.originalOpacities)', shell)
        self.assertIn('const GLASS_WINDOW_ALPHA = 0.94', shell)
        self.assertIn('<method name="GlassWindowState">', shell)
        self.assertIn('GlassWindowState: app => glassWindowState(', shell)
        self.assertIn('background_mode: Shell.BlurMode?.BACKGROUND ?? null', shell)
        self.assertIn("'localzet-settings', 'com.localzet.settings'", shell)
        self.assertNotIn('const dimSurface', shell)
        self.assertIn("const childAdded = actor.connect('child-added'", shell)
        self.assertIn("const firstFrame = actor.connect('first-frame'", shell)
        self.assertIn('glass.blurActor.destroy()', shell)
        self.assertIn('this._detachWindowGlass(actor, glass)', shell)
        self.assertIn('.localzet-window-blur {', stylesheet)
        self.assertIn('blurActor.add_style_class_name(\'localzet-window-fallback\')', shell)
        self.assertIn('fallback: !blurEnabled', shell)
        self.assertIn('this._setWindowFallbackTheme(glass.blurActor, fallbackTheme)', shell)
        for theme, color in (
            ('blue', '#0a1120'),
            ('purple', '#20112e'),
            ('black', '#0c0c0f'),
        ):
            with self.subTest(fallback_theme=theme):
                self.assertIn(f'.localzet-window-fallback-{theme} {{', stylesheet)
                self.assertIn(f'background-color: {color};', stylesheet)

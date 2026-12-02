import json
import re
import importlib.util
import tempfile
from pathlib import Path
import unittest
import xml.etree.ElementTree as ET

ROOT = Path(__file__).resolve().parents[1]


class AssetsTests(unittest.TestCase):
    def test_gnome_metadata(self):
        folder = ROOT / 'extensions' / 'localzet-shell@localzet.com'
        metadata = json.loads((folder / 'metadata.json').read_text())
        self.assertEqual(metadata['uuid'], folder.name)
        self.assertIn('50', metadata['shell-version'])
        self.assertTrue((folder / 'extension.js').is_file())

    def test_design_tokens(self):
        data = json.loads((ROOT / 'assets/design-tokens.json').read_text())
        self.assertEqual(data['colors']['accent'], '#FF7E00')
        self.assertEqual(data['colors']['primary'], '#9B72F2')
        self.assertEqual(data['density']['panelHeight'], 32)
        self.assertEqual(data['density']['dockIcon'], 28)
        self.assertEqual(data['density']['dockHeight'], 48)
        self.assertEqual(data['glass']['surfaceOpacity'], 0.62)
        self.assertEqual(data['glass']['dockOpacity'], 0.68)
        self.assertEqual(data['glass']['panelOpacity'], 0.70)
        self.assertEqual(data['glass']['opticalGate']['lowPassRetentionMin'], 0.20)
        self.assertEqual(data['glass']['opticalGate']['broadFieldRetentionMin'], 0.18)
        dock = (ROOT / 'extensions/localzet-shell@localzet.com/dock.js').read_text()
        self.assertIn(f"app.create_icon_texture({data['density']['dockIcon']})", dock)
        self.assertIn(f"const height = {data['density']['dockHeight']};", dock)
        self.assertEqual(data['colors']['surface'], '#28183F')
        css = (ROOT / 'extensions/localzet-shell@localzet.com/stylesheet.css').read_text()
        self.assertIn("rgba(40, 24, 63, .62)", css)
        self.assertIn("rgba(40, 24, 63, .68)", css)
        self.assertIn("rgba(40, 24, 63, 0.70)", css)
        self.assertIn(data['colors']['accent'], css)
        for name in ('panel', 'surface', 'card', 'text', 'textSecondary'):
            self.assertIn(data['shellSurfaces'][name], css)
        self.assertEqual(data['shellSurfaces']['surface'], data['glass']['opaqueFallback'])
        self.assertLessEqual(data['radii']['lg'], 14)
        rootfs = (ROOT / "packaging/live/customize-rootfs.sh").read_text()
        self.assertIn("color-scheme='prefer-dark'", rootfs)
        self.assertIn("accent-color='purple'", rootfs)
        self.assertNotIn("accent-color='blue'", rootfs)

    def test_native_aurora_professional_palette(self):
        from localzet.appearance import MIDNIGHT_CSS
        data = json.loads((ROOT / 'assets/design-tokens.json').read_text())
        for key in ('background', 'header', 'card', 'text', 'textSecondary', 'focus', 'primaryAction'):
            self.assertIn(data['nativeApplications'][key].encode(), MIDNIGHT_CSS)
        self.assertIn(data['colors']['primary'].encode(), MIDNIGHT_CSS)
        self.assertIn(data['colors']['accent'].encode(), MIDNIGHT_CSS)
        plymouth = (ROOT / 'packaging/live/aurora.plymouth').read_text().lower()
        for key in ('background', 'surface', 'accent'):
            self.assertIn('0x' + data['colors'][key][1:].lower(), plymouth)

        from localzet.appearance import PALETTE, palette_css
        expected = {
            "background": data["nativeApplications"]["background"],
            "surface": data["nativeFiles"]["sidebar"],
            "surface_elevated": data["nativeApplications"]["card"],
            "header": data["nativeApplications"]["header"],
            "primary": data["colors"]["primary"],
            "accent": data["colors"]["accent"],
            "selection": data["nativeApplications"]["selection"],
            "text": data["nativeApplications"]["text"],
            "text_secondary": data["nativeApplications"]["textSecondary"],
            "on_accent": data["colors"]["onAccent"],
        }
        for key, value in expected.items():
            self.assertEqual(PALETTE[key], value, key)
        self.assertEqual(
            palette_css(b".sample { background: __SURFACE__; }"),
            b".sample { background: #28183F; }",
        )
        for path in ("src/localzet/network_app.py", "src/localzet/windows_app.py",
                     "src/localzet/containers_app.py"):
            source = (ROOT / path).read_text()
            self.assertIn("palette_css", source, path)
            for legacy in ("#202124", "#292a2e", "#343539", "#2f3034",
                           "#39495e", "#45464b", "#2874c8"):
                self.assertNotIn(legacy, source, (path, legacy))

    def test_native_apps_follow_system_light_and_high_contrast(self):
        appearance = (ROOT / "src/localzet/appearance.py").read_text()
        self.assertNotIn("style.set_color_scheme", appearance)
        self.assertIn('style.connect("notify::dark", refresh)', appearance)
        self.assertIn('style.connect("notify::high-contrast", refresh)', appearance)
        self.assertIn("style.get_dark() and not style.get_high_contrast()", appearance)
        containers = (ROOT / "src/localzet/containers_app.py").read_text()
        self.assertIn('self.engine_button.add_css_class("suggested-action")', containers)
        smoke = (ROOT / "scripts/ci/containers-gtk-smoke.sh").read_text()
        self.assertIn("ADW_DEBUG_COLOR_SCHEME=prefer-dark", smoke)
        self.assertIn("ADW_DEBUG_COLOR_SCHEME=prefer-light", smoke)
        self.assertIn("window-light.png", smoke)
        self.assertIn("p{500,300}", smoke)
        self.assertIn("PASS: installed Aurora GTK palette and orange primary action", smoke)
        self.assertIn("PASS: native light appearance fallback", smoke)
        self.assertIn("PASS: high-contrast appearance fallback", smoke)
        self.assertIn("window-high-contrast.png", smoke)

    def test_installed_control_center_screenshots_use_real_line_markers(self):
        smoke = (ROOT / "scripts/qemu-interactive-install-smoke.py").read_text()
        block = smoke.split("if branded_control_center:", 1)[1].split(
            "if executive_review and office:", 1)[0]
        self.assertIn("printf '%s\\n' \"$pid\"", block)
        self.assertIn("printf 'LOCALZET_CANDIDATE_ABOUT_CAPTURE_READY\\n'", block)
        self.assertIn("printf 'LOCALZET_CANDIDATE_APPEARANCE_CAPTURE_READY\\n'", block)
        self.assertNotIn("printf '%s\\\\n' \"$pid\"", block)
        self.assertNotIn("CAPTURE_READY\\\\n'", block)
        self.assertIn('self.capture("about")', smoke)
        self.assertIn('self.capture("appearance")', smoke)
        self.assertIn("Installed Control Center About page is blank or visually insufficient", smoke)
        self.assertIn("Installed Appearance settings page is blank or visually insufficient", smoke)

    def test_gdm_greeter_wallpaper_uses_a_separate_update_safe_resource(self):
        builder = (ROOT / "scripts/build-gdm-theme.py").read_text()
        package = (ROOT / "scripts/build-desktop-deb.sh").read_text()
        rootfs = (ROOT / "packaging/live/customize-rootfs.sh").read_text()
        smoke = (ROOT / "scripts/qemu-interactive-install-smoke.py").read_text()
        self.assertIn("gdm-theme.gresource", builder)
        self.assertIn("/usr/share/localzet/gdm/gnome-shell-theme.gresource", builder)
        self.assertIn("update-alternatives", builder)
        self.assertIn('"/usr/bin/dpkg-query", "-S"', builder)
        self.assertIn("Upstream copyright:", builder)
        self.assertIn('f"Upstream package: {owner}\\n"', builder)
        self.assertNotIn('f"Upstream package: {owner}\\\\n"', builder)
        self.assertIn("interest-noawait /usr/share/gnome-shell", package)
        self.assertIn("GDM theme resource is generated at install time", package)
        self.assertIn('    triggered)', package)
        self.assertIn("libglib2.0-dev-bin", package)
        self.assertIn("build-gdm-theme.py", package)
        self.assertIn("libglib2.0-dev-bin", (ROOT / "scripts/build-live-rootfs.sh").read_text())
        self.assertIn("build-gdm-theme.py", rootfs)
        self.assertIn("background-size: cover", builder)
        self.assertIn("dpkg-trigger --by-package=localzet-desktop --no-await /usr/share/gnome-shell", rootfs)
        self.assertIn("dpkg --triggers-only --pending", rootfs)
        self.assertIn("Upstream package:", rootfs)
        self.assertIn("Upstream copyright:", rootfs)
        self.assertIn("[com/ubuntu/login-screen]", rootfs)
        self.assertIn("background-picture-uri='file:///usr/share/backgrounds/localzet/executive-dusk.jpg'", rootfs)
        self.assertIn("background-size='cover'", rootfs)
        self.assertIn("assert_gsettings gdm com.ubuntu.login-screen background-picture-uri", rootfs)
        self.assertIn("assert_gsettings gdm com.ubuntu.login-screen background-size", rootfs)
        self.assertIn('if ! dconf_update_output="$(chroot "$root" dconf update 2>&1)"; then', rootfs)
        self.assertIn("FAIL: dconf update failed for the GDM/user system databases", rootfs)
        self.assertIn('[[ ! -s "$root/etc/dconf/db/localzet-gdm" ]]', rootfs)
        self.assertIn("PASS: GDM resource has a Localzet-owned greeter background override", rootfs)
        self.assertIn("ImageFilter.FIND_EDGES", smoke)
        self.assertIn("photographic_regions", smoke)
        self.assertIn("actual installed GDM greeter shows photographic Aurora wallpaper", smoke)
        self.assertIn("at least three unobstructed background regions", smoke)

    def test_app_center_uses_professional_appearance(self):
        source = (ROOT / "src/localzet/app_center.py").read_text()
        self.assertIn("from localzet.appearance import apply_professional", source)
        self.assertIn("self.appearance = apply_professional(self.window)", source)
        self.assertIn(".localzet-midnight .app-sidebar { background-color: #28183F; }", source)
        self.assertNotIn("#292a2e", source)

    def test_single_localzet_application_launcher_lives_in_the_dock(self):
        panel = (ROOT / "extensions/localzet-shell@localzet.com/panel.js").read_text()
        extension = (ROOT / "extensions/localzet-shell@localzet.com/extension.js").read_text()
        dock = (ROOT / "extensions/localzet-shell@localzet.com/dock.js").read_text()
        css = (ROOT / "extensions/localzet-shell@localzet.com/stylesheet.css").read_text()
        self.assertNotIn("PanelMenu.Button", panel)
        self.assertNotIn("_installNavigation", panel)
        self.assertNotIn("localzet-panel-navigation", panel)
        self.assertNotIn("localzet-panel-brand", css)
        self.assertIn("new AuroraLauncher(this._actor)", dock)
        self.assertIn("this._anchor.connect('clicked', () => this._launcher.toggle())", dock)
        self.assertIn("new AuroraPanel()", extension)
        self.assertIn("keep GNOME Activities native", panel)

    def test_shell_glass_default_and_opaque_override(self):
        panel = (ROOT / "extensions/localzet-shell@localzet.com/panel.js").read_text()
        self.assertIn("LOCALZET_DISABLE_GLASS", panel)
        self.assertIn("Shell.BlurEffect", panel)
        self.assertIn("this._glassEnabled = GLib.getenv('LOCALZET_DISABLE_GLASS') !== '1';", panel)
        self.assertIn("high-contrast", panel)
        wallpaper_glass = (ROOT / "extensions/localzet-shell@localzet.com/wallpaper-glass.js").read_text()
        self.assertIn("GLib.getenv('LOCALZET_DISABLE_GLASS') === '1'", wallpaper_glass)
        self.assertIn("backgroundGroup instanceof Meta.BackgroundGroup", wallpaper_glass)
        self.assertIn("global.window_group.insert_child_above(this._backdrop, backgroundGroup)", wallpaper_glass)
        self.assertNotIn("Main.uiGroup.insert_child_above(this._backdrop", wallpaper_glass)
        self.assertIn("mode: Shell.BlurMode.BACKGROUND", wallpaper_glass)

    def test_landscape_default_and_alternate(self):
        registry = ET.parse(ROOT / "assets/wallpapers/localzet-wallpapers.xml").getroot()
        paths = {node.findtext("filename") for node in registry.findall("wallpaper")}
        self.assertEqual(paths, {"/usr/share/backgrounds/budgie/mt_shuksan_by_ezspain.jpg",
                                 "/usr/share/backgrounds/localzet/executive-dusk.jpg",
                                 "/usr/share/backgrounds/localzet/aurora.svg"})
        for path in ("scripts/build-desktop-deb.sh", "scripts/build-live-rootfs.sh",
                     ".github/workflows/gnome-visual-smoke.yml"):
            self.assertIn("budgie-wallpapers-resolute", (ROOT / path).read_text())
        for path in ("packaging/live/customize-rootfs.sh", "scripts/ci/gnome50-visual-smoke.sh"):
            self.assertIn("/usr/share/backgrounds/budgie/mt_shuksan_by_ezspain.jpg", (ROOT / path).read_text())
            self.assertIn("/usr/share/backgrounds/budgie/mont_blanc_from_arpy_lake_by_puffettacicciottella.jpg", (ROOT / path).read_text())
        self.assertIn("CC BY-SA 4.0", (ROOT / "assets/wallpapers/ATTRIBUTION.txt").read_text())
        package_script = (ROOT / "scripts/build-desktop-deb.sh").read_text()
        for value in ("python3-pil", "DEBIAN/postinst", "DEBIAN/postrm", "executive-dusk.jpg"):
            self.assertIn(value, package_script)

    def test_wallpaper_is_svg(self):
        root = ET.parse(ROOT / 'assets/wallpapers/aurora.svg').getroot()
        self.assertEqual(root.tag, '{http://www.w3.org/2000/svg}svg')
        self.assertEqual(root.attrib['viewBox'], '0 0 1920 1080')
        self.assertEqual(root.attrib['width'], '3840')
        self.assertEqual(root.attrib['height'], '2160')

    def test_original_dock_glyphs(self):
        folder = ROOT / "extensions/localzet-shell@localzet.com/icons"
        expected = {"launcher.svg", "browser.svg", "files.svg", "terminal.svg", "settings.svg"}
        self.assertEqual({path.name for path in folder.glob("*.svg")}, expected)
        for path in folder.glob("*.svg"):
            root = ET.parse(path).getroot()
            self.assertEqual(root.tag, "{http://www.w3.org/2000/svg}svg")
            self.assertEqual(root.attrib["viewBox"], "0 0 64 64")
            self.assertTrue(all("href" not in key for node in root.iter() for key in node.attrib))

    def test_aurora_system_icon_theme(self):
        spec = importlib.util.spec_from_file_location("aurora_icons", ROOT / "scripts/build-aurora-icons.py")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        with tempfile.TemporaryDirectory() as directory:
            theme = module.build(directory)
            index = (theme / "index.theme").read_text()
            self.assertIn("Inherits=Adwaita,hicolor", index)
            self.assertNotIn("Papirus", index)
            files = list(theme.glob("scalable/*/*.svg"))
            self.assertGreaterEqual(len(files), 100)
            self.assertGreaterEqual(len(module.GLYPHS), 40)
            self.assertEqual(len({path.stem for path in files}), len(files))
            for path in files:
                root = ET.parse(path).getroot()
                self.assertEqual(root.attrib["viewBox"], "0 0 64 64")
                self.assertTrue(all("href" not in key for node in root.iter() for key in node.attrib))
            for name in ("Settings", "Hardware", "WindowsRuntime", "Containers", "Connect", "Installer", "Network"):
                icon = "com.localzet." + name
                self.assertTrue((theme / "scalable/apps" / (icon + ".svg")).is_file())
            self.assertIn("url(#violet)", (theme / "scalable/places/folder.svg").read_text())
            for name in module.SYMBOLIC:
                icon = ET.parse(theme / "scalable/categories" / (name + ".svg")).getroot()
                self.assertEqual(icon.attrib["width"], "16")
            for name in ("drive-harddisk", "media-flash-usb"):
                self.assertIn("url(#", (theme / "scalable/devices" / (name + ".svg")).read_text())
            self.assertIn("url(#graphite)", (theme / "scalable/apps/org.gnome.Ptyxis.svg").read_text())
            self.assertTrue(any(
                "url(#ember)" in path.read_text()
                for path in files
            ))
            for upstream in ("firefox", "google-chrome", "google-chrome-stable", "microsoft-edge", "microsoft-edge-stable",
                             "steam", "com.valvesoftware.Steam", "netbird", "org.wails.netbird", "nectarlink",
                             "org.telegram.desktop", "telegram-desktop", "com.discordapp.Discord", "discord",
                             "net.lutris.Lutris", "lutris", "com.heroicgameslauncher.hgl", "heroic",
                             "onlyoffice-desktopeditors", "onlyoffice", "code", "com.visualstudio.code",
                             "yandex-music", "YandexMusic", "gimp", "org.gimp.GIMP", "vlc",
                             "qbittorrent", "org.qbittorrent.qBittorrent", "com.localzet.usernet"):
                self.assertFalse((theme / "scalable/apps" / (upstream + ".svg")).exists())
            for kind in ("camera", "calendar", "clock", "mail", "vm", "scanner", "printer",
                         "installer", "help", "optical", "desktop", "office", "torrent", "paint", "chat", "games"):
                self.assertIn(kind, module.MATERIAL)
            self.assertNotEqual(module.render("chat", "apps", "com.localzet.AIWorkspace"),
                                module.render("code", "apps", "gvim"))
            with self.assertRaises(FileExistsError):
                module.build(directory)

    def test_visual_smoke_preloads_favorites_and_icon_theme(self):
        script = (ROOT / "scripts/ci/gnome50-visual-smoke.sh").read_text()
        shell_start = script.index("LOCALZET_EXPERIMENTAL_GLASS=1 gnome-shell")
        self.assertLess(script.index("gsettings set org.gnome.desktop.interface icon-theme Aurora"), shell_start)
        self.assertLess(script.index("gsettings set org.gnome.shell favorite-apps"), shell_start)
        self.assertIn("gsettings set org.gnome.desktop.interface accent-color purple", script)
        favorite_line = next(line for line in script.splitlines()
                             if "gsettings set org.gnome.shell favorite-apps" in line)
        favorites = re.findall(r"'([^']+\.desktop)'", favorite_line)
        self.assertEqual(len(favorites), 5)
        spec = importlib.util.spec_from_file_location("aurora_icons", ROOT / "scripts/build-aurora-icons.py")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        aliases = {name for names in module.GROUPS["apps"].values() for name in names.split()}
        for app_id in favorites:
            self.assertIn(app_id.removesuffix(".desktop"), aliases)
        self.assertIn('grep -F "firstIcon.icon is null"', script)

    def test_grub_branding(self):
        theme = (ROOT / "packaging/grub/theme.txt").read_text()
        self.assertIn('desktop-image: "background.png"', theme)
        self.assertIn('file = "logo.png"', theme)
        self.assertIn('selected_item_color = "#FF7E00"', theme)
        cfg = (ROOT / "packaging/live/grub.cfg").read_text()
        self.assertIn("if terminal_output gfxterm; then", cfg)
        self.assertEqual(cfg.count("menuentry "), 3)
        self.assertIn("diagnostics / recovery", cfg)
        self.assertIn("set default=0", cfg)
        self.assertIn("set timeout=5", cfg)
        svg = ET.parse(ROOT / "assets/brand/grub-background.svg").getroot()
        self.assertEqual(svg.attrib["viewBox"], "0 0 1024 768")

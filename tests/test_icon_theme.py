from configparser import ConfigParser
from pathlib import Path
import subprocess
import tempfile
import unittest
import xml.etree.ElementTree as ET

ROOT = Path(__file__).resolve().parents[1]
THEME = ROOT / "theme/icons/Localzet"
NAMESPACE = "{http://www.w3.org/2000/svg}"
EXPECTED_CONTEXTS = {
    "scalable/apps": "Applications",
}


class IconThemeTests(unittest.TestCase):
    def test_index_declares_scalable_fallback_contexts(self):
        config = ConfigParser()
        config.read(THEME / "index.theme", encoding="utf-8")
        declared = set(config["Icon Theme"]["Directories"].split(","))
        self.assertEqual(declared, set(EXPECTED_CONTEXTS))
        self.assertEqual(
            config["Icon Theme"]["Inherits"],
            "Yaru-blue,Yaru,Adwaita,hicolor",
        )
        for directory, context in EXPECTED_CONTEXTS.items():
            with self.subTest(directory=directory):
                section = config[directory]
                self.assertEqual(section["Type"], "Scalable")
                self.assertEqual(section["Context"], context)
                self.assertEqual(section["MinSize"], "16")
                self.assertEqual(section["MaxSize"], "256")
                self.assertTrue((THEME / directory).is_dir())

    def test_svg_artwork_is_nonempty_and_local(self):
        files = sorted(THEME.rglob("*.svg"))
        self.assertEqual({path.name for path in files}, {
            "localzet-brand.svg", "localzet-symbol.svg",
        })
        for path in files:
            with self.subTest(icon=path.relative_to(THEME)):
                root = ET.parse(path).getroot()
                self.assertEqual(root.tag, f"{NAMESPACE}svg")
                self.assertTrue(root.attrib.get("viewBox"))
                drawable = {"path", "rect", "circle", "ellipse", "polygon", "polyline", "line"}
                self.assertTrue(any(element.tag.removeprefix(NAMESPACE) in drawable for element in root.iter()))
                self.assertFalse(any(element.tag.removeprefix(NAMESPACE) in {"script", "foreignObject", "image"}
                                     for element in root.iter()))

    def test_standard_icons_are_delegated_to_upstream_themes(self):
        config = ConfigParser()
        config.read(THEME / "index.theme", encoding="utf-8")
        for context in (
            "actions", "categories", "devices", "emblems", "mimetypes",
            "places", "status",
        ):
            with self.subTest(context=context):
                self.assertNotIn(f"scalable/{context}", config["Icon Theme"]["Directories"].split(","))
                icons = list((THEME / "scalable" / context).glob("*.svg"))
                self.assertEqual(icons, [])

    def test_installed_resolution_smoke_covers_upstream_roles(self):
        smoke = (ROOT / "scripts/gnome-icon-resolution-smoke.py").read_text()
        self.assertIn('"--staged-theme-root"', smoke)
        self.assertIn('theme = Gtk.IconTheme.new()', smoke)
        self.assertIn('theme.set_search_path([str(theme_root.parent), "/usr/share/icons"])', smoke)
        self.assertIn('theme.set_theme_name(configured_theme)', smoke)
        self.assertIn('"Localzet-Purple": Path("/usr/share/icons/Yaru-purple")', smoke)
        self.assertIn('"Localzet-Black": Path("/usr/share/icons/Yaru-purple-dark")', smoke)
        self.assertIn('Resolution mode: staged checkout; GNOME settings unchanged', smoke)
        for icon_name in (
            "applications-system", "applications-games",
            "preferences-system-symbolic", "view-app-grid-symbolic",
            "system-search-symbolic", "go-home-symbolic",
            "battery-symbolic", "network-wireless-symbolic",
            "audio-volume-high-symbolic", "application-pdf",
            "application-x-msi", "application-x-ms-dos-executable",
            "x-office-document",
        ):
            with self.subTest(icon=icon_name):
                self.assertIn(f'"{icon_name}"', smoke)
        self.assertIn('"categories"', smoke)
        self.assertIn('"symbolic"', smoke)
        self.assertIn('"status"', smoke)
        self.assertIn('"mimetypes"', smoke)
        self.assertIn('resolved.is_relative_to(root)', smoke)

    def test_generated_icons_are_valid_svg(self):
        with tempfile.TemporaryDirectory() as directory:
            destination = Path(directory) / "Localzet"
            subprocess.run(
                ["python3", str(ROOT / "scripts/generate-icon-theme.py"), "--theme-root", str(destination)],
                check=True,
                capture_output=True,
                text=True,
            )
            generated = sorted(destination.rglob("*.svg"))
            self.assertEqual({path.name for path in generated}, {
                "localzet-brand.svg", "localzet-symbol.svg",
            })
            for path in generated:
                with self.subTest(icon=path.name):
                    ET.parse(path)
                self.assertEqual(
                    path.read_bytes(),
                    (ROOT / "assets/icons/aurora" / path.name).read_bytes(),
                )
            expected_inherits = {
                "Localzet": "Yaru-blue,Yaru,Adwaita,hicolor",
                "Localzet-Purple": "Yaru-purple,Yaru,Adwaita,hicolor",
                "Localzet-Black": "Yaru-purple-dark,Yaru-dark,Yaru,Adwaita,hicolor",
            }
            for name, inherits in expected_inherits.items():
                theme_root = destination if name == "Localzet" else destination.with_name(name)
                config = ConfigParser()
                config.read(theme_root / "index.theme", encoding="utf-8")
                with self.subTest(theme=name):
                    self.assertEqual(config["Icon Theme"]["Inherits"], inherits)
                    self.assertEqual(
                        {path.name for path in theme_root.rglob("*.svg")},
                        {"localzet-brand.svg", "localzet-symbol.svg"},
                    )

    def test_shell_brand_mark_matches_approved_asset_source(self):
        asset = ROOT / "assets/icons/aurora/localzet-symbol.svg"
        installed = THEME / "scalable/apps/localzet-symbol.svg"
        self.assertEqual(asset.read_bytes(), installed.read_bytes())

    def test_shell_wordmark_matches_approved_atom_geometry(self):
        asset = ROOT / "assets/icons/aurora/localzet-brand.svg"
        installed = THEME / "scalable/apps/localzet-brand.svg"
        self.assertEqual(asset.read_bytes(), installed.read_bytes())
        shell_asset = ROOT / "extensions/localzet-shell@localzet.com/localzet-brand.svg"
        self.assertEqual(asset.read_bytes(), shell_asset.read_bytes())
        extension = (ROOT / "extensions/localzet-shell@localzet.com/extension.js").read_text()
        self.assertIn("new Gio.FileIcon", extension)
        self.assertIn("this.dir.get_child('localzet-brand.svg')", extension)
        self.assertIn("this._indicator.accessible_name = 'Localzet OS'", extension)
        self.assertIn("GLib.file_test(VISUAL_TEST_MODE", extension)
        self.assertIn("org.localzet.VisualTest", extension)
        self.assertIn('<arg name="ready" type="b" direction="out" />', extension)
        self.assertIn("return menu.isOpen === true;", extension)
        self.assertIn("OpenQuickSettings", extension)
        self.assertIn("FindWindow", extension)
        self.assertIn("CloseWindow", extension)
        self.assertIn("global.get_window_actors()", extension)
        self.assertIn("actor.meta_window.delete(global.get_current_time())", extension)
        svg = ET.parse(asset).getroot()
        self.assertEqual(len(svg.findall(f"{NAMESPACE}ellipse")), 0)
        self.assertEqual(len(svg.findall(f"{NAMESPACE}g/{NAMESPACE}ellipse")), 3)

    def test_own_desktop_entries_use_upstream_icons_and_metainfo(self):
        applications = ROOT / "packaging"
        icon_names = {
            path.stem
            for path in (THEME / "scalable/apps").glob("*.svg")
        }
        upstream_icons = {
            "Settings": "org.gnome.Settings",
            "Connect": "phone",
            "WindowsRuntime": "application-x-ms-dos-executable",
        }
        for app, expected_icon in upstream_icons.items():
            desktop = ConfigParser(interpolation=None)
            desktop.read(applications / f"com.localzet.{app}.desktop", encoding="utf-8")
            icon = desktop["Desktop Entry"]["Icon"]
            with self.subTest(app=app):
                self.assertEqual(icon, expected_icon)
                self.assertNotIn(icon, icon_names)
                metainfo = applications / f"com.localzet.{app}.metainfo.xml"
                root = ET.parse(metainfo).getroot()
                self.assertEqual(root.findtext("id"), f"com.localzet.{app}")
                self.assertEqual(root.findtext("icon"), icon)

    def test_package_builder_installs_and_refreshes_theme(self):
        builder = (ROOT / "scripts/build-desktop-deb.sh").read_text(encoding="utf-8")
        self.assertIn('"$pkg/usr/share/icons/"', builder)
        self.assertNotIn('"$pkg/usr/share/icons/hicolor/scalable/apps"', builder)
        self.assertIn("yaru-theme-icon", builder)
        self.assertIn("gtk-update-icon-cache, libglib2.0-bin", builder)
        self.assertIn('for theme in Localzet Localzet-Purple Localzet-Black; do', builder)
        self.assertIn('"$repo/scripts/generate-icon-theme.py"', builder)
        self.assertIn('"/usr/share/icons/$theme"', builder)
        self.assertIn('gtk-update-icon-cache --force --quiet /usr/share/icons/hicolor', builder)
        self.assertIn('rm -f "/usr/share/icons/$theme/icon-theme.cache"', builder)

    def test_svg_renders_at_required_sizes_when_gdk_pixbuf_is_available(self):
        try:
            import gi
            gi.require_version("GdkPixbuf", "2.0")
            from gi.repository import GdkPixbuf
        except (ImportError, ValueError):
            self.skipTest("python3-gi with GdkPixbuf is not installed")

        icons = sorted((THEME / "scalable").rglob("*.svg"))
        self.assertEqual(len(icons), 2)
        with tempfile.TemporaryDirectory() as directory:
            for icon in icons:
                for size in (16, 20, 24, 32, 48, 64, 128, 256):
                    with self.subTest(icon=icon.name, size=size):
                        pixbuf = GdkPixbuf.Pixbuf.new_from_file_at_scale(
                            str(icon), size, size, False,
                        )
                        self.assertEqual((pixbuf.get_width(), pixbuf.get_height()), (size, size))
                        pixels = pixbuf.get_pixels()
                        if pixbuf.get_has_alpha():
                            self.assertTrue(any(pixels[3::pixbuf.get_n_channels()]))
                        else:
                            self.assertTrue(any(pixels))
                        if icon.name == "localzet-brand.svg" and size == 32:
                            output = Path(directory) / f"{icon.stem}-{size}.png"
                            self.assertTrue(pixbuf.savev(str(output), "png", []))
                            self.assertGreater(output.stat().st_size, 64)


if __name__ == "__main__":
    unittest.main()

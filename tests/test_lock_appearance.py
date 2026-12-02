import json
from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parents[1]
LOCK = ROOT / "extensions/localzet-lock@localzet.com"


class LockAppearanceTests(unittest.TestCase):
    def test_scope(self):
        metadata = json.loads((LOCK / "metadata.json").read_text())
        self.assertEqual(metadata["session-modes"], ["user", "unlock-dialog"])
        desktop = json.loads((ROOT / "extensions/localzet-shell@localzet.com/metadata.json").read_text())
        self.assertNotIn("unlock-dialog", desktop.get("session-modes", []))
        css = (LOCK / "lock-material.css").read_text()
        # In GNOME's screenShield actor tree, #lockDialogGroup is the parent
        # of .unlock-dialog. A descendant selector cannot match this actor.
        self.assertRegex(css, r"(?m)^#lockDialogGroup\s*\{")
        self.assertNotIn(".unlock-dialog #lockDialogGroup", css)
        self.assertIn('background-image: url("file:///usr/share/backgrounds/localzet/executive-dusk.jpg")', css)
        self.assertIn("background-size: cover", css)
        self.assertIn("background-position: center", css)
        self.assertIn("background-color: #10091E", css)
        for selector in (".unlock-dialog-clock-time", ".unlock-dialog-clock-date", ".unlock-dialog-notifications-container"):
            self.assertIn(selector, css)
        for forbidden in ("prompt-entry", "login-dialog", "parental-controls"):
            self.assertNotIn(forbidden, css)
        source = (LOCK / "extension.js").read_text()
        self.assertIn("Main.sessionMode.currentMode === 'unlock-dialog'", source)
        self.assertIn("!this._settings.get_boolean('high-contrast')", source)
        self.assertIn("unload_stylesheet", source)
        self.assertNotIn("screenShield", source)

    def test_desktop_lock_and_gdm_share_the_installed_wallpaper(self):
        rootfs = (ROOT / "packaging/live/customize-rootfs.sh").read_text()
        wallpaper = "file:///usr/share/backgrounds/localzet/executive-dusk.jpg"
        self.assertIn("[org/gnome/desktop/screensaver]", rootfs)
        self.assertGreaterEqual(rootfs.count(f"picture-uri='{wallpaper}'"), 3)
        self.assertGreaterEqual(rootfs.count(f"picture-uri-dark='{wallpaper}'"), 2)
        self.assertIn(wallpaper, (LOCK / "lock-material.css").read_text())
        self.assertIn("assert_gsettings user org.gnome.desktop.screensaver picture-uri", rootfs)
        self.assertIn("assert_gsettings gdm org.gnome.desktop.screensaver picture-uri", rootfs)
        self.assertGreaterEqual(rootfs.count(f"picture-uri='{wallpaper}'"), 4)
        self.assertIn("assert_gsettings gdm org.gnome.desktop.background picture-uri", rootfs)
        self.assertIn("assert_gsettings gdm org.gnome.desktop.screensaver picture-uri", rootfs)

    def test_gdm_greeter_branding_is_locked_against_user_db_shadowing(self):
        rootfs = (ROOT / "packaging/live/customize-rootfs.sh").read_text()
        self.assertIn('mkdir -p "$root/etc/dconf/db/localzet-gdm.d/locks"', rootfs)
        for key in (
            "/org/gnome/login-screen/logo",
            "/com/ubuntu/login-screen/background-picture-uri",
            "/com/ubuntu/login-screen/background-size",
        ):
            self.assertIn(key, rootfs)
        self.assertIn("background-size='cover'", rootfs)
        self.assertIn("runuser -u gdm", rootfs)
        self.assertIn("dconf read /com/ubuntu/login-screen/background-picture-uri", rootfs)
        self.assertIn("GDM user cannot read the Aurora wallpaper", rootfs)

    def test_packaged_and_enabled(self):
        for path in ("scripts/build-desktop-deb.sh", "packaging/live/customize-rootfs.sh"):
            self.assertIn("localzet-lock@localzet.com", (ROOT / path).read_text())

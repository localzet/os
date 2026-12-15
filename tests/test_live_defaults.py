import ast
import runpy
import sys
import tempfile
import unittest
from pathlib import Path
import xml.etree.ElementTree as ET


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))


class LiveDefaultsTests(unittest.TestCase):
    def test_appearance_verifier_expects_icon_theme_for_each_palette(self):
        profiles = runpy.run_path(
            str(ROOT / "scripts/live-appearance-verify.py"),
            run_name="live_appearance_verify",
        )["THEMES"]
        self.assertEqual(
            {name: profile["icons"] for name, profile in profiles.items()},
            {
                "blue": "Localzet",
                "purple": "Localzet-Purple",
                "black": "Localzet-Black",
                "restore": "Adwaita",
            },
        )

    def test_iso_assembler_checks_findmnt_failures(self):
        assembler = (ROOT / "scripts/assemble-live-iso.sh").read_text(
            encoding="utf-8"
        )

        self.assertIn(
            'mount_targets="$(findmnt --noheadings --raw --output TARGET)"',
            assembler,
        )
        self.assertIn("mformat", assembler)
        self.assertIn('done <<< "$mount_targets"', assembler)
        self.assertNotIn("findmnt --list --noheadings --raw", assembler)

    def test_verified_iso_apt_overlay_installs_and_checks_the_pinned_web_browser(self):
        builder = (ROOT / "scripts/build-live-rootfs.sh").read_text(encoding="utf-8")
        upstream = builder.split("    # The source ISO layers do not guarantee", 1)[1]
        upstream = upstream.split("\nelse\n# Use a minimal GNOME stack", 1)[0]
        self.assertIn("Signed-By: /usr/share/keyrings/ubuntu-archive-keyring.gpg", upstream)
        self.assertIn(
            'chroot "$root" apt-get "${apt_options[@]}" install '
            "--yes --no-install-recommends --no-upgrade lvm2 epiphany-browser\n",
            upstream,
        )
        self.assertLess(
            upstream.index("lvm2 epiphany-browser\n"),
            upstream.index('if [[ "$profile" == live && "${LOCALZET_LIVE_VISUAL_TEST:-0}" == 1 ]]'),
        )
        self.assertIn("dpkg-query -W -f='${db:Status-Status}' epiphany-browser", upstream)
        self.assertIn("/usr/share/applications/org.gnome.Epiphany.desktop", upstream)
        self.assertIn("grep -Fxq 'Icon=org.gnome.Epiphany'", upstream)
        self.assertIn('test -x "$(command -v "$executable")"', upstream)

    def test_browser_icon_gate_distinguishes_missing_package_from_icon_failures(self):
        resolve = runpy.run_path(
            str(ROOT / "scripts/gnome-visual-test-agent.py"), run_name="visual_agent"
        )["_application_icon_resolution"]
        theme = Path("/usr/share/icons/Localzet")
        expected = Path("/usr/share/icons/Yaru-blue/32x32/apps/org.gnome.Epiphany.png")
        with tempfile.TemporaryDirectory() as work:
            desktop = Path(work) / "org.gnome.Epiphany.desktop"
            self.assertEqual(resolve(desktop, self.fail, theme)["problem"], "missing-desktop-entry")
            desktop.write_text("[Desktop Entry]\nExec=epiphany %U\n", encoding="utf-8")
            self.assertEqual(resolve(desktop, self.fail, theme)["problem"], "missing-icon-key")
            desktop.write_text(
                "[Desktop Entry]\nExec=epiphany %U\nIcon=org.gnome.Epiphany\n", encoding="utf-8"
            )
            self.assertEqual(resolve(desktop, lambda _: None, theme)["problem"], "unresolved-icon")
            result = resolve(desktop, lambda _: theme / "web.svg", theme)
            self.assertEqual(result["problem"], "local-icon-instead-of-upstream")
            self.assertFalse(result["uses_upstream"])
            result = resolve(desktop, lambda name: expected if name == expected.stem else None, theme)
            self.assertEqual(result, {
                "desktop": "org.gnome.Epiphany.desktop", "icon": "org.gnome.Epiphany",
                "resolved": str(expected), "uses_upstream": True,
            })

    def test_dock_default_pins_are_installed_live_applications(self):
        schema = ET.parse(
            ROOT / "extensions/localzet-shell@localzet.com/schemas/com.localzet.shell.gschema.xml"
        )
        default = schema.find(".//key[@name='pinned-apps']/default")
        self.assertIsNotNone(default)
        pins = ast.literal_eval(default.text)
        expected = [
            "org.gnome.Nautilus.desktop",
            "org.gnome.Epiphany.desktop",
            "com.localzet.Connect.desktop",
            "org.gnome.Ptyxis.desktop",
            "com.localzet.Settings.desktop",
            "com.localzet.WindowsRuntime.desktop",
            "org.gnome.Calculator.desktop",
            "org.gnome.TextEditor.desktop",
        ]
        self.assertEqual(pins, expected)

        rootfs_builder = (ROOT / "scripts/build-live-rootfs.sh").read_text(
            encoding="utf-8"
        )
        for package in ("epiphany-browser", "gnome-calculator", "gnome-text-editor"):
            with self.subTest(package=package):
                self.assertIn(package, rootfs_builder)
        self.assertIn("yaru-theme-icon", rootfs_builder)
        self.assertIn("gnome-software", rootfs_builder)

        mime_defaults = (ROOT / "packaging/mimeapps.list").read_text(encoding="utf-8")
        self.assertIn(
            "application/vnd.debian.binary-package=gnome-software-local-file-packagekit.desktop;",
            mime_defaults,
        )

    def test_live_session_uses_localzet_shell_mode_without_ubuntu_dock(self):
        import json

        mode = json.loads(
            (ROOT / "packaging/gnome-shell/modes/localzet.json").read_text(
                encoding="utf-8"
            )
        )
        session = (
            ROOT / "packaging/gnome-session/localzet.session"
        ).read_text(encoding="utf-8")
        session_entry = (
            ROOT / "packaging/gnome-session/localzet.desktop"
        ).read_text(encoding="utf-8")
        session_target = (
            ROOT
            / "packaging/systemd/user/gnome-session@localzet.target.d/localzet.session.conf"
        ).read_text(encoding="utf-8")
        builder = (ROOT / "scripts/build-desktop-deb.sh").read_text(
            encoding="utf-8"
        )
        customizer = (ROOT / "packaging/live/customize-rootfs.sh").read_text(
            encoding="utf-8"
        )

        self.assertEqual(mode["parentMode"], "user")
        self.assertTrue(mode["hasNotifications"])
        self.assertEqual(mode["enabledExtensions"], ["localzet-shell@localzet.com"])
        self.assertIn("Name=Localzet OS", session)
        self.assertIn("--session=localzet", session_entry)
        self.assertIn("DesktopNames=localzet;GNOME", session_entry)
        self.assertIn("localzet.json", builder)
        self.assertIn("org.gnome.Shell@localzet.service", session_target)
        self.assertIn("gnome-session-services.target", session_target)
        self.assertIn('"$root/var/lib/AccountsService/users"', customizer)
        self.assertIn("XSession=localzet", customizer)
        self.assertIn("chmod 0600 \"$root/var/lib/AccountsService/users/localzet\"", customizer)

    def test_first_login_uses_aurora_blue_and_localzet_icons(self):
        customizer = (ROOT / "packaging/live/customize-rootfs.sh").read_text(
            encoding="utf-8"
        )
        defaults = customizer.split("[org/gnome/desktop/background]", 1)[1].split(
            "[org/gnome/desktop/input-sources]", 1
        )[0]

        self.assertIn(
            "picture-uri='file:///usr/share/backgrounds/localzet/aurora-blue.webp'",
            defaults,
        )
        self.assertIn(
            "picture-uri-dark='file:///usr/share/backgrounds/localzet/aurora-blue.webp'",
            defaults,
        )
        self.assertIn("icon-theme='Localzet'", defaults)
        self.assertIn("gtk-theme='Localzet-Aurora-Blue'", defaults)
        self.assertIn("accent-color='blue'", defaults)
        self.assertIn("/* Localzet Aurora override start */", customizer)
        self.assertIn("/* Localzet Aurora override end */", customizer)
        self.assertIn(
            'sed \'/^[[:space:]]*@import[[:space:]]/d\' "$blue_theme_css"',
            customizer,
        )
        self.assertIn(
            "@import url(\"resource:///com/ubuntu/themes/Yaru-dark/4.0/gtk.css\");",
            customizer,
        )
        self.assertIn(
            'gtk_skel_css="$root/etc/skel/.config/gtk-4.0/gtk.css"',
            customizer,
        )
        self.assertTrue((ROOT / "assets/wallpapers/aurora-blue.webp").is_file())
        self.assertNotIn("aurora.svg", defaults)
        for theme in ("Blue", "Purple", "Black"):
            path = ROOT / "theme/gtk" / f"Localzet-Aurora-{theme}" / "gtk-4.0/gtk.css"
            self.assertTrue(path.is_file(), path)
        desktop_builder = (ROOT / "scripts/build-desktop-deb.sh").read_text(
            encoding="utf-8"
        )
        self.assertIn(
            '"$repo/theme/gtk/$gtk_theme/gtk-4.0/gtk.css"',
            desktop_builder,
        )
        blue_css = (
            ROOT / "theme/gtk/Localzet-Aurora-Blue/gtk-4.0/gtk.css"
        ).read_text(encoding="utf-8")
        self.assertIn("@define-color accent_bg_color #5799f5;", blue_css)
        self.assertIn(
            'gnome-icon-resolution-smoke.py" "$root/usr/lib/localzet/gnome-icon-resolution-smoke.py"',
            customizer,
        )
        self.assertIn(
            'gnome-shell-log-smoke.py" "$root/usr/lib/localzet/gnome-shell-log-smoke.py"',
            customizer,
        )

    def test_dock_tracks_and_disconnects_pinned_app_changes(self):
        dock = (
            ROOT / "extensions/localzet-shell@localzet.com/dock.js"
        ).read_text(encoding="utf-8")

        self.assertIn("'changed::pinned-apps'", dock)
        self.assertIn("this._settings.disconnect(this._pinnedAppsChanged)", dock)
        self.assertIn("this._pinnedAppsChanged = 0", dock)
        self.assertIn("trackFullscreen: true", dock)

    def test_dock_layouts_use_rendered_width_and_responsive_icon_geometry(self):
        dock = (
            ROOT / "extensions/localzet-shell@localzet.com/dock.js"
        ).read_text(encoding="utf-8")
        stylesheet = (
            ROOT / "extensions/localzet-shell@localzet.com/stylesheet.css"
        ).read_text(encoding="utf-8")

        self.assertIn("this._actor.get_preferred_width(-1)", dock)
        self.assertIn("Math.ceil(preferredWidth)", dock)
        self.assertIn("(monitor.width - width) / 2", dock)
        self.assertIn("app.create_icon_texture(iconSize)", dock)
        self.assertIn("layout === 'macos' ? 44 : layout === 'windows' ? 36 : 38", dock)
        self.assertIn("icon_name: 'view-app-grid-symbolic', icon_size: iconSize", dock)
        self.assertIn("localzet: {height: 64, bottom: 24}", dock)
        self.assertIn("windows: {height: 60, bottom: 12}", dock)
        self.assertIn("macos: {height: 78, bottom: 10}", dock)
        self.assertIn("min-width: 42px", stylesheet)
        self.assertIn("min-height: 42px", stylesheet)
        self.assertIn(
            "border-radius: 12px",
            stylesheet.split(".localzet-dock {", 1)[1].split("}", 1)[0],
        )
        self.assertNotIn("count * 63", dock)

    def test_live_image_has_gsettings_and_notification_commands(self):
        rootfs_builder = (ROOT / "scripts/build-live-rootfs.sh").read_text(
            encoding="utf-8"
        )

        self.assertIn("libglib2.0-bin", rootfs_builder)
        self.assertIn("libnotify-bin", rootfs_builder)

    def test_visual_control_agent_is_opt_in_for_disposable_visual_builds(self):
        rootfs_builder = (ROOT / "scripts/build-live-rootfs.sh").read_text(
            encoding="utf-8"
        )
        customizer = (ROOT / "packaging/live/customize-rootfs.sh").read_text(
            encoding="utf-8"
        )
        workflow = (ROOT / ".github/workflows/live-iso.yml").read_text(
            encoding="utf-8"
        )

        self.assertIn('LOCALZET_LIVE_VISUAL_TEST:-0', rootfs_builder)
        self.assertIn('LOCALZET_LIVE_VISUAL_TEST:-0', customizer)
        self.assertIn('LOCALZET_LIVE_VISUAL_TEST=1', workflow)
        self.assertIn('localzet-visual-test-mode', customizer)
        self.assertIn('scripts/gnome-visual-test-agent.py"', customizer)
        self.assertIn('scripts/gnome-test-mpris.py"', customizer)
        visual_test_block = customizer.split('if [[ "${LOCALZET_LIVE_VISUAL_TEST:-0}" == 1 ]]; then', 1)[1]
        self.assertLess(
            visual_test_block.index('scripts/gnome-test-mpris.py"'),
            visual_test_block.index('\nfi'),
        )
        self.assertIn('packaging/live/localzet-visual-test-agent.service', customizer)
        self.assertIn('enable localzet-visual-test-agent.service', customizer)
        self.assertIn('python3-pyatspi', rootfs_builder)
        udev_rule = (
            ROOT / "packaging/live/90-localzet-visual-test-uaccess.rules"
        ).read_text(encoding="utf-8")
        agent_service = (
            ROOT / "packaging/live/localzet-visual-test-agent.service"
        ).read_text(encoding="utf-8")

        self.assertIn('OWNER="1000"', udev_rule)
        self.assertIn('MODE="0600"', udev_rule)
        self.assertIn('User=localzet', agent_service)
        self.assertIn('WAYLAND_DISPLAY=wayland-0', agent_service)
        self.assertIn('DBUS_SESSION_BUS_ADDRESS=unix:path=/run/user/1000/bus', agent_service)
        self.assertIn('Requires=localzet-live-ready.service', agent_service)
        self.assertIn('WantedBy=graphical.target', agent_service)
        self.assertIn('NoNewPrivileges=yes', agent_service)
        self.assertIn('RestrictAddressFamilies=AF_UNIX', agent_service)
        self.assertNotIn('ProtectSystem=full', agent_service)
        self.assertNotIn('PrivateTmp=yes', agent_service)

    def test_qemu_readiness_accepts_crlf_serial_marker(self):
        visual = runpy.run_path(
            str(ROOT / "scripts/qemu-live-visual.py"), run_name="visual_test"
        )
        with tempfile.TemporaryDirectory() as directory:
            serial = Path(directory) / "serial.log"
            stderr = Path(directory) / "qemu-stderr.log"
            serial.write_bytes(
                b"\x1b[KLOCALZET_LIVE_GRAPHICAL_VT=7\r\n"
                b"\x1b[KLOCALZET_LIVE_READY\r\n"
            )
            stderr.write_text("", encoding="utf-8")

            class RunningProcess:
                def poll(self):
                    return None

            self.assertEqual(
                visual["wait_for_ready"](serial, RunningProcess(), 1, stderr),
                7,
            )

    def test_qemu_readiness_requires_logind_graphical_vt(self):
        visual = runpy.run_path(
            str(ROOT / "scripts/qemu-live-visual.py"), run_name="visual_test"
        )
        with tempfile.TemporaryDirectory() as directory:
            serial = Path(directory) / "serial.log"
            stderr = Path(directory) / "qemu-stderr.log"
            serial.write_bytes(b"LOCALZET_LIVE_READY\r\n")
            stderr.write_text("", encoding="utf-8")

            class RunningProcess:
                def poll(self):
                    return None

            with self.assertRaisesRegex(RuntimeError, "graphical VT"):
                visual["wait_for_ready"](serial, RunningProcess(), 1, stderr)

    def test_qemu_keyboard_maps_enter_to_qcode_ret(self):
        visual = runpy.run_path(
            str(ROOT / "scripts/qemu-live-visual.py"), run_name="visual_test"
        )
        calls = []

        class RecordingQMP:
            def execute(self, command, arguments):
                calls.append((command, arguments))

        visual["press"](RecordingQMP(), "enter")

        self.assertEqual(calls[0][0], "send-key")
        self.assertEqual(calls[0][1]["keys"], [{"type": "qcode", "data": "ret"}])


if __name__ == "__main__":
    unittest.main()

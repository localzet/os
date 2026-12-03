import json
import os
from pathlib import Path
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from threading import Event
import time
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from localzet.settings.appearance import (
    AppearanceError,
    BACKGROUND_SCHEMA,
    EXTENSION_SCHEMA,
    GTK_CSS_END,
    GTK_CSS_START,
    INTERFACE_SCHEMA,
    PTYXIS_PROFILE_SCHEMA,
    PTYXIS_SCHEMA,
    apply_appearance,
    apply_layout,
    current_appearance,
    current_layout,
    restore_point_available,
    restore_appearance,
    state_path,
)


class FakeSettings:
    def __init__(self, *, extension=True):
        self.values = {
            (INTERFACE_SCHEMA, "accent-color"): "blue",
            (INTERFACE_SCHEMA, "color-scheme"): "default",
            (INTERFACE_SCHEMA, "icon-theme"): "Adwaita",
            (INTERFACE_SCHEMA, "gtk-theme"): "Yaru-dark",
            (BACKGROUND_SCHEMA, "picture-uri"): "file:///usr/share/backgrounds/old.jpg",
            (BACKGROUND_SCHEMA, "picture-uri-dark"): "file:///usr/share/backgrounds/old-dark.jpg",
        }
        if extension:
            self.values[(EXTENSION_SCHEMA, "appearance")] = "blue"
            self.values[(EXTENSION_SCHEMA, "desktop-layout")] = "localzet"
        self.fail_once = None

    def supports(self, schema, key):
        return (schema, key) in self.values

    def get(self, schema, key):
        return self.values[(schema, key)]

    def set(self, schema, key, value):
        identity = (schema, key)
        if self.fail_once == identity:
            self.fail_once = None
            raise RuntimeError("simulated setting failure")
        self.values[identity] = value


class AppearanceTests(unittest.TestCase):
    def setUp(self):
        state_home = tempfile.TemporaryDirectory()
        self.addCleanup(state_home.cleanup)
        config_home = tempfile.TemporaryDirectory()
        self.addCleanup(config_home.cleanup)
        environment = patch.dict("os.environ", {
            "XDG_STATE_HOME": state_home.name,
            "XDG_CONFIG_HOME": config_home.name,
        })
        environment.start()
        self.addCleanup(environment.stop)

    def test_restore_point_availability_tracks_regular_snapshot_files(self):
        with tempfile.TemporaryDirectory() as directory:
            snapshot = Path(directory) / "appearance.json"
            self.assertFalse(restore_point_available(snapshot))
            snapshot.write_text("[]", encoding="utf-8")
            self.assertTrue(restore_point_available(snapshot))
            link = Path(directory) / "linked-appearance.json"
            link.symlink_to(snapshot)
            self.assertFalse(restore_point_available(link))
            snapshot.unlink()
            self.assertFalse(restore_point_available(snapshot))

    def test_restore_point_availability_fails_closed_for_invalid_state_home(self):
        with patch.dict("os.environ", {"XDG_STATE_HOME": "relative/state"}):
            self.assertFalse(restore_point_available())

    def test_ptyxis_palette_tracks_theme_and_is_restored(self):
        for profile_uuid in (
            "a3d6b7e2186b4b5b92256abcde123456",
            "a3d6b7e2-186b-4b5b-9225-6abcde123456",
        ):
            with self.subTest(profile_uuid=profile_uuid):
                profile_schema = (
                    f"{PTYXIS_PROFILE_SCHEMA}:/org/gnome/Ptyxis/Profiles/"
                    f"{profile_uuid}/"
                )
                settings = FakeSettings()
                settings.values[(PTYXIS_SCHEMA, "default-profile-uuid")] = profile_uuid
                settings.values[(profile_schema, "palette")] = "Ubuntu"
                with tempfile.TemporaryDirectory() as directory:
                    with patch.dict("os.environ", {"XDG_DATA_HOME": directory}):
                        snapshot = Path(directory) / "appearance.json"
                        apply_appearance("purple", store=settings, snapshot=snapshot)
                        self.assertEqual(
                            settings.get(profile_schema, "palette"), "Aurora Purple",
                        )
                        palette_dir = Path(directory) / "org.gnome.Ptyxis" / "palettes"
                        self.assertTrue((palette_dir / "Aurora Blue.palette").is_file())
                        self.assertTrue((palette_dir / "Aurora Purple.palette").is_file())
                        self.assertTrue((palette_dir / "Aurora Black.palette").is_file())

                        result = restore_appearance(store=settings, snapshot=snapshot)

                self.assertEqual(result.pending, 0)
                self.assertEqual(settings.get(profile_schema, "palette"), "Ubuntu")

    def test_gtk_theme_tracks_aurora_variant_and_restores_previous_theme(self):
        settings = FakeSettings()
        with tempfile.TemporaryDirectory() as directory:
            snapshot = Path(directory) / "appearance.json"
            apply_appearance("purple", store=settings, snapshot=snapshot)
            self.assertEqual(
                settings.get(INTERFACE_SCHEMA, "gtk-theme"),
                "Localzet-Aurora-Purple",
            )

            restore_appearance(store=settings, snapshot=snapshot)

        self.assertEqual(settings.get(INTERFACE_SCHEMA, "gtk-theme"), "Yaru-dark")

    def test_gtk_user_css_tracks_theme_and_restores_original_content(self):
        settings = FakeSettings()
        config_home = Path(os.environ["XDG_CONFIG_HOME"])
        css_path = config_home / "gtk-4.0" / "gtk.css"
        css_path.parent.mkdir()
        original = (
            b'@import url("resource:///com/ubuntu/themes/Yaru-dark/4.0/gtk.css");\n'
            b"/* Keep the user's GTK rules. */\nbutton { padding: 2px; }\n"
        )
        css_path.write_bytes(original)
        with tempfile.TemporaryDirectory() as directory:
            snapshot = Path(directory) / "appearance.json"
            apply_appearance("purple", store=settings, snapshot=snapshot)
            purple_css = css_path.read_text(encoding="utf-8")
            self.assertIn(GTK_CSS_START, purple_css)
            self.assertIn("@define-color accent_bg_color #bb84e8;", purple_css)
            self.assertRegex(
                purple_css,
                r"window\.background,\s*window\.background\.csd\s*"
                r"\{[^}]*background-color:\s*@window_bg_color;",
            )
            self.assertIn("@define-color window_bg_color rgba(32, 17, 46, 0.94);", purple_css)
            self.assertNotIn("background-color: transparent;", purple_css)
            self.assertIn(
                '@import url("resource:///com/ubuntu/themes/Yaru-dark/4.0/gtk.css");',
                purple_css,
            )
            self.assertIn("Keep the user's GTK rules", purple_css)

            apply_appearance("black", store=settings, snapshot=snapshot)
            black_css = css_path.read_text(encoding="utf-8")
            self.assertIn("@define-color accent_bg_color #b476ed;", black_css)
            self.assertNotIn("@define-color accent_bg_color #bb84e8;", black_css)
            self.assertIn(GTK_CSS_END, black_css)
            self.assertEqual(black_css.count("@import"), 1)

            result = restore_appearance(store=settings, snapshot=snapshot)

        self.assertEqual(result.pending, 0)
        self.assertEqual(css_path.read_bytes(), original)

    def test_gtk_user_css_created_for_aurora_is_removed_on_restore(self):
        settings = FakeSettings()
        config_home = Path(os.environ["XDG_CONFIG_HOME"])
        css_path = config_home / "gtk-4.0" / "gtk.css"
        with tempfile.TemporaryDirectory() as directory:
            snapshot = Path(directory) / "appearance.json"
            apply_appearance("blue", store=settings, snapshot=snapshot)
            self.assertTrue(css_path.is_file())
            restore_appearance(store=settings, snapshot=snapshot)
        self.assertFalse(css_path.exists())

    def test_gtk_user_css_symlink_blocks_apply_before_settings_change(self):
        settings = FakeSettings()
        before = settings.values.copy()
        config_home = Path(os.environ["XDG_CONFIG_HOME"])
        gtk_dir = config_home / "gtk-4.0"
        gtk_dir.mkdir()
        outside = config_home / "outside.css"
        outside.write_text("button { color: red; }", encoding="utf-8")
        (gtk_dir / "gtk.css").symlink_to(outside)
        with tempfile.TemporaryDirectory() as directory:
            snapshot = Path(directory) / "appearance.json"
            with self.assertRaisesRegex(AppearanceError, "символической ссылкой"):
                apply_appearance("purple", store=settings, snapshot=snapshot)
            self.assertFalse(snapshot.exists())
        self.assertEqual(settings.values, before)

    def test_gtk_user_css_rolls_back_when_later_apply_step_fails(self):
        settings = FakeSettings()
        before = settings.values.copy()
        config_home = Path(os.environ["XDG_CONFIG_HOME"])
        css_path = config_home / "gtk-4.0" / "gtk.css"
        css_path.parent.mkdir()
        original = b"/* Existing user theme. */\n"
        css_path.write_bytes(original)
        with tempfile.TemporaryDirectory() as directory:
            snapshot = Path(directory) / "appearance.json"
            with patch(
                "localzet.settings.appearance._write_local_appearance",
                side_effect=OSError("simulated local fallback failure"),
            ), self.assertRaisesRegex(AppearanceError, "Не удалось применить тему"):
                apply_appearance("purple", store=settings, snapshot=snapshot)
            self.assertTrue(snapshot.is_file())
        self.assertEqual(settings.values, before)
        self.assertEqual(css_path.read_bytes(), original)

    def test_snapshot_rejects_untrusted_ptyxis_profile_path(self):
        with tempfile.TemporaryDirectory() as directory:
            snapshot = Path(directory) / "appearance.json"
            snapshot.write_text(json.dumps([{
                "schema": f"{PTYXIS_PROFILE_SCHEMA}:/org/gnome/Ptyxis/Profiles/../../",
                "key": "palette",
                "value": "Ubuntu",
            }]), encoding="utf-8")
            with self.assertRaisesRegex(AppearanceError, "неизвестные настройки"):
                restore_appearance(store=FakeSettings(), snapshot=snapshot)

    def test_invalid_theme_does_not_modify_settings(self):
        settings = FakeSettings()
        before = settings.values.copy()
        with tempfile.TemporaryDirectory() as directory:
            with self.assertRaises(AppearanceError):
                apply_appearance("orange", store=settings, snapshot=Path(directory) / "appearance.json")
        self.assertEqual(settings.values, before)

    def test_layout_selection_shares_restore_point_and_restores_original(self):
        settings = FakeSettings()
        with tempfile.TemporaryDirectory() as directory:
            snapshot = Path(directory) / "appearance.json"
            apply_layout("windows", store=settings, snapshot=snapshot)
            self.assertEqual(current_layout(settings), "windows")
            first_snapshot = json.loads(snapshot.read_text(encoding="utf-8"))
            apply_layout("macos", store=settings, snapshot=snapshot)
            self.assertEqual(json.loads(snapshot.read_text(encoding="utf-8")), first_snapshot)
            result = restore_appearance(store=settings, snapshot=snapshot)
        self.assertEqual(current_layout(settings), "localzet")
        self.assertEqual(result.pending, 0)
        self.assertFalse(snapshot.exists())

    def test_invalid_layout_does_not_modify_settings(self):
        settings = FakeSettings()
        before = settings.values.copy()
        with tempfile.TemporaryDirectory() as directory:
            with self.assertRaisesRegex(AppearanceError, "Неизвестная раскладка"):
                apply_layout("ubuntu", store=settings, snapshot=Path(directory) / "appearance.json")
        self.assertEqual(settings.values, before)

    def test_layout_requires_localzet_shell_extension(self):
        settings = FakeSettings(extension=False)
        with tempfile.TemporaryDirectory() as directory:
            with self.assertRaisesRegex(AppearanceError, "включённом Localzet Shell"):
                apply_layout("windows", store=settings, snapshot=Path(directory) / "appearance.json")
        self.assertEqual(settings.values, FakeSettings(extension=False).values)

    def test_switch_keeps_original_snapshot_and_restore_returns_every_value(self):
        settings = FakeSettings()
        before = settings.values.copy()
        with tempfile.TemporaryDirectory() as directory:
            snapshot = Path(directory) / "appearance.json"
            self.assertFalse(restore_point_available(snapshot))
            apply_appearance("purple", store=settings, snapshot=snapshot)
            self.assertTrue(restore_point_available(snapshot))
            self.assertEqual(
                settings.get(INTERFACE_SCHEMA, "icon-theme"), "Localzet-Purple",
            )
            first_snapshot = json.loads(snapshot.read_text())
            self.assertEqual(settings.get(INTERFACE_SCHEMA, "accent-color"), "purple")
            apply_appearance("black", store=settings, snapshot=snapshot)
            self.assertEqual(json.loads(snapshot.read_text()), first_snapshot)
            self.assertEqual(settings.get(EXTENSION_SCHEMA, "appearance"), "black")
            self.assertEqual(settings.get(INTERFACE_SCHEMA, "accent-color"), "purple")
            self.assertEqual(
                settings.get(INTERFACE_SCHEMA, "icon-theme"), "Localzet-Black",
            )
            result = restore_appearance(store=settings, snapshot=snapshot)
            self.assertFalse(restore_point_available(snapshot))
            self.assertEqual(result.restored, len(before))
            self.assertEqual(result.pending, 0)
            self.assertEqual(settings.values, before)
            self.assertFalse(snapshot.exists())

    def test_restore_waits_for_in_progress_apply(self):
        apply_started = Event()
        allow_apply_to_finish = Event()
        restore_started = Event()

        class BlockingSettings(FakeSettings):
            def set(self, schema, key, value):
                super().set(schema, key, value)
                if (schema, key, value) == (EXTENSION_SCHEMA, "appearance", "purple"):
                    apply_started.set()
                    if not allow_apply_to_finish.wait(timeout=5):
                        raise RuntimeError("timed out waiting for test release")

        settings = BlockingSettings()
        before = settings.values.copy()
        with tempfile.TemporaryDirectory() as directory:
            snapshot = Path(directory) / "appearance.json"
            with ThreadPoolExecutor(max_workers=2) as executor:
                applying = executor.submit(
                    apply_appearance, "purple", store=settings, snapshot=snapshot
                )
                self.assertTrue(apply_started.wait(timeout=2))

                def restore():
                    restore_started.set()
                    return restore_appearance(store=settings, snapshot=snapshot)

                restoring = executor.submit(restore)
                try:
                    self.assertTrue(restore_started.wait(timeout=2))
                    time.sleep(0.05)
                    self.assertFalse(restoring.done())
                finally:
                    allow_apply_to_finish.set()

                applying.result(timeout=2)
                result = restoring.result(timeout=2)

            self.assertEqual(result.pending, 0)
            self.assertEqual(settings.values, before)
            self.assertFalse(snapshot.exists())

    def test_parallel_apply_calls_preserve_the_original_restore_point(self):
        apply_started = Event()
        allow_apply_to_finish = Event()

        class BlockingSettings(FakeSettings):
            def set(self, schema, key, value):
                super().set(schema, key, value)
                if (schema, key, value) == (EXTENSION_SCHEMA, "appearance", "purple"):
                    apply_started.set()
                    if not allow_apply_to_finish.wait(timeout=5):
                        raise RuntimeError("timed out waiting for test release")

        settings = BlockingSettings()
        before = settings.values.copy()
        with tempfile.TemporaryDirectory() as directory:
            snapshot = Path(directory) / "appearance.json"
            with ThreadPoolExecutor(max_workers=2) as executor:
                applying_purple = executor.submit(
                    apply_appearance, "purple", store=settings, snapshot=snapshot
                )
                self.assertTrue(apply_started.wait(timeout=2))
                applying_black = executor.submit(
                    apply_appearance, "black", store=settings, snapshot=snapshot
                )
                try:
                    time.sleep(0.05)
                    self.assertFalse(applying_black.done())
                finally:
                    allow_apply_to_finish.set()

                applying_purple.result(timeout=2)
                applying_black.result(timeout=2)

            self.assertEqual(settings.get(EXTENSION_SCHEMA, "appearance"), "black")
            result = restore_appearance(store=settings, snapshot=snapshot)
            self.assertEqual(result.pending, 0)
            self.assertEqual(settings.values, before)
            self.assertFalse(snapshot.exists())

    def test_missing_shell_extension_applies_general_theme_and_restores(self):
        settings = FakeSettings(extension=False)
        before = settings.values.copy()
        with tempfile.TemporaryDirectory() as directory:
            snapshot = Path(directory) / "appearance.json"
            changed = apply_appearance("purple", store=settings, snapshot=snapshot)
            self.assertEqual(len(changed), len(before))
            self.assertNotIn((EXTENSION_SCHEMA, "appearance"), settings.values)
            self.assertEqual(current_appearance(settings), "purple")
            result = restore_appearance(store=settings, snapshot=snapshot)
            self.assertEqual(result.restored, len(before))
            self.assertEqual(result.pending, 0)
            self.assertEqual(current_appearance(settings), "blue")
        self.assertEqual(settings.values, before)

    def test_restore_keeps_shell_setting_pending_when_extension_is_removed(self):
        settings = FakeSettings()
        before = settings.values.copy()
        with tempfile.TemporaryDirectory() as directory:
            snapshot = Path(directory) / "appearance.json"
            apply_appearance("purple", store=settings, snapshot=snapshot)
            del settings.values[(EXTENSION_SCHEMA, "appearance")]

            result = restore_appearance(store=settings, snapshot=snapshot)

            self.assertEqual(result.restored, len(before) - 1)
            self.assertEqual(result.pending, 1)
            self.assertEqual(
                {(item["schema"], item["key"], item["value"])
                 for item in json.loads(snapshot.read_text())},
                {(EXTENSION_SCHEMA, "appearance", "blue")},
            )
            settings.values[(EXTENSION_SCHEMA, "appearance")] = "purple"
            result = restore_appearance(store=settings, snapshot=snapshot)

            self.assertEqual(result.restored, 1)
            self.assertEqual(result.pending, 0)
            self.assertEqual(settings.values, before)
            self.assertFalse(snapshot.exists())

    def test_legacy_snapshot_restores_local_fallback_from_shell_value(self):
        settings = FakeSettings()
        original = settings.values.copy()
        with tempfile.TemporaryDirectory() as directory:
            snapshot = Path(directory) / "appearance.json"
            apply_appearance("purple", store=settings, snapshot=snapshot)
            values = [
                item for item in json.loads(snapshot.read_text())
                if not (item["schema"] == "com.localzet.settings" and item["key"] == "appearance")
            ]
            snapshot.write_text(json.dumps(values), encoding="utf-8")
            del settings.values[(EXTENSION_SCHEMA, "appearance")]

            result = restore_appearance(store=settings, snapshot=snapshot)

            self.assertEqual(result.pending, 1)
            self.assertEqual(current_appearance(settings), original[(EXTENSION_SCHEMA, "appearance")])
            self.assertEqual(
                {(item["schema"], item["key"]) for item in json.loads(snapshot.read_text())},
                {(EXTENSION_SCHEMA, "appearance")},
            )

    def test_newly_available_shell_schema_is_added_to_restore_snapshot(self):
        settings = FakeSettings(extension=False)
        before = settings.values.copy()
        with tempfile.TemporaryDirectory() as directory:
            snapshot = Path(directory) / "appearance.json"
            apply_appearance("purple", store=settings, snapshot=snapshot)
            settings.values[(EXTENSION_SCHEMA, "appearance")] = "blue"
            before[(EXTENSION_SCHEMA, "appearance")] = "blue"
            apply_appearance("black", store=settings, snapshot=snapshot)
            restore_appearance(store=settings, snapshot=snapshot)
        self.assertEqual(settings.values, before)

    def test_apply_rolls_back_partial_changes_and_keeps_recovery_file(self):
        settings = FakeSettings()
        before = settings.values.copy()
        settings.fail_once = (INTERFACE_SCHEMA, "icon-theme")
        with tempfile.TemporaryDirectory() as directory:
            snapshot = Path(directory) / "appearance.json"
            with self.assertRaises(AppearanceError):
                apply_appearance("black", store=settings, snapshot=snapshot)
            self.assertEqual(settings.values, before)
            self.assertTrue(snapshot.is_file())

    def test_unwritable_snapshot_is_reported_before_settings_change(self):
        settings = FakeSettings()
        before = settings.values.copy()
        with tempfile.TemporaryDirectory() as directory:
            blocked_parent = Path(directory) / "file-not-directory"
            blocked_parent.write_text("block", encoding="utf-8")
            with self.assertRaises(AppearanceError):
                apply_appearance(
                    "black",
                    store=settings,
                    snapshot=blocked_parent / "appearance.json",
                )
        self.assertEqual(settings.values, before)

    def test_relative_xdg_state_home_is_rejected_before_settings_change(self):
        settings = FakeSettings()
        before = settings.values.copy()
        with patch.dict("os.environ", {"XDG_STATE_HOME": "relative-state"}):
            with self.assertRaises(AppearanceError):
                apply_appearance("purple", store=settings)
        self.assertEqual(settings.values, before)

    def test_snapshot_removal_failure_is_reported_after_restore(self):
        settings = FakeSettings()
        before = settings.values.copy()
        with tempfile.TemporaryDirectory() as directory:
            snapshot = Path(directory) / "appearance.json"
            apply_appearance("black", store=settings, snapshot=snapshot)
            real_unlink = Path.unlink

            def reject_snapshot_unlink(path, *args, **kwargs):
                if path == snapshot:
                    raise PermissionError("simulated permission error")
                return real_unlink(path, *args, **kwargs)

            with patch.object(Path, "unlink", reject_snapshot_unlink):
                with self.assertRaises(AppearanceError):
                    restore_appearance(store=settings, snapshot=snapshot)

            self.assertEqual(settings.values, before)
            self.assertTrue(snapshot.is_file())

    def test_corrupt_snapshot_is_not_applied_or_deleted(self):
        settings = FakeSettings()
        with tempfile.TemporaryDirectory() as directory:
            snapshot = Path(directory) / "appearance.json"
            invalid_snapshots = (
                '[{"schema": [], "key": "appearance", "value": "blue"}]',
                '[{"schema": "com.localzet.settings", "key": {}, "value": "blue"}]',
                '[{"schema": "com.localzet.settings", "key": "appearance", "value": []}]',
                '[{"schema": "org.gnome.shell", "key": "enabled-extensions", "value": "bad"}]',
            )
            for raw in invalid_snapshots:
                with self.subTest(snapshot=raw):
                    snapshot.write_text(raw, encoding="utf-8")
                    with self.assertRaises(AppearanceError):
                        restore_appearance(store=settings, snapshot=snapshot)
            self.assertTrue(snapshot.is_file())

            snapshot.write_bytes(b"\xff")
            with self.assertRaises(AppearanceError):
                restore_appearance(store=settings, snapshot=snapshot)
            self.assertTrue(snapshot.is_file())

    def test_current_appearance_uses_blue_when_shell_schema_is_unavailable(self):
        self.assertEqual(current_appearance(FakeSettings(extension=False)), "blue")

    def test_corrupt_local_theme_falls_back_to_blue(self):
        settings = FakeSettings(extension=False)
        path = state_path().with_name("appearance-current.json")
        path.parent.mkdir(parents=True)
        path.write_text('{"appearance": []}', encoding="utf-8")
        self.assertEqual(current_appearance(settings), "blue")

        path.write_bytes(b"\xff")
        self.assertEqual(current_appearance(settings), "blue")


if __name__ == "__main__":
    unittest.main()

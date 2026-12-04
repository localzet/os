import importlib.util
import json
import runpy
import socket
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from threading import Event, Thread
import time
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "qemu-live-visual.py"
sys.path.insert(0, str(SCRIPT.parent))

spec = importlib.util.spec_from_file_location("qemu_live_visual", SCRIPT)
assert spec and spec.loader
visual_script = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = visual_script
spec.loader.exec_module(visual_script)
choose_acceleration = visual_script.choose_acceleration

agent_spec = importlib.util.spec_from_file_location(
    "gnome_visual_test_agent", ROOT / "scripts" / "gnome-visual-test-agent.py"
)
assert agent_spec and agent_spec.loader
visual_agent = importlib.util.module_from_spec(agent_spec)
agent_spec.loader.exec_module(visual_agent)


class QemuLiveVisualTests(unittest.TestCase):
    def test_auto_acceleration_refuses_before_creating_output_or_spawning_qemu(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            iso = root / "live.iso"
            iso.touch()
            output = root / "captures"
            arguments = [
                "qemu-live-visual.py", str(iso), "--out", str(output),
            ]
            with patch.object(sys, "argv", arguments), \
                    patch.object(visual_script.shutil, "which", return_value="qemu-system-x86_64"), \
                    patch.object(visual_script, "choose_acceleration", side_effect=ValueError("KVM unavailable")), \
                    patch.object(visual_script.subprocess, "Popen") as spawn:
                with self.assertRaises(SystemExit):
                    visual_script.main()

            spawn.assert_not_called()
            self.assertFalse(output.exists())

    def test_wait_for_action_waits_until_accessible_control_is_actionable(self):
        action = object()
        with patch.object(
            visual_agent, "_find_name", side_effect=[None, action],
        ) as find_name, patch.object(
            visual_agent.time, "monotonic", side_effect=[0, 0, 0],
        ), patch.object(visual_agent.time, "sleep") as sleep:
            result = visual_agent._wait_for_action(("Оформление",))

        self.assertIs(result, action)
        self.assertEqual(find_name.call_count, 2)
        self.assertEqual(
            find_name.call_args.kwargs,
            {"actionable": True, "showing_only": True},
        )
        sleep.assert_called_once_with(0.25)

    def test_settings_page_waits_for_window_before_activation_and_content(self):
        events = []
        window = {"app": "settings", "title": "Localzet Settings", "ready": True}

        def wait_window(app):
            events.append(("window", app))
            return window

        def activate(names):
            events.append(("activate", names))
            return names[0]

        def wait_for_name(names):
            events.append(("content", names))
            return names[0]

        with patch.object(visual_agent, "_wait_window", side_effect=wait_window), \
                patch.object(visual_agent, "_activate_name", side_effect=activate), \
                patch.object(visual_agent, "_wait_for_name", side_effect=wait_for_name):
            result = visual_agent._page_ready("appearance")

        self.assertEqual(
            events,
            [
                ("window", "settings"),
                ("activate", ("Оформление",)),
                ("content", ("Aurora",)),
            ],
        )
        self.assertTrue(result["ready"])
        self.assertIs(result["window"], window)

    def test_appearance_capture_reopens_page_after_theme_application(self):
        class FakeAgent:
            def __init__(self):
                self.calls = []

            def call(self, operation, arguments):
                self.calls.append((operation, arguments))
                return {"ready": True, "page": arguments["page"]}

        agent = FakeAgent()

        ready = visual_script.refresh_appearance_page(agent)

        self.assertEqual(
            agent.calls,
            [
                ("open_page", {"page": "home"}),
                ("open_page", {"page": "appearance"}),
            ],
        )
        self.assertEqual(ready["page"], "appearance")

    def test_notification_errors_include_the_guest_diagnostic(self):
        failed = subprocess.CompletedProcess(
            args=["notify-send"], returncode=1, stdout="", stderr="No bus owner"
        )
        with patch.object(visual_agent.subprocess, "run", return_value=failed):
            with self.assertRaisesRegex(RuntimeError, "No bus owner"):
                visual_agent._send_notification()

    def test_notification_stays_visible_longer_than_popup_readiness_window(self):
        completed = subprocess.CompletedProcess(
            args=["notify-send"], returncode=0, stdout="", stderr=""
        )
        with patch.object(visual_agent.subprocess, "run", return_value=completed) as run:
            visual_agent._send_notification()

        self.assertIn("--expire-time=60000", run.call_args.args[0])

    def test_popup_timeout_reports_visible_accessible_names(self):
        class Node:
            name = "Settings window"

        with patch.object(visual_agent, "_accessible_nodes", return_value=[Node()]), \
                patch.object(visual_agent, "_is_showing", return_value=True), \
                patch.object(visual_agent, "_showing_name_fragment", return_value=False), \
                patch.object(visual_agent.time, "monotonic", side_effect=[0, 0, 20]), \
                patch.object(visual_agent.time, "sleep"):
            with self.assertRaisesRegex(
                TimeoutError, "visible accessible names: \\[.*Settings window.*\\]"
            ):
                visual_agent._wait_popup("notification")

    def test_test_media_wait_uses_exact_shell_island_state_not_atspi(self):
        popup_states = [
            {
                "available": True,
                "controls": None,
                "island": {
                    "visible": False,
                    "title": "",
                    "accessibleName": "Нет активного воспроизведения",
                },
            },
            {
                "available": True,
                "controls": {
                    "identity": "Localzet Test Player",
                    "title": "Aurora Visual Track 1",
                    "playbackStatus": "Playing",
                },
                "island": {
                    "visible": True,
                    "title": "Aurora Visual Track 1",
                    "accessibleName": "Сейчас воспроизводится: Aurora Visual Track 1",
                },
            },
        ]
        with patch.object(
            visual_agent, "_media_popup_state", side_effect=popup_states,
        ), patch.object(
            visual_agent, "_showing_name_fragment",
            side_effect=AssertionError("media readiness must use Shell's test bus"),
        ), patch.object(
            visual_agent.time, "monotonic", side_effect=[0, 0, 0],
        ), patch.object(visual_agent.time, "sleep"):
            result = visual_agent._wait_test_media()

        self.assertTrue(result["ready"])
        self.assertTrue(result["visible"])
        self.assertEqual(result["island"]["title"], "Aurora Visual Track 1")

    def test_test_media_wait_rejects_stale_or_partial_shell_state(self):
        invalid_states = [
            {
                "available": True,
                "controls": {"identity": "Localzet Test Player"},
                "island": {
                    "visible": True,
                    "title": "Aurora Visual Track 2",
                    "accessibleName": "Сейчас воспроизводится: Aurora Visual Track 2",
                },
            },
            {
                "available": True,
                "controls": {"identity": "Other Player"},
                "island": {
                    "visible": True,
                    "title": "Aurora Visual Track",
                    "accessibleName": "Сейчас воспроизводится: Aurora Visual Track",
                },
            },
            {
                "available": True,
                "controls": {
                    "identity": "Localzet Test Player",
                    "title": "Aurora Visual Track 2",
                    "playbackStatus": "Playing",
                },
                "island": {
                    "visible": True,
                    "title": "Aurora Visual Track 1",
                    "accessibleName": "Сейчас воспроизводится: Aurora Visual Track 1",
                },
            },
        ]
        with patch.object(
            visual_agent, "_media_popup_state", side_effect=invalid_states,
        ), patch.object(
            visual_agent.time, "monotonic", side_effect=[0, 0, 0, 0, 11],
        ), patch.object(visual_agent.time, "sleep"):
            with self.assertRaisesRegex(TimeoutError, "media island state"):
                visual_agent._wait_test_media()

    def test_test_media_wait_requires_playing_status(self):
        paused = {
            "available": True,
            "controls": {
                "identity": "Localzet Test Player",
                "playbackStatus": "Paused",
            },
            "island": {
                "visible": True,
                "title": "Aurora Visual Track",
                "accessibleName": "Сейчас воспроизводится: Aurora Visual Track",
            },
        }
        with patch.object(
            visual_agent, "_media_popup_state", side_effect=[paused, paused],
        ), patch.object(
            visual_agent.time, "monotonic", side_effect=[0, 0, 0, 11],
        ), patch.object(visual_agent.time, "sleep"):
            with self.assertRaisesRegex(TimeoutError, "media island state"):
                visual_agent._wait_test_media()

    def test_paused_media_wait_accepts_numbered_title_and_confirms_shell_state(self):
        paused = {
            "available": True,
            "controls": {
                "identity": "Localzet Test Player",
                "title": "Aurora Visual Track 1",
                "playbackStatus": "Paused",
            },
            "island": {
                "visible": True,
                "title": "Aurora Visual Track 1",
                "accessibleName": "Сейчас воспроизводится: Aurora Visual Track 1",
            },
        }
        with patch.object(
            visual_agent, "_media_popup_state", return_value=paused,
        ), patch.object(
            visual_agent.time, "monotonic", return_value=0,
        ), patch.object(visual_agent.time, "sleep"):
            result = visual_agent._wait_media_paused()

        self.assertTrue(result["ready"])
        self.assertEqual(result["status"], "Paused")
        self.assertEqual(result["title"], "Aurora Visual Track 1")

    def test_media_gone_wait_requires_hidden_island_and_no_active_player(self):
        paused = {
            "available": True,
            "controls": {
                "identity": "Localzet Test Player",
                "playbackStatus": "Paused",
            },
            "island": {
                "visible": True,
                "title": "Aurora Visual Track",
                "accessibleName": "Сейчас воспроизводится: Aurora Visual Track",
            },
        }
        absent = {
            "available": True,
            "controls": None,
            "island": {
                "visible": False,
                "title": "",
                "accessibleName": "Нет активного воспроизведения",
            },
        }
        with patch.object(
            visual_agent, "_media_popup_state", side_effect=[paused, absent],
        ), patch.object(
            visual_agent.time, "monotonic", side_effect=[0, 0, 0],
        ), patch.object(visual_agent.time, "sleep"):
            result = visual_agent._wait_media_gone()

        self.assertTrue(result["ready"])
        self.assertFalse(result["visible"])
        self.assertEqual(result["island"].get("title"), "")

    def test_media_control_wait_requires_every_enabled_action(self):
        expected = {
            "canControl": True,
            "previous": True,
            "playPause": True,
            "next": True,
            "playerDesktopId": "localzet-test-player.desktop",
            "playerIconResolved": True,
        }
        popup_states = [
            {"available": True, "controls": {**expected, "next": False}},
            {"available": True, "controls": {**expected, "playerIconResolved": False}},
            {"available": True, "controls": expected},
        ]
        with patch.object(
            visual_agent, "_media_popup_state", side_effect=popup_states,
        ), patch.object(
            visual_agent.time, "monotonic", side_effect=[0, 0, 0, 0],
        ), patch.object(visual_agent.time, "sleep") as sleep:
            result = visual_agent._wait_media_control_state("enabled")

        self.assertEqual(result["controls"], expected)
        self.assertTrue(result["ready"])
        self.assertEqual(sleep.call_count, 2)

    def test_media_control_wait_requires_all_actions_disabled_when_player_cannot_control(self):
        disabled = {
            "canControl": False,
            "previous": False,
            "playPause": False,
            "next": False,
            "playerDesktopId": "localzet-test-player.desktop",
            "playerIconResolved": True,
        }
        with patch.object(
            visual_agent, "_media_popup_state",
            return_value={"available": True, "controls": disabled},
        ):
            result = visual_agent._wait_media_control_state("disabled")

        self.assertEqual(result["controls"], disabled)

    def test_media_control_uses_the_allowlisted_shell_button_signal(self):
        completed = subprocess.CompletedProcess(
            args=["gdbus"], returncode=0, stdout="(true,)\n", stderr="",
        )
        with patch.object(visual_agent.subprocess, "run", return_value=completed) as run:
            result = visual_agent._select_media_control("next")

        self.assertEqual(result, {"control": "next", "requested": True, "ready": True})
        self.assertEqual(
            run.call_args.args[0][-2:],
            ["org.localzet.VisualTest.MediaControl", "next"],
        )

        completed.stdout = "(false,)\n"
        with patch.object(visual_agent.subprocess, "run", return_value=completed):
            result = visual_agent._select_media_control("next")
        self.assertFalse(result["requested"])

        failed = subprocess.CompletedProcess(
            args=["gdbus"], returncode=1, stdout="",
            stderr="GDBus.Error: org.localzet.Error: control failed",
        )
        with patch.object(visual_agent.subprocess, "run", return_value=failed):
            with self.assertRaisesRegex(RuntimeError, "control failed"):
                visual_agent._select_media_control("next")

    def test_live_iso_boot_arguments_keep_optical_boot(self):
        arguments = visual_script.boot_media_arguments(Path("/tmp/live.iso"), None)

        self.assertEqual(arguments[:2], ["-boot", "order=d"])
        self.assertEqual(arguments[2:], ["-cdrom", "/tmp/live.iso"])

    def test_disposable_disk_boot_discards_guest_writes(self):
        arguments = visual_script.boot_media_arguments(None, Path("/tmp/system.qcow2"))

        self.assertEqual(arguments[:2], ["-boot", "order=c"])
        self.assertEqual(arguments[2], "-drive")
        self.assertIn("format=qcow2", arguments[3])
        self.assertIn("snapshot=on", arguments[3])

    def test_boot_arguments_require_exactly_one_guest_image(self):
        for iso, disk in ((None, None), (Path("/tmp/live.iso"), Path("/tmp/system.qcow2"))):
            with self.subTest(iso=iso, disk=disk):
                with self.assertRaisesRegex(ValueError, "exactly one"):
                    visual_script.boot_media_arguments(iso, disk)

    def test_visual_runner_accepts_release_review_resolutions(self):
        for value, expected in (
            ("1536x1024", (1536, 1024)),
            ("1920x1080", (1920, 1080)),
            ("2560X1440", (2560, 1440)),
        ):
            with self.subTest(value=value):
                self.assertEqual(visual_script.parse_resolution(value), expected)

    def test_visual_runner_rejects_unreviewed_resolutions(self):
        for value in ("", "1920", "1920x1080x2", "1280x720"):
            with self.subTest(value=value), self.assertRaises(
                visual_script.argparse.ArgumentTypeError
            ):
                visual_script.parse_resolution(value)

    def test_scale_capture_covers_core_surfaces_and_restores_guest_display(self):
        class FakeAgent:
            def __init__(self):
                self.calls = []

            def call(self, operation, arguments=None, timeout=45):
                self.calls.append((operation, arguments, timeout))
                if operation == "set_display_scale":
                    return {"scale": 1.5, "ready": True}
                if operation == "restore_display_scale":
                    return {"scale": 1.0, "restored": True}
                if operation == "open_app" and arguments["app"] == "terminal":
                    return {"ready": True, "profile_palette": "Aurora Blue"}
                if operation == "desktop_ready":
                    return {"ready": True, "scene": "desktop"}
                if operation == "open_page":
                    return {"ready": True, "page": arguments["page"]}
                if operation == "open_popup":
                    return {"ready": True, "popup": arguments["popup"]}
                if operation == "wait_popup":
                    return {"ready": True, "popup": arguments["popup"]}
                if operation == "glass_state":
                    return {
                        "ready": True,
                        "attached": True,
                        "gtk_theme": "Localzet-Aurora-Blue",
                        "window_bounds": {"x": 100, "y": 80, "width": 800, "height": 600},
                        "stage_size": [1536, 1024],
                        "surface": {"opacity": 240, "original_opacity": 255},
                        "blur": {
                            "visible": True, "mapped": True,
                            "background_mode": 1, "mode": 1,
                            "radius": visual_script.GLASS_BLUR_RADIUS,
                        },
                    }
                return {"ready": True}

        agent = FakeAgent()
        records = []

        def fake_capture(_qmp, output, name, theme, target_records, readiness):
            record = {
                "file": f"{name}.png",
                "theme": theme,
                "scene": name.removeprefix("blue-"),
                "window_readiness": readiness,
            }
            target_records.append(record)
            return record

        with patch.object(visual_script, "capture", side_effect=fake_capture), \
                patch.object(
                    visual_script, "verify_popup_render", return_value={"ready": True},
                ), \
                patch.object(visual_script, "press"), \
                patch.object(visual_script, "verify_gtk_glass_surface", return_value={}), \
                patch.object(visual_script, "verify_terminal_palette", return_value={}):
            scale, restored = visual_script.capture_display_scale_scenes(
                object(), agent, Path("/tmp/scale"), "150", records,
            )

        self.assertEqual(scale["scale"], 1.5)
        self.assertTrue(restored["restored"])
        self.assertEqual(
            {record["scene"] for record in records},
            {
                "scale-150-desktop", "scale-150-appearance", "scale-150-settings",
                "scale-150-launcher", "scale-150-quick-settings", "scale-150-nautilus",
                "scale-150-terminal", "scale-150-notifications",
                "scale-150-restored-desktop",
            },
        )
        self.assertEqual(agent.calls[-1][0], "desktop_ready")
        self.assertTrue(any(call[0] == "restore_display_scale" for call in agent.calls))

    def test_scale_capture_restores_guest_display_after_capture_failure(self):
        class FakeAgent:
            def __init__(self):
                self.operations = []

            def call(self, operation, _arguments=None, timeout=45):
                self.operations.append(operation)
                if operation == "set_display_scale":
                    return {"scale": 1.25, "ready": True}
                if operation == "restore_display_scale":
                    return {"scale": 1.0, "restored": True}
                return {"ready": True}

        agent = FakeAgent()
        with patch.object(
            visual_script, "capture", side_effect=RuntimeError("capture failed")
        ), self.assertRaisesRegex(RuntimeError, "capture failed"):
            visual_script.capture_display_scale_scenes(
                object(), agent, Path("/tmp/scale"), "125", [],
            )
        self.assertIn("restore_display_scale", agent.operations)

    def test_popup_render_verification_rejects_a_desktop_frame(self):
        from PIL import Image

        with tempfile.TemporaryDirectory() as directory:
            desktop = Path(directory) / "desktop.png"
            popup = Path(directory) / "popup.png"
            Image.new("RGB", (1000, 800), (12, 24, 42)).save(desktop)
            Image.new("RGB", (1000, 800), (12, 24, 42)).save(popup)

            with self.assertRaisesRegex(RuntimeError, "popup is absent"):
                visual_script.verify_popup_render(desktop, popup, "launcher")

    def test_popup_render_verification_accepts_visible_launcher_region(self):
        from PIL import Image, ImageDraw

        with tempfile.TemporaryDirectory() as directory:
            desktop = Path(directory) / "desktop.png"
            popup = Path(directory) / "popup.png"
            Image.new("RGB", (1000, 800), (12, 24, 42)).save(desktop)
            image = Image.new("RGB", (1000, 800), (12, 24, 42))
            ImageDraw.Draw(image).rounded_rectangle(
                (80, 38, 470, 788), radius=12, fill=(50, 70, 95),
            )
            image.save(popup)

            result = visual_script.verify_popup_render(desktop, popup, "launcher")

        self.assertTrue(result["ready"])
        self.assertGreater(result["changed_pixel_ratio"], 0.05)

    def test_notification_render_verification_requires_a_visible_banner(self):
        from PIL import Image, ImageDraw

        with tempfile.TemporaryDirectory() as directory:
            desktop = Path(directory) / "desktop.png"
            notification = Path(directory) / "notification.png"
            Image.new("RGB", (1000, 800), (12, 24, 42)).save(desktop)
            image = Image.new("RGB", (1000, 800), (12, 24, 42))
            ImageDraw.Draw(image).rounded_rectangle(
                (220, 38, 780, 210), radius=16, fill=(50, 70, 95),
            )
            image.save(notification)

            result = visual_script.verify_popup_render(
                desktop, notification, "notification",
            )

            self.assertEqual(result["region"], [140, 32, 860, 260])
            self.assertGreater(result["changed_pixel_ratio"], 0.05)
            with self.assertRaisesRegex(RuntimeError, "popup is absent"):
                visual_script.verify_popup_render(desktop, desktop, "notification")

    def test_notification_capture_dismisses_startup_banner_and_checks_frame(self):
        events = []

        class FakeAgent:
            def call(self, operation, arguments=None):
                events.append(("agent", operation, arguments))
                if operation == "wait_popup":
                    return {"ready": True, "source": "gnome-shell"}
                return {"ready": True}

        def fake_press(_qmp, key):
            events.append(("press", key))

        def fake_capture(_qmp, _output, name, _theme, _records, _ready):
            events.append(("capture", name))
            return {"file": f"{name}.png"}

        def fake_verify(_desktop, _frame, popup):
            events.append(("verify", popup))
            return {"ready": True}

        with (
            patch.object(visual_script, "press", side_effect=fake_press),
            patch.object(visual_script, "capture", side_effect=fake_capture),
            patch.object(visual_script, "verify_popup_render", side_effect=fake_verify),
            patch.object(visual_script.time, "sleep"),
        ):
            result = visual_script.capture_notification_scene(
                object(), FakeAgent(), Path("out"), "blue", "blue-notifications",
                Path("out/blue-desktop.png"), [],
            )

        self.assertEqual(
            events,
            [
                ("press", "esc"),
                ("agent", "notify", None),
                ("agent", "wait_popup", {"popup": "notification"}),
                ("capture", "blue-notifications"),
                ("verify", "notification"),
                ("press", "esc"),
                ("agent", "desktop_ready", None),
            ],
        )
        self.assertEqual(result["popup_render"], {"ready": True})

    def test_guest_wait_notification_requires_visible_header_and_body(self):
        with patch.object(visual_agent, "_accessible_nodes", return_value=[]), \
                patch.object(visual_agent, "_showing_name_fragment", return_value=True):
            ready = visual_agent._wait_popup("notification")

        self.assertEqual(
            ready["visible_controls"],
            ["Localzet Aurora notification", "Aurora visual capture"],
        )
        self.assertTrue(ready["ready"])

    def test_guest_agent_startup_timeout_is_bounded(self):
        self.assertEqual(visual_script.GUEST_AGENT_READY_TIMEOUT, 30)

    def test_appearance_theme_action_uses_its_row_when_button_label_is_generic(self):
        class Action:
            nActions = 1

            def __init__(self):
                self.invoked = False

            def doAction(self, _index):
                self.invoked = True
                return True

        class Node:
            def __init__(self, name, role, children=(), action=None):
                self.name = name
                self.role = role
                self.children = list(children)
                self.action = action
                self.parent = None
                for child in self.children:
                    child.parent = self

            def getRoleName(self):
                return self.role

            def getChildCount(self):
                return len(self.children)

            def getChildAtIndex(self, index):
                return self.children[index]

            def queryAction(self):
                return self.action

        click = Action()
        apply_button = Node("Применить", "push button", action=click)
        blue_row = Node("Aurora Blue", "list item", [apply_button])
        settings = Node("Localzet Settings", "frame", [blue_row])

        with patch.object(
            visual_agent, "_accessible_nodes",
            lambda: [settings, blue_row, apply_button],
        ), \
                patch.object(visual_agent, "_is_showing", lambda _node: True):
            activated = visual_agent._activate_theme("blue")

        self.assertEqual(activated, "Применить")
        self.assertTrue(click.invoked)

    def test_appearance_apply_reports_ready_after_state_and_window_confirmation(self):
        wallpaper = "file:///usr/share/backgrounds/localzet/aurora-purple.webp"
        state = {
            "appearance": "purple",
            "accent_color": "purple",
            "color_scheme": "prefer-dark",
            "icon_theme": "Localzet-Purple",
            "gtk_theme": "Localzet-Aurora-Purple",
            "picture_uri": wallpaper,
            "picture_uri_dark": wallpaper,
            "ptyxis_profile_uuid": "a3d6b7e2186b4b5b92256abcde123456",
            "ptyxis_palette": "Aurora Purple",
        }
        window = {"app": "settings", "title": "Localzet Settings", "ready": True}
        with patch.object(visual_agent, "_activate_theme"), \
                patch.object(visual_agent, "_state", return_value=state), \
                patch.object(visual_agent, "_wait_window", return_value=window):
            result = visual_agent._apply_theme("purple")

        self.assertTrue(result["ready"])
        self.assertEqual(result["state"], state)
        self.assertEqual(result["window"], window)

    def test_appearance_apply_waits_for_terminal_palette_and_all_desktop_settings(self):
        wallpaper = "file:///usr/share/backgrounds/localzet/aurora-purple.webp"
        expected = {
            "appearance": "purple",
            "accent_color": "purple",
            "color_scheme": "prefer-dark",
            "icon_theme": "Localzet-Purple",
            "gtk_theme": "Localzet-Aurora-Purple",
            "picture_uri": wallpaper,
            "picture_uri_dark": wallpaper,
            "ptyxis_profile_uuid": "a3d6b7e2186b4b5b92256abcde123456",
            "ptyxis_palette": "Aurora Purple",
        }
        pending = {**expected, "ptyxis_palette": "Aurora Blue"}
        window = {"app": "settings", "title": "Localzet Settings", "ready": True}
        with patch.object(visual_agent, "_activate_theme"), \
                patch.object(visual_agent, "_state", side_effect=[pending, expected]) as read_state, \
                patch.object(visual_agent, "_wait_window", return_value=window):
            result = visual_agent._apply_theme("purple")

        self.assertEqual(read_state.call_count, 2)
        self.assertEqual(result["state"], expected)

    def test_appearance_apply_allows_palette_before_first_ptyxis_profile(self):
        wallpaper = "file:///usr/share/backgrounds/localzet/aurora-blue.webp"
        state = {
            "appearance": "blue",
            "accent_color": "blue",
            "color_scheme": "prefer-dark",
            "icon_theme": "Localzet",
            "gtk_theme": "Localzet-Aurora-Blue",
            "picture_uri": wallpaper,
            "picture_uri_dark": wallpaper,
            "ptyxis_profile_uuid": None,
            "ptyxis_palette": None,
        }
        window = {"app": "settings", "title": "Localzet Settings", "ready": True}
        with patch.object(visual_agent, "_activate_theme"), \
                patch.object(visual_agent, "_state", return_value=state), \
                patch.object(visual_agent, "_wait_window", return_value=window):
            result = visual_agent._apply_theme("blue")

        self.assertTrue(result["ready"])
        self.assertIsNone(result["state"]["ptyxis_profile_uuid"])

    def test_appearance_restore_accepts_visible_button_label_and_confirms_state(self):
        wallpaper = "file:///usr/share/backgrounds/localzet/aurora-black.webp"
        state = {
            "appearance": "purple",
            "icon_theme": "Adwaita",
            "gtk_theme": "Yaru-dark",
            "picture_uri": wallpaper,
            "picture_uri_dark": wallpaper,
            "color_scheme": "default",
            "restore_point": False,
        }
        window = {"app": "settings", "title": "Localzet Settings", "ready": True}
        with patch.object(visual_agent, "_activate_name") as activate, \
                patch.object(visual_agent, "_state", return_value=state), \
                patch.object(visual_agent, "_wait_window", return_value=window):
            result = visual_agent._restore()

        activate.assert_called_once_with((
            "Восстановить исходные настройки оформления",
            "Восстановить исходный вид",
        ))
        self.assertTrue(result["ready"])
        self.assertEqual(result["state"], state)
        self.assertEqual(result["window"], window)

    def test_terminal_capture_uses_the_selected_ptyxis_profile(self):
        window = {"app": "terminal", "title": "Ptyxis", "ready": True}
        profile_uuid = "a3d6b7e2186b4b5b92256abcde123456"
        profile = type("Profile", (), {
            "get_string": lambda _self, _key: "Aurora Purple",
        })()
        with tempfile.TemporaryDirectory() as directory:
            palette_dir = Path(directory) / "org.gnome.Ptyxis" / "palettes"
            palette_dir.mkdir(parents=True)
            (palette_dir / "Aurora Purple.palette").write_text(
                "[Palette]\nName=Aurora Purple\nBackground=#20112e\n",
                encoding="utf-8",
            )
            with patch.dict("os.environ", {"XDG_DATA_HOME": directory}), \
                patch.object(visual_agent, "_default_profile_uuid", return_value=profile_uuid), \
                patch.object(visual_agent, "_profile_settings", return_value=profile), \
                patch.object(visual_agent.subprocess, "Popen") as launch, \
                patch.object(visual_agent, "_wait_window", return_value=window):
                result = visual_agent._open_app("terminal")

        launch.assert_called_once_with(
            ["ptyxis", "--standalone", "--new-window"],
            close_fds=True,
            start_new_session=True,
        )
        self.assertEqual(result["profile_uuid"], profile_uuid)
        self.assertEqual(result["profile_palette"], "Aurora Purple")
        self.assertEqual(result["palette"]["background"], "#20112e")
        self.assertTrue(result["ready"])

    def test_default_profile_uuid_preserves_compact_value(self):
        profile_uuid = "a3d6b7e2186b4b5b92256abcde123456"
        root = type("RootSettings", (), {
            "get_string": lambda _self, _key: profile_uuid,
        })()
        with patch.object(visual_agent, "_settings", return_value=root):
            self.assertEqual(visual_agent._default_profile_uuid(), profile_uuid)

    def test_profile_settings_preserves_uuid_path_representation(self):
        for profile_uuid in (
            "a3d6b7e2186b4b5b92256abcde123456",
            "a3d6b7e2-186b-4b5b-9225-6abcde123456",
        ):
            with self.subTest(profile_uuid=profile_uuid):
                profile = object()
                with patch.object(
                    visual_agent, "_default_profile_uuid", return_value=profile_uuid,
                ), patch.object(
                    visual_agent, "_settings", return_value=profile,
                ) as settings:
                    self.assertIs(visual_agent._profile_settings(), profile)
                settings.assert_called_once_with(
                    "org.gnome.Ptyxis.Profile",
                    f"/org/gnome/Ptyxis/Profiles/{profile_uuid}/",
                )

    def test_terminal_first_launch_uses_the_default_profile(self):
        window = {"app": "terminal", "title": "Ptyxis", "ready": True}
        with patch.object(visual_agent, "_default_profile_uuid", return_value=None), \
                patch.object(visual_agent, "_profile_settings", return_value=None), \
                patch.object(visual_agent.subprocess, "Popen") as launch, \
                patch.object(visual_agent, "_wait_window", return_value=window):
            result = visual_agent._open_app("terminal")

        launch.assert_called_once_with(
            ["ptyxis", "--standalone", "--new-window"],
            close_fds=True,
            start_new_session=True,
        )
        self.assertIsNone(result["profile_uuid"])
        self.assertIsNone(result["profile_palette"])

    def test_terminal_framebuffer_must_render_the_selected_palette(self):
        result = visual_script.verify_terminal_palette_sample(
            "purple", (32, 17, 46), 4096, 4096,
        )
        self.assertEqual(result["sampled_background"], "#20112e")
        self.assertGreaterEqual(result["dominant_ratio"], 0.90)

        glass_result = visual_script.verify_terminal_palette_sample(
            "blue", (10, 19, 35), 2140, 4096,
        )
        self.assertLess(glass_result["dominant_ratio"], 0.90)
        self.assertEqual(glass_result["sampled_background"], "#0a1323")

        with self.assertRaisesRegex(RuntimeError, "expected #20112e, got #0a1120"):
            visual_script.verify_terminal_palette_sample(
                "purple", (10, 17, 32), 4096, 4096,
            )

    def test_nautilus_framebuffer_limits_wallpaper_bleed_through_surface(self):
        region = visual_script.gtk_glass_sample_region({
            "x": 323, "y": 254, "width": 891, "height": 550,
        })
        result = visual_script.verify_gtk_glass_sample(
            "purple", (0.0, 0.0, 0.0), region,
        )
        self.assertEqual(result["surface"], "Nautilus")
        self.assertEqual(region, (1035, 430, 1055, 450))
        self.assertEqual(result["sample_region"], [1035, 430, 1055, 450])
        spread = max(result["wallpaper_detail_stddev"])
        self.assertLessEqual(spread, 8.0)

        with self.assertRaisesRegex(RuntimeError, "maximum 8.00"):
            visual_script.verify_gtk_glass_sample("black", (10.0, 12.0, 13.0), region)

    def test_nautilus_glass_sample_tracks_window_bounds_and_fails_closed(self):
        region = visual_script.gtk_glass_sample_region({
            "x": 100, "y": 80, "width": 800, "height": 600,
        })
        self.assertEqual(region, (740, 272, 760, 292))
        with self.assertRaisesRegex(RuntimeError, "bounds are missing or invalid"):
            visual_script.gtk_glass_sample_region({})
        with self.assertRaisesRegex(RuntimeError, "outside the framebuffer"):
            visual_script.gtk_glass_sample_region({
                "x": 1400, "y": 80, "width": 200, "height": 600,
            })
        scaled_region = visual_script.gtk_glass_sample_region(
            {"x": 200, "y": 100, "width": 600, "height": 400},
            image_size=(1536, 1024), stage_size=(1024, 683),
        )
        self.assertGreater(scaled_region[0], 1000)

    def test_nautilus_surface_matches_the_selected_aurora_palette(self):
        for theme, color in (
            ("blue", (16, 35, 61)),
            ("purple", (47, 26, 62)),
            ("black", (19, 19, 24)),
        ):
            with self.subTest(theme=theme):
                result = visual_script.verify_gtk_theme_sample(theme, color)
                self.assertEqual(result["sampled_view_rgb"], list(color))

        with self.assertRaisesRegex(RuntimeError, "not Aurora Purple"):
            visual_script.verify_gtk_theme_sample("purple", (16, 35, 61))

        blended = visual_script.verify_gtk_theme_sample(
            "blue", (20, 40, 68), (88, 135, 201),
        )
        self.assertEqual(blended["expected_composite_rgb"], [20, 40, 68])
        with self.assertRaisesRegex(RuntimeError, "not Aurora Blue"):
            visual_script.verify_gtk_theme_sample(
                "blue", (51, 37, 76), (88, 135, 201),
            )

    def test_glass_window_state_requires_mapped_background_blur_and_theme_alpha(self):
        state = {
            "ready": True,
            "attached": True,
            "gtk_theme": "Localzet-Aurora-Purple",
            "window_bounds": {"x": 100, "y": 80, "width": 800, "height": 600},
            "stage_size": [1536, 1024],
            "surface": {"opacity": 240, "original_opacity": 255},
            "blur": {
                "visible": True,
                "mapped": True,
                "background_mode": 1,
                "mode": 1,
                "radius": visual_script.GLASS_BLUR_RADIUS,
            },
        }
        result = visual_script.verify_glass_window_state(state, "purple")
        self.assertEqual(result["surface_opacity"], 240)
        self.assertTrue(result["blur_mapped"])

        invalid = dict(state)
        invalid["surface"] = {**state["surface"], "opacity": 255}
        with self.assertRaisesRegex(RuntimeError, "opacity was not applied"):
            visual_script.verify_glass_window_state(invalid, "purple")

        invalid = dict(state)
        invalid["blur"] = {**state["blur"], "mode": 0}
        with self.assertRaisesRegex(RuntimeError, "glass actors"):
            visual_script.verify_glass_window_state(invalid, "purple")

        invalid["blur"] = {
            **state["blur"], "mode": None, "background_mode": None,
        }
        with self.assertRaisesRegex(RuntimeError, "glass actors"):
            visual_script.verify_glass_window_state(invalid, "purple")

    def test_glass_window_readiness_waits_for_shell_actor_attachment(self):
        state = {
            "ready": True,
            "attached": True,
            "gtk_theme": "Localzet-Aurora-Blue",
            "window_bounds": {"x": 100, "y": 80, "width": 800, "height": 600},
            "stage_size": [1536, 1024],
            "surface": {"opacity": 240, "original_opacity": 255},
            "blur": {
                "visible": True,
                "mapped": True,
                "background_mode": 1,
                "mode": 1,
                "radius": visual_script.GLASS_BLUR_RADIUS,
            },
        }

        class FakeAgent:
            def __init__(self):
                self.states = [
                    {"ready": True, "attached": False},
                    state,
                ]

            def call(self, operation, arguments):
                self.assertion = (operation, arguments)
                return self.states.pop(0)

        agent = FakeAgent()
        with patch.object(visual_script.time, "sleep") as sleep:
            observed, result = visual_script.wait_for_glass_window_state(
                agent, "files", "blue",
            )

        self.assertIs(observed, state)
        self.assertEqual(result["gtk_theme"], "Localzet-Aurora-Blue")
        self.assertEqual(agent.assertion, ("glass_state", {"app": "files"}))
        sleep.assert_called_once_with(0.1)

    def test_glass_dbus_failure_includes_shell_journal_diagnostics(self):
        class FakeAgent:
            def call(self, operation, arguments=None, timeout=45):
                if operation == "glass_state":
                    raise RuntimeError("GlassWindowState failed")
                return {"js_errors": ["TypeError: test diagnostic"]}

        with self.assertRaisesRegex(
            RuntimeError, "TypeError: test diagnostic",
        ):
            visual_script.wait_for_glass_window_state(
                FakeAgent(), "files", "blue",
            )

    def test_glass_blur_gate_rejects_nearly_equal_raster_models(self):
        with self.assertRaisesRegex(RuntimeError, "clearly blurred backdrop"):
            visual_script.verify_blur_model_margin(9.5, 10.0)

        result = visual_script.verify_blur_model_margin(7.5, 10.0)
        self.assertEqual(result["backdrop_blur_pattern_margin"], 2.5)
        self.assertEqual(result["backdrop_blur_pattern_improvement_percent"], 25.0)

    def test_glass_blur_gate_normalizes_margin_for_matter_surfaces(self):
        ratio = visual_script.glass_backdrop_transmission_ratio()
        self.assertAlmostEqual(ratio, 0.60, places=2)
        result = visual_script.verify_blur_model_margin(0.32, 1.13, ratio)
        self.assertEqual(result["backdrop_blur_pattern_margin"], 0.81)
        self.assertAlmostEqual(result["backdrop_transmission_ratio"], ratio, places=3)

        with self.assertRaisesRegex(RuntimeError, "clearly blurred backdrop"):
            visual_script.verify_blur_model_margin(0.60, 1.13, ratio)

    def test_blur_pattern_check_ignores_uniform_color_offset(self):
        import numpy as np

        blurred = np.array([
            [[20, 30, 40], [22, 32, 42], [24, 34, 44]],
            [[21, 31, 41], [23, 33, 43], [25, 35, 45]],
            [[22, 32, 42], [24, 34, 44], [26, 36, 46]],
        ], dtype=float)
        sharp = np.array([
            [[0, 0, 0], [255, 255, 255], [0, 0, 0]],
            [[255, 255, 255], [0, 0, 0], [255, 255, 255]],
            [[0, 0, 0], [255, 255, 255], [0, 0, 0]],
        ], dtype=float)
        actual = blurred + 18

        self.assertEqual(visual_script.backdrop_pattern_rmse(actual, blurred), 0)
        self.assertGreater(
            visual_script.backdrop_pattern_rmse(actual, sharp), 0,
        )

    def test_settings_framebuffer_matches_each_aurora_surface_color(self):
        expected = {
            "blue": (9, 22, 42),
            "purple": (32, 17, 46),
            "black": (12, 12, 15),
        }
        for theme, color in expected.items():
            with self.subTest(theme=theme):
                result = visual_script.verify_settings_surface_sample(theme, color)
                self.assertEqual(result["sampled_rgb"], list(color))

        with self.assertRaisesRegex(RuntimeError, "expected #20112e, got #0a1120"):
            visual_script.verify_settings_surface_sample("purple", (10, 17, 32))

    def test_settings_glass_sample_blends_selected_theme_with_blurred_desktop(self):
        result = visual_script.verify_settings_surface_sample(
            "blue", (17, 31, 51), backdrop_rgb=(80, 100, 120),
        )
        self.assertEqual(result["expected_color"], "#09162a")
        self.assertEqual(result["expected_composite_rgb"], [17, 31, 51])
        self.assertEqual(result["maximum_channel_error"], 0)
        self.assertEqual(result["background_blur_radius"], 14)

    def test_settings_glass_gate_models_css_window_and_native_shell_opacity(self):
        result = visual_script.verify_settings_surface_sample(
            "blue", (11, 28, 53), backdrop_rgb=(26, 72, 135),
        )
        self.assertEqual(result["expected_color"], "#09162a")
        self.assertEqual(result["expected_composite_rgb"], [11, 28, 53])
        self.assertEqual(result["maximum_channel_error"], 0)

        with self.assertRaisesRegex(RuntimeError, "maximum channel error 5"):
            visual_script.verify_settings_surface_sample(
                "blue", (0, 0, 0), backdrop_rgb=(80, 100, 120),
            )

    def test_capture_requires_the_intended_guest_window_to_be_focused(self):
        window = {
            "source": "gnome-shell",
            "visible": True,
            "focused": True,
            "workspace_visible": True,
        }
        readiness = {"ready": True, **window}
        self.assertEqual(
            visual_script.validate_capture_readiness(readiness, "nautilus"),
            readiness,
        )

        for field in ("visible", "focused", "workspace_visible"):
            with self.subTest(field=field):
                stale_window = {**window, field: False}
                with self.assertRaisesRegex(RuntimeError, "visible and focused"):
                    visual_script.validate_capture_readiness(
                        {"ready": True, **stale_window}, "nautilus",
                    )

    @patch("qemu_accel.os.access", return_value=True)
    def test_auto_uses_kvm_when_device_is_accessible(self, access):
        self.assertEqual(choose_acceleration("auto"), "kvm")
        access.assert_called_once()

    @patch("qemu_accel.os.access", return_value=False)
    def test_auto_refuses_tcg_without_kvm_access(self, access):
        with self.assertRaisesRegex(ValueError, "CPU-heavy TCG"):
            choose_acceleration("auto")
        access.assert_called_once()

    @patch("qemu_accel.os.access")
    def test_explicit_acceleration_does_not_depend_on_probe(self, access):
        self.assertEqual(choose_acceleration("tcg"), "tcg")
        access.assert_not_called()

    @patch("qemu_accel.os.access", return_value=True)
    def test_explicit_kvm_checks_device_access(self, access):
        self.assertEqual(choose_acceleration("kvm"), "kvm")
        access.assert_called_once()

    def test_visual_guest_control_uses_a_strict_allowlist(self):
        agent = runpy.run_path(str(ROOT / "scripts/gnome-visual-test-agent.py"))
        validate = agent["validate_request"]

        self.assertEqual(
            validate({"id": 3, "op": "select_theme", "args": {"theme": "blue"}}),
            (3, "select_theme", {"theme": "blue"}),
        )
        self.assertEqual(
            validate({"id": 5, "op": "open_popup", "args": {"popup": "launcher"}}),
            (5, "open_popup", {"popup": "launcher"}),
        )
        self.assertEqual(
            validate({"id": 11, "op": "open_popup", "args": {"popup": "media"}}),
            (11, "open_popup", {"popup": "media"}),
        )
        self.assertEqual(
            validate({"id": 12, "op": "media_control", "args": {"control": "next"}}),
            (12, "media_control", {"control": "next"}),
        )
        self.assertEqual(
            validate({"id": 13, "op": "start_test_media", "args": {}}),
            (13, "start_test_media", {}),
        )
        self.assertEqual(
            validate({"id": 14, "op": "start_test_media_uncontrollable", "args": {}}),
            (14, "start_test_media_uncontrollable", {}),
        )
        self.assertEqual(
            validate({"id": 15, "op": "wait_media_control_state", "args": {"state": "disabled"}}),
            (15, "wait_media_control_state", {"state": "disabled"}),
        )
        self.assertEqual(
            validate({"id": 10, "op": "wait_popup", "args": {"popup": "notification"}}),
            (10, "wait_popup", {"popup": "notification"}),
        )
        self.assertEqual(
            validate({"id": 6, "op": "close_app", "args": {"app": "terminal"}}),
            (6, "close_app", {"app": "terminal"}),
        )
        self.assertEqual(
            validate({"id": 7, "op": "set_display_scale", "args": {"scale": "150"}}),
            (7, "set_display_scale", {"scale": "150"}),
        )
        for request in (
            {"id": 4, "op": "run", "args": {"command": "gsettings get"}},
            {"id": 4, "op": "open_app", "args": {"app": "shell"}},
            {"id": 4, "op": "select_theme", "args": {"theme": "ubuntu"}},
            {"id": 4, "op": "media_control", "args": {"control": "shell"}},
            {"id": 4, "op": "wait_media_control_state", "args": {"state": "maybe"}},
            {"id": 4, "op": "state", "args": {"path": "/etc/passwd"}},
            {"id": 6, "op": "open_popup", "args": {"popup": "notification"}},
            {"id": 7, "op": "set_display_scale", "args": {"scale": "100"}},
            {"id": 8, "op": "set_display_scale", "args": {"scale": "250"}},
            {"id": 9, "op": "set_display_scale", "args": {"scale": "1.5"}},
        ):
            with self.subTest(request=request), self.assertRaises(agent["RequestError"]):
                validate(request)

    def test_guest_scale_plan_keeps_monitor_placement_and_uses_current_modes(self):
        logical = [(0, 0, 1.0, 0, True, [("VIRTUAL-1", "vendor", "model", "")], {})]

        result = visual_agent._scaled_logical_monitors(
            logical, {"VIRTUAL-1": "mode-1920x1080"}, 1.5,
        )

        self.assertEqual(
            result,
            [(0, 0, 1.5, 0, True, [("VIRTUAL-1", "mode-1920x1080", {})])],
        )
        self.assertEqual(
            len(result[0]), 6,
            "ApplyMonitorsConfig omits GetCurrentState logical monitor properties",
        )
        self.assertEqual(
            visual_agent.APPLY_MONITORS_CONFIG_SIGNATURE,
            "(uua(iiduba(ssa{sv}))a{sv})",
        )

    def test_guest_scale_plan_rejects_non_single_monitor_layout(self):
        with self.assertRaisesRegex(RuntimeError, "one virtual monitor"):
            visual_agent._scaled_logical_monitors([], {}, 1.5)

    def test_shell_popup_action_is_allowlisted_and_confirmed(self):
        opened = type("Completed", (), {"stdout": "(true,)\n"})()
        state = {
            "available": True,
            "is_open": True,
            "visible": True,
            "opacity": 255,
            "x": 0,
            "y": 35,
            "width": 460,
            "height": 800,
        }
        popup_state = type(
            "Completed",
            (),
            {"stdout": f"({json.dumps(json.dumps(state))},)\n"},
        )()
        with patch.object(
            visual_agent.subprocess, "run", side_effect=[opened, popup_state]
        ) as run, patch.object(visual_agent.time, "sleep"):
            result = visual_agent._open_popup("launcher")

        self.assertEqual(run.call_count, 2)
        self.assertEqual(
            run.call_args_list[0].args[0][-1],
            "org.localzet.VisualTest.OpenLauncher",
        )
        self.assertEqual(
            run.call_args_list[1].args[0][-2:],
            ["org.localzet.VisualTest.PopupState", "launcher"],
        )
        self.assertTrue(result["ready"])
        self.assertEqual(result["popup"], "launcher")
        self.assertEqual(result["action"], "OpenLauncher")
        self.assertEqual(result["popup_state"], state)

    def test_shell_popup_action_rejects_an_invisible_popup_actor(self):
        opened = type("Completed", (), {"stdout": "(true,)\n"})()
        hidden_state = {
            "available": True,
            "is_open": True,
            "visible": False,
            "opacity": 0,
            "x": 0,
            "y": 35,
            "width": 460,
            "height": 800,
        }
        popup_state = type(
            "Completed",
            (),
            {"stdout": f"({json.dumps(json.dumps(hidden_state))},)\n"},
        )()
        with patch.object(
            visual_agent.subprocess, "run", side_effect=[opened, popup_state]
        ), patch.object(
            visual_agent.time, "monotonic", side_effect=[0, 1, 6]
        ), patch.object(visual_agent.time, "sleep"):
            with self.assertRaisesRegex(RuntimeError, "did not become visible"):
                visual_agent._open_popup("launcher")

    def test_quick_settings_readiness_is_confirmed_by_framebuffer_when_actor_has_no_size(self):
        opened = type("Completed", (), {"stdout": "(true,)\n"})()
        popup_state = {
            "available": True,
            "is_open": True,
            "visible": True,
            "opacity": 255,
            "x": 0,
            "y": 0,
            "width": 0,
            "height": 0,
        }
        state_result = type(
            "Completed",
            (),
            {"stdout": f"({json.dumps(json.dumps(popup_state))},)\n"},
        )()
        with patch.object(
            visual_agent.subprocess, "run", side_effect=[opened, state_result]
        ), patch.object(visual_agent.time, "sleep"):
            ready = visual_agent._open_popup("quick_settings")

        self.assertTrue(ready["ready"])
        self.assertEqual(ready["popup_state"]["width"], 0)

    def test_shell_popup_action_rejects_unconfirmed_open_state(self):
        completed = type("Completed", (), {"stdout": "(false,)\n"})()
        with patch.object(visual_agent.subprocess, "run", return_value=completed):
            with self.assertRaisesRegex(RuntimeError, "did not report an open state"):
                visual_agent._open_popup("launcher")

    def test_visual_runner_does_not_type_commands_and_uses_virtio_control(self):
        source = SCRIPT.read_text(encoding="utf-8")
        self.assertNotIn("type_text", source)
        self.assertNotIn('press(qmp, "alt", "f4")', source)
        self.assertNotIn("live-appearance-verify.py", source)
        self.assertIn('"virtserialport,chardev=visual-control,name=org.localzet.visual-test"', source)
        self.assertIn('agent.call("open_popup", {"popup": "launcher"})', source)
        self.assertIn('agent.call("open_popup", {"popup": "quick_settings"})', source)
        self.assertIn('agent.call("close_app", {"app": "terminal"})', source)
        self.assertIn('qmp.execute("screendump"', source)

    def test_guest_control_uses_structured_request_and_response_lines(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "visual-control.sock"
            listener = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            listener.bind(str(path))
            listener.listen(1)
            errors = []

            def serve():
                try:
                    connection, _ = listener.accept()
                    with connection:
                        greeting = json.dumps({
                            "event": "ready", "protocol": 1, "wayland": True,
                        }).encode() + b"\n"
                        connection.sendall(greeting[:12])
                        time.sleep(0.01)
                        connection.sendall(greeting[12:])
                        buffer = bytearray()
                        while b"\n" not in buffer:
                            buffer.extend(connection.recv(4096))
                        request = json.loads(bytes(buffer).split(b"\n", 1)[0])
                        response = json.dumps({
                            "id": request["id"],
                            "ok": True,
                            "result": {"scene": "desktop", "ready": True},
                        }).encode() + b"\n"
                        connection.sendall(response)
                except Exception as error:
                    errors.append(error)
                finally:
                    listener.close()

            server = Thread(target=serve, daemon=True)
            server.start()
            control = visual_script.GuestControl(path, timeout=2)
            try:
                greeting = control.wait_ready(timeout=2)
                result = control.call("desktop_ready", timeout=2)
            finally:
                control.close()
            server.join(timeout=2)

        self.assertFalse(errors)
        self.assertEqual(greeting["protocol"], 1)
        self.assertEqual(result, {"scene": "desktop", "ready": True})

    def test_guest_window_readiness_requires_a_showing_window(self):
        class Window:
            name = "Localzet Settings"

            @staticmethod
            def getRoleName():
                return "frame"

        with patch.object(visual_agent, "_accessible_nodes", lambda: [Window()]), \
                patch.object(visual_agent, "_is_showing", lambda _node: False):
            self.assertIsNone(visual_agent._find_window("settings"))

        with patch.object(visual_agent, "_accessible_nodes", lambda: [Window()]), \
                patch.object(visual_agent, "_is_showing", lambda _node: True):
            self.assertTrue(visual_agent._find_window("settings")["ready"])

    def test_guest_window_readiness_can_use_gnome_window_state(self):
        with patch.object(visual_agent, "_find_window", return_value=None), \
                patch.object(visual_agent, "_shell_window_title", return_value="Ptyxis"):
            window = visual_agent._wait_window("terminal")

        self.assertEqual(window["title"], "Ptyxis")
        self.assertEqual(window["source"], "gnome-shell")
        self.assertTrue(window["ready"])

    def test_nautilus_capture_has_visible_standard_folder_icons(self):
        with tempfile.TemporaryDirectory() as directory:
            entries = visual_agent.prepare_nautilus_icon_fixtures(Path(directory))
            self.assertEqual(
                entries,
                [
                    "Desktop", "Documents", "Downloads", "Music", "Pictures",
                    "Videos", "Aurora sample.txt",
                ],
            )
            self.assertTrue((Path(directory) / "Documents").is_dir())
            self.assertTrue(
                (Path(directory) / "Aurora sample.txt").is_file()
            )

    def test_nautilus_capture_requires_real_folder_and_file_labels(self):
        window = {"icon_gallery": ["Documents", "Aurora sample.txt"]}
        visual_script.validate_icon_gallery_capture(
            window,
            "blue-nautilus",
            "home documents downloads aurora sample txt",
        )
        with self.assertRaisesRegex(RuntimeError, "standard folder/file entries"):
            visual_script.validate_icon_gallery_capture(
                window,
                "blue-nautilus",
                "home downloads aurora sample txt",
            )

    def test_gnome_window_query_uses_only_allowlisted_app_names(self):
        with self.assertRaisesRegex(visual_agent.RequestError, "unsupported application"):
            visual_agent._shell_window_title("arbitrary")

        completed = type("Completed", (), {"stdout": "('Ptyxis',)\n"})()
        with patch.object(visual_agent.subprocess, "run", return_value=completed) as run:
            self.assertEqual(visual_agent._shell_window_title("terminal"), "Ptyxis")

        args = run.call_args.args[0]
        self.assertEqual(args[-2:], ["org.localzet.VisualTest.FindWindow", "terminal"])

    def test_glass_state_query_uses_allowlisted_app_and_parses_json_object(self):
        state = {
            "app": "files",
            "wm_class": "org.gnome.Nautilus",
            "gtk_theme": "Localzet-Aurora-Blue",
            "attached": True,
            "surface_opacity": 255,
            "label": "Домашняя папка",
        }
        payload = json.dumps(state, ensure_ascii=False, separators=(",", ":"))
        completed = type("Completed", (), {"stdout": repr((payload,)) + "\n"})()

        with patch.object(visual_agent.subprocess, "run", return_value=completed) as run:
            result = visual_agent._shell_window_glass_state("files")

        self.assertEqual(result, state)
        args = run.call_args.args[0]
        self.assertEqual(
            args[-2:],
            ["org.localzet.VisualTest.GlassWindowState", "files"],
        )
        self.assertEqual(run.call_args.kwargs["timeout"], 5)

    def test_glass_state_query_rejects_unallowlisted_app_without_dbus_call(self):
        with patch.object(visual_agent.subprocess, "run") as run:
            with self.assertRaisesRegex(
                visual_agent.RequestError, "unsupported application",
            ):
                visual_agent._shell_window_glass_state("arbitrary")

        run.assert_not_called()

    def test_glass_state_query_rejects_malformed_gdbus_tuple(self):
        malformed_outputs = (
            "not a tuple\n",
            "()\n",
            "('{}', '{}')\n",
            "(1,)\n",
        )
        for output in malformed_outputs:
            with self.subTest(output=output):
                completed = type("Completed", (), {"stdout": output})()
                with patch.object(
                    visual_agent.subprocess, "run", return_value=completed,
                ):
                    with self.assertRaises(RuntimeError):
                        visual_agent._shell_window_glass_state("files")

    def test_glass_state_query_rejects_invalid_json_and_non_object_json(self):
        for payload in ("{broken", "[]", '"state"', "null", "42"):
            with self.subTest(payload=payload):
                completed = type(
                    "Completed", (), {"stdout": repr((payload,)) + "\n"},
                )()
                with patch.object(
                    visual_agent.subprocess, "run", return_value=completed,
                ):
                    with self.assertRaises(RuntimeError):
                        visual_agent._shell_window_glass_state("files")

    def test_guest_close_app_confirms_the_window_is_gone(self):
        completed = type("Completed", (), {"stdout": "(true,)\n"})()
        with patch.object(visual_agent.subprocess, "run", return_value=completed) as run, \
                patch.object(
                    visual_agent,
                    "_shell_window_title",
                    side_effect=["Ptyxis", None],
                ) as find_window:
            with patch.object(visual_agent.time, "sleep"):
                result = visual_agent._close_app("terminal")

        self.assertEqual(result, {"app": "terminal", "closed": True, "ready": True})
        self.assertEqual(find_window.call_count, 2)
        self.assertEqual(
            run.call_args.args[0][-2:],
            ["org.localzet.VisualTest.CloseWindow", "terminal"],
        )

    def test_guest_close_app_rejects_an_unconfirmed_close_request(self):
        completed = type("Completed", (), {"stdout": "(false,)\n"})()
        with patch.object(visual_agent.subprocess, "run", return_value=completed):
            with self.assertRaisesRegex(RuntimeError, "did not request closing"):
                visual_agent._close_app("settings")

    def test_desktop_readiness_requires_local_wallpaper_and_visible_dock(self):
        with tempfile.TemporaryDirectory() as directory:
            wallpaper = Path(directory) / "aurora-blue.webp"
            wallpaper.touch()
            state = {
                "picture_uri": wallpaper.as_uri(),
                "icon_theme": "Localzet",
            }
            dock_launcher = object()
            with patch.object(visual_agent, "_state", lambda: state), \
                    patch.object(visual_agent, "_find_name", lambda _names: dock_launcher), \
                    patch.object(visual_agent, "_node_name", lambda _node: "Приложения"):
                ready = visual_agent._desktop_ready()

            self.assertTrue(ready["ready"])
            self.assertEqual(ready["wallpaper_uri"], wallpaper.as_uri())
            self.assertEqual(ready["dock_launcher"], "Приложения")

            with patch.object(visual_agent, "_state", lambda: state), \
                    patch.object(visual_agent, "_find_name", lambda _names: None), \
                    patch.object(visual_agent, "DOCK_READY_TIMEOUT", 0):
                with self.assertRaisesRegex(RuntimeError, "Dock launcher"):
                    visual_agent._desktop_ready()

    def test_desktop_readiness_waits_until_dock_is_accessible(self):
        with tempfile.TemporaryDirectory() as directory:
            wallpaper = Path(directory) / "aurora-blue.webp"
            wallpaper.touch()
            state = {"picture_uri": wallpaper.as_uri(), "icon_theme": "Localzet"}
            dock_launcher = object()
            with patch.object(visual_agent, "_state", lambda: state), \
                    patch.object(
                        visual_agent,
                        "_find_name",
                        side_effect=[None, None, dock_launcher],
                    ) as find_name, \
                    patch.object(visual_agent, "_node_name", lambda _node: "Приложения"), \
                    patch.object(visual_agent.time, "sleep") as sleep:
                ready = visual_agent._desktop_ready()

        self.assertTrue(ready["ready"])
        self.assertEqual(find_name.call_count, 3)
        self.assertEqual(sleep.call_count, 2)


if __name__ == "__main__":
    unittest.main()

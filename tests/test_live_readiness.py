import importlib.util
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

SOURCE = Path(__file__).resolve().parents[1] / "packaging/live/localzet-live-ready.py"
sys.path.insert(0, str(SOURCE.parents[2] / "scripts"))
from qemu_serial import has_serial_marker, normalized_serial_lines, serial_integer

spec = importlib.util.spec_from_file_location("live_readiness", SOURCE)
probe = importlib.util.module_from_spec(spec)
spec.loader.exec_module(probe)


class LiveReadinessTests(unittest.TestCase):
    def test_live_readiness_and_visual_agent_units_require_visual_boot_flag(self):
        root = SOURCE.parents[2]
        for unit in (
            "packaging/live/localzet-live-ready.service",
            "packaging/live/localzet-visual-test-agent.service",
        ):
            with self.subTest(unit=unit):
                self.assertIn(
                    "ConditionKernelCommandLine=localzet.visual-test=1",
                    (root / unit).read_text(encoding="utf-8"),
                )

    def test_ready_serial_messages_terminate_an_existing_console_prompt(self):
        vt_marker, ready_marker = probe.serial_ready_messages(2)
        serial = b"Ubuntu ttyS0 login: " + vt_marker + ready_marker

        lines = normalized_serial_lines(serial)
        self.assertIn(b"Ubuntu ttyS0 login: ", lines)
        self.assertEqual(serial_integer(serial, b"LOCALZET_LIVE_GRAPHICAL_VT"), 2)
        self.assertTrue(has_serial_marker(serial, b"LOCALZET_LIVE_READY"))

    def check_session(self, properties, shell=True, active_vt=None):
        current_vt = [active_vt or f"tty{properties.get('VTNr', '2')}"]

        def read_text(path):
            if str(path) == "/proc/cmdline":
                return "boot=casper localzet.visual-test=1"
            if str(path) == "/etc/os-release":
                return "ID=localzet"
            if str(path) == "/sys/class/tty/tty0/active":
                return current_vt[0]
            raise AssertionError(path)

        class FakePath:
            def __init__(self, path):
                self.path = path

            def read_text(self):
                return read_text(self.path)

        def command(*args):
            if args[0] == "findmnt":
                return "overlay"
            if args[0] == "systemctl":
                return "active"
            if args[0] == "pgrep":
                return "123" if shell else ""
            if args[:2] == ("loginctl", "activate"):
                current_vt[0] = f"tty{properties.get('VTNr', '')}"
                return ""
            if args[1] == "list-sessions":
                return "1 1000 localzet seat0"
            if args[1] == "show-session":
                return "\n".join(f"{k}={v}" for k, v in properties.items())
            raise AssertionError(args)
        with patch.object(probe, "Path", FakePath), \
                patch.object(probe, "run", side_effect=command):
            return probe.readiness()

    def properties(self, **overrides):
        result = dict(Name="localzet", Active="yes", Type="wayland",
                      Class="user", Remote="no", Seat="seat0", Desktop="",
                      VTNr="9")
        result.update(overrides)
        return result

    def test_real_local_session_without_desktop_metadata(self):
        self.assertEqual(self.check_session(self.properties()), 9)

    def test_readiness_probe_is_opt_in_for_visual_test_boots(self):
        with patch.object(probe, "Path") as path_type:
            path_type.return_value.read_text.return_value = "boot=casper"
            self.assertEqual(probe.readiness(), "not-visual-test")

    def test_graphical_vt_comes_from_active_logind_session(self):
        self.assertEqual(self.check_session(self.properties(VTNr="7")), 7)

    def test_inactive_graphical_vt_is_activated_from_logind_session(self):
        self.assertEqual(
            self.check_session(self.properties(VTNr="7"), active_vt="tty1"),
            7,
        )

    def test_missing_graphical_vt_keeps_readiness_false(self):
        self.assertEqual(
            self.check_session(self.properties(VTNr="")),
            "active-gnome-wayland-session-vtnr-unavailable",
        )

    def test_missing_compositor(self):
        self.assertIn('"gnome_shell":false', self.check_session(self.properties(), shell=False))

    def test_wrong_session_type(self):
        self.assertIsNotNone(self.check_session(self.properties(Type="tty")))

    def test_remote_and_greeter_sessions(self):
        for changes in ({"Remote": "yes"}, {"Class": "greeter"}, {"Name": "gdm"},
                        {"Seat": ""}, {"Active": "no"}):
            with self.subTest(changes=changes):
                self.assertIsNotNone(self.check_session(self.properties(**changes)))

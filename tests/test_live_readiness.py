import importlib.util
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import patch

SOURCE = Path(__file__).resolve().parents[1] / "packaging/live/localzet-live-ready.py"
spec = importlib.util.spec_from_file_location("live_readiness", SOURCE)
probe = importlib.util.module_from_spec(spec)
spec.loader.exec_module(probe)


class LiveReadinessTests(unittest.TestCase):
    def check_session(self, properties, shell=True):
        def command(*args):
            if args[0] == "findmnt":
                return "overlay"
            if args[0] == "systemctl":
                return "active"
            if args[0] == "pgrep":
                return "123" if shell else ""
            if args[1] == "list-sessions":
                return "1 1000 localzet seat0"
            if args[1] == "show-session":
                return "\n".join(f"{k}={v}" for k, v in properties.items())
            raise AssertionError(args)
        with patch.object(probe.Path, "read_text", side_effect=[
            "boot=casper", "ID=localzet"
        ]), patch.object(probe, "run", side_effect=command), patch.object(
            probe, "session_ready", return_value=None
        ):
            return probe.readiness()

    def properties(self, **overrides):
        result = dict(Name="localzet", Active="yes", Type="wayland",
                      Class="user", Remote="no", Seat="seat0", Desktop="")
        result.update(overrides)
        return result

    def test_real_local_session_without_desktop_metadata(self):
        self.assertIsNone(self.check_session(self.properties()))

    def test_missing_compositor(self):
        self.assertIn('"gnome_shell":false', self.check_session(self.properties(), shell=False))

    def test_wrong_session_type(self):
        self.assertIsNotNone(self.check_session(self.properties(Type="tty")))

    def test_remote_and_greeter_sessions(self):
        for changes in ({"Remote": "yes"}, {"Class": "greeter"}, {"Name": "gdm"},
                        {"Seat": ""}, {"Active": "no"}):
            with self.subTest(changes=changes):
                self.assertIsNotNone(self.check_session(self.properties(**changes)))

    def test_requires_running_gnome_session_and_active_aurora_extension(self):
        account = SimpleNamespace(pw_uid=1000, pw_gid=1000, pw_dir="/home/localzet")
        with patch.object(probe.pwd, "getpwnam", return_value=account), \
             patch.object(probe.Path, "exists", return_value=True), \
             patch.object(probe, "run", side_effect=[
                 "(true,)", "localzet-shell@localzet.com\nubuntu-appindicators@ubuntu.com"
             ]) as run:
            self.assertIsNone(probe.session_ready())
        self.assertEqual(run.call_count, 2)
        first = run.call_args_list[0].args
        second = run.call_args_list[1].args
        self.assertIn("org.gnome.SessionManager", first)
        self.assertTrue(any(argument.endswith("IsSessionRunning") for argument in first))
        self.assertIn("gnome-extensions", second)
        self.assertIn("--active", second)

    def test_rejects_greeter_or_starting_session(self):
        account = SimpleNamespace(pw_uid=1000, pw_gid=1000, pw_dir="/home/localzet")
        with patch.object(probe.pwd, "getpwnam", return_value=account), \
             patch.object(probe.Path, "exists", return_value=True), \
             patch.object(probe, "run", return_value="(false,)"):
            self.assertEqual(probe.session_ready(), "gnome-session-not-running")

    def test_requires_aurora_extension_after_session_manager_is_running(self):
        account = SimpleNamespace(pw_uid=1000, pw_gid=1000, pw_dir="/home/localzet")
        with patch.object(probe.pwd, "getpwnam", return_value=account), \
             patch.object(probe.Path, "exists", return_value=True), \
             patch.object(probe, "run", side_effect=["(true,)", "ubuntu-appindicators@ubuntu.com"]):
            self.assertEqual(probe.session_ready(), "aurora-extension-not-active")

    def test_live_probe_is_bounded_and_reports_diagnostics(self):
        source = SOURCE.read_text()
        service = (SOURCE.parent / "localzet-live-ready.service").read_text()
        self.assertIn("deadline = time.monotonic() + 420", source)
        self.assertIn("diagnostic_snapshot()", source)
        self.assertIn("TimeoutStartSec=540", service)
        self.assertIn("ProtectHome=read-only", service)
        self.assertNotIn("org.gnome.Shell.Peer.Ping", source)


if __name__ == "__main__":
    unittest.main()

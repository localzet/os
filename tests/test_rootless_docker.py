import unittest
from unittest.mock import patch, MagicMock, call
from pathlib import Path
from localzet import rootless_docker as r
from localzet.containers import EngineError


class RootlessTests(unittest.TestCase):
    def test_subordinate_range(self):
        self.assertTrue(r.has_range("alice:100000:65536", "alice", 1000))
        self.assertTrue(r.has_range("1000:100000:65536", "alice", 1000))
        for value in ("other:100000:65536", "alice:0:65536", "alice:100000:65535", "alice:x:65536", "alice:4294967000:65536"):
            self.assertFalse(r.has_range(value, "alice", 1000))

    def test_invalid_action_and_root(self):
        with self.assertRaises(ValueError):
            r.change("restart")
        with patch.object(r.os, "geteuid", return_value=0):
            with self.assertRaises(EngineError):
                r.change("start")

    def test_stop_only_fixed_unit(self):
        with patch.object(r, "_preflight"), patch.object(r, "_ctl", side_effect=["active", ""]) as ctl:
            self.assertEqual(r.change("stop"), "остановлен")
            self.assertEqual(ctl.call_args_list, [
                call("show", r.UNIT, "--property=ActiveState", "--value"),
                call("stop", r.UNIT),
            ])

    def test_stop_is_idempotent_for_inactive_or_failed_unit(self):
        for state in ("inactive", "failed"):
            with self.subTest(state=state), patch.object(r, "_preflight"), patch.object(r, "_ctl", return_value=state) as ctl:
                self.assertEqual(r.change("stop"), "остановлен")
                ctl.assert_called_once_with("show", r.UNIT, "--property=ActiveState", "--value")

    def test_start_verifies_real_security_option(self):
        socket = MagicMock(spec=Path)
        socket.exists.return_value = False
        socket.is_symlink.return_value = False
        with patch.object(r, "_preflight", return_value=socket), patch.object(r.Path, "is_file", return_value=True), patch.object(r.os, "access", return_value=True), patch.object(r.Path, "read_text", return_value="alice:100000:65536"), patch.object(r.pwd, "getpwuid", return_value=MagicMock(pw_name="alice")), patch.object(r, "_ctl", side_effect=["not-found", "inactive", ""]) as ctl, patch.object(r, "Engine") as engine:
            engine.return_value._run.return_value = '["name=rootless","name=seccomp"]'
            self.assertEqual(r.change("start"), "rootless подтверждён")
            ctl.assert_called_with("start", r.UNIT)

    def test_cold_start_retries_only_one_failed_inactive_unit(self):
        socket = MagicMock(spec=Path)
        socket.exists.return_value = socket.is_symlink.return_value = False
        with patch.object(r, "_ctl", side_effect=[EngineError("cold start"), "failed", "0", "", ""]) as ctl:
            r.start_unit(socket)
            self.assertEqual(ctl.call_count, 5)
            ctl.assert_called_with("start", r.UNIT)

    def test_cold_start_never_retries_foreign_socket(self):
        socket = MagicMock(spec=Path)
        socket.exists.return_value = True
        with patch.object(r, "_ctl", side_effect=[EngineError("cold start"), "failed", "0"]) as ctl:
            with self.assertRaises(EngineError):
                r.start_unit(socket)
            self.assertEqual(ctl.call_count, 3)

    def test_cold_start_never_retries_active_or_remaining_process(self):
        socket = MagicMock(spec=Path)
        for states in (["active"], ["failed", "123"]):
            with patch.object(r, "_ctl", side_effect=[EngineError("start"), *states]) as ctl:
                with self.assertRaises(EngineError):
                    r.start_unit(socket)
                self.assertEqual(ctl.call_count, 1 + len(states))

    def test_second_failure_is_not_retried(self):
        socket = MagicMock(spec=Path)
        socket.exists.return_value = socket.is_symlink.return_value = False
        with patch.object(r, "_ctl", side_effect=[EngineError("first"), "failed", "0", "", EngineError("second")]) as ctl:
            with self.assertRaisesRegex(EngineError, "second"):
                r.start_unit(socket)
            self.assertEqual(ctl.call_count, 5)

class RootlessGtkTests(unittest.TestCase):
    def test_rootless_gtk_exercises_real_metrics_and_logs_in_aurora_dark_mode(self):
        smoke = Path("scripts/ci/containers-rootless-smoke.sh").read_text()
        gtk = Path("scripts/ci/containers-rootless-gtk.py").read_text()
        self.assertIn("ADW_DEBUG_COLOR_SCHEME=prefer-dark", smoke)
        self.assertIn('app.metrics_button.emit("clicked")', gtk)
        self.assertIn('app.logs_button.emit("clicked")', gtk)
        self.assertIn('"CPU:", "Память:", "Сеть:", "Диск:", "Процессы:"', gtk)
        self.assertIn('"localzet-rootless-ready"', gtk)
        self.assertIn('capture("rootless-metrics")', gtk)
        self.assertIn('capture("rootless-logs")', gtk)


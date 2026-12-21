"""Exercise the actual chooser methods without a host GTK session or disk access."""

import importlib.util
import json
import sys
import unittest
from pathlib import Path
from unittest.mock import MagicMock, Mock, patch


class ApplicationStub:
    def __init__(self, **kwargs):
        pass


def load_chooser():
    # Keep the application class real so an undefined signal callback fails here.
    gi = MagicMock()
    gi.repository.Adw.Application = ApplicationStub
    gi.repository.Gtk.Entry.side_effect = lambda: MagicMock()
    gi.repository.Gtk.ListBoxRow.side_effect = lambda: MagicMock()
    path = Path(__file__).with_name("localzet-installer.py")
    spec = importlib.util.spec_from_file_location("live_chooser", path)
    module = importlib.util.module_from_spec(spec)
    with patch.dict(sys.modules, {"gi": gi, "gi.repository": gi.repository}):
        spec.loader.exec_module(module)
    return module


class InstallerChooserTests(unittest.TestCase):
    def setUp(self):
        self.module = load_chooser()
        self.app = self.module.InstallerChooser()
        self.app._run_async = Mock()
        self.app.do_activate()

    def test_activation_connects_the_wipe_and_account_signals_before_inventory(self):
        app = self.app
        app.acknowledgement.connect.assert_called_once_with("toggled", app._refresh_action_state)
        for entry in (app.real_name, app.username, app.password, app.password_confirmation):
            entry.connect.assert_called_once_with("changed", app._refresh_action_state)
        app.action.connect.assert_called_once_with("clicked", app._on_prepare)
        app.window.present.assert_called_once_with()
        app._run_async.assert_called_once()
        app._refresh_action_state(app.username)
        app.action.set_sensitive.assert_called_with(False)

    def test_prepare_maps_a_fixed_helper_code_but_never_copies_stderr(self):
        body = json.dumps({"status": "rejected", "diagnostic_code": "review-backend-error"}).encode()
        with patch.object(self.module.subprocess, "run",
                          return_value=Mock(returncode=2, stdout=body, stderr=b"private message")):
            with self.assertRaises(RuntimeError) as caught:
                self.module.call_helper(["prepare"], {}, privileged=True)
        self.assertEqual(str(caught.exception),
                         self.module.PREPARE_DIAGNOSTIC_LABEL.format("review-backend-error"))

    def test_unknown_malformed_or_extended_prepare_messages_use_generic_refusal(self):
        for body in (b"\xff", b"not json", b"{}", b"[]",
                     b'{"status":"rejected","diagnostic_code":"not public"}',
                     b'{"status":"rejected","diagnostic_code":["review-target"]}',
                     b'{"status":"rejected","diagnostic_code":"review-target","private":42}',
                     b" " * 513):
            with self.subTest(body=body), patch.object(
                    self.module.subprocess, "run",
                    return_value=Mock(returncode=2, stdout=body, stderr=b"private message")):
                with self.assertRaises(RuntimeError) as caught:
                    self.module.call_helper(["prepare"], {}, privileged=True)
                self.assertEqual(str(caught.exception),
                                 "Системный помощник отклонил запрос. Диск не изменён.")

    def test_selection_retains_the_exact_row_and_invalidates_previous_consent(self):
        app = self.app
        target = {"status": "manual_review_only", "serial": "A", "identity": "serial:A"}
        app._append_disk(target)
        row = app.disk_list.append.call_args.args[0]
        self.assertIs(app.disks_by_row[row], target)
        app._run_async.reset_mock()
        app._on_disk_selected(app.disk_list, row)
        app._run_async.assert_called_once()
        work, done = app._run_async.call_args.args
        with patch.object(self.module, "call_helper", return_value={}) as helper:
            with self.assertRaises(ValueError):
                work()
        helper.assert_called_once_with(["plan", "serial:A"])
        app._append_disk({"status": "blocked", "serial": "B", "identity": "serial:B"})
        blocked = app.disk_list.append.call_args.args[0]
        for new_row in (blocked, object(), None):
            with self.subTest(row=new_row):
                app.current_plan = {"selected_identity": "serial:A"}
                app._on_disk_selected(app.disk_list, new_row)
                self.assertIsNone(app.current_plan)
                app.acknowledgement.set_active.assert_called_with(False)
                app.acknowledgement.set_sensitive.assert_called_with(False)
                app.action.set_sensitive.assert_called_with(False)
        app._run_async.assert_called_once()
        done({"target": target}, None)
        self.assertIsNone(app.current_plan)


if __name__ == "__main__":
    unittest.main()

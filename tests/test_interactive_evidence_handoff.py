"""Read-only evidence checks for runtime serial-bound installer handoff."""
import contextlib
import importlib.util
import io
import json
from pathlib import Path
import unittest
from unittest import mock

from test_installer_applied_plan import BINDING, example


ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location(
    "interactive_evidence", ROOT / "packaging/installer/interactive-evidence.py"
)
evidence = importlib.util.module_from_spec(SPEC)
assert SPEC.loader
SPEC.loader.exec_module(evidence)


CANONICAL_SERIAL = "0QEMU_QEMU_HARDDISK_LZ_UI_TARGET"
EXPECTED_SOURCE = {"current_id": "localzet-desktop", "sources": [
    {"id": "localzet-desktop", "default": True, "name": "private label"},
]}


def config(serial=CANONICAL_SERIAL):
    return {
        "version": 1,
        "source": {"id": "localzet-desktop"},
        "locale": "ru_RU.UTF-8",
        "identity": {"realname": "Test User", "username": "localzet-test",
                     "hostname": "localzet-test", "password": "$6$salt$hash"},
        "storage": {"layout": {"name": "direct", "match": {"serial": serial}}},
    }


def disk(path, serial):
    return {"type": "disk", "path": path, "serial": serial}


def observe_config():
    devices = {"blockdevices": [
        disk("/dev/sda", "LZ_UI_TARGET") | {"maj:min": "8:0"},
    ]}
    def read_properties(path, _timeout):
        if path != "/dev/sda":
            raise AssertionError("Unexpected device")
        return {"DEVNAME": path, "DEVTYPE": "disk", "MAJOR": "8", "MINOR": "0",
                "ID_SERIAL": CANONICAL_SERIAL, "ID_SCSI_SERIAL": "LZ_UI_TARGET"}
    return evidence.autoinstall_summary(devices, read_properties=read_properties)


class AutoinstallHandoffEvidenceTests(unittest.TestCase):
    def test_autoinstall_summary_accepts_only_the_bounded_localzet_marker(self):
        path = ROOT / "tests/.autoinstall-evidence-fixture"
        original = evidence.AUTOINSTALL_PATH
        try:
            evidence.AUTOINSTALL_PATH = path
            path.write_text(evidence.AUTOINSTALL_MARKER + "\n"
                            + json.dumps(config()) + "\n", encoding="utf-8")
            result = observe_config()
            self.assertEqual(result["target_serial"], "LZ_UI_TARGET")
            self.assertTrue(result["password_hash_present"])
            self.assertNotIn(config()["identity"]["password"], json.dumps(result))
            self.assertNotIn(config()["identity"]["username"], json.dumps(result))
            self.assertNotIn(CANONICAL_SERIAL, json.dumps(result))
        finally:
            path.unlink(missing_ok=True)
            evidence.AUTOINSTALL_PATH = original

    def test_autoinstall_summary_rejects_interactive_sections_and_unknown_serial(self):
        path = ROOT / "tests/.autoinstall-evidence-fixture"
        original = evidence.AUTOINSTALL_PATH
        try:
            evidence.AUTOINSTALL_PATH = path
            invalid = config()
            invalid["interactive-sections"] = ["identity"]
            path.write_text(evidence.AUTOINSTALL_MARKER + "\n"
                            + json.dumps(invalid) + "\n", encoding="utf-8")
            with self.assertRaisesRegex(RuntimeError, "interactive-sections"):
                observe_config()
            for serial in ("NOT_A_QEMU_SERIAL", "LZ_UI_TARGET", CANONICAL_SERIAL + "*"):
                path.write_text(evidence.AUTOINSTALL_MARKER + "\n"
                                + json.dumps(config(serial)) + "\n", encoding="utf-8")
                with self.subTest(serial=serial), self.assertRaisesRegex(RuntimeError, "serial-bound contract"):
                    observe_config()
        finally:
            path.unlink(missing_ok=True)
            evidence.AUTOINSTALL_PATH = original

    def test_pre_handoff_check_preserves_each_gate_without_reporting_payloads(self):
        for fault, expected in (
            (None, []),
            ("initial-state", ["initial-status"]),
            ("initial-interactive", ["initial-status"]),
            ("storage-probe", ["storage-probe"]),
            ("guided-probe", ["guided-probe"]),
            ("guided-configured", ["guided-already-configured"]),
            ("original-actions", ["graph-changed"]),
            ("applied-actions", ["graph-changed"]),
            ("other-graph-field", ["graph-changed"]),
            ("closing-state", ["closing-status"]),
            ("closing-interactive", ["closing-status"]),
            ("wrong-source", ["wrong-source"]),
            ("changed-source", ["wrong-source"]),
            ("duplicate-source", ["wrong-source"]),
            ("source-not-default", ["wrong-source"]),
        ):
            with self.subTest(fault=fault):
                _devices, first, _after, projection = example()
                graph = json.loads(json.dumps(first))
                initial = {"state": "WAITING", "interactive": True,
                           "error": "private backend diagnostic"}
                closing = initial.copy()
                source = json.loads(json.dumps(EXPECTED_SOURCE))
                repeated_source = json.loads(json.dumps(EXPECTED_SOURCE))
                guided = {"status": "DONE", "configured": None,
                          "targets": [{"label": "private disk label"}]}
                if fault == "initial-state":
                    initial["state"] = ["private unknown state"]
                elif fault == "initial-interactive":
                    initial["interactive"] = "private invalid interactive data"
                elif fault == "storage-probe":
                    projection["status"] = "PROBING"
                elif fault == "guided-probe":
                    guided["status"] = "FAILED"
                elif fault == "guided-configured":
                    guided["configured"] = {"password": "private staged password"}
                elif fault == "original-actions":
                    graph["orig_config"][0]["name"] = "private origin data"
                elif fault == "applied-actions":
                    graph["config"][0]["name"] = "private applied data"
                elif fault == "other-graph-field":
                    graph["unrecognized"] = "private other data"
                elif fault == "closing-state":
                    closing["state"] = "RUNNING"
                elif fault == "closing-interactive":
                    closing["interactive"] = False
                elif fault == "wrong-source":
                    source["current_id"] = "private other source"
                elif fault == "changed-source":
                    repeated_source["current_id"] = "private changed source"
                elif fault == "duplicate-source":
                    source["sources"].append(source["sources"][0])
                elif fault == "source-not-default":
                    source["sources"][0]["default"] = "private malformed default flag"
                replies = {
                    evidence.STATUS_PATH: [initial, closing],
                    evidence.ACTIONS_PATH: [first, graph],
                    evidence.STORAGE_PATH: [projection],
                    evidence.GUIDED_DISCOVERY: [guided],
                    evidence.SOURCE_PATH: [source, repeated_source],
                }
                read_json = mock.Mock(side_effect=lambda path: replies[path].pop(0))
                snapshot, report = evidence.inspect_pre_handoff(read_json)
                self.assertEqual(report["blockers"], expected)
                self.assertEqual(snapshot is None, fault is not None)
                self.assertNotIn("private", json.dumps(report))
                self.assertNotIn(BINDING.canonical, json.dumps(report))
                self.assertEqual(report["type"], "pre-handoff-check")
                if fault == "original-actions":
                    self.assertIs(report["original_actions_unchanged"], False)
                    self.assertIs(report["applied_actions_unchanged"], True)
                elif fault == "applied-actions":
                    self.assertIs(report["original_actions_unchanged"], True)
                    self.assertIs(report["applied_actions_unchanged"], False)
                elif fault == "other-graph-field":
                    self.assertIs(report["original_actions_unchanged"], True)
                    self.assertIs(report["applied_actions_unchanged"], True)
                elif fault is None:
                    self.assertEqual(snapshot, (first, projection, guided))
                    self.assertEqual([call.args[0] for call in read_json.call_args_list], [
                        evidence.STATUS_PATH, evidence.ACTIONS_PATH, evidence.STORAGE_PATH,
                        evidence.GUIDED_DISCOVERY, evidence.SOURCE_PATH, evidence.ACTIONS_PATH,
                        evidence.SOURCE_PATH, evidence.STATUS_PATH,
                    ])


    def test_observer_uses_guided_only_for_baseline_and_attests_applied_storage_afterward(self):
        devices, pre, post, projection = example()
        for i, serial in enumerate(("LZ_UI_READONLY", "LZ_UI_LUKS"), start=2):
            devices["blockdevices"].append(disk(f"/dev/sd{chr(ord('a') + i)}", serial))
        waiting = {"state": "WAITING", "interactive": True}
        pending = {"state": "NEEDS_CONFIRMATION", "interactive": False}
        replies = {
            evidence.STATUS_PATH: [waiting, waiting, pending, pending, pending],
            evidence.ACTIONS_PATH: [pre, pre, post, post],
            evidence.STORAGE_PATH: [projection, projection, projection],
            evidence.GUIDED_DISCOVERY: [{"status": "DONE", "configured": None, "targets": []}],
            evidence.SOURCE_PATH: [EXPECTED_SOURCE, EXPECTED_SOURCE],
        }
        get = mock.Mock(side_effect=lambda path: replies[path].pop(0))
        staged_path = mock.Mock()
        staged_path.is_file.side_effect = [False, True]
        channel = io.StringIO()
        snap = {"revision": "665", "version": "26.04.1", "status": "active"}
        with contextlib.ExitStack() as stack:
            for name, value in {
                "AUTOINSTALL_PATH": staged_path, "PORT": mock.Mock(),
                "boot_state": mock.Mock(return_value={"casper": True}),
                "inventory": mock.Mock(return_value=devices),
                "installer_snap": mock.Mock(return_value=snap),
                "get_json": get, "run": mock.Mock(return_value="/dev/sr0"),
                "disk_serials": mock.Mock(), "bind_serial": mock.Mock(return_value=BINDING),
                "running_firmware": mock.Mock(return_value="UEFI"),
                "staged_configuration": mock.Mock(return_value=b"not published"),
                "autoinstall_summary": mock.Mock(return_value={"target_serial": BINDING.observed}),
            }.items():
                stack.enter_context(mock.patch.object(evidence, name, value))
            stack.enter_context(mock.patch.object(evidence.Path, "is_socket", return_value=True))
            evidence.PORT.open.return_value = contextlib.nullcontext(channel)
            evidence.main()
        records = [json.loads(line) for line in channel.getvalue().splitlines()]
        self.assertEqual([x.get("phase") for x in records if x["type"] == "storage"],
                         ["pre-handoff", "post-handoff"])
        check = next(x for x in records if x["type"] == "pre-handoff-check")
        self.assertEqual(check["blockers"], [])
        self.assertEqual(check["initial_state"], "WAITING")
        self.assertEqual(check["closing_state"], "WAITING")
        baseline = next(x for x in records if x.get("phase") == "pre-handoff")
        self.assertEqual(baseline["source_id"], "localzet-desktop")
        self.assertIs(check["exact_localzet_source"], True)
        self.assertNotIn("private label", channel.getvalue())
        self.assertEqual(get.call_args_list.count(mock.call(evidence.SOURCE_PATH)), 2)
        self.assertEqual(get.call_args_list.count(mock.call(evidence.GUIDED_DISCOVERY)), 1)
        self.assertEqual(records[-1]["target"]["attestation"], "subiquity-applied-actions-v1")
        self.assertNotIn("guided", records[-1])
        self.assertNotIn("not published", channel.getvalue())

    def test_protected_action_drift_is_deduplicated_and_never_reported_as_acceptance(self):
        devices, pre, _post, projection = example()
        for i, serial in enumerate(("LZ_UI_READONLY", "LZ_UI_LUKS"), start=2):
            devices["blockdevices"].append(disk(f"/dev/sd{chr(ord('a') + i)}", serial))
        waiting = {"state": "WAITING", "interactive": True}
        pending = {"state": "NEEDS_CONFIRMATION", "interactive": False}
        replies = {
            evidence.STATUS_PATH: [waiting, waiting, pending, pending],
            evidence.ACTIONS_PATH: [pre, pre],
            evidence.STORAGE_PATH: [projection],
            evidence.GUIDED_DISCOVERY: [{"status": "DONE", "configured": None, "targets": []}],
            evidence.SOURCE_PATH: [EXPECTED_SOURCE, EXPECTED_SOURCE],
        }
        get = mock.Mock(side_effect=lambda path: replies[path].pop(0))
        staged_path = mock.Mock()
        staged_path.is_file.side_effect = [False, True, True]
        channel = io.StringIO()
        snap = {"revision": "665", "version": "26.04.1", "status": "active"}
        protected = {"type": "disk", "path": "/dev/private", "name": "private old name"}
        drift = evidence.ProtectedActionDrift([(protected, protected | {"name": "private new name"})])
        with contextlib.ExitStack() as stack:
            for name, value in {
                "AUTOINSTALL_PATH": staged_path, "PORT": mock.Mock(),
                "boot_state": mock.Mock(return_value={"casper": True}),
                "inventory": mock.Mock(return_value=devices),
                "installer_snap": mock.Mock(return_value=snap),
                "get_json": get, "run": mock.Mock(return_value="/dev/sr0"),
                "disk_serials": mock.Mock(), "bind_serial": mock.Mock(return_value=BINDING),
                "running_firmware": mock.Mock(return_value="UEFI"),
                "staged_configuration": mock.Mock(return_value=b"not published"),
                "autoinstall_summary": mock.Mock(return_value={"target_serial": BINDING.observed}),
                "attest_pending": mock.Mock(side_effect=drift),
            }.items():
                stack.enter_context(mock.patch.object(evidence, name, value))
            stack.enter_context(mock.patch.object(evidence.Path, "is_socket", return_value=True))
            stack.enter_context(mock.patch.object(evidence.time, "sleep"))
            stack.enter_context(mock.patch.object(evidence.time, "monotonic",
                                                  side_effect=[0, 0, 1, 541]))
            evidence.PORT.open.return_value = contextlib.nullcontext(channel)
            with self.assertRaisesRegex(RuntimeError, "A protected storage action changed"):
                evidence.main()
            self.assertEqual(evidence.attest_pending.call_count, 2)
        records = [json.loads(line) for line in channel.getvalue().splitlines()]
        observed, = [x for x in records if x["type"] == "post-handoff-attestation-refused"]
        self.assertEqual(observed, {"type": "post-handoff-attestation-refused",
                                    "code": "protected-action-drift",
                                    "fixture_graph_stat": {"status": "unavailable"}} | drift.diagnostic)
        self.assertEqual([x.get("phase") for x in records if x["type"] == "storage"],
                         ["pre-handoff"])
        self.assertNotIn("private", channel.getvalue())

    def test_public_handoff_state_omits_arbitrary_backend_and_account_data(self):
        observed = evidence.public_handoff_state(
            {"state": "ERROR", "interactive": False, "error": "private backend message"},
            applied_plan_attested=True,
        )
        self.assertEqual(observed, {"type": "handoff-state", "installer_state": "ERROR",
                                    "interactive": False, "applied_plan_attested": True})
        for malformed in (None, {}, "private account data", ["ERROR"]):
            observed = evidence.public_handoff_state(
                {"state": malformed, "interactive": "unknown"}, applied_plan_attested="unknown",
            )
            self.assertEqual(observed, {"type": "handoff-state", "installer_state": "UNRECOGNIZED",
                                        "interactive": None, "applied_plan_attested": False})

    def test_meta_status_is_get_only_and_explicitly_allowlisted(self):
        self.assertIn(evidence.STATUS_ENDPOINT, evidence.ENDPOINTS)
        self.assertIn(evidence.SOURCE_PATH, evidence.ENDPOINTS)
        with self.assertRaisesRegex(ValueError, "unapproved"):
            evidence.get_json(evidence.SOURCE_PATH, path=evidence.SNAP_SOCKET)
        with self.assertRaisesRegex(ValueError, "unapproved"):
            evidence.get_json("/meta/confirm")


if __name__ == "__main__":
    unittest.main()

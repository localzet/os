"""Regression tests for the CI-only interactive discovery boundary."""
import copy
import importlib.util
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch, Mock
from PIL import Image, ImageDraw

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS))
spec = importlib.util.spec_from_file_location("interactive", SCRIPTS / "qemu-interactive-installer.py")
interactive = importlib.util.module_from_spec(spec)
spec.loader.exec_module(interactive)
evidence_spec = importlib.util.spec_from_file_location(
    "installer_evidence", SCRIPTS.parent / "packaging/installer/interactive-evidence.py"
)
evidence = importlib.util.module_from_spec(evidence_spec)
evidence_spec.loader.exec_module(evidence)


class InteractiveDiscoveryTests(unittest.TestCase):
    def test_does_not_confuse_firmware_or_terminal_with_installer(self):
        for text in ("GNU GRUB install Ubuntu", "tty1 login: erase disk",
                     "Run a command install Ubuntu", "", "display output is not active"):
            self.assertIsNone(interactive.classify_screen(text))

    def test_storage_and_confirmation_take_priority_over_navigation(self):
        self.assertEqual(interactive.classify_screen("Disk setup Next"), "storage")
        self.assertEqual(interactive.classify_screen("Ready to install Erase disk"), "confirmation")
        self.assertEqual(interactive.classify_screen("Разметка диска Далее"), "storage")
        self.assertEqual(interactive.classify_screen("Настройка диска Далее"), "storage")
        self.assertEqual(
            interactive.classify_screen("Файловая система и шифрование Без шифрования"),
            "filesystem-encryption",
        )
        self.assertEqual(
            interactive.classify_screen("Доступно обновление для программы установки Пропустить"),
            "installer-update",
        )
        self.assertEqual(interactive.classify_screen("Тип установки Интерактивная установка"), "installation-mode")
        self.assertEqual(
            interactive.classify_screen("Приложения Какие приложения хотели бы установить для начала?"),
            "applications",
        )
        self.assertEqual(interactive.classify_screen("Choose where to install Ubuntu Erase disk and install Ubuntu"), "guided-storage")
        self.assertEqual(interactive.classify_screen("Просмотрите свой выбор Стереть диск"), "confirmation")
        self.assertIsNone(interactive.classify_screen("Applications"))
        self.assertIsNone(interactive.classify_screen("Добро пожаловать! Русский English"))
        self.assertNotIn("install", interactive.ACCESSIBLE_ACTION_BUTTONS["next"])
        self.assertIn("try-install", interactive.ACCESSIBLE_ACTION_PAGES["next"])
        self.assertIn("installation-mode", interactive.ACCESSIBLE_ACTION_PAGES["next"])
        self.assertIn("storage", interactive.ACCESSIBLE_ACTION_PAGES["next"])
        self.assertIn("filesystem-encryption", interactive.ACCESSIBLE_ACTION_PAGES["next"])
        self.assertNotIn("erase-mode", interactive.ACCESSIBLE_ACTION_BUTTONS)
        self.assertNotIn("try-install", interactive.ACCESSIBLE_ACTION_BUTTONS)
        self.assertNotIn("interactive-install", interactive.ACCESSIBLE_ACTION_BUTTONS)
        self.assertEqual(interactive.classify_screen("Добро пожаловать в Ubuntu Подготовка Ubuntu..."), "loading")
        self.assertIsNone(interactive.classify_screen("Welcome to Ubuntu"))

    def test_no_destructive_navigation_actions(self):
        for value in ("install", "erase disk", "confirm", "установить", "стереть диск"):
            self.assertNotIn(value, interactive.NEXT)
        self.assertIn("skip", interactive.NEXT)
        self.assertIn("пропустить", interactive.NEXT)

    def test_qmp_fixture_io_uses_exact_backends_and_emits_only_fixed_fields(self):
        def row(device):
            return {"device": device, "stats": dict.fromkeys(interactive.QMP_MUTATION_FIELDS, 0),
                    "parent": {"filename": "/private/source.raw", "stats": {"wr_bytes": 100}}}

        rows = [row(device) for device in ["target", "control", "readonly", "luks", "cdrom"]]
        qmp = Mock()
        qmp.execute.return_value = rows
        before = interactive.fixture_block_counters(qmp)
        qmp.execute.assert_called_once_with("query-blockstats", {"query-nodes": False})
        rows[1]["stats"]["wr_bytes"] = 8192
        rows[1]["stats"]["wr_operations"] = 2
        rows[2]["stats"]["failed_wr_operations"] = 1
        rows[3]["stats"]["flush_operations"] = 1
        after = interactive.fixture_block_counters(qmp)
        evidence_record = interactive.fixture_block_window(before, after)
        self.assertEqual(evidence_record["roles"]["keep"],
                         {"increased": ["wr_operations", "wr_bytes"], "regressed": []})
        self.assertEqual(evidence_record["roles"]["readonly"]["increased"], ["failed_wr_operations"])
        self.assertEqual(evidence_record["roles"]["luks"]["increased"], ["flush_operations"])
        self.assertEqual(interactive.fixture_block_window(after, before)["roles"]["keep"]["regressed"],
                         ["wr_operations", "wr_bytes"])
        self.assertNotIn("8192", json.dumps(evidence_record))
        self.assertNotIn("/private/", json.dumps(evidence_record))

    def test_qmp_fixture_io_missing_ambiguous_malformed_or_disconnected_is_unavailable(self):
        valid = [{"device": device, "stats": dict.fromkeys(interactive.QMP_MUTATION_FIELDS, 0)}
                 for device in interactive.QMP_FIXTURE_ROLES]
        too_big = copy.deepcopy(valid)
        too_big[0]["stats"]["wr_bytes"] = 2**64
        boolean = copy.deepcopy(valid)
        boolean[0]["stats"]["wr_operations"] = True
        missing = copy.deepcopy(valid)
        del missing[0]["stats"]["unmap_bytes"]
        qmp = Mock()
        for rows in ([], valid[:-1], valid + [valid[0]], too_big, boolean, missing):
            with self.subTest(rows=len(rows)):
                qmp.execute.return_value = rows
                self.assertIsNone(interactive.fixture_block_counters(qmp))
        qmp.execute.side_effect = OSError("private path")
        record = interactive.fixture_block_window(None, interactive.fixture_block_counters(qmp))
        self.assertEqual(record, {"status": "unavailable"})

    @staticmethod
    def _fixture_graph_stat_inputs():
        def metadata(path, kind, major, minor):
            return {path: {"DEVNAME": path, "DEVTYPE": kind, "MAJOR": major, "MINOR": minor,
                           "attrs": {"stat": " ".join(["0"] * 17)}}}

        inventory, actions = [], []
        for i, (serial, role) in enumerate(evidence.FIXTURE_ROLES.items()):
            path = "/dev/sd" + chr(ord("a") + i)
            node_type, number, idx = "disk", f"8:{i * 16}", f"disk-{i}"
            disk = {"path": path, "maj:min": number, "serial": serial, "type": node_type}
            inventory.append(disk)
            actions.append({"path": path, "id": idx, "type": node_type,
                            "info": metadata(path, node_type, "8", str(i * 16))})
            if role == "keep":
                part = path + "1"
                disk["children"] = [{"path": part, "maj:min": f"8:{i * 16 + 1}", "type": "part"}]
                actions.append({"path": part, "type": "partition", "id": "part-1", "device": idx,
                                "info": metadata(part, "partition", "8", str(i * 16 + 1))})
        return {"blockdevices": inventory}, actions

    def test_guest_fixture_graph_stat_maps_exact_disk_and_partition_but_never_exports_binding(self):
        devices, actions = self._fixture_graph_stat_inputs()
        before = evidence.fixture_graph_stat(devices, actions)
        keep, partition = [row for row in actions if row["path"] in ("/dev/sdb", "/dev/sdb1")]
        for action, changes in ((keep, {4: 2, 6: 897654, 15: 1}), (partition, {4: 2, 6: 897654})):
            values = [str(changes.get(i, 0)) for i in range(17)]
            action["info"][action["path"]]["attrs"]["stat"] = " ".join(values)
        after = evidence.fixture_graph_stat(devices, actions)
        result = evidence.fixture_graph_stat_delta(before, after)
        self.assertEqual(result["roles"]["keep"]["increased"],
                         ["write-requests", "write-sectors", "flush-requests"])
        self.assertEqual(result["roles"]["keep-partition"]["increased"],
                         ["write-requests", "write-sectors"])
        self.assertEqual(evidence.fixture_graph_stat_delta(after, before)["roles"]["keep-partition"]["regressed"],
                         ["write-requests", "write-sectors"])
        for secret in ("/dev/", "897654", "LZ_UI_KEEP", "8:17"):
            self.assertNotIn(secret, json.dumps(result))

    def test_guest_fixture_graph_stat_refuses_wrong_parent_or_device_binding_and_unexpected_fixtures(self):
        for mutation in (
            lambda devices, actions: actions[2].update(device="disk-0"),
            lambda devices, actions: actions[2]["info"]["/dev/sdb1"].update(MINOR="1"),
            lambda devices, actions: actions[2]["info"]["/dev/sdb1"]["attrs"].update(stat="0"),
            lambda devices, actions: devices["blockdevices"][3].update(serial=evidence.TARGET_SERIAL),
            lambda devices, actions: devices["blockdevices"][2].update(unknown=True, serial="outside-fixture"),
            lambda devices, actions: actions.append(copy.deepcopy(actions[2])),
        ):
            devices, actions = self._fixture_graph_stat_inputs()
            baseline = evidence.fixture_graph_stat(devices, actions)
            mutation(devices, actions)
            actual = evidence.fixture_graph_stat(devices, actions)
            self.assertIsNone(actual)
            self.assertEqual(evidence.fixture_graph_stat_delta(baseline, actual), {"status": "unavailable"})

    def test_review_target_refusal_wait_is_read_only_bounded_and_requires_detail(self):
        path = Path("unused")
        process = Mock()
        process.poll.return_value = None
        clock = [0.0]

        def advance(seconds):
            clock[0] += seconds

        pending = {"type": "handoff-state", "installer_state": "WAITING"}
        incomplete = {"type": "post-handoff-attestation-refused",
                      "code": "protected-action-drift", "groups": []}
        detail = incomplete | {"changed_action_count": 1, "groups": [{"action_kind": "disk"}]}
        with patch.object(interactive, "read_evidence", side_effect=[
            [pending], [pending, incomplete], [pending, detail],
        ]) as read, patch.object(interactive.time, "monotonic", side_effect=lambda: clock[0]), \
             patch.object(interactive.time, "sleep", side_effect=advance):
            self.assertEqual(interactive.wait_for_review_refusal_evidence(path, process, timeout=2),
                             "protected-drift-observed")
        self.assertEqual(read.call_count, 3)
        self.assertEqual(clock[0], 1.0)

        clock[0] = 0.0
        with patch.object(interactive, "read_evidence", return_value=[pending]), \
             patch.object(interactive.time, "monotonic", side_effect=lambda: clock[0]), \
             patch.object(interactive.time, "sleep", side_effect=advance):
            self.assertEqual(interactive.wait_for_review_refusal_evidence(path, process, timeout=2),
                             "unavailable-timeout")
        self.assertEqual(clock[0], 2.0)
        process.poll.return_value = 1
        with patch.object(interactive, "read_evidence", return_value=[pending]), \
             patch.object(interactive.time, "sleep") as sleep:
            self.assertEqual(interactive.wait_for_review_refusal_evidence(path, process),
                             "unavailable-guest-exit")
        sleep.assert_not_called()

    def test_refusal_reports_only_known_protected_comparator_reasons(self):
        record = {"type": "post-handoff-attestation-refused", "code": "protected-action-drift",
                  "groups": [{"equivalence_refusal": "stat-write-discard-flush"},
                             {"equivalence_refusal": "private-path\\n::warning::"},
                             {"equivalence_refusal": "stat-in-flight"},
                             {"equivalence_refusal": ["stat-format"]}, None]}
        self.assertEqual(interactive.review_drift_reason_codes([record, record]),
                         ["stat-in-flight", "stat-write-discard-flush"])
        self.assertEqual(interactive.review_drift_reason_codes([record | {"groups": [None] * 65}]), [])
        self.assertEqual(interactive.review_drift_reason_codes([record | {"code": "unexpected"}]), [])

    def test_review_target_refusal_remains_the_original_failure_even_after_observation(self):
        for observation in ("protected-drift-observed", "independent-attestation-observed",
                            "unavailable-timeout", OSError("read failure")):
            with self.subTest(observation=observation):
                control, process, report = Mock(), Mock(), {}
                path = Path("unused")
                original = RuntimeError(interactive.REVIEW_TARGET_REFUSAL)
                control.call.side_effect = original
                with patch.object(interactive, "wait_for_review_refusal_evidence") as wait, \
                     patch("builtins.print") as log, \
                     patch.object(interactive, "read_evidence", return_value=[]):
                    if isinstance(observation, OSError):
                        wait.side_effect = observation
                    else:
                        wait.return_value = observation
                    with self.assertRaises(RuntimeError) as refused:
                        interactive.prepare_handoff_and_preserve_refusal(control, path, process, report)
                    self.assertIs(refused.exception, original)
                    wait.assert_called_once_with(path, process)
                expected = "unavailable-read" if isinstance(observation, OSError) else observation
                self.assertEqual(report["review_refusal_observation"], expected)
                log.assert_called_once_with(f"review-target independent observation: {expected}",
                                            flush=True)
                control.call.assert_called_once_with(
                    "installer_prepare_test", timeout=interactive.INSTALLER_GUEST_FLOW_TIMEOUT,
                )

        for other in (RuntimeError("an unrelated guest refusal"), {"status": "reported"}):
            control, process, report = Mock(), Mock(), {}
            with patch.object(interactive, "wait_for_review_refusal_evidence") as wait:
                if isinstance(other, RuntimeError):
                    control.call.side_effect = other
                    with self.assertRaises(RuntimeError) as refused:
                        interactive.prepare_handoff_and_preserve_refusal(control, Path("unused"), process, report)
                    self.assertIs(refused.exception, other)
                else:
                    control.call.return_value = other
                    self.assertIs(interactive.prepare_handoff_and_preserve_refusal(
                        control, Path("unused"), process, report), other)
                wait.assert_not_called()
            self.assertNotIn("review_refusal_observation", report)

    def test_source_onboarding_replays_proven_route_and_stops_before_storage_action(self):
        route = ("language", "accessibility", "keyboard", "network", "installer-update",
                 "try-install", "installation-mode", "applications", "software", "storage")
        initial = {"screen": "language", "active_frame": True}
        boundary = {"screen": "storage", "active_frame": True, "ocr": "Настройка диска"}

        def respond(operation, args):
            self.assertEqual(operation, "installer_action")
            self.assertEqual(args["action"], "source-next")
            page = args["page"]
            return {"action": args["action"], "page": page, "window": "Localzet OS",
                    "button": "Пропустить" if page == "installer-update" else "Далее",
                    "page_marker": interactive.SCREENS[page][0],
                    "selected_option": "interactive" if page == "installation-mode" else None}

        control = Mock()
        control.call.side_effect = respond
        actions = []
        frames = [{"screen": page, "active_frame": True} for page in route[1:-1]] + [boundary]
        with patch.object(interactive, "frame",
                          side_effect=[{"screen": "loading", "active_frame": True}, *frames]), \
             patch.object(interactive.time, "sleep"), patch.object(interactive.visual, "press") as press:
            result = interactive.complete_bootstrap_source(
                Mock(), control, Path("unused"), [], initial, actions,
            )
        self.assertIs(result, boundary)
        self.assertEqual([x["page"] for x in actions], list(route[:-1]))
        self.assertEqual(control.call.call_count, len(route) - 1)
        self.assertNotIn("storage", interactive.ACCESSIBLE_ACTION_PAGES["source-next"])
        self.assertNotIn("confirmation", interactive.ACCESSIBLE_ACTION_PAGES["source-next"])
        press.assert_not_called()

    def test_source_onboarding_never_retries_or_advances_unexpected_pages(self):
        initial = {"screen": "language", "active_frame": True}
        for unexpected in ("storage", "filesystem-encryption", "confirmation", "guided-storage",
                           "software", "installation-mode", None):
            with self.subTest(unexpected=unexpected):
                result = {"window": "Localzet OS", "button": "Next"}
                observation = {"screen": unexpected, "active_frame": True}
                with patch.object(interactive, "activate_installer_action", return_value=result) as action, \
                     patch.object(interactive, "frame", return_value=observation), \
                     patch.object(interactive.time, "sleep"), self.assertRaises((RuntimeError, TimeoutError)):
                    interactive.complete_bootstrap_source(
                        Mock(), Mock(), Path("unused"), [], initial, [],
                    )
                self.assertEqual([x.args[1:] for x in action.call_args_list],
                                 [("source-next", "language")])

        with patch.object(interactive, "activate_installer_action") as action, \
             self.assertRaisesRegex(RuntimeError, "language page"):
            interactive.complete_bootstrap_source(
                Mock(), Mock(), Path("unused"), [], {"screen": "storage", "active_frame": True}, [],
            )
        action.assert_not_called()

    def test_installer_actions_require_structured_guest_confirmation(self):
        class Control:
            selections = {"storage": "alongside", "filesystem-encryption": "encrypted"}

            def call(self, operation, arguments):
                self.request = (operation, arguments)
                markers = {"language": "choose your language",
                           "storage": "настройка диска",
                           "filesystem-encryption": "файловая система и шифрование"}
                if operation == "installer_inspect":
                    page = arguments["page"]
                    return {"page": page, "page_marker": markers[page],
                            "window": "Ubuntu Desktop Bootstrap",
                            "selected_option": self.selections[page]}
                if operation == "installer_select":
                    page = arguments["page"]
                    self.selections[page] = arguments["option"]
                    return {"page": page, "page_marker": markers[page],
                            "window": "Ubuntu Desktop Bootstrap",
                            "selected_option": self.selections[page]}
                return {"action": arguments["action"], "page": arguments["page"],
                        "page_marker": markers[arguments["page"]],
                        "window": "Ubuntu Desktop Bootstrap", "button": "Next",
                        "selected_option": self.selections.get(arguments["page"])}

        control = Control()
        result = interactive.activate_installer_action(control, "next", "language")
        self.assertEqual(control.request, ("installer_action", {"action": "next", "page": "language"}))
        self.assertEqual(result["button"], "Next")
        result = interactive.inspect_storage_mode(control)
        self.assertEqual(control.request, ("installer_inspect", {"page": "storage"}))
        self.assertEqual(result["selected_option"], "alongside")
        with self.assertRaisesRegex(RuntimeError, "erase mode is selected"):
            interactive.activate_installer_action(control, "next", "storage")
        with self.assertRaisesRegex(RuntimeError, "filesystem encryption is disabled"):
            interactive.activate_installer_action(control, "next", "filesystem-encryption")
        result = interactive.select_installer_option(control, "storage", "erase")
        self.assertEqual(result["selected_option"], "erase")
        result = interactive.activate_installer_action(control, "next", "storage")
        self.assertEqual(result["selected_option"], "erase")
        result = interactive.select_installer_option(control, "filesystem-encryption", "none")
        self.assertEqual(result["selected_option"], "none")
        result = interactive.activate_installer_action(control, "next", "filesystem-encryption")
        self.assertEqual(result["selected_option"], "none")
        with self.assertRaises(ValueError):
            interactive.select_installer_option(control, "storage", "manual")
        for action in ("confirm", "select-target", "install"):
            with self.subTest(action=action):
                with self.assertRaises(ValueError):
                    interactive.activate_installer_action(control, action, "language")
        for action, page in (("next", "confirmation"), ("next", "guided-storage"),
                             ("erase-mode", "language"), ("try-install", "try-install"),
                             ("interactive-install", "installation-mode")):
            with self.subTest(action=action, page=page):
                with self.assertRaises(ValueError):
                    interactive.activate_installer_action(control, action, page)

    def test_installer_action_refuses_wrong_window_or_result(self):
        class Control:
            result = {"action": "next", "page": "language",
                      "page_marker": "choose your language",
                      "window": "Ubuntu Desktop Bootstrap", "button": "Next"}

            def call(self, _operation, _arguments):
                return self.result

        control = Control()
        for field, value in (("window", "Files"), ("page", "storage"),
                             ("button", "Erase disk and install Ubuntu"),
                             ("page_marker", "")):
            with self.subTest(field=field):
                original = control.result.copy()
                control.result[field] = value
                with self.assertRaisesRegex(RuntimeError, "did not confirm"):
                    interactive.activate_installer_action(control, "next", "language")
                control.result = original

    def test_installer_navigation_requires_a_new_real_frame(self):
        self.assertEqual(
            interactive.require_screen_transition(
                "language", {"active_frame": True, "screen": "keyboard"}
            )["screen"],
            "keyboard",
        )
        self.assertEqual(
            interactive.require_screen_transition(
                "language", {"active_frame": True, "screen": "loading"}
            )["screen"],
            "loading",
        )
        for frame in ({"active_frame": False, "screen": "keyboard"},
                      {"active_frame": True, "screen": "language"},
                      {"active_frame": True, "screen": None}):
            with self.subTest(frame=frame):
                with self.assertRaises(RuntimeError):
                    interactive.require_screen_transition("language", frame)

    def test_interactive_storage_boundary_requires_visible_target_and_control_identity(self):
        report = {"status": "guided-disk-screen-captured-review-required",
                  "target_serial_visible": True, "control_serial_visible": True}
        self.assertIsNone(interactive.require_target_identity_evidence(report))
        for key, value in (("status", "storage-mode-captured-review-required"),
                           ("target_serial_visible", False),
                           ("control_serial_visible", False)):
            invalid = report | {key: value}
            with self.subTest(key=key, value=value):
                with self.assertRaises(RuntimeError):
                    interactive.require_target_identity_evidence(invalid)

    def test_backend_assessment_distinguishes_actual_guided_candidates_from_policy(self):
        def disk(serial, path, **kwargs):
            return {"type": "disk", "serial": serial, "path": path, **kwargs}
        record = {"type": "storage", "phase": "pre-handoff", "live_source": "/dev/sr0",
                  "inventory": {"blockdevices": [
                      disk(interactive.TARGET_SERIAL, "/dev/vda"),
                      disk(interactive.CONTROL_SERIAL, "/dev/vdb", pttype="gpt",
                           children=[{"fstype": "ext4"}]),
                      disk(interactive.READONLY_SERIAL, "/dev/vdc", ro=True),
                      disk(interactive.LUKS_SERIAL, "/dev/vdd", fstype="crypto_LUKS"),
                      {"type": "rom", "path": "/dev/sr0", "ro": True},
                  ]},
                  "storage": {"status": "DONE", "disks": [
                      {"id": "target", "path": "/dev/vda"},
                      {"id": "control", "path": "/dev/vdb"},
                      {"id": "encrypted", "path": "/dev/vdd"},
                  ]},
                  "guided": {"status": "DONE", "configured_present": False, "targets": [
                      {"disk_id": "target", "allowed": ["DIRECT"]},
                      {"disk_id": "control", "allowed": ["DIRECT"]},
                      {"disk_id": "encrypted", "allowed": ["DIRECT"]},
                      {"allowed": ["MANUAL"]},
                  ]}}
        for phase in (None, "post-handoff", "unknown"):
            invalid = record.copy()
            if phase is None:
                invalid.pop("phase")
            else:
                invalid["phase"] = phase
            with self.subTest(phase=phase), self.assertRaisesRegex(ValueError, "pre-handoff"):
                interactive.assess_backend(invalid)
        result = interactive.assess_backend(record)
        self.assertEqual(
            result["protected_guided_offered"],
            [interactive.CONTROL_SERIAL, interactive.LUKS_SERIAL],
        )
        self.assertTrue(result["manual_path_unverified"])
        self.assertFalse(result["write_boundary_verified"])
        record["guided"]["targets"][1]["allowed"] = []
        self.assertEqual(
            interactive.assess_backend(record)["protected_guided_offered"],
            [interactive.LUKS_SERIAL],
        )
        record["guided"]["targets"][2]["allowed"] = []
        self.assertEqual(interactive.assess_backend(record)["protected_guided_offered"], [])
        record["guided"]["targets"][0]["allowed"] = []
        with self.assertRaisesRegex(ValueError, "positive control"):
            interactive.assess_backend(record)
        record["guided"]["targets"][0]["allowed"] = ["DIRECT"]
        # An unmapped device cannot be treated as an excluded protected disk.
        for path in (None, "/dev/disk/by-id/unknown", "/dev/vdz", ""):
            with self.subTest(path=path):
                record["storage"]["disks"][2]["path"] = path
                with self.assertRaisesRegex(ValueError, "unbound backend disk path"):
                    interactive.assess_backend(record)
        record["storage"]["disks"][2]["path"] = "/dev/vdd"
        record["guided"]["targets"].append({"allowed": ["DIRECT"]})
        with self.assertRaisesRegex(ValueError, "unbound guided candidate"):
            interactive.assess_backend(record)
        record["guided"]["targets"].pop()
        record["guided"]["targets"].append({"disk_id": "unseen", "allowed": ["DIRECT"]})
        with self.assertRaisesRegex(ValueError, "unknown backend disk"):
            interactive.assess_backend(record)

    def test_readonly_fixture_is_enforced_by_qemu_not_only_metadata(self):
        with tempfile.TemporaryDirectory() as temp:
            scratch = Path(temp)
            target, control, readonly, luks = [scratch / name for name in
                                              ("target.raw", "control.raw", "readonly.raw", "luks.raw")]
            for path in (target, control, readonly, luks):
                path.touch()
            args = interactive.disk_arguments(scratch, target, control, (readonly, luks))
            self.assertIn(f"if=none,id=readonly,file={readonly},format=raw,readonly=on", args)
            self.assertIn("scsi-hd,bus=installer-scsi.0,scsi-id=3,drive=luks,"
                          "serial=LZ_UI_LUKS,rotation_rate=1", args)
            self.assertEqual(args[0:2], ["-device", "virtio-scsi-pci,id=installer-scsi"])
            with self.assertRaises(ValueError):
                interactive.disk_arguments(scratch, target, control, (target, luks))

    def test_graphical_frame_selects_only_reported_vt_and_rejects_console(self):
        qmp = Mock()
        active = {"active_frame": True}
        with patch.object(interactive.visual, "press") as press, \
                patch.object(interactive.time, "sleep"), \
                patch.object(interactive, "frame", side_effect=[{"active_frame": False}, active]):
            self.assertIs(interactive.wait_for_graphical_frame(qmp, Path("."), [], 2), active)
            press.assert_called_once_with(qmp, "ctrl", "alt", "f2")
            with self.assertRaises(ValueError):
                interactive.wait_for_graphical_frame(qmp, Path("."), [], 0)
        with patch.object(interactive.visual, "press"), patch.object(interactive.time, "sleep"), \
                patch.object(interactive, "frame", return_value={"active_frame": False}):
            with self.assertRaisesRegex(RuntimeError, "no active graphical"):
                interactive.wait_for_graphical_frame(qmp, Path("."), [], 2)

    def test_qmp_capture_rejects_black_console_and_inactive_display_frames(self):
        class QMP:
            def __init__(self, *, black=False):
                self.black = black

            def execute(self, command, arguments):
                self.assertion = (command, arguments)
                image = Image.new("RGB", (interactive.WIDTH, interactive.HEIGHT), "black")
                if not self.black:
                    draw = ImageDraw.Draw(image)
                    for x in range(0, interactive.WIDTH, 16):
                        draw.rectangle((x, 0, x + 7, interactive.HEIGHT), fill="#607080")
                image.save(arguments["filename"], format="PPM")

        cases = (
            (False, "Ready to install. Review your choices.", True, "confirmation"),
            (True, "Ready to install. Review your choices.", False, "confirmation"),
            (False, "GNU GRUB version 2.12", False, None),
            (False, "Display output is not active", False, None),
        )
        for black, ocr, active, screen in cases:
            with self.subTest(black=black, ocr=ocr), tempfile.TemporaryDirectory() as temp:
                records = []
                qmp = QMP(black=black)
                with patch.object(interactive, "recognize", return_value=ocr):
                    result = interactive.frame(qmp, Path(temp), "capture", records)
                self.assertEqual(qmp.assertion[0], "screendump")
                self.assertEqual(result["active_frame"], active)
                self.assertEqual(result["screen"], screen)
                self.assertEqual(result["resolution"], [interactive.WIDTH, interactive.HEIGHT])
                png = Path(temp) / result["file"]
                self.assertTrue(png.is_file())
                self.assertEqual(result["sha256"], interactive.digest(png))

    def test_snap_readiness_requires_real_guest_record(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "evidence.jsonl"
            path.write_text('{"type":"boot"}\n{"type":"snap-ready","snap":{"name":"ubuntu-desktop-bootstrap","status":"active","revision":"665"}}\n')
            process = Mock()
            self.assertEqual(interactive.wait_for_snap_ready(path, process)["type"], "snap-ready")
            path.write_text('{"type":"boot"}\n')
            process.poll.return_value = 1
            with self.assertRaisesRegex(RuntimeError, "guest exited"):
                interactive.wait_for_snap_ready(path, process)

    def test_loading_page_is_not_navigated_and_autostart_is_not_relaunched(self):
        qmp = Mock()
        loading = {"active_frame": True, "ocr": "Подготовка Ubuntu...", "screen": "loading"}
        language = {"active_frame": True, "ocr": "Выберите язык", "screen": "language"}
        with patch.object(interactive, "frame", side_effect=[loading, language]), \
                patch.object(interactive.time, "sleep"), patch.object(interactive.visual, "press") as press:
            self.assertIs(interactive.wait_for_installer(qmp, Path("."), []), language)
            press.assert_not_called()

    def test_ocr_uses_bounded_thread_count(self):
        with patch.object(interactive.subprocess, "run") as run:
            interactive.recognize(Path("frame.png"))
            self.assertEqual(run.call_args.kwargs["env"]["OMP_THREAD_LIMIT"], "1")
            self.assertEqual(run.call_args.kwargs["timeout"], interactive.OCR_TIMEOUT)

    def test_guest_probe_rejects_non_get_allowlist_and_is_not_in_regular_builder(self):
        root = SCRIPTS.parent
        with self.assertRaisesRegex(ValueError, "unapproved"):
            evidence.get_json("/storage/v2/reset")
        with self.assertRaisesRegex(ValueError, "unapproved"):
            evidence.get_json(evidence.SNAP_ENDPOINT)
        with self.assertRaisesRegex(ValueError, "unapproved"):
            evidence.get_json("/storage/v2?wait=false", path=evidence.SNAP_SOCKET)
        result = {"name": "ubuntu-desktop-bootstrap", "status": "active", "revision": "665", "version": "26.04.1", "private": "do not export"}
        with patch.object(evidence, "get_json", return_value={"type": "sync", "status-code": 200, "result": result}) as get:
            self.assertEqual(evidence.installer_snap()["revision"], "665")
            self.assertNotIn("private", evidence.installer_snap())
            get.assert_called_with(evidence.SNAP_ENDPOINT, path=evidence.SNAP_SOCKET)
            result["status"] = "installed"
            with self.assertRaisesRegex(RuntimeError, "not an active"):
                evidence.installer_snap()
        unit = (root / "packaging/installer/localzet-interactive-evidence.service").read_text()
        self.assertIn("ConditionKernelCommandLine=boot=casper", unit)
        self.assertIn("ConditionKernelCommandLine=localzet.visual-test=1", unit)
        self.assertIn("ConditionVirtualization=vm", unit)
        self.assertIn("snapd.seeded.service", unit)
        self.assertNotIn("interactive-evidence.py", (root / "packaging/live/customize-rootfs.sh").read_text())
        self.assertNotIn("interactive-evidence.py", (root / "scripts/build-live-rootfs.sh").read_text())

    def test_autoinstall_evidence_requires_exact_marker_and_redacts_credentials(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "autoinstall.yaml"
            canonical_serial = "0QEMU_QEMU_HARDDISK_LZ_UI_TARGET"
            devices = {"blockdevices": [
                {"type": "disk", "path": "/dev/sda", "serial": "LZ_UI_TARGET", "maj:min": "8:0"},
                {"type": "disk", "path": "/dev/sdb", "serial": "LZ_UI_KEEP", "maj:min": "8:16"},
            ]}

            def read_properties(path, _timeout):
                device = next(device for device in devices["blockdevices"] if device["path"] == path)
                major, minor = device["maj:min"].split(":")
                return {"DEVNAME": path, "DEVTYPE": "disk", "MAJOR": major, "MINOR": minor,
                        "ID_SERIAL": f'0QEMU_QEMU_HARDDISK_{device["serial"]}',
                        "ID_SCSI_SERIAL": device["serial"]}

            config = {
                "version": 1,
                "source": {"id": "localzet-desktop"},
                "identity": {"username": "visual-test", "password": "$6$salt$" + "x" * 86},
                "storage": {"layout": {"name": "direct", "match": {"serial": canonical_serial}}},
            }
            password_hash = config["identity"]["password"]
            body = json.dumps(config)
            with patch.object(evidence, "AUTOINSTALL_PATH", path):
                path.write_text(evidence.AUTOINSTALL_MARKER + "\n" + body + "\n")
                summary = evidence.autoinstall_summary(devices, read_properties=read_properties)
                self.assertEqual(summary["target_serial"], "LZ_UI_TARGET")
                self.assertFalse(summary["interactive_sections"])
                self.assertTrue(summary["password_hash_present"])
                public = json.dumps(summary)
                self.assertNotIn(password_hash, public)
                self.assertNotIn(config["identity"]["username"], public)
                self.assertNotIn(canonical_serial, public)

                for raw in (
                    "# unknown marker\n" + body + "\n",
                    "prefix\n" + evidence.AUTOINSTALL_MARKER + "\n" + body + "\n",
                    evidence.AUTOINSTALL_MARKER + "\n" + body,
                ):
                    with self.subTest(raw=raw[:32]), self.assertRaises(RuntimeError):
                        path.write_text(raw)
                        evidence.autoinstall_summary(devices, read_properties=read_properties)

                for invalid in (
                    config | {"interactive-sections": ["storage"]},
                    config | {"storage": {"layout": {"name": "direct",
                                                   "match": {"serial": "0QEMU_QEMU_HARDDISK_LZ_UI_KEEP"}}}},
                    config | {"storage": {"layout": {"name": "direct",
                                                   "match": {"serial": "LZ_UI_TARGET"}}}},
                ):
                    with self.subTest(storage=invalid["storage"]), self.assertRaises(RuntimeError):
                        path.write_text(evidence.AUTOINSTALL_MARKER + "\n"
                                        + json.dumps(invalid) + "\n")
                        evidence.autoinstall_summary(devices, read_properties=read_properties)

    def test_post_handoff_acceptance_requires_review_page_target_and_unchanged_hashes(self):
        record = {
            "type": "storage",
            "phase": "post-handoff",
            "installer_state": "NEEDS_CONFIRMATION",
            "autoinstall": {"target_serial": "LZ_UI_TARGET"},
            "target": {"target_serial": "LZ_UI_TARGET", "configured_target_count": 1,
                       "configured_disk_id": "disk-selected", "attestation": interactive.APPLIED_PLAN_ATTESTATION,
                       "partition_table": "gpt", "bootloader": "UEFI", "partitions": [
                           {"role": "efi-system", "number": 1, "size_bytes": 1075 * 1024**2},
                           {"role": "ext4-root", "number": 2, "size_bytes": 30 * 1024**3},
                       ]},
            "ui": {"window": "Ubuntu Desktop Bootstrap", "page": "confirmation",
                   "active": True, "final_confirmation_started": False},
            "frame": {"active_frame": True, "screen": "confirmation",
                      "sha256": "a" * 64, "ocr": "Ready to install LZ_UI_TARGET GPT EFI ext4",
                      "resolution": [interactive.WIDTH, interactive.HEIGHT]},
            "final_confirmation_started": False,
        }
        before = {"target.raw": "b" * 64, "keep.raw": "c" * 64,
                  "readonly.raw": "d" * 64, "luks.raw": "e" * 64}
        after = before.copy()
        interactive.require_post_handoff_evidence(record, "LZ_UI_TARGET", before, after, firmware="uefi")

        invalid_records = []
        for field, value in (("phase", "pre-handoff"), ("installer_state", "INSTALLING"),
                             ("final_confirmation_started", True)):
            invalid = copy.deepcopy(record)
            invalid[field] = value
            invalid_records.append((field, value, invalid))
        for field, value in (("autoinstall", {"target_serial": "LZ_UI_KEEP"}),
                             ("target", {"target_serial": "LZ_UI_KEEP", "configured_target_count": 1}),
                             ("target", {"target_serial": "LZ_UI_TARGET", "configured_target_count": 2}),
                             ("target", {"target_serial": "LZ_UI_TARGET"})):
            invalid = copy.deepcopy(record)
            invalid[field] = value
            invalid_records.append((field, value, invalid))
        for field, value in (("window", "Files"), ("page", "storage"),
                             ("active", False), ("final_confirmation_started", True)):
            invalid = copy.deepcopy(record)
            invalid["ui"][field] = value
            invalid_records.append((f"ui.{field}", value, invalid))
        invalid = copy.deepcopy(record)
        invalid["ui"].pop("final_confirmation_started")
        invalid_records.append(("ui.final_confirmation_started", "missing", invalid))
        for field, value in (("active_frame", False), ("screen", "storage"),
                             ("sha256", "short"), ("resolution", [800, 600]),
                             ("ocr", "Ready to install LZ_UI_TARGET")):
            invalid = copy.deepcopy(record)
            invalid["frame"][field] = value
            invalid_records.append((f"frame.{field}", value, invalid))
        for field in ("configured_disk_id", "attestation", "partition_table", "bootloader", "partitions"):
            invalid = copy.deepcopy(record)
            invalid["target"].pop(field)
            invalid_records.append((f"target.{field}", "missing", invalid))
        for field in ("phase", "installer_state", "autoinstall", "target", "ui", "frame",
                      "final_confirmation_started"):
            invalid = {key: value for key, value in record.items() if key != field}
            invalid_records.append((field, "missing", invalid))

        for field, value, invalid in invalid_records:
            with self.subTest(field=field, value=value), self.assertRaises((ValueError, RuntimeError)):
                interactive.require_post_handoff_evidence(
                    invalid, "LZ_UI_TARGET", before, after, firmware="uefi"
                )
        with self.assertRaises((ValueError, RuntimeError)):
            interactive.require_post_handoff_evidence(record, "LZ_UI_KEEP", before, after, firmware="uefi")
        with self.assertRaises((ValueError, RuntimeError)):
            interactive.require_post_handoff_evidence(
                record, "LZ_UI_TARGET", before, after | {"target.raw": "f" * 64}, firmware="uefi"
            )
        for invalid_before, invalid_after in (
            ({"target.raw": "bad"}, {"target.raw": "bad"}),
            ({"target.raw": "b" * 64, "keep.raw": "c" * 64},
             {"target.raw": "b" * 64}),
        ):
            with self.subTest(before=invalid_before, after=invalid_after), \
                    self.assertRaises(ValueError):
                interactive.require_post_handoff_evidence(
                    record, "LZ_UI_TARGET", invalid_before, invalid_after, firmware="uefi"
                )

    def test_only_distinct_regular_scratch_disks(self):
        with tempfile.TemporaryDirectory() as temp:
            scratch = Path(temp)
            target, control = scratch / "target.raw", scratch / "control.raw"
            target.touch()
            control.touch()
            args = interactive.disk_arguments(scratch, target, control)
            self.assertIn("scsi-hd,bus=installer-scsi.0,scsi-id=0,drive=target,"
                          "serial=LZ_UI_TARGET,rotation_rate=1", args)
            self.assertIn("scsi-hd,bus=installer-scsi.0,scsi-id=1,drive=control,"
                          "serial=LZ_UI_KEEP,rotation_rate=1", args)
            with self.assertRaises(ValueError):
                interactive.disk_arguments(scratch, target, target)
            control.unlink()
            control.symlink_to(target)
            with self.assertRaises(ValueError):
                interactive.disk_arguments(scratch, target, control)


if __name__ == "__main__":
    unittest.main()

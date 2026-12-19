"""Dry safety tests; no QEMU, networking, or real devices."""
import ast
from contextlib import redirect_stderr, redirect_stdout
from copy import deepcopy
from io import StringIO
import json
import os
from pathlib import Path
import stat
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock, patch

import yaml

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import qemu_offline_installer as probe


# QEMU 10.2.1's query-block reports child QOM paths for virtio-blk
# drives, but the explicit IDE CD ID and direct machine pflash paths.
FRONTENDS = {
    "target": "/machine/peripheral/localzet-target/virtio-backend",
    "install-media": "localzet-cd",
    "seed": "/machine/peripheral/localzet-seed/virtio-backend",
    "firmware-code": "/machine/system.flash0",
    "firmware-vars": "/machine/system.flash1",
    "paused-fault": "/machine/peripheral/localzet-paused-fault/virtio-backend",
}


def fake_graph(disks):
    nodes, frontends = [], []
    for disk in disks:
        leaf = f"{disk.name}-file"
        common = {
            "ro": disk.read_only, "active": True, "encrypted": False,
            "backing_file_depth": 0, "file": str(disk.path),
        }
        nodes.append({**common, "node-name": leaf, "drv": "file", "children": []})
        raw = {
            **common, "node-name": disk.name, "drv": "raw",
            "children": [{"child": "file", "node-name": leaf}],
        }
        nodes.append(raw)
        frontends.append({"qdev": FRONTENDS[disk.name], "inserted": deepcopy(raw)})
    return {"query-status": {"running": False, "status": "prelaunch"},
            "query-block": frontends, "query-named-block-nodes": nodes,
            "query-pci": [{"devices": [
                {"class_info": {"class": 0x0604}, "pci_bridge": {}},
                {"class_info": {"class": 0x0100}},
            ]}]}


class FakeQMP:
    def __init__(self, reports):
        self.reports = reports
        self.commands = []

    def request(self, name):
        self.commands.append(name)
        return self.reports.get(name)


def fake_block_reads(disks):
    return [
        {"qdev": FRONTENDS[disk.name], "node-name": disk.name,
         "stats": {field: 10 for field in probe.QMP_READ_FIELDS},
         "unused-private-fields": "do-not-export"}
        for disk in disks
    ]


def matches_workflow_predicate(predicate, github, inputs):
    """Interpret only the Boolean and equality forms used by this workflow."""
    expression = predicate.replace(" && ", " and ").replace(" || ", " or ").replace(" == true", " == True")
    context = {"github": github, "inputs": inputs}

    def value(node):
        if isinstance(node, ast.Name):
            return context[node.id]
        if isinstance(node, ast.Attribute):
            parent = value(node.value)
            return parent.get(node.attr) if isinstance(parent, dict) else None
        if isinstance(node, ast.Constant):
            return node.value
        if isinstance(node, ast.Compare) and len(node.ops) == 1 and isinstance(node.ops[0], ast.Eq):
            return value(node.left) == value(node.comparators[0])
        if isinstance(node, ast.BoolOp):
            if isinstance(node.op, ast.And):
                return all(value(item) for item in node.values)
            if isinstance(node.op, ast.Or):
                return any(value(item) for item in node.values)
        raise AssertionError(f"Unexpected workflow expression shape: {type(node).__name__}")

    return value(ast.parse(expression, mode="eval").body)


def reviewed_draft_event():
    return {
        "repository": "localzet/os", "event_name": "pull_request", "ref": "refs/pull/235/merge",
        "event": {"action": "synchronize", "before": "efbd897ded499513cf89c7c6190ba572a6073548",
                  "after": "next-head",
                  "pull_request": {
                      "number": 235, "draft": True,
                      "base": {"ref": "main", "repo": {"full_name": "localzet/os"}},
                      "head": {"ref": "fix/installer-gtk-live-activation", "sha": "next-head",
                               "repo": {"full_name": "localzet/os"}},
                  }},
    }


def job_predicate(install, env_name):
    gate = " ".join(install["env"][env_name].split())
    prefix, suffix = "${{ ( ", " ) && '1' || '0' }}"
    if not gate.startswith(prefix) or not gate.endswith(suffix):
        raise AssertionError(f"Unexpected workflow selector: {env_name}")
    return gate[len(prefix):-len(suffix)]


class OfflineInstallerTests(unittest.TestCase):
    def fixture(self, root, firmware="bios", *, install=True):
        disks = probe.media_layout(root, firmware, install=install)
        for disk in disks:
            with disk.path.open("xb") as stream:
                stream.truncate(probe.TARGET_SIZE if disk.name == "target" else 1024)
        (root / "canary.raw").write_bytes(b"untouched scratch canary")
        return disks, probe.private_inventory(root, disks)

    def test_existing_ci_runs_paused_inventory_independently_for_both_firmware(self):
        workflow = Path(__file__).resolve().parents[1] / ".github/workflows/uefi-install-smoke.yml"
        steps = yaml.safe_load(workflow.read_text(encoding="utf-8"))["jobs"]["install"]["steps"]
        ids = {step["id"]: step for step in steps if "id" in step}
        self.assertIn("Build disposable", ids["disposable_iso"]["name"])
        for firmware in ("bios", "uefi"):
            with self.subTest(firmware=firmware):
                step = ids[f"paused_{firmware}"]
                self.assertEqual(step["if"], "${{ !cancelled() && steps.disposable_iso.outcome == 'success' }}")
                self.assertFalse(step.get("continue-on-error"))
                self.assertIn("--disposable-ci --accel tcg --firmware " + firmware, step["run"])
                self.assertIn("--iso-sha256", step["run"])
                self.assertNotIn("--exercise-install", step["run"])
                self.assertNotIn("upload", step["run"])
        upload = next(step for step in steps if step.get("uses", "").startswith("actions/upload-artifact@"))
        self.assertEqual(upload["if"], "always()")
        paths = upload["with"]["path"].splitlines()
        self.assertNotIn("dist/", paths)
        self.assertFalse(any(path.endswith(".iso") or "localzet-offline" in path for path in paths))

    def test_offline_exercise_control_is_explicit_and_ref_scoped(self):
        path = Path(__file__).resolve().parents[1] / ".github/workflows/uefi-install-smoke.yml"
        workflow = yaml.safe_load(path.read_text(encoding="utf-8"))
        triggers = workflow.get("on", workflow.get(True))
        manual_inputs = triggers["workflow_dispatch"]["inputs"]
        for name in ("exercise_offline_installer", "exercise_offline_password_login"):
            self.assertIs(manual_inputs[name]["default"], False)
        install = workflow["jobs"]["install"]
        predicate = job_predicate(install, "LOCALZET_DISPOSABLE_OFFLINE_EXERCISE")
        login = job_predicate(install, "LOCALZET_DISPOSABLE_OFFLINE_TTY_LOGIN")
        faults = job_predicate(install, "LOCALZET_DISPOSABLE_PAUSED_FAULT_PROOF")
        self.assertEqual(
            " ".join(install["timeout-minutes"].split()),
            "${{ ( " + predicate + " ) && 180 || 90 }}",
        )
        manual_positive = "(inputs.exercise_offline_installer || inputs.exercise_offline_password_login)"
        self.assertEqual(login, predicate.replace(manual_positive, "inputs.exercise_offline_password_login"))
        self.assertEqual(faults, predicate.replace(manual_positive, "inputs.prove_paused_offline_refusal"))
        expected_branch = "fix/installer-gtk-live-activation"
        approved = reviewed_draft_event()
        for control in (predicate, login, faults):
            self.assertTrue(matches_workflow_predicate(control, approved, {}))
        for keys, changed in (
            (("repository",), "someone/os"),
            (("event_name",), "push"),
            (("ref",), "refs/pull/236/merge"),
            (("event", "action"), "opened"),
            (("event", "before"), "subsequent-push"),
            (("event", "before"), "d4a38b497f235e85e964c735aa1bf43e81d43158"),
            (("event", "before"), "5693205a67384c9206ceed3091bfe95db619d221"),
            (("event", "before"), "80a14e66328b14e71ed7209a413d7ff4e3f16fb1"),
            (("event", "before"), "160a915279369b2ecb0088d1bce35dbdfe7cee48"),
            (("event", "before"), "4b1b9738858e777eef782efaa89994ed2058b647"),
            (("event", "after"), "not-current-pr-head"),
            (("event", "pull_request", "number"), 236),
            (("event", "pull_request", "draft"), False),
            (("event", "pull_request", "head", "repo", "full_name"), "someone/os"),
            (("event", "pull_request", "head", "ref"), "other-branch"),
            (("event", "pull_request", "base", "ref"), "other-base"),
            (("event", "pull_request", "base", "repo", "full_name"), "someone/os"),
        ):
            with self.subTest(field=keys, changed=changed):
                event = deepcopy(approved)
                field = event
                for key in keys[:-1]:
                    field = field[key]
                field[keys[-1]] = changed
                for control in (predicate, login, faults):
                    self.assertFalse(matches_workflow_predicate(control, event, {}))
        manual = {"repository": "localzet/os", "event_name": "workflow_dispatch",
                  "ref": "refs/heads/" + expected_branch}
        for inputs, expected in (
            ({}, (False, False, False)),
            (dict.fromkeys(manual_inputs, False), (False, False, False)),
            ({"exercise_offline_installer": True}, (True, False, False)),
            ({"exercise_offline_password_login": True}, (True, True, False)),
            ({"prove_paused_offline_refusal": True}, (False, False, True)),
            (dict.fromkeys(manual_inputs, True), (True, True, True)),
        ):
            with self.subTest(inputs=inputs):
                self.assertEqual(tuple(matches_workflow_predicate(c, manual, inputs)
                                       for c in (predicate, login, faults)), expected)
        all_manual_options = dict.fromkeys(manual_inputs, True)
        for key, changed in (("ref", "refs/heads/main"), ("repository", "someone/os"),
                             ("event_name", "push")):
            for control in (predicate, login, faults):
                self.assertFalse(matches_workflow_predicate(control, {**manual, key: changed}, all_manual_options))

        steps = install["steps"]
        ids = {step["id"]: step for step in steps if "id" in step}
        upload = next(step for step in steps if step.get("uses", "").startswith("actions/upload-artifact@"))
        self.assertEqual(upload["if"], "always()")
        for firmware in ("bios", "uefi"):
            with self.subTest(firmware=firmware):
                step = ids[f"exercise_offline_{firmware}"]
                self.assertEqual(step["if"],
                                 "${{ !cancelled() && env.LOCALZET_DISPOSABLE_OFFLINE_EXERCISE == '1' && "
                                 "steps.disposable_iso.outcome == 'success' && "
                                 f"steps.paused_{firmware}.outcome == 'success' " "}}")
                self.assertFalse(step.get("continue-on-error"))
                command = step["run"]
                self.assertIn('if [[ "$LOCALZET_DISPOSABLE_OFFLINE_TTY_LOGIN" == 1 ]]; then', command)
                self.assertEqual(command.count("login_args+=(--exercise-password-login)"), 1)
                self.assertIn(' --disposable-ci --exercise-install "${login_args[@]}" ', command)
                self.assertNotIn("--prove-paused-refusal", command)
                self.assertNotIn("LOCALZET_DISPOSABLE_PAUSED_FAULT_PROOF", step["if"])
                self.assertLess(steps.index(ids[f"paused_{firmware}"]), steps.index(step))
                self.assertLess(steps.index(step), steps.index(upload))

    def test_paused_fault_ci_is_default_off_and_keeps_firmware_checks_independent(self):
        path = Path(__file__).resolve().parents[1] / ".github/workflows/uefi-install-smoke.yml"
        workflow = yaml.safe_load(path.read_text(encoding="utf-8"))
        triggers = workflow.get("on", workflow.get(True))
        self.assertIs(triggers["workflow_dispatch"]["inputs"]["prove_paused_offline_refusal"]["default"], False)
        install = workflow["jobs"]["install"]
        steps = install["steps"]
        ids = {step["id"]: step for step in steps if "id" in step}
        upload = next(step for step in steps if step.get("uses", "").startswith("actions/upload-artifact@"))
        for firmware in ("bios", "uefi"):
            with self.subTest(firmware=firmware):
                step = ids[f"paused_fault_{firmware}"]
                self.assertEqual(step["if"],
                                 "${{ !cancelled() && env.LOCALZET_DISPOSABLE_PAUSED_FAULT_PROOF == '1' && "
                                 "steps.disposable_iso.outcome == 'success' && "
                                 f"steps.paused_{firmware}.outcome == 'success' " "}}")
                self.assertIn("for fault in extra-writable wrong-backing; do", step["run"])
                self.assertIn("--iso-sha256", step["run"])
                self.assertIn("--disposable-ci --accel tcg --firmware " + firmware, step["run"])
                self.assertIn('--prove-paused-refusal "$fault"', step["run"])
                self.assertNotIn("--exercise-install", step["run"])
                self.assertNotIn("--exercise-password-login", step["run"])
                self.assertFalse(step.get("continue-on-error"))
                self.assertEqual(upload["if"], "always()")
                self.assertLess(steps.index(ids[f"paused_{firmware}"]), steps.index(step))
                self.assertLess(steps.index(step), steps.index(upload))
                self.assertNotIn("paused_fault_", ids[f"exercise_offline_{firmware}"]["if"])

    def test_guest_attestation_is_only_requested_by_the_offline_detached_harness(self):
        checkout = Path(__file__).resolve().parents[1]
        guest = (checkout / "packaging/installer/vm-installed-ready.sh").read_text()
        ordinary = (checkout / "scripts/qemu-subiquity-install-smoke.py").read_text()
        ordinary_channel = (checkout / "scripts/qemu_serial.py").read_text()
        boundary = 'if [[ -c /dev/virtio-ports/' + probe.DETACHED_ATTESTATION_SWITCH + ' ]]; then'
        self.assertIn(boundary, guest)
        self.assertNotIn(probe.DETACHED_ATTESTATION_SWITCH, ordinary + ordinary_channel)
        self.assertLess(guest.index('lsblk -dn -o PKNAME'), guest.index(boundary))
        self.assertLess(guest.index(boundary), guest.index("LOCALZET_INSTALLED_ROOT_ON_TARGET=ext4"))
        self.assertLess(guest.index("LOCALZET_INSTALLED_ROOT_ON_TARGET=ext4"), guest.index("LOCALZET_INSTALLED_READY"))

    def test_detached_boot_requires_ordered_firmware_root_and_esp_evidence(self):
        for firmware, esp in (("bios", b"absent"), ("uefi", b"vfat")):
            with self.subTest(firmware=firmware):
                lines = [probe.CHECKS_STARTED, probe.FIRMWARE_MARKER + firmware.encode(),
                         probe.ROOT_MARKER + b"ext4", probe.ESP_MARKER + esp, probe.READY]
                evidence = b"\n".join(lines) + b"\n"
                self.assertTrue(probe.detached_ready(evidence, firmware))
                self.assertFalse(probe.detached_ready(evidence[:-1], firmware))
                for wrong in (
                    lines[:1] + lines[2:],
                    lines[:2] + [probe.ROOT_MARKER + b"btrfs"] + lines[3:],
                    lines[:3] + [probe.ESP_MARKER + b"other"] + lines[4:],
                    lines[:1] + [probe.FIRMWARE_MARKER + b"unexpected"] + lines[2:],
                    lines[:1] + [lines[2], lines[1]] + lines[3:],
                    lines[:2] + [lines[1]] + lines[2:],
                ):
                    with self.assertRaisesRegex(probe.Refused, "firmware-or-target-evidence-mismatch"):
                        probe.detached_ready(b"\n".join(wrong) + b"\n", firmware)
                with self.assertRaisesRegex(probe.Refused, "^installed-readiness-failed$"):
                    probe.detached_ready(evidence + b"LOCALZET_INSTALLED_FAILED do-not-export\n", firmware)

    def test_detached_readiness_never_uses_the_installer_console(self):
        with tempfile.TemporaryDirectory() as work:
            root = Path(work)
            lines = [probe.CHECKS_STARTED, probe.FIRMWARE_MARKER + b"bios",
                     probe.ROOT_MARKER + b"ext4", probe.ESP_MARKER + b"absent", probe.READY]
            evidence = b"\n".join(lines) + b"\n"
            proc = SimpleNamespace(poll=lambda: 0)
            (root / "guest.serial").write_bytes(evidence)
            with self.assertRaisesRegex(probe.Refused, "detached-guest-exited"):
                probe.monitor_detached_boot(proc, root, "bios", 1)
            (root / "installed.evidence").write_bytes(evidence)
            probe.monitor_detached_boot(proc, root, "bios", 1)

    def test_unavailable_kvm_refuses_before_launch_without_fallback(self):
        with tempfile.TemporaryDirectory() as work:
            root = Path(work)
            self.fixture(root)
            args = SimpleNamespace(firmware="bios", accel="kvm", kvm_acl_user="runner")
            with patch.object(probe, "ensure_kvm_access_for_user", side_effect=RuntimeError), \
                    patch.object(probe.subprocess, "Popen") as launch:
                with self.assertRaisesRegex(probe.Refused, "kvm-access-denied"):
                    probe.run_guest(root, args, install=True, release=True)
            launch.assert_not_called()

    def test_inventory_only_does_not_resume_guest(self):
        for firmware in ("bios", "uefi"):
            with self.subTest(firmware=firmware), tempfile.TemporaryDirectory() as work:
                root = Path(work)
                disks, before = self.fixture(root, firmware)
                qmp = FakeQMP(fake_graph(disks))
                probe.check_and_release(qmp, root, disks, before, release=False)
                self.assertEqual(qmp.commands, [
                    "query-status", "query-block", "query-named-block-nodes", "query-pci",
                ])

    def test_explicit_release_follows_all_checks(self):
        with tempfile.TemporaryDirectory() as work:
            root = Path(work)
            disks, before = self.fixture(root, "uefi")
            qmp = FakeQMP(fake_graph(disks))
            probe.check_and_release(qmp, root, disks, before, release=True)
            self.assertEqual(qmp.commands[-2:], ["query-pci", "cont"])

    def test_bad_inventory_never_continues(self):
        with tempfile.TemporaryDirectory() as work:
            root = Path(work)
            disks, before = self.fixture(root, "uefi")
            matrices = {
                "already running": lambda sample: sample["query-status"].update(running=True),
                "extra frontend": lambda sample: sample["query-block"].append({"qdev": "another"}),
                "no expected frontend": lambda sample: sample["query-block"].pop(),
                "bare PCI ID is not a backend": lambda sample: sample["query-block"][0].update(qdev="localzet-target"),
                "unrecognized virtio child": lambda sample: sample["query-block"][0].update(
                    qdev="/machine/peripheral/unexpected/virtio-backend",
                ),
                "seed backend presented as target": lambda sample: sample["query-block"][0].update(
                    inserted=deepcopy(sample["query-block"][2]["inserted"]),
                ),
                "hidden backend": lambda sample: sample["query-named-block-nodes"].append({"node-name": "keep"}),
                "wrong file": lambda sample: sample["query-named-block-nodes"][0].update(file=str(root / "canary.raw")),
                "second data leaf": lambda sample: sample["query-named-block-nodes"][1]["children"].append(
                    {"child": "backing", "node-name": "seed-file"},
                ),
                "overlay": lambda sample: sample["query-named-block-nodes"][1].update(drv="qcow2"),
                "writable media": lambda sample: sample["query-named-block-nodes"][2].update(ro=False),
                "NIC behind bridge": lambda sample: sample["query-pci"][0]["devices"][0]["pci_bridge"].update(
                    devices=[{"class_info": {"class": 0x0200}}],
                ),
                "missing PCI response": lambda sample: sample.update({"query-pci": None}),
                "wrong pflash frontend": lambda sample: sample["query-block"][-1].update(qdev="localzet-host-disk"),
                "missing children field": lambda sample: sample["query-named-block-nodes"][1].pop("children"),
            }
            for case, modify in matrices.items():
                with self.subTest(case=case):
                    graph = fake_graph(disks)
                    modify(graph)
                    qmp = FakeQMP(graph)
                    with self.assertRaises(probe.Refused):
                        probe.check_and_release(qmp, root, disks, before, release=True)
                    self.assertNotIn("cont", qmp.commands)

    def test_changed_filesystem_identity_cannot_resume_guest(self):
        with tempfile.TemporaryDirectory() as work:
            root = Path(work)
            disks, before = self.fixture(root)
            replaced = root / "new-target.raw"
            with replaced.open("xb") as stream:
                stream.truncate(probe.TARGET_SIZE)
            replaced.replace(root / "target.raw")
            qmp = FakeQMP(fake_graph(disks))
            with self.assertRaisesRegex(probe.Refused, "backing-identity-changed"):
                probe.check_and_release(qmp, root, disks, before, release=True)
            self.assertNotIn("cont", qmp.commands)

    def test_symlink_hardlink_and_nonregular_backing_are_rejected(self):
        with tempfile.TemporaryDirectory() as work:
            root = Path(work)
            original = root / "fixture.raw"
            original.write_bytes(b"fixture")
            peer = root / "alias.raw"
            peer.symlink_to(original)
            with self.assertRaises(probe.Refused):
                probe.regular_identity(peer)
            peer.unlink()
            os.link(original, peer)
            with self.assertRaises(probe.Refused):
                probe.regular_identity(original)
            with patch.object(Path, "lstat", return_value=SimpleNamespace(st_mode=stat.S_IFBLK)):
                with self.assertRaises(probe.Refused):
                    probe.regular_identity(original)

    def test_commands_use_only_plain_scratch_backings_and_private_firmware(self):
        for firmware in ("bios", "uefi"):
            for install in (True, False):
                with self.subTest(firmware=firmware, install=install), tempfile.TemporaryDirectory() as work:
                    root = Path(work)
                    command = probe.vm_command(root, firmware, "tcg", install=install)
                    self.assertIn("-S", command)
                    self.assertIn("-nodefaults", command)
                    self.assertEqual(command[command.index("-nic") + 1], "none")
                    self.assertNotIn("-netdev", command)
                    self.assertIn(
                        f"virtio-blk-pci,id=localzet-target,drive=target,serial={probe.TARGET_SERIAL},"
                        f"bootindex={2 if install else 1}", command,
                    )
                    seed = "virtio-blk-pci,id=localzet-seed,drive=seed,serial=LZ_NOCLOUD_SEED"
                    self.assertEqual(seed in command, install)
                    self.assertEqual("null,id=offline-attestation-switch" in command, not install)
                    self.assertEqual(any(probe.DETACHED_ATTESTATION_SWITCH in value for value in command), not install)
                    self.assertFalse(any("canary" in value or "/dev/fdset/" in value for value in command))
                    options = [json.loads(command[i + 1]) for i, opt in enumerate(command) if opt == "-blockdev"]
                    leaves = {node["node-name"]: node for node in options if node["driver"] == "file"}
                    expected = {"target-file"}
                    if install:
                        expected |= {"install-media-file", "seed-file"}
                    if firmware == "uefi":
                        expected |= {"firmware-code-file", "firmware-vars-file"}
                    self.assertEqual(set(leaves), expected)
                    self.assertEqual(
                        {name for name, node in leaves.items() if not node["read-only"]},
                        {"target-file", "firmware-vars-file"} if firmware == "uefi" else {"target-file"},
                    )
                    self.assertTrue(all(Path(node["filename"]).parent == root for node in leaves.values()))

    def test_password_uart_bound_to_detached_boot_checks_only(self):
        token = "z" * 43  # Synthetic placeholder, kept off the launch arguments.
        for firmware in ("bios", "uefi"):
            with self.subTest(firmware=firmware), tempfile.TemporaryDirectory() as work:
                root = Path(work)
                disks, _ = self.fixture(root, firmware, install=False)
                qmp = FakeQMP(fake_graph(disks))
                args = SimpleNamespace(
                    firmware=firmware, accel="tcg", kvm_acl_user=None, exercise_install=True, boot_timeout=481,
                )
                events = []
                transport = MagicMock()
                channel = transport.__enter__.return_value

                def connect(*_args):
                    self.assertNotIn("cont", qmp.commands)
                    events.append("open")
                    return transport

                def ready(_process, actual_root, actual_firmware, timeout):
                    self.assertEqual(qmp.commands, [
                        "query-status", "query-block", "query-named-block-nodes", "query-pci", "cont",
                    ])
                    self.assertEqual((actual_root, actual_firmware, timeout), (root, firmware, 481))
                    events.append("ready")

                def prove(actual_channel, value, *, boot_deadline):
                    self.assertIs(actual_channel, channel)
                    self.assertTrue(value == token)  # Do not log either input on assertion failure.
                    self.assertEqual(boot_deadline, 1481)
                    events.append("pam")
                    return "ru" if firmware == "bios" else "en"

                with (
                    patch.object(probe.subprocess, "Popen") as launch,
                    patch.object(probe, "connect_monitor"),
                    patch.object(probe, "QMP", return_value=qmp),
                    patch.object(probe, "connect_tty_login", side_effect=connect),
                    patch.object(probe, "monitor_detached_boot", side_effect=ready),
                    patch.object(probe, "prove_tty_password", side_effect=prove),
                    patch.object(probe.time, "monotonic", return_value=1000),
                ):
                    process = launch.return_value.__enter__.return_value
                    process.poll.return_value = None
                    language = probe.run_guest(root, args, install=False, release=True, tty_password=token)
                self.assertEqual(language, "ru" if firmware == "bios" else "en")
                command = launch.call_args.args[0]
                self.assertEqual(events, ["open", "ready", "pam"])
                self.assertFalse(any(token in argument for argument in command))
                self.assertEqual([command[i+1] for i, option in enumerate(command) if option == "-serial"],
                                 [f"file:{root / 'guest.serial'}", "chardev:offline-tty-login"])
                self.assertFalse(any("install-media" in option or "seed" in option for option in command))
                self.assertEqual(command[command.index("-nic") + 1], "none")
                transport.__exit__.assert_called_once()
                process.terminate.assert_called_once()

    def test_getty_phase_reports_only_complete_post_ready_allowlisted_lines(self):
        stale = b"LOCALZET_TTY_PHASE unit=inactive process=login nologin=both user_sessions=inactive"
        bad = b"LOCALZET_TTY_PHASE unit=private-unit process=private-process nologin=other user_sessions=other"
        agetty = b"LOCALZET_TTY_PHASE unit=active process=agetty nologin=none user_sessions=active"
        login = b"LOCALZET_TTY_PHASE unit=active process=login nologin=runtime user_sessions=activating"
        for lines in ([], [stale, probe.READY], [probe.READY, bad], [probe.READY, agetty, probe.READY]):
            with self.subTest(lines=lines):
                self.assertEqual(probe.observe_tty_getty(lines), {"witness": "unavailable"})
        self.assertEqual(probe.observe_tty_getty([stale, probe.READY, agetty, bad]), {
            "witness": "observed", "last_unit": "active", "last_process": "agetty",
            "agetty_seen": True, "login_seen": False,
            "nologin_last": "none", "nologin_seen": False, "user_sessions_last": "active",
        })
        self.assertEqual(probe.observe_tty_getty([probe.READY, agetty, login, agetty, None]), {
            "witness": "observed", "last_unit": "active", "last_process": "agetty",
            "agetty_seen": True, "login_seen": True,
            "nologin_last": "none", "nologin_seen": True, "user_sessions_last": "active",
        })

    def test_tty_phase_observer_stays_on_private_detached_fixture(self):
        path = Path(__file__).resolve().parents[1] / "packaging/installer/vm-installed-ready.sh"
        guest = path.read_text()
        observe, _, main_getty = guest.partition("if (( $# != 0 )); then")
        self.assertIn('exec > "$port"', observe)
        self.assertIn('[[ -c "$port" && -c "$offline_switch" && -c "$tty_switch" && -c /dev/ttyS1 ]]',
                      observe)
        self.assertIn("systemd-detect-virt --vm --quiet", observe)
        self.assertIn('readlink "/proc/$pid/exe"', observe)
        self.assertNotIn("journalctl", observe)
        self.assertNotIn("stty", observe)
        self.assertIn("-e /var/run/nologin", observe)
        self.assertIn("-e /etc/nologin", observe)
        self.assertIn("systemd-user-sessions.service --property=ActiveState --value", observe)
        self.assertNotIn("cat /etc/nologin", observe)
        self.assertIn("RuntimeMaxSec=82s", main_getty)
        self.assertIn("systemd-run --quiet --no-block --collect", main_getty)
        self.assertLess(main_getty.index("LOCALZET_INSTALLED_READY"), main_getty.index("systemd-run"))
        self.assertIn("exec > /dev/null 2>&1\n            systemd-run", main_getty)

    def test_password_timeout_attaches_only_serial_shapes_and_getty_phase(self):
        token = "z" * 43
        with tempfile.TemporaryDirectory() as work:
            iso = Path(work) / "verified-input.iso"
            iso.write_bytes(b"synthetic ISO")
            args = SimpleNamespace(iso=iso, iso_sha256=probe.file_digest(iso),
                                   firmware="bios", exercise_install=True)
            shape = {
                "username_echo": "complete-line", "terminal_eol": "mixed", "post_username_output": "echo-only",
            }

            def timeout(scratch, _args, *, install, release, tty_password=None):
                self.assertTrue(release)
                if install:
                    self.assertIsNone(tty_password)
                    return
                self.assertTrue(tty_password == token)
                (scratch / "installed.evidence").write_bytes(
                    probe.READY + b"\n"
                    b"LOCALZET_TTY_PHASE unit=active process=agetty nologin=none user_sessions=active\n"
                    b"LOCALZET_TTY_PHASE unit=active process=login nologin=persistent user_sessions=active\n"
                    b"LOCALZET_TTY_PHASE unit=private-unit process=private-process nologin=bad user_sessions=bad\n"
                    b"arbitrary-private-log-line\n"
                )
                raise probe.TtyLoginRefused("tty-login-password-prompt-timeout", shape)

            with patch.object(probe, "prepare_autoinstall_iso", return_value=token), \
                    patch.object(probe, "run_guest", side_effect=timeout):
                with self.assertRaisesRegex(probe.Refused, "^tty-login-password-prompt-timeout$") as caught:
                    probe.run(args, exercise_password_login=True)
            observed = caught.exception.observations
            self.assertEqual(observed, {
                "tty_password_wait": shape,
                "tty_getty": {
                    "witness": "observed", "last_unit": "active", "last_process": "login",
                    "agetty_seen": True, "login_seen": True,
                    "nologin_last": "persistent", "nologin_seen": True, "user_sessions_last": "active",
                },
            })
            summary = json.dumps(observed)
            self.assertFalse(any(value in summary for value in (token, "arbitrary-private", "private-unit")))

    def test_tty_probe_refuses_install_paused_and_fault_modes_before_launch(self):
        token = "z" * 43
        with patch.object(probe.subprocess, "Popen") as launch:
            for install, release, fault, positive in (
                (True, True, None, True),
                (False, False, None, True),
                (True, False, "wrong-backing", False),
                (False, True, "extra-writable", True),
                (False, True, None, False),
            ):
                with self.subTest(install=install, release=release, fault=fault, positive=positive):
                    with self.assertRaisesRegex(probe.Refused, "^invalid-tty-login-mode$"):
                        probe.run_guest(
                            Path("/not-read"), SimpleNamespace(exercise_install=positive),
                            install=install, release=release, fault=fault, tty_password=token,
                        )
            launch.assert_not_called()
        for positive, fault in ((False, None), (True, "wrong-backing")):
            with self.assertRaisesRegex(probe.Refused, "^invalid-tty-login-mode$"):
                probe.run(SimpleNamespace(exercise_install=positive), fault=fault, exercise_password_login=True)

    def test_password_report_required_only_on_explicit_success(self):
        token = "z" * 43
        with tempfile.TemporaryDirectory() as work:
            iso = Path(work) / "verified-input.iso"
            iso.write_bytes(b"synthetic ISO")
            args = SimpleNamespace(iso=iso, iso_sha256=probe.file_digest(iso),
                                   firmware="bios", exercise_install=True)

            with patch.object(probe, "prepare_autoinstall_iso", return_value=token) as prepare, \
                    patch.object(probe, "run_guest") as guest:
                report = probe.run(args)
                self.assertEqual(prepare.call_args.kwargs, {})
                self.assertEqual(guest.call_args.kwargs, {"install": False, "release": True})
                self.assertNotIn("detached_tty_pam_login", report)
                self.assertNotIn("wrong_password_rejected", report)
                self.assertNotIn("tty_pam_prompt_language", report)

            with patch.object(probe, "prepare_autoinstall_iso", return_value=token) as prepare, \
                    patch.object(probe, "run_guest", side_effect=(None, "ru")) as guest:
                report = probe.run(args, exercise_password_login=True)
                self.assertEqual(prepare.call_args.kwargs, {"retain_test_password": True})
                self.assertEqual(len(guest.call_args_list), 2)
                self.assertEqual(guest.call_args_list[0].kwargs, {"install": True, "release": True})
                self.assertFalse(guest.call_args.kwargs["install"])
                self.assertTrue(guest.call_args.kwargs["tty_password"] == token)
                self.assertIs(report["detached_tty_pam_login"], True)
                self.assertIs(report["wrong_password_rejected"], True)
                self.assertEqual(report["tty_pam_prompt_language"], "ru")
                self.assertTrue(token not in json.dumps(report))

            with patch.object(probe, "prepare_autoinstall_iso", return_value=token), \
                    patch.object(probe, "run_guest", side_effect=(None, probe.TtyLoginRefused("tty-login-transport"))):
                with self.assertRaisesRegex(probe.Refused, "^tty-login-transport$"):
                    probe.run(args, exercise_password_login=True)

            with patch.object(probe, "prepare_autoinstall_iso", return_value=None), \
                    patch.object(probe, "run_guest") as guest:
                with self.assertRaisesRegex(probe.Refused, "^tty-login-missing-fixture$"):
                    probe.run(args, exercise_password_login=True)
                guest.assert_not_called()

    def test_language_enum_is_not_success_when_the_actual_pam_proof_is_absent(self):
        token = "z" * 43
        with tempfile.TemporaryDirectory() as work:
            iso = Path(work) / "verified-input.iso"
            iso.write_bytes(b"synthetic ISO")
            args = SimpleNamespace(iso=iso, iso_sha256=probe.file_digest(iso),
                                   firmware="bios", exercise_install=True)
            for value in (None, "unexpected"):
                with self.subTest(value=value), \
                        patch.object(probe, "prepare_autoinstall_iso", return_value=token), \
                        patch.object(probe, "run_guest", side_effect=(None, value)):
                    with self.assertRaisesRegex(probe.Refused, "^tty-login-missing-pam-evidence$"):
                        probe.run(args, exercise_password_login=True)
            failure = probe.TtyLoginRefused("tty-login-shell-proof-timeout", {"pam_prompt_language": "ru"})
            with patch.object(probe, "prepare_autoinstall_iso", return_value=token), \
                    patch.object(probe, "run_guest", side_effect=(None, failure)):
                with self.assertRaisesRegex(probe.Refused, "^tty-login-shell-proof-timeout$") as caught:
                    probe.run(args, exercise_password_login=True)
            self.assertEqual(caught.exception.observations, {"tty_auth": {"pam_prompt_language": "ru"}})

    def test_cli_password_proof_does_not_inherit_paused_or_default_mode(self):
        argv = ["probe", "scratch.iso", "--iso-sha256", "d" * 64, "--firmware", "bios",
                "--disposable-ci", "--accel", "tcg"]
        with patch.dict(os.environ, {"GITHUB_ACTIONS": "true"}), \
                patch.object(probe, "run", return_value={"result": "expected"}) as probe_run, \
                redirect_stdout(StringIO()), redirect_stderr(StringIO()):
            for options, enabled in ((["--exercise-install"], False),
                                     (["--exercise-install", "--exercise-password-login"], True)):
                with patch.object(sys, "argv", argv + options):
                    self.assertEqual(probe.main(), 0)
                    self.assertIs(probe_run.call_args.kwargs["exercise_password_login"], enabled)
            calls = probe_run.call_count
            for options in (["--exercise-password-login"],
                            ["--prove-paused-refusal", "wrong-backing", "--exercise-password-login"]):
                with patch.object(sys, "argv", argv + options), self.assertRaises(SystemExit) as refused:
                    probe.main()
                self.assertEqual(refused.exception.code, 2)
            self.assertEqual(probe_run.call_count, calls)

    def fault_graph(self, root, disks, fault):
        if fault == "extra-writable":
            extra = probe.Medium("paused-fault", root / "fault.raw", False, FRONTENDS["paused-fault"])
            return fake_graph((*disks, extra))
        self.assertEqual(fault, "wrong-backing")
        return fake_graph(tuple(
            probe.Medium(disk.name, root / "fault.raw", disk.read_only, disk.frontend)
            if disk.name == "target" else disk for disk in disks
        ))

    def test_paused_fault_command_changes_only_one_synthetic_attachment(self):
        with tempfile.TemporaryDirectory() as work:
            root = Path(work)
            command = probe.vm_command(root, "uefi", "tcg", install=True)
            extra = probe.inject_paused_fault(command, root, "extra-writable")
            self.assertEqual(extra[:len(command)], command)
            self.assertEqual(extra[-2:], ["-device",
                             "virtio-blk-pci,id=localzet-paused-fault,drive=paused-fault,serial=LZ_PAUSED_FAULT"])
            self.assertEqual(json.loads(extra[-5]), {
                "driver": "file", "node-name": "paused-fault-file",
                "filename": str(root / "fault.raw"), "read-only": False,
            })
            self.assertEqual(json.loads(extra[-3]), {
                "driver": "raw", "node-name": "paused-fault", "file": "paused-fault-file", "read-only": False,
            })
            wrong = probe.inject_paused_fault(command, root, "wrong-backing")
            self.assertEqual(len(command), len(wrong))
            changes = [(old, new) for old, new in zip(command, wrong) if old != new]
            self.assertEqual(len(changes), 1)
            old, new = map(json.loads, changes[0])
            self.assertEqual(old["node-name"], "target-file")
            self.assertEqual(old["filename"], str(root / "target.raw"))
            self.assertEqual(new, {**old, "filename": str(root / "fault.raw")})
            for altered in (extra, wrong):
                self.assertIn("-S", altered)
                self.assertEqual(altered[altered.index("-nic") + 1], "none")
                self.assertNotIn("-netdev", altered)
                self.assertFalse(any("canary" in value or "/dev/fdset/" in value for value in altered))
            for unsafe in ([part for part in command if part != "-S"],
                           [*command, "-netdev", "user,id=unexpected"]):
                with self.assertRaisesRegex(probe.Refused, "^negative-test-missing-paused-isolation-flags$"):
                    probe.inject_paused_fault(unsafe, root, "extra-writable")

    def test_paused_fault_checks_exact_injected_graph_then_real_refusal(self):
        for firmware in ("bios", "uefi"):
            for fault, expected in (("extra-writable", "unexpected-qmp-frontends"),
                                    ("wrong-backing", "unexpected-qmp-backing-or-access")):
                with self.subTest(firmware=firmware, fault=fault), tempfile.TemporaryDirectory() as work:
                    root = Path(work)
                    disks, before = self.fixture(root, firmware)
                    (root / "fault.raw").write_bytes(b"synthetic fault")
                    qmp = FakeQMP(self.fault_graph(root, disks, fault))
                    self.assertEqual(probe.PAUSED_FAULT_REFUSALS[fault], expected)
                    probe.prove_paused_refusal(qmp, root, disks, before, fault)
                    self.assertEqual(qmp.commands.count("query-status"), 3)
                    self.assertEqual(qmp.commands[-1], "query-status")
                    self.assertNotIn("cont", qmp.commands)
                    unchanged = FakeQMP(fake_graph(disks))
                    with self.assertRaisesRegex(probe.Refused, "^negative-test-fault-not-observed$"):
                        probe.prove_paused_refusal(unchanged, root, disks, before, fault)
                    self.assertNotIn("cont", unchanged.commands)

    def test_paused_fault_rejects_spurious_refusal_and_any_attempt_to_resume(self):
        with tempfile.TemporaryDirectory() as work:
            root = Path(work)
            disks, before = self.fixture(root)
            (root / "fault.raw").write_bytes(b"synthetic fault")
            fault = "extra-writable"
            qmp = FakeQMP(self.fault_graph(root, disks, fault))
            with patch.object(probe, "check_and_release", side_effect=probe.Refused("other-failure")):
                with self.assertRaisesRegex(probe.Refused, "^negative-guard-did-not-refuse-expected$"):
                    probe.prove_paused_refusal(qmp, root, disks, before, fault)
            with patch.object(probe, "check_and_release", return_value=None):
                with self.assertRaisesRegex(probe.Refused, "^negative-guard-did-not-refuse-expected$"):
                    probe.prove_paused_refusal(qmp, root, disks, before, fault)

            def tries_resume(monitor, *args, release):
                self.assertTrue(release)
                with self.assertRaisesRegex(probe.Refused, "^negative-guard-attempted-resume$"):
                    monitor.request("cont")
                # Even code that catches the transport denial can't pass.
                raise probe.Refused(probe.PAUSED_FAULT_REFUSALS[fault])

            with patch.object(probe, "check_and_release", side_effect=tries_resume):
                with self.assertRaisesRegex(probe.Refused, "^negative-guard-attempted-resume$"):
                    probe.prove_paused_refusal(qmp, root, disks, before, fault)
            self.assertNotIn("cont", qmp.commands)

    def test_paused_fault_requires_second_live_prelaunch_check(self):
        with tempfile.TemporaryDirectory() as work:
            root = Path(work)
            disks, before = self.fixture(root)
            (root / "fault.raw").write_bytes(b"synthetic fault")
            qmp = FakeQMP(self.fault_graph(root, disks, "wrong-backing"))
            original = qmp.request

            def changed_status(name):
                response = original(name)
                return ({"running": True, "status": "running"}
                        if name == "query-status" and qmp.commands.count(name) == 3 else response)

            with patch.object(qmp, "request", side_effect=changed_status):
                with self.assertRaisesRegex(probe.Refused, "^guest-not-paused-before-boot$"):
                    probe.prove_paused_refusal(qmp, root, disks, before, "wrong-backing")
            self.assertNotIn("cont", qmp.commands)

    def test_paused_fault_guest_path_stops_before_boot_and_requires_empty_serial(self):
        with tempfile.TemporaryDirectory() as work:
            root = Path(work)
            disks, _ = self.fixture(root)
            (root / "fault.raw").write_bytes(b"synthetic fault")
            serial = root / "guest.serial"
            serial.touch()
            args = SimpleNamespace(firmware="bios", accel="tcg", kvm_acl_user=None)
            fault = "wrong-backing"
            qmp = FakeQMP(self.fault_graph(root, disks, fault))
            with (
                patch.object(probe.subprocess, "Popen") as launch,
                patch.object(probe, "connect_monitor"),
                patch.object(probe, "QMP", return_value=qmp),
                patch.object(probe, "monitor_install") as watch,
            ):
                process = launch.return_value.__enter__.return_value
                process.poll.return_value = None
                probe.run_guest(root, args, install=True, release=False, fault=fault)
                command = launch.call_args.args[0]
                self.assertIn("-S", command)
                self.assertTrue(any(str(root / "fault.raw") in part for part in command))
                process.terminate.assert_called_once()
                self.assertNotIn("cont", qmp.commands)
                watch.assert_not_called()
                serial.write_bytes(b"unexpected guest output")
                with self.assertRaisesRegex(probe.Refused, "^negative-test-serial-not-empty-regular-file$"):
                    probe.run_guest(root, args, install=True, release=False, fault=fault)
            with patch.object(probe.subprocess, "Popen") as launch:
                for install, release in ((True, True), (False, False)):
                    with self.assertRaisesRegex(probe.Refused, "^invalid-paused-fault-mode$"):
                        probe.run_guest(root, args, install=install, release=release, fault=fault)
                launch.assert_not_called()

    def test_paused_fault_compares_whole_target_fault_and_unattached_canary(self):
        with tempfile.TemporaryDirectory() as work:
            root = Path(work)
            iso = root / "verified-input.iso"
            iso.write_bytes(b"synthetic ISO")
            args = SimpleNamespace(iso=iso, iso_sha256=probe.file_digest(iso), firmware="bios",
                                   exercise_install=False, accel="tcg", kvm_acl_user=None)
            for changed in (None, "target.raw", "fault.raw", "canary.raw"):
                with self.subTest(changed=changed):
                    def mock_guest(scratch, args, *, install, release, fault):
                        self.assertTrue(install)
                        self.assertFalse(release)
                        self.assertEqual(fault, "wrong-backing")
                        if changed is not None:
                            with (scratch / changed).open("r+b") as output:
                                output.seek(1024)
                                old = output.read(1)
                                output.seek(1024)
                                output.write(bytes([old[0] ^ 255]))

                    with (
                        patch.object(probe, "TARGET_SIZE", 4096),
                        patch.object(probe, "prepare_autoinstall_iso"),
                        patch.object(probe, "file_digest", wraps=probe.file_digest) as digest,
                        patch.object(probe, "run_guest", side_effect=mock_guest),
                    ):
                        if changed is None:
                            report = probe.run(args, fault="wrong-backing")
                            self.assertEqual(report["result"], "paused-fault-refused-before-resume")
                            self.assertTrue(report["whole_backings_unchanged"])
                            self.assertTrue(report["guest_serial_empty"])
                            self.assertFalse(report["resume_attempted"])
                            self.assertEqual(set(report["whole_file_sha256"]), {
                                "target", "synthetic_fault", "unattached_canary",
                            })
                            for name in ("target.raw", "fault.raw", "canary.raw"):
                                self.assertEqual(sum(call.args[0].name == name for call in digest.call_args_list), 2)
                        else:
                            error = "unattached-canary-changed" if changed == "canary.raw" else (
                                "negative-test-whole-backing-changed"
                            )
                            with self.assertRaisesRegex(probe.Refused, f"^{error}$"):
                                probe.run(args, fault="wrong-backing")

    def test_uefi_delta_observes_reads_only_for_exact_known_media(self):
        disks = probe.media_layout(Path("/synthetic"), "uefi", install=True)
        baseline = fake_block_reads(disks)
        after = deepcopy(baseline)
        after[1]["stats"]["rd_operations"] += 1
        after[2]["stats"]["invalid_rd_operations"] += 1
        readings = probe.classify_uefi_reads(
            probe.block_read_counts(disks, baseline), probe.block_read_counts(disks, after), "running",
        )
        self.assertEqual(readings, {
            "sample": "observed", "machine": "running",
            "install-media": "read-observed", "seed": "read-error-observed",
            "target": "no-reads-observed", "firmware-code": "no-reads-observed",
            "firmware-vars": "no-reads-observed",
        })
        decreasing = deepcopy(after)
        decreasing[0]["stats"]["rd_operations"] -= 1
        self.assertEqual(probe.classify_uefi_reads(
            probe.block_read_counts(disks, baseline), probe.block_read_counts(disks, decreasing),
            "do-not-export",
        ), {"sample": "unavailable", "machine": "unavailable"})
        for change in (
            lambda rows: rows[1].update(qdev="unrecognized"),
            lambda rows: rows[0].update(**{"node-name": "seed"}),
            lambda rows: rows[1]["stats"].update(rd_operations=True),
            lambda rows: rows.append(deepcopy(rows[0])),
            lambda rows: rows[1]["stats"].pop("failed_rd_operations"),
        ):
            with self.subTest(change=change):
                wrong = deepcopy(baseline)
                change(wrong)
                with self.assertRaises(probe.Refused):
                    probe.block_read_counts(disks, wrong)

    def test_probe_monitor_only_queries_block_counters_and_optional_fixed_status(self):
        disks = probe.media_layout(Path("/synthetic"), "uefi", install=True)
        for include_status in (True, False):
            with self.subTest(include_status=include_status):
                qmp = FakeQMP({
                    "query-blockstats": fake_block_reads(disks),
                    "query-status": {"status": "io-error", "private": "do-not-export"},
                })
                with patch.object(probe, "connect_monitor", return_value=MagicMock()), \
                        patch.object(probe, "QMP", return_value=qmp):
                    counters, machine = probe.sample_block_reads(
                        Path("/opaque"), object(), disks, include_status=include_status,
                    )
                self.assertEqual(qmp.commands, (
                    ["query-status", "query-blockstats"] if include_status else ["query-blockstats"]
                ))
                self.assertEqual(set(counters), probe.UEFI_BLOCK_ROLES)
                self.assertEqual(machine, "io-error" if include_status else "unavailable")
        malformed = FakeQMP({"query-status": {"status": "private-value"}, "query-blockstats": []})
        with patch.object(probe, "connect_monitor", return_value=MagicMock()), \
                patch.object(probe, "QMP", return_value=malformed):
            self.assertEqual(probe.sample_block_reads(
                Path("/opaque"), object(), disks, include_status=True,
            ), (None, "unavailable"))

    def test_fixed_periodic_stage_selects_latest_complete_allowlisted_record(self):
        nonce = b"private=do-not-export"
        lines = [
            b"LOCALZET_OFFLINE_INSTALL_STAGE uptime_s=80 backend=RUNNING phase=curtin-initial outcome=started",
            None,
            b"LOCALZET_OFFLINE_INSTALL_STAGE uptime_s=120 backend=RUNNING phase=curthooks-packages outcome=started",
            b"LOCALZET_OFFLINE_INSTALL_STAGE uptime_s=121 backend=RUNNING phase=unseen outcome=failed",
            b"LOCALZET_OFFLINE_INSTALL_STAGE uptime_s=123 backend=RUNNING phase=curthooks-kernel outcome=started "
            + nonce,
            b"LOCALZET_OFFLINE_INSTALL_STAGE uptime_s=0124 backend=RUNNING phase=curthooks-kernel outcome=started",
        ]
        self.assertEqual(probe.last_offline_stage(lines), {
            "sample_uptime_s": 120, "backend": "RUNNING",
            "phase": "curthooks-packages", "outcome": "started",
        })
        self.assertEqual(probe.last_offline_stage([
            b"LOCALZET_OFFLINE_INSTALL_STAGE uptime_s=unknown backend=UNKNOWN phase=unseen outcome=unseen",
        ])["sample_uptime_s"], None)

    def test_uefi_exit_keeps_the_last_running_read_sample_explicitly_labelled(self):
        disks = probe.media_layout(Path("/synthetic"), "uefi", install=True)
        graph = fake_block_reads(disks)
        before = probe.block_read_counts(disks, graph)
        graph[1]["stats"]["rd_operations"] += 1
        running = probe.block_read_counts(disks, graph)
        result = probe.report_uefi_reads(before, None, "unavailable", (running, "running"))
        self.assertEqual(result["sample"], "observed")
        self.assertEqual(result["checkpoint"], "last-running-sample")
        self.assertEqual(result["machine"], "running")
        self.assertEqual(result["machine_at_refusal"], "unavailable")
        self.assertEqual(result["install-media"], "read-observed")
        self.assertEqual(result["baseline"], "observed")
        no_baseline = probe.report_uefi_reads(None, None, "unavailable", (running, "running"))
        self.assertEqual(no_baseline["sample"], "unavailable")
        self.assertEqual(no_baseline["baseline"], "unavailable")
        self.assertNotIn("install-media", no_baseline)

    def test_curthooks_terminal_refusal_requires_consecutive_fresh_typed_failures(self):
        def stage(age, phase="curthooks-media-metadata", outcome="failed", backend="ERROR"):
            return (
                f"LOCALZET_OFFLINE_INSTALL_STAGE uptime_s={age} backend={backend} "
                f"phase={phase} outcome={outcome}"
            ).encode("ascii")

        prev, newest = stage(100), stage(120)
        self.assertTrue(probe.confirmed_curthooks_failure([prev, b"private", newest], 126))
        for lines, elapsed in (
            ([newest], 126),
            ([prev, newest], 250),  # stale
            ([prev, newest], 90),  # future relative to the authorized run
            ([newest, newest], 126),  # not two samples
            ([stage(10), newest], 126),
            ([stage(100, outcome="warned"), newest], 126),
            ([stage(100, backend="RUNNING"), newest], 126),
            ([stage(100, "curthooks-kernel"), newest], 126),
            ([stage(100, "curtin-partitioning"), stage(120, "curtin-partitioning")], 126),
            ([stage("unknown"), newest], 126),
            ([prev, b"LOCALZET_OFFLINE_INSTALL_STAGE malformed", newest], 126),
            ([prev, None, newest], 126),
        ):
            with self.subTest(lines=lines, elapsed=elapsed):
                self.assertFalse(probe.confirmed_curthooks_failure(lines, elapsed))

    def test_curthooks_refuses_early_on_typed_error_but_never_overrides_clean_completion(self):
        evidence = (
            b"LOCALZET_OFFLINE_INSTALL_STAGE uptime_s=100 backend=ERROR "
            b"phase=curtin-curthooks outcome=failed\n"
            b"LOCALZET_OFFLINE_INSTALL_STAGE uptime_s=120 backend=ERROR "
            b"phase=curtin-curthooks outcome=failed\n"
        )
        with tempfile.TemporaryDirectory() as work:
            root = Path(work)
            serial = root / "guest.serial"
            serial.write_bytes(probe.EARLY + b"\n" + evidence)
            with patch.object(probe.time, "monotonic", side_effect=[0, 126, 126]), \
                    patch.object(probe.time, "sleep") as sleep:
                with self.assertRaisesRegex(probe.Refused, "confirmed-curthooks-failure"):
                    probe.monitor_install(SimpleNamespace(poll=lambda: None), root, 1800)
            sleep.assert_not_called()
            serial.write_bytes(probe.EARLY + b"\n" + evidence + probe.LATE + b"\n")
            probe.monitor_install(SimpleNamespace(poll=lambda: 0), root, 1)

    def test_process_exit_evidence_is_an_enum_not_a_raw_return_code(self):
        with tempfile.TemporaryDirectory() as work:
            root = Path(work)
            for rc, category in ((0, "clean"), (7, "nonzero"), (-9, "signal")):
                with self.subTest(category=category):
                    with self.assertRaisesRegex(probe.Refused, "^offline-installer-failed-or-missing-markers$") as caught:
                        probe.monitor_install(SimpleNamespace(poll=lambda: rc), root, 1)
                    self.assertEqual(caught.exception.observations, {"qemu_exit": category})

    def test_failure_serial_reports_only_allowlisted_observations(self):
        lines = [
            b"[    0.000000] Linux version 6.0 private-build-field",
            b"[    0.000000] Kernel command line: boot=casper ds=nocloud autoinstall "
            b"layerfs-path=localzet-live.squashfs opaque=do-not-export",
            probe.EARLY, probe.SNAPSHOT_START,
            b"subiquity/Meta/status_GET: SUCCESS: 200 {\"state\": \"RUNNING\", \"private\": \"do-not-export\"}",
            b"---- [[ subiquity step partitioning ]] ----",
            b"Skipping mirror check since network is not available.",
            b"--- Cloud-init status ---", b"status: done",
            b"--- NoCloud devices ---", b'/dev/vda: LABEL="CIDATA" UUID="do-not-export"',
            probe.SNAPSHOT_END, b"private-field=do-not-export",
        ]
        self.assertEqual(probe.observed_install_progress(lines), {
            "sample": "private-serial", "serial_lines": "observed", "kernel_console": True,
            "expected_boot_flags": True, "early_marker": True, "late_marker": False,
            "boot_snapshot": "complete", "snapshot_cidata": True, "snapshot_cloud_init": "done",
            "snapshot_bootstrap": "RUNNING", "snapshot_curtin": "partitioning",
            "snapshot_apt": "mirror-skipped-no-network",
        })
        evidence = probe.observed_install_progress([
            probe.SNAPSHOT_START, b"--- Cloud-init status ---", b"status: private-value",
            None, b"--- NoCloud devices ---", b'/dev/sdx: LABEL="CIDATA"',
        ])
        self.assertEqual(evidence["boot_snapshot"], "partial")
        self.assertIsNone(evidence["snapshot_cidata"])
        self.assertEqual(evidence["snapshot_cloud_init"], "unseen")
        self.assertNotIn("private-value", json.dumps(evidence))

    def test_failure_serial_has_bounded_windows_and_rejects_partial_lines(self):
        with tempfile.TemporaryDirectory() as work:
            path = Path(work) / "guest.serial"
            path.write_bytes(b"first\n" + b"x" * 8192 + b"\n" + probe.EARLY + b"\n" + probe.LATE)
            with patch.object(probe, "SERIAL_WINDOW", 128):
                lines = probe.bounded_serial_lines(path)
            self.assertEqual(lines[:2], [b"first", None])
            self.assertIn(probe.EARLY, lines)
            self.assertNotIn(probe.LATE, lines)

    def test_installer_failure_attaches_private_scratch_observation_before_removal(self):
        with tempfile.TemporaryDirectory() as work:
            iso = Path(work) / "verified-input.iso"
            iso.write_bytes(b"synthetic ISO")
            args = SimpleNamespace(iso=iso, iso_sha256=probe.file_digest(iso),
                                   firmware="bios", exercise_install=True)

            def refused_guest(root, args, *, install, release):
                self.assertTrue(install and release)
                (root / "guest.serial").write_bytes(
                    probe.EARLY + b"\nprivate=do-not-export\n"
                    b"LOCALZET_OFFLINE_INSTALL_STAGE uptime_s=180 backend=RUNNING "
                    b"phase=curtin-curthooks outcome=started\n"
                )
                with (root / "target.raw").open("r+b") as output:
                    output.seek(512)
                    output.write(b"EFI PART")
                raise probe.Refused("offline-install-late-marker-timeout")

            with patch.object(probe, "prepare_autoinstall_iso"), \
                    patch.object(probe, "run_guest", side_effect=refused_guest):
                with self.assertRaisesRegex(probe.Refused, "^offline-install-late-marker-timeout$") as caught:
                    probe.run(args)
            observations = caught.exception.observations
            self.assertTrue(observations["scratch_gpt_observed"])
            self.assertTrue(observations["early_marker"])
            self.assertFalse(observations["late_marker"])
            self.assertEqual(observations["boot_snapshot"], "unseen")
            self.assertEqual(observations["last_stage"], {
                "sample_uptime_s": 180, "backend": "RUNNING",
                "phase": "curtin-curthooks", "outcome": "started",
            })
            self.assertNotIn("do-not-export", json.dumps(observations))

    def test_offline_installer_requires_both_markers_and_clean_exit(self):
        with tempfile.TemporaryDirectory() as work:
            root = Path(work)
            proc = SimpleNamespace(poll=lambda: 0)
            serial = root / "guest.serial"
            serial.write_bytes(probe.LATE + b"\n" + probe.EARLY + b"\n")
            with self.assertRaisesRegex(probe.Refused, "late-marker-before-early"):
                probe.monitor_install(proc, root, 1)
            serial.write_bytes(probe.EARLY + b"\n")
            with self.assertRaisesRegex(probe.Refused, "missing-markers"):
                probe.monitor_install(proc, root, 1)
            serial.write_bytes(probe.EARLY + b"\n" + probe.LATE + b"\n")
            probe.monitor_install(proc, root, 1)


if __name__ == "__main__":
    unittest.main()

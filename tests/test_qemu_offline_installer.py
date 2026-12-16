"""Dry safety tests; no QEMU, networking, or real devices."""
from copy import deepcopy
import json
import os
from pathlib import Path
import stat
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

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

"""Tests for the Live installer handoff; none of these writes to a block device."""
from __future__ import annotations

import importlib.util
import io
import json
import os
from pathlib import Path
import socket
import tempfile
import threading
import unittest
from unittest import mock
import yaml

from localzet.installer import live_handoff as handoff
from localzet.installer.target import read_only_target_plan


def disk(path: str, serial: str, **kwargs):
    value = {
        "name": path.rsplit("/", 1)[-1], "path": path, "type": "disk",
        "size": 128 * 1024**3, "ro": False, "rm": False, "rota": False,
        "model": "Test SSD", "serial": serial, "wwn": "", "tran": "nvme",
        "mountpoints": [], "children": [],
        "pttype": None, "fstype": None, "uuid": None, "partuuid": None,
    }
    value.update(kwargs)
    return value


def payload():
    return {"blockdevices": [
        disk("/dev/nvme0n1", "KEEP-DISK", children=[{
            "name": "nvme0n1p1", "path": "/dev/nvme0n1p1", "type": "part",
            "size": 1024**3, "fstype": "ext4", "mountpoints": ["/"],
        }]),
        disk("/dev/nvme1n1", "INSTALL-DISK"),
    ]}


HASH = "$6$salt$" + "A" * 86


def request_for(inventory_payload=None):
    inventory_payload = inventory_payload or payload()
    target_plan = read_only_target_plan(inventory_payload, "serial:INSTALL-DISK")
    return {
        "selected_identity": target_plan["selected_identity"],
        "hardware_fingerprint": target_plan["hardware_fingerprint"],
        "layout_fingerprint": target_plan["layout_fingerprint"],
        "real_name": "Test User",
        "username": "test-user",
        "password": "valid test password",
        "password_confirmation": "valid test password",
    }


class LiveInventoryTests(unittest.TestCase):
    def test_inventory_exposes_only_read_only_facts_and_stable_serial_identity(self):
        result = handoff.build_inventory(payload())
        self.assertEqual(result["operation"], "read_only_inventory")
        self.assertFalse(result["writable_operations_available"])
        self.assertFalse(result["install_ready"])
        self.assertEqual(result["disks"][0]["identity"], "serial:KEEP-DISK")
        self.assertEqual(result["disks"][1]["identity"], "serial:INSTALL-DISK")
        self.assertEqual(result["disks"][0]["status"], "blocked")
        self.assertEqual(result["disks"][1]["status"], "manual_review_only")

    def test_duplicate_serial_is_blocked_in_inventory_and_plan(self):
        source = payload()
        source["blockdevices"].append(disk("/dev/nvme2n1", "INSTALL-DISK"))
        result = handoff.build_inventory(source)
        self.assertEqual(result["disks"][1]["status"], "blocked")
        self.assertIn("Disk serial is not unique", result["disks"][1]["blockers"])
        with self.assertRaisesRegex(handoff.HandoffError, "ambiguous"):
            handoff.plan(source, "serial:INSTALL-DISK")

    def test_plan_is_read_only_and_requires_unique_serial_for_autoinstall(self):
        result = handoff.plan(payload(), "serial:INSTALL-DISK")
        self.assertEqual(result["operation"], "read_only_target_plan")
        self.assertFalse(result["install_ready"])
        self.assertFalse(result["write_operations_available"])
        source = payload()
        source["blockdevices"][1]["serial"] = ""
        source["blockdevices"][1]["wwn"] = "0x1234"
        with self.assertRaisesRegex(handoff.HandoffError, "unique serial"):
            handoff.plan(source, "wwn:0x1234")


class BlankOnlyHandoffTests(unittest.TestCase):
    def assert_protected(self, target_changes, reason, *, remove=()):
        source = payload()
        source["blockdevices"][1].update(target_changes)
        for key in remove:
            del source["blockdevices"][1][key]
        source["blockdevices"].append(disk("/dev/nvme2n1", "SPARE-DISK"))
        # Keep the generic inspector advisory, and construct a valid request
        # using it to prove the privileged helper enforces its own policy.
        request = request_for(source)
        rows = handoff.build_inventory(source)["disks"]
        row = rows[1]
        self.assertEqual(row["status"], "blocked")
        self.assertEqual(rows[2]["status"], "manual_review_only")
        self.assertRegex("; ".join(row["blockers"]), reason)
        with self.assertRaisesRegex(handoff.HandoffError, reason):
            handoff.plan(source, "serial:INSTALL-DISK")
        with tempfile.TemporaryDirectory() as directory:
            config_path = Path(directory) / "autoinstall.yaml"
            previous = b"previous Localzet contents"
            config_path.write_bytes(previous)
            with mock.patch.object(handoff, "_read_previous_config", return_value=previous), \
                 mock.patch.object(handoff, "_atomic_write") as write:
                restart = mock.Mock()
                hasher = mock.Mock()
                with self.assertRaisesRegex(handoff.HandoffError, reason):
                    handoff.prepare_handoff(
                        request, read_inventory=lambda: source, config_path=config_path,
                        restart=restart, password_hasher=hasher,
                    )
                write.assert_not_called()
            self.assertEqual(config_path.read_bytes(), previous)
            hasher.assert_not_called()
            restart.assert_not_called()

    def test_existing_gpt_ext4_is_blocked_even_when_unmounted(self):
        self.assert_protected({
            "pttype": "gpt",
            "children": [{"type": "part", "fstype": "ext4", "mountpoints": [None]}],
        }, "Existing partitions")

    def test_gpt_without_partitions_is_not_blank(self):
        self.assert_protected({"pttype": "gpt"}, "partition-table")

    def test_signatures_without_partitions_are_not_blank(self):
        self.assert_protected({"fstype": "ext4"}, "filesystem signatures")

    def test_fat_esp_is_not_blank(self):
        self.assert_protected({
            "children": [{"type": "part", "fstype": "vfat", "mountpoints": [None]}],
        }, "Existing partitions")

    def test_missing_signature_facts_fail_closed(self):
        self.assert_protected({}, "signature inventory is incomplete", remove=("pttype",))

    def test_ready_to_stage_rejects_gpt_appearing_during_password_hash(self):
        initial, changed = payload(), payload()
        changed["blockdevices"][1]["pttype"] = "gpt"
        reads = mock.Mock(side_effect=[initial, changed])
        hasher = mock.Mock(return_value=HASH)
        restart = mock.Mock()
        with tempfile.TemporaryDirectory() as directory:
            config_path = Path(directory) / "autoinstall.yaml"
            with mock.patch.object(handoff, "_atomic_write") as write:
                with self.assertRaisesRegex(handoff.HandoffError, "layout_fingerprint"):
                    handoff.prepare_handoff(
                        request_for(initial), read_inventory=reads, config_path=config_path,
                        restart=restart, password_hasher=hasher,
                    )
                write.assert_not_called()
            self.assertFalse(config_path.exists())
        self.assertEqual(reads.call_count, 2)
        hasher.assert_called_once()
        restart.assert_not_called()

    def test_failed_second_inventory_is_not_a_blank_result(self):
        initial = payload()
        reads = mock.Mock(side_effect=[initial, OSError("probe failed")])
        restart = mock.Mock()
        with tempfile.TemporaryDirectory() as directory:
            config_path = Path(directory) / "autoinstall.yaml"
            with self.assertRaisesRegex(OSError, "probe failed"):
                handoff.prepare_handoff(
                    request_for(initial), read_inventory=reads, config_path=config_path,
                    restart=restart, password_hasher=lambda _password: HASH,
                )
            self.assertFalse(config_path.exists())
        restart.assert_not_called()


class LiveAutoinstallTests(unittest.TestCase):
    def test_config_uses_direct_layout_match_and_full_identity_without_interactive_sections(self):
        config = handoff.build_autoinstall_config(
            serial="INSTALL-DISK", real_name="Test User", username="test-user",
            hostname="localzet-test-user-pc", password_hash=HASH,
        )
        self.assertEqual(config["version"], 1)
        self.assertEqual(config["source"], {"id": "localzet-desktop"})
        self.assertEqual(config["storage"]["layout"], {
            "name": "direct", "match": {"serial": "INSTALL-DISK"},
        })
        self.assertEqual(config["identity"], {
            "realname": "Test User", "username": "test-user",
            "hostname": "localzet-test-user-pc", "password": HASH,
        })
        self.assertEqual(config["locale"], "ru_RU.UTF-8")
        self.assertNotIn("interactive-sections", config)
        with self.assertRaises(handoff.HandoffError):
            handoff.build_autoinstall_config(
                serial="SSD*", real_name="Test User", username="test-user",
                hostname="localzet-test-user-pc", password_hash=HASH,
            )

    def test_prepare_revalidates_hardware_and_partition_layout_before_staging(self):
        source = payload()
        request = request_for(source)
        source["blockdevices"][1]["children"] = [{
            "name": "nvme1n1p1", "type": "part", "size": 1024**3,
            "fstype": "ext4", "mountpoints": [],
        }]
        called = []
        with tempfile.TemporaryDirectory() as directory:
            config_path = Path(directory) / "autoinstall.yaml"
            with self.assertRaisesRegex(handoff.HandoffError, "layout_fingerprint"):
                handoff.prepare_handoff(
                    request, read_inventory=lambda: source, config_path=config_path,
                    restart=lambda: called.append("restart"),
                    password_hasher=lambda _password: HASH,
                )
            self.assertFalse(config_path.exists())
            self.assertEqual(called, [])

    def test_prepare_rejects_changed_target_size_before_staging(self):
        source = payload()
        request = request_for(source)
        source["blockdevices"][1]["size"] += 1024**3
        with tempfile.TemporaryDirectory() as directory:
            config_path = Path(directory) / "autoinstall.yaml"
            with self.assertRaisesRegex(handoff.HandoffError, "hardware_fingerprint"):
                handoff.prepare_handoff(
                    request, read_inventory=lambda: source, config_path=config_path,
                    restart=lambda: None, password_hasher=lambda _password: HASH,
                )
            self.assertFalse(config_path.exists())

    def test_prepare_stages_config_but_never_runs_a_disk_writer(self):
        request = request_for()
        restarted = []
        with tempfile.TemporaryDirectory() as directory:
            config_path = Path(directory) / "autoinstall.yaml"
            with mock.patch.object(handoff.subprocess, "run") as run:
                result = handoff.prepare_handoff(
                    request, read_inventory=payload, config_path=config_path,
                    restart=lambda: restarted.append(True),
                    password_hasher=lambda _password: HASH,
                )
            self.assertFalse(run.called)
            self.assertEqual(restarted, [True])
            self.assertEqual(result["status"], "prepared")
            self.assertTrue(result["final_confirmation_required"])
            self.assertFalse(result["disk_writes_started"])
            contents = config_path.read_text(encoding="utf-8")
            self.assertTrue(contents.startswith(handoff.LOCALZET_MARKER))
            config = json.loads(contents[len(handoff.LOCALZET_MARKER):])
            self.assertEqual(yaml.safe_load(contents), config)
            self.assertEqual(config["storage"]["layout"]["match"], {
                "serial": "INSTALL-DISK",
            })
            self.assertEqual(config["identity"]["password"], HASH)
            self.assertNotIn(request["password"], contents)
            self.assertEqual(config_path.stat().st_mode & 0o777, 0o600)

    def test_invalid_identity_is_rejected_without_hashing_or_staging(self):
        request = request_for()
        request["username"] = "Bad User"
        called = []
        with tempfile.TemporaryDirectory() as directory:
            config_path = Path(directory) / "autoinstall.yaml"
            with self.assertRaisesRegex(handoff.HandoffError, "Username"):
                handoff.prepare_handoff(
                    request, read_inventory=payload, config_path=config_path,
                    restart=lambda: called.append("restart"),
                    password_hasher=lambda _password: called.append("hash") or HASH,
                )
            self.assertFalse(config_path.exists())
            self.assertEqual(called, [])

    def test_mismatched_password_confirmation_is_rejected(self):
        request = request_for()
        request["password_confirmation"] = "different password"
        with self.assertRaisesRegex(handoff.HandoffError, "does not match"):
            handoff.prepare_handoff(
                request, read_inventory=payload,
                password_hasher=lambda _password: HASH,
            )

    def test_existing_user_config_is_never_overwritten(self):
        request = request_for()
        with tempfile.TemporaryDirectory() as directory:
            config_path = Path(directory) / "autoinstall.yaml"
            user_config = b"version: 1\nstorage: {}\n"
            config_path.write_bytes(user_config)
            with self.assertRaises(handoff.HandoffError):
                handoff.prepare_handoff(
                    request, read_inventory=payload, config_path=config_path,
                    restart=lambda: None, password_hasher=lambda _password: HASH,
                )
            self.assertEqual(config_path.read_bytes(), user_config)

    def test_symlink_config_path_is_never_followed_or_overwritten(self):
        request = request_for()
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            victim = root / "user-file"
            victim.write_text("keep", encoding="utf-8")
            config_path = root / "autoinstall.yaml"
            config_path.symlink_to(victim)
            with self.assertRaisesRegex(handoff.HandoffError, "trusted regular"):
                handoff.prepare_handoff(
                    request, read_inventory=payload, config_path=config_path,
                    restart=lambda: None, password_hasher=lambda _password: HASH,
                )
            self.assertEqual(victim.read_text(encoding="utf-8"), "keep")

    def test_definitive_restart_rejection_rolls_back_staged_config(self):
        request = request_for()
        with tempfile.TemporaryDirectory() as directory:
            config_path = Path(directory) / "autoinstall.yaml"

            def reject():
                raise handoff.DefinitiveRestartError("HTTP 503")

            with self.assertRaises(handoff.DefinitiveRestartError):
                handoff.prepare_handoff(
                    request, read_inventory=payload, config_path=config_path,
                    restart=reject, password_hasher=lambda _password: HASH,
                )
            self.assertFalse(config_path.exists())

    def test_uncertain_restart_keeps_staged_config_for_recovery(self):
        request = request_for()
        with tempfile.TemporaryDirectory() as directory:
            config_path = Path(directory) / "autoinstall.yaml"

            def uncertain():
                raise handoff.RestartOutcomeUncertain("connection closed")

            with self.assertRaises(handoff.RestartOutcomeUncertain):
                handoff.prepare_handoff(
                    request, read_inventory=payload, config_path=config_path,
                    restart=uncertain, password_hasher=lambda _password: HASH,
                )
            self.assertTrue(config_path.exists())

    def test_owned_config_is_restored_after_definitive_restart_rejection(self):
        request = request_for()
        with tempfile.TemporaryDirectory() as directory:
            config_path = Path(directory) / "autoinstall.yaml"
            previous = (handoff.LOCALZET_MARKER + '{"version":1}\n').encode()
            config_path.write_bytes(previous)

            def reject():
                raise handoff.DefinitiveRestartError("HTTP 503")

            with mock.patch.object(handoff, "_read_previous_config", return_value=previous):
                with self.assertRaises(handoff.DefinitiveRestartError):
                    handoff.prepare_handoff(
                        request, read_inventory=payload, config_path=config_path,
                        restart=reject, password_hasher=lambda _password: HASH,
                    )
            self.assertEqual(config_path.read_bytes(), previous)


class RuntimeGateTests(unittest.TestCase):
    def test_exact_bootstrap_version_and_revision_are_required(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            snap = root / handoff.EXPECTED_BOOTSTRAP_REVISION / "meta" / "snap.yaml"
            snap.parent.mkdir(parents=True)
            snap.write_text(
                "name: ubuntu-desktop-bootstrap\nversion: 26.04.1\n", encoding="utf-8",
            )
            current = root / "current"
            current.symlink_to(snap.parents[1])
            handoff.require_supported_bootstrap(current / "meta" / "snap.yaml")
            snap.write_text(
                "name: ubuntu-desktop-bootstrap\nversion: 26.04.2\n", encoding="utf-8",
            )
            with self.assertRaisesRegex(handoff.HandoffError, "not validated"):
                handoff.require_supported_bootstrap(current / "meta" / "snap.yaml")

    def test_wrong_bootstrap_revision_is_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            snap = root / "666" / "meta" / "snap.yaml"
            snap.parent.mkdir(parents=True)
            snap.write_text(
                "name: ubuntu-desktop-bootstrap\nversion: 26.04.1\n", encoding="utf-8",
            )
            with self.assertRaisesRegex(handoff.HandoffError, "not validated"):
                handoff.require_supported_bootstrap(snap)

    def test_cmdline_autoinstall_switch_is_rejected_to_preserve_confirmation(self):
        with tempfile.TemporaryDirectory() as directory:
            cmdline = Path(directory) / "cmdline"
            cmdline.write_text("boot=casper quiet ds=nocloud", encoding="utf-8")
            handoff.require_interactive_confirmation(cmdline)
            cmdline.write_text("boot=casper autoinstall", encoding="utf-8")
            with self.assertRaisesRegex(handoff.HandoffError, "bypass"):
                handoff.require_interactive_confirmation(cmdline)

    def test_restart_uses_only_subiquity_meta_endpoint_and_propagates_rejection(self):
        with tempfile.TemporaryDirectory() as directory:
            socket_path = Path(directory) / "subiquity.sock"
            server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            server.bind(str(socket_path))
            server.listen(1)
            observed = []

            def respond():
                client, _ = server.accept()
                with client:
                    request = client.recv(4096)
                    observed.append(request)
                    client.sendall(
                        b"HTTP/1.1 503 Service Unavailable\r\n"
                        b"Content-Length: 0\r\nConnection: close\r\n\r\n"
                    )

            thread = threading.Thread(target=respond)
            thread.start()
            try:
                with self.assertRaisesRegex(handoff.DefinitiveRestartError, "HTTP 503"):
                    handoff.request_subiquity_restart(socket_path)
            finally:
                thread.join(timeout=5)
                server.close()
            self.assertEqual(len(observed), 1)
            self.assertTrue(observed[0].startswith(b"POST /meta/restart HTTP/1.1"))

    def test_password_hash_command_receives_secret_only_on_stdin(self):
        with mock.patch.object(handoff.subprocess, "run") as run:
            run.return_value = mock.Mock(stdout=HASH + "\n")
            self.assertEqual(handoff.hash_password("not a cli argument"), HASH)
        argv = run.call_args.args[0]
        kwargs = run.call_args.kwargs
        self.assertEqual(argv, ["openssl", "passwd", "-6", "-stdin"])
        self.assertNotIn("not a cli argument", argv)
        self.assertEqual(kwargs["input"], "not a cli argument\n")


def load_helper_script():
    path = Path(__file__).parents[1] / "packaging/live/localzet-installer-helper.py"
    spec = importlib.util.spec_from_file_location("localzet_installer_helper", path)
    module = importlib.util.module_from_spec(spec)
    assert spec and spec.loader
    spec.loader.exec_module(module)
    return module


class HelperCommandTests(unittest.TestCase):
    def test_wrong_snap_version_stops_before_reading_request_or_staging_config(self):
        helper = load_helper_script()
        with tempfile.TemporaryDirectory() as directory:
            config_path = Path(directory) / "autoinstall.yaml"
            with mock.patch.object(handoff.os, "geteuid", return_value=0), \
                 mock.patch.object(handoff, "read_lsblk") as read_inventory, \
                 mock.patch.object(handoff, "require_supported_bootstrap",
                                   side_effect=handoff.HandoffError("not validated")), \
                 mock.patch.object(handoff, "AUTOINSTALL_PATH", config_path):
                result = helper.main(["prepare"])
            self.assertEqual(result, 2)
            read_inventory.assert_not_called()
            self.assertFalse(config_path.exists())


if __name__ == "__main__":
    unittest.main()

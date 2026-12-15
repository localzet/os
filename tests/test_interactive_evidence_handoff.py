"""Read-only evidence checks for runtime serial-bound installer handoff."""
import importlib.util
import json
from pathlib import Path
import unittest


ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location(
    "interactive_evidence", ROOT / "packaging/installer/interactive-evidence.py"
)
evidence = importlib.util.module_from_spec(SPEC)
assert SPEC.loader
SPEC.loader.exec_module(evidence)


CANONICAL_SERIAL = "0QEMU_QEMU_HARDDISK_LZ_UI_TARGET"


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

    def test_configured_storage_target_must_resolve_to_selected_serial(self):
        payload = {"blockdevices": [
            disk("/dev/vda", "LZ_UI_TARGET"), disk("/dev/vdb", "LZ_UI_KEEP"),
        ]}
        storage = {"disks": [
            {"id": "disk-vda", "path": "/dev/vda"},
            {"id": "disk-vdb", "path": "/dev/vdb"},
        ]}
        guided = {"configured": {"target": {"disk_id": "disk-vda"}}}
        result = evidence.post_handoff_storage_summary(
            payload, storage, guided, "LZ_UI_TARGET"
        )
        self.assertEqual(result["configured_target_count"], 1)
        self.assertEqual(result["target_serial"], "LZ_UI_TARGET")
        guided["configured"] = {"targets": [
            {"disk_id": "disk-vda"}, {"disk_id": "disk-vdb"},
        ]}
        with self.assertRaisesRegex(RuntimeError, "exactly one disk"):
            evidence.post_handoff_storage_summary(
                payload, storage, guided, "LZ_UI_TARGET"
            )

    def test_configured_target_rejects_disk_id_mismatch(self):
        payload = {"blockdevices": [disk("/dev/vda", "LZ_UI_TARGET")]}
        storage = {"disks": [{"id": "disk-vda", "path": "/dev/vda"}]}
        guided = {"configured": {"target": {"disk_id": "disk-vda"}}}
        with self.assertRaisesRegex(RuntimeError, "selected serial"):
            evidence.post_handoff_storage_summary(
                payload, storage, guided, "LZ_UI_KEEP"
            )

    def test_public_handoff_state_omits_arbitrary_backend_and_account_data(self):
        observed = evidence.public_handoff_state(
            {"state": "ERROR", "interactive": False, "error": "private backend message"},
            {"configured": {"user": "private account data"}},
        )
        self.assertEqual(observed, {"type": "handoff-state", "installer_state": "ERROR",
                                    "interactive": False, "guided_configured": True})
        for malformed in (None, {}, "private account data", ["ERROR"]):
            observed = evidence.public_handoff_state(
                {"state": malformed, "interactive": "unknown"}, {"configured": None},
            )
            self.assertEqual(observed, {"type": "handoff-state", "installer_state": "UNRECOGNIZED",
                                        "interactive": None, "guided_configured": False})

    def test_meta_status_is_get_only_and_explicitly_allowlisted(self):
        self.assertIn(evidence.STATUS_ENDPOINT, evidence.ENDPOINTS)
        with self.assertRaisesRegex(ValueError, "unapproved"):
            evidence.get_json("/meta/confirm")


if __name__ == "__main__":
    unittest.main()

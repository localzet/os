import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from localzet_installer_contract import (  # noqa: E402
    format_size,
    parse_helper_json,
    validate_account,
    validate_inventory,
    validate_plan,
)


class InstallerUiContractTests(unittest.TestCase):
    def test_inventory_requires_read_only_contract(self):
        value = {"operation": "read_only_inventory",
                 "writable_operations_available": False, "disks": []}
        self.assertEqual(validate_inventory(value), [])
        value["writable_operations_available"] = True
        with self.assertRaises(ValueError):
            validate_inventory(value)

    def test_plan_requires_exact_identity_and_no_write_claim(self):
        plan = {
            "operation": "read_only_target_plan",
            "selected_identity": "serial:TEST-1",
            "hardware_fingerprint": "h1",
            "layout_fingerprint": "l1",
            "target": {"status": "manual_review_only"},
            "install_ready": False,
            "write_operations_available": False,
            "requires_backup": True,
            "requires_destructive_confirmation": True,
        }
        self.assertEqual(validate_plan(plan, "serial:TEST-1"), plan)
        with self.assertRaises(ValueError):
            validate_plan(plan, "serial:OTHER")
        plan["write_operations_available"] = True
        with self.assertRaises(ValueError):
            validate_plan(plan, "serial:TEST-1")

    def test_account_fields_are_validated_without_returning_secrets(self):
        self.assertIsNone(validate_account("Ada Lovelace", "ada", "secret-123", "secret-123"))
        self.assertIsNotNone(validate_account("Ada", "Bad Name", "secret-123", "secret-123"))
        self.assertIsNotNone(validate_account("Ada", "ada", "secret-123", "other-123"))
        self.assertIsNotNone(validate_account("Ada", "ada", "short", "short"))

    def test_json_and_size_helpers_handle_malformed_values(self):
        self.assertEqual(parse_helper_json('{"ok": true}'), {"ok": True})
        with self.assertRaises(ValueError):
            parse_helper_json("[]")
        self.assertEqual(format_size(64 * 1024**3), "64 GiB")
        self.assertEqual(format_size("bad"), "Размер не определён")


if __name__ == "__main__":
    unittest.main()

"""Advisory disk policy regression: not evidence of Subiquity enforcement."""
import unittest
from localzet.installer.target import read_only_target_plan, revalidate_target, TargetSelectionError


def disk(serial, **changes):
    return {"type": "disk", "name": serial, "path": "/dev/" + serial,
            "serial": serial, "size": 64 * 1024**3, "ro": False,
            "rm": False, "rota": False, "tran": "nvme", "children": [], **changes}


class InteractivePolicyTests(unittest.TestCase):
    def test_blocked_target_does_not_fall_back_to_control(self):
        control = disk("control")
        for change in (
            {"ro": True}, {"rm": True}, {"tran": "usb"},
            {"children": [{"type": "part", "fstype": "crypto_LUKS"}]},
            {"children": [{"type": "part", "fstype": "linux_raid_member"}]},
            {"children": [{"type": "part", "fstype": "LVM2_member"}]},
            {"children": [{"type": "part", "mountpoints": ["/cdrom"]}]},
            {"children": [{"type": "part", "mountpoints": ["/mnt/data"]}]},
            {"children": [{"type": "part", "ro": True}]},
        ):
            with self.subTest(change=change):
                with self.assertRaises(TargetSelectionError):
                    read_only_target_plan({"blockdevices": [control, disk("target", **change)]}, "serial:target")

    def test_existing_partitions_require_explicit_review_and_never_grant_write(self):
        target = disk("target", children=[{"type": "part", "fstype": "ext4", "mountpoints": [None]}])
        payload = {"blockdevices": [disk("control"), target]}
        plan = read_only_target_plan(payload, "serial:target")
        self.assertTrue(plan["requires_destructive_confirmation"])
        self.assertTrue(plan["requires_backup"])
        self.assertFalse(plan["write_operations_available"])
        self.assertEqual(plan["non_target_disks"][0]["serial"], "control")
        self.assertTrue(any("Existing partitions" in w for w in plan["target"]["warnings"]))
        target["children"][0]["mountpoints"] = ["/mnt/data"]
        with self.assertRaises(TargetSelectionError):
            revalidate_target(payload, plan)

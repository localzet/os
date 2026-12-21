"""Only an actual, stable, pinned Subiquity DIRECT model can prove review."""
import copy
import json
import unittest
from unittest.mock import Mock

from localzet.installer import applied_plan as plan
from localzet.installer.udev_serial import DeviceSerials


MIB = plan.MIB
DISK_SIZE = 40 * 1024**3
BINDING = DeviceSerials("/dev/sda", "8:0", "LZ_UI_TARGET",
                        "0QEMU_QEMU_HARDDISK_LZ_UI_TARGET", "LZ_UI_TARGET")


def example(firmware="UEFI", *, binding=BINDING, keep_path="/dev/sdb",
            keep_serial="LZ_UI_KEEP", keep_number="8:16", size=DISK_SIZE):
    """Match the pinned FOR_API renderer and v2 projection field shapes."""
    devices = {"blockdevices": [
        {"type": "disk", "path": binding.path, "serial": binding.observed,
         "maj:min": binding.device_number, "size": size, "ro": False,
         "children": [], "fstype": None, "pttype": None, "uuid": None, "partuuid": None},
        {"type": "disk", "path": keep_path, "serial": keep_serial,
         "maj:min": keep_number, "size": size, "ro": False,
         "pttype": "gpt", "fstype": None, "uuid": None, "partuuid": None},
    ]}
    old_disk = {"type": "disk", "id": "disk-selected", "path": binding.path,
                "serial": binding.canonical}
    keep_disk = {"type": "disk", "id": "disk-keep", "path": keep_path,
                 "serial": keep_serial, "ptable": "gpt"}
    keep_partition = {"type": "partition", "id": "partition-keep", "device": "disk-keep",
                      "offset": MIB, "size": 1024 * MIB, "number": 1}
    keep_format = {"type": "format", "id": "format-keep", "volume": "partition-keep",
                   "fstype": "ext4"}
    origin = [old_disk, keep_disk, keep_partition, keep_format]
    unchanged = [raw | {"preserve": True} for raw in origin]
    unchanged[0] |= {"name": "", "is_in_use": False, "has_in_use_partition": False,
                     "grub_device": False, "info": {binding.path: {"SIZE": str(size)}}}
    uefi = firmware == "UEFI"
    boot_size = 1075 * MIB if uefi else MIB
    root_size = size // MIB * MIB - 2 * MIB - boot_size
    base = {"status": "DONE", "storage_version": 2, "bootloader": firmware,
            "error_report": None, "orig_config": origin, "config": unchanged}
    boot = {"type": "partition", "id": "partition-0", "device": "disk-selected",
            "offset": MIB, "size": boot_size, "number": 1, "preserve": False,
            "is_in_use": False, "flag": "boot" if uefi else "bios_grub"}
    if uefi:
        boot |= {"wipe": "superblock", "grub_device": True}
    root = {"type": "partition", "id": "partition-1", "device": "disk-selected",
            "offset": MIB + boot_size, "size": root_size, "number": 2, "preserve": False,
            "is_in_use": False, "wipe": "superblock"}
    root_format = {"type": "format", "id": "format-root", "volume": root["id"],
                   "fstype": "ext4", "preserve": False}
    root_mount = {"type": "mount", "id": "mount-root", "path": "/", "device": "format-root"}
    extra = [boot, root, root_format, root_mount]
    if uefi:
        extra += [
            {"type": "format", "id": "format-esp", "volume": boot["id"],
             "fstype": "fat32", "preserve": False},
            {"type": "mount", "id": "mount-esp", "path": "/boot/efi", "device": "format-esp"},
        ]
    active = base | {"config": [
        unchanged[0] | {"ptable": "gpt", "wipe": "superblock-recursive",
                        "preserve": False, "grub_device": not uefi},
        *unchanged[1:], *extra,
    ]}
    projection = {"status": "DONE", "need_root": False, "need_boot": False, "disks": [
        {"id": "disk-selected", "path": binding.path, "ptable": "gpt",
         "boot_device": True, "preserve": False, "size": size,
         "partitions": [
             {"$type": "Partition", "number": 1, "offset": MIB, "size": boot_size,
              "preserve": False, "boot": True, "effectively_encrypted": False,
              "format": "fat32" if uefi else None, "mount": "/boot/efi" if uefi else None},
             {"$type": "Partition", "number": 2, "offset": MIB + boot_size, "size": root_size,
              "preserve": False, "boot": False, "effectively_encrypted": False,
              "format": "ext4", "mount": "/"},
         ]},
        {"id": "disk-keep", "path": keep_path},
    ]}
    return tuple(copy.deepcopy(value) for value in (devices, base, active, projection))


STAT_BASELINE = (20, 1, 128, 45, 2, 3, 44, 55, 0, 100, 120, 0, 0, 0, 0, 1, 1)
STAT_AFTER_READS = (23, 2, 152, 49, 2, 3, 44, 55, 0, 102, 125, 0, 0, 0, 0, 1, 1)


def stat_text(counters):
    return " ".join(str(count) for count in counters)


def probed_example(firmware="UEFI"):
    """Match the pinned Probert metadata shape on target, KEEP and its partition."""
    devices, before, after, projection = example(firmware)
    for index, path in enumerate(("/dev/sda", "/dev/sdb", "/dev/sdb1")):
        old, new = before["config"][index], after["config"][index]
        old["path"] = new["path"] = path
        raw = {
            "DEVNAME": path, "ID_SERIAL": f"canonical-wire-{index}", "MAJOR": "8",
            "MINOR": str(index), "ID_FS_UUID": f"stable-uuid-{index}",
            "DEVLINKS": f"/dev/disk/by-id/id-{index} /dev/disk/by-path/path-{index}",
            "attrs": {"size": str(DISK_SIZE), "ro": "0", "inflight": "0 0",
                      "stat": stat_text(STAT_BASELINE)},
        }
        old["info"] = {path: copy.deepcopy(raw)}
        now = copy.deepcopy(raw)
        now["DEVLINKS"] = " ".join(reversed(raw["DEVLINKS"].split(" ")))
        now["attrs"]["stat"] = "  " + stat_text(STAT_AFTER_READS) + "\n"
        new["info"] = {path: now}
    return devices, before, after, projection


class AppliedPlanTests(unittest.TestCase):
    def assert_rejection(self, mutate):
        devices, before, after, projection = example()
        baseline = plan.baseline_plan(before, devices, BINDING, "UEFI")
        mutate(devices, before, after, projection)
        with self.assertRaises(plan.AppliedPlanError):
            plan.applied_plan(after, projection, devices, baseline)

    def test_exact_firmware_plans_keep_non_target_and_emit_only_safe_summary(self):
        for firmware, role in (("BIOS", "bios-grub"), ("UEFI", "efi-system")):
            with self.subTest(firmware=firmware):
                devices, before, after, projection = example(firmware)
                baseline = plan.baseline_plan(before, devices, BINDING, firmware)
                result = plan.applied_plan(after, projection, devices, baseline)
                self.assertEqual(result["target_serial"], "LZ_UI_TARGET")
                self.assertEqual(result["bootloader"], firmware)
                self.assertEqual(result["configured_target_count"], 1)
                self.assertEqual([x["role"] for x in result["partitions"]],
                                 [role, "ext4-root"])
                self.assertNotIn(BINDING.canonical, str(result))
                self.assertNotIn("disk-keep", str(result))
                self.assertNotIn("orig_config", str(result))

    def test_untouched_baseline_refuses_off_target_writes_unknown_and_no_blank_target(self):
        mutations = (
            lambda d, g: g["config"][1].update(preserve=False),
            lambda d, g: g["config"][1].update(grub_device=True),
            lambda d, g: g["config"][2].update(resize=True),
            lambda d, g: g["config"][0].update(serial=BINDING.observed),
            lambda d, g: g["config"][1].update(path="/dev/foreign"),
            lambda d, g: g["config"][3].update(type="dm_crypt"),
            lambda d, g: g["orig_config"][0].update(path="/dev/foreign"),
            lambda d, g: d["blockdevices"][0].update(fstype="crypto_LUKS"),
            lambda d, g: d["blockdevices"][0].pop("partuuid"),
        )
        for mutation in mutations:
            devices, before, _after, _projection = example()
            mutation(devices, before)
            with self.subTest(mutation=mutation), self.assertRaises(plan.AppliedPlanError):
                plan.baseline_plan(before, devices, BINDING, "UEFI")

    def test_surprise_writes_and_graph_aliases_refuse(self):
        mutations = (
            lambda d, b, a, p: a["config"][1].update(preserve=False),
            lambda d, b, a, p: a["config"][1].update(wipe="superblock"),
            lambda d, b, a, p: a["config"][1].update(grub_device=True),
            lambda d, b, a, p: a["config"].pop(2),
            lambda d, b, a, p: a["config"][4].update(device="disk-keep"),
            lambda d, b, a, p: a["config"][4].update(device="partition-0"),
            lambda d, b, a, p: a["config"][4].update(type="lvm_partition"),
            lambda d, b, a, p: a["config"][4].update(resize=True),
            lambda d, b, a, p: a["config"][4].update(offset=0),
            lambda d, b, a, p: a["config"][5].update(offset=MIB),
            lambda d, b, a, p: a["config"][5].update(number=1),
            lambda d, b, a, p: a["config"][6].update(volume="partition-keep"),
            lambda d, b, a, p: a["config"][6].update(extra_options=["unexpected"]),
            lambda d, b, a, p: a["config"][7].update(path="/mnt"),
            lambda d, b, a, p: a["config"][7].update(device="mount-root"),
            lambda d, b, a, p: a["config"][7].update(device="format-esp"),
            lambda d, b, a, p: a["config"][9].update(device="format-root"),
            lambda d, b, a, p: a["config"].append(dict(a["config"][0])),
            lambda d, b, a, p: a["config"].append(a["config"][0] | {"id": "alias"}),
            lambda d, b, a, p: a["config"].pop(),
            lambda d, b, a, p: a.update(config=b["config"]),
            lambda d, b, a, p: a.update(bootloader="BIOS"),
        )
        for mutate in mutations:
            with self.subTest(mutation=mutate):
                self.assert_rejection(mutate)

    def test_protected_drift_still_refuses_and_exports_only_bounded_schema_enums(self):
        devices, before, after, projection = example()
        before["config"][1]["info"] = {"/dev/private-path": {
            "attrs": {"stat": "private old counter", "inflight": "0 0", "size": "123"},
            "ID_FS_UUID": "private historical UUID",
            "private original key": "private old field",
        }}
        after["config"][1]["info"] = {"/dev/private-path": {
            "attrs": {"stat": "private new counter", "inflight": "1 0", "size": "123",
                      "private unexpected sysfs name": "private attribute"},
            "ID_FS_UUID": "private UUID is different",
            "private original key": "private new field",
        }}
        after["config"][2]["wipe"] = "private mutation value"
        after["config"][0]["info"][BINDING.path]["SIZE"] = "private target metadata"
        baseline = plan.baseline_plan(before, devices, BINDING, "UEFI")
        with self.assertRaisesRegex(plan.ProtectedActionDrift, "A protected storage action changed") as exc:
            plan.applied_plan(after, projection, devices, baseline)
        diagnosis = exc.exception.diagnostic
        self.assertEqual(diagnosis["changed_action_count"], 2)
        self.assertEqual(diagnosis["omitted_action_count"], 0)
        self.assertEqual(diagnosis["groups"], [
            {"action_kind": "disk", "action_fields": ["info"],
             "info_fields": ["ID_FS_UUID", "attrs", "other"],
             "attribute_fields": ["inflight", "stat", "other"], "count": 1},
            {"action_kind": "partition", "action_fields": ["wipe"],
             "info_fields": [], "attribute_fields": [], "count": 1},
        ])
        self.assertEqual(diagnosis["selected_action_drift"],
                         {"action_kind": "disk", "action_fields": ["info"],
                          "info_fields": ["other"], "attribute_fields": []})
        serialized = json.dumps(diagnosis)
        for hidden in ("private", BINDING.path, "disk-keep", "partition-keep", BINDING.canonical):
            self.assertNotIn(hidden, serialized)

    def test_protected_drift_missing_action_and_unexpected_info_shape_still_refuse(self):
        for fault in ("missing-format", "changed-metadata-path"):
            with self.subTest(fault=fault):
                devices, before, after, projection = example()
                if fault == "missing-format":
                    after["config"].pop(3)
                    fields, info_fields = ["missing"], []
                else:
                    before["config"][1]["info"] = {"/dev/private-1": {"attrs": {"stat": "1"}}}
                    after["config"][1]["info"] = {"/dev/private-2": {"attrs": {"stat": "1"}}}
                    fields, info_fields = ["info"], ["shape"]
                baseline = plan.baseline_plan(before, devices, BINDING, "UEFI")
                with self.assertRaises(plan.ProtectedActionDrift) as exc:
                    plan.applied_plan(after, projection, devices, baseline)
                group, = exc.exception.diagnostic["groups"]
                self.assertEqual(group["action_fields"], fields)
                self.assertEqual(group["info_fields"], info_fields)
                self.assertNotIn("private", str(exc.exception.diagnostic))

    def test_provider_link_order_and_monotone_read_counters_are_semantically_equivalent(self):
        for firmware in ("BIOS", "UEFI"):
            with self.subTest(firmware=firmware):
                devices, before, after, projection = probed_example(firmware)
                baseline = plan.baseline_plan(before, devices, BINDING, firmware)
                result = plan.applied_plan(after, projection, devices, baseline)
                self.assertEqual(result["target_serial"], BINDING.observed)
                self.assertEqual(result["bootloader"], firmware)

    def test_write_discard_flush_and_inflight_changes_never_match_read_activity(self):
        for position in (4, 5, 6, 7, 8, 11, 12, 13, 14, 15, 16):
            for row, path in ((0, "/dev/sda"), (1, "/dev/sdb"), (2, "/dev/sdb1")):
                with self.subTest(position=position, path=path):
                    devices, before, after, projection = probed_example()
                    baseline = plan.baseline_plan(before, devices, BINDING, "UEFI")
                    counters = list(STAT_AFTER_READS)
                    counters[position] += 1
                    after["config"][row]["info"][path]["attrs"]["stat"] = stat_text(counters)
                    with self.assertRaises(plan.AppliedPlanError) as refusal:
                        plan.applied_plan(after, projection, devices, baseline)
                    expected = "stat-in-flight" if position == 8 else "stat-write-discard-flush"
                    if isinstance(refusal.exception, plan.ProtectedActionDrift):
                        group, = refusal.exception.diagnostic["groups"]
                        self.assertEqual(group["equivalence_refusal"], expected)
                    else:
                        self.assertIn(expected, str(refusal.exception))

        # The in-flight field may not drift or stay nonzero when accepting
        # changed counters; it has no read/write attribution.
        for post_inflight in (0, 1):
            devices, before, after, projection = probed_example()
            for view, inflight, counts in ((before, 1, STAT_BASELINE),
                                            (after, post_inflight, STAT_AFTER_READS)):
                counters = list(counts)
                counters[8] = inflight
                view["config"][1]["info"]["/dev/sdb"]["attrs"]["stat"] = stat_text(counters)
            baseline = plan.baseline_plan(before, devices, BINDING, "UEFI")
            with self.assertRaises(plan.AppliedPlanError):
                plan.applied_plan(after, projection, devices, baseline)

    def test_bad_counter_format_and_decreasing_read_activity_refuse(self):
        reset = list(STAT_AFTER_READS)
        reset[2] = 0
        overwide = list(STAT_AFTER_READS)
        overwide[0] = 2**64
        for counters in ("", "0 " * 11, "0 " * 18, "-1 " + "0 " * 16,
                         stat_text(reset), stat_text(overwide), None, list(STAT_AFTER_READS)):
            with self.subTest(counters=counters):
                devices, before, after, projection = probed_example()
                baseline = plan.baseline_plan(before, devices, BINDING, "UEFI")
                after["config"][1]["info"]["/dev/sdb"]["attrs"]["stat"] = counters
                with self.assertRaises(plan.ProtectedActionDrift) as refusal:
                    plan.applied_plan(after, projection, devices, baseline)
                group, = refusal.exception.diagnostic["groups"]
                expected = "stat-read-counter-regressed" if counters == stat_text(reset) else "stat-format"
                self.assertEqual(group["equivalence_refusal"], expected)

    def test_device_aliases_and_all_other_metadata_stay_exact(self):
        alias_variants = (
            "/dev/disk/by-id/id-1",
            "/dev/disk/by-id/id-1 /dev/disk/by-path/path-1 /dev/disk/by-id/extra",
            "/dev/disk/by-id/id-1 /dev/disk/by-path/path-1 /dev/disk/by-id/id-1",
            "/dev/disk/by-id/id-1 /dev/other/path-1",
            "/dev/disk/by-id/id-1 /not-dev/disk/path-1",
            "/dev/disk/by-id/id-1 /dev/../disk/path-1",
            "/dev/disk/by-id/id-1\t/dev/disk/by-path/path-1",
            " /dev/disk/by-id/id-1 /dev/disk/by-path/path-1",
        )
        for aliases in alias_variants:
            with self.subTest(aliases=aliases):
                devices, before, after, projection = probed_example()
                baseline = plan.baseline_plan(before, devices, BINDING, "UEFI")
                after["config"][1]["info"]["/dev/sdb"]["DEVLINKS"] = aliases
                with self.assertRaises(plan.ProtectedActionDrift) as refusal:
                    plan.applied_plan(after, projection, devices, baseline)
                group, = refusal.exception.diagnostic["groups"]
                self.assertIn(group["equivalence_refusal"], {"devlinks-membership", "devlinks-format"})
                self.assertNotIn(aliases, json.dumps(group))

        for scope, key, value in (("info", "ID_SERIAL", "wrong-serial"),
                                  ("info", "ID_FS_UUID", "wrong-fs-uuid"),
                                  ("info", "DEVNAME", "/dev/elsewhere"),
                                  ("info", "MINOR", "100"),
                                  ("info", "unexpected", "unclassified"),
                                  ("attrs", "size", "32768"),
                                  ("attrs", "ro", "1"),
                                  ("attrs", "inflight", "1 0"),
                                  ("attrs", "unexpected", "unclassified")):
            with self.subTest(scope=scope, key=key):
                devices, before, after, projection = probed_example()
                baseline = plan.baseline_plan(before, devices, BINDING, "UEFI")
                metadata = after["config"][1]["info"]["/dev/sdb"]
                (metadata if scope == "info" else metadata["attrs"])[key] = value
                with self.assertRaises(plan.AppliedPlanError):
                    plan.applied_plan(after, projection, devices, baseline)

    def test_destructive_and_identity_mutations_refuse_despite_equivalent_read_metadata(self):
        for mutate in (
            lambda graph: graph["config"][0].update(serial="wrong-selected-device"),
            lambda graph: graph["config"][1].update(path="/dev/sdc"),
            lambda graph: graph["config"][1].update(preserve=False),
            lambda graph: graph["config"][1].update(wipe="superblock"),
            lambda graph: graph["config"][1].update(grub_device=True),
            lambda graph: graph["config"][2].update(device="disk-selected"),
            lambda graph: graph["config"][2].update(offset=MIB * 2),
            lambda graph: graph["config"][2].update(size=MIB * 2),
            lambda graph: graph["config"][2].update(resize=True),
            lambda graph: graph["config"][3].update(fstype="xfs"),
            lambda graph: graph["orig_config"][1].update(ptable="msdos"),
        ):
            with self.subTest(mutation=mutate):
                devices, before, after, projection = probed_example()
                baseline = plan.baseline_plan(before, devices, BINDING, "UEFI")
                mutate(after)
                with self.assertRaises(plan.AppliedPlanError):
                    plan.applied_plan(after, projection, devices, baseline)

    def test_repeated_post_probe_is_still_raw_exact_not_normalized(self):
        devices, before, after, projection = probed_example()
        baseline = plan.baseline_plan(before, devices, BINDING, "UEFI")
        changed = copy.deepcopy(after)
        metadata = changed["config"][1]["info"]["/dev/sdb"]
        metadata["DEVLINKS"] = " ".join(reversed(metadata["DEVLINKS"].split(" ")))
        read = Mock(side_effect=[
            {"state": "NEEDS_CONFIRMATION", "interactive": False}, after, projection, changed,
        ])
        with self.assertRaisesRegex(plan.AppliedPlanError, "Applied model changed"):
            plan.attest_pending(read, lambda: devices, baseline)

    def test_inventory_and_storage_projection_must_agree_with_the_applied_graph(self):
        mutations = (
            lambda d, b, a, p: d["blockdevices"][0].update(path="/dev/sdz"),
            lambda d, b, a, p: d["blockdevices"][0].update(**{"maj:min": "8:99"}),
            lambda d, b, a, p: d["blockdevices"][1].update(serial=BINDING.observed),
            lambda d, b, a, p: d["blockdevices"][0].update(ro=True),
            lambda d, b, a, p: d["blockdevices"][0].update(children=[{}]),
            lambda d, b, a, p: a["orig_config"][1].update(ptable="msdos"),
            lambda d, b, a, p: a["config"][0].update(serial=BINDING.observed),
            lambda d, b, a, p: p.update(need_root=True),
            lambda d, b, a, p: p.update(need_boot=True),
            lambda d, b, a, p: p["disks"][0].update(path="/dev/sdb"),
            lambda d, b, a, p: p["disks"][0]["partitions"][0].update(boot=False),
            lambda d, b, a, p: p["disks"][0]["partitions"][1].update(format="xfs"),
            lambda d, b, a, p: p["disks"][0]["partitions"][1].update(effectively_encrypted=True),
        )
        for mutate in mutations:
            with self.subTest(mutation=mutate):
                self.assert_rejection(mutate)

    def test_attestation_brackets_original_and_applied_graph_physical_inventory_and_state(self):
        devices, before, after, projection = example()
        baseline = plan.baseline_plan(before, devices, BINDING, "UEFI")
        pending = {"state": "NEEDS_CONFIRMATION", "interactive": False}
        snap = {plan.ACTIONS_PATH: after, plan.STORAGE_PATH: projection}
        for change in (None, "graph", "projection", "inventory", "state"):
            with self.subTest(change=change):
                replies = {endpoint: [copy.deepcopy(result), copy.deepcopy(result)]
                           for endpoint, result in snap.items()} | {
                               plan.STATUS_PATH: [pending, pending],
                           }
                now = copy.deepcopy(devices)
                if change == "graph":
                    replies[plan.ACTIONS_PATH][1]["config"][0]["name"] = "changed"
                if change == "projection":
                    replies[plan.STORAGE_PATH][1]["install_minimum_size"] = 1
                if change == "inventory":
                    now["blockdevices"][1]["size"] += MIB
                if change == "state":
                    replies[plan.STATUS_PATH][1] = {"state": "RUNNING", "interactive": False}
                read = Mock(side_effect=lambda path: replies[path].pop(0))
                inventory = Mock(side_effect=[devices, now])
                if change is not None:
                    with self.assertRaises(plan.AppliedPlanError):
                        plan.attest_pending(read, inventory, baseline)
                else:
                    self.assertEqual(plan.attest_pending(read, inventory, baseline)["attestation"],
                                     plan.METHOD)
                    self.assertEqual([call.args[0] for call in read.call_args_list], [
                        plan.STATUS_PATH, plan.ACTIONS_PATH, plan.STORAGE_PATH,
                        plan.ACTIONS_PATH, plan.STORAGE_PATH, plan.STATUS_PATH,
                    ])
                    self.assertEqual(inventory.call_count, 2)


if __name__ == "__main__":
    unittest.main()

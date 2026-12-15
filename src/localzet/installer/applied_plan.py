"""Attest the applied, still-uncommitted Subiquity DIRECT storage model.

Pinned Bootstrap revision 665 (desktop source fc9a9699, Subiquity e3ba1544):
GET /storage exports the current model's FOR_API actions, as well as the
original probe actions. The guided-discovery endpoint recomputes alternatives
and cannot serialize the applied DIRECT choice's bool recovery_key. Discovery
is not an attestation; do not retry through it or accept a staged YAML alone.
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
import re
from typing import Any, Callable

from localzet.installer.udev_serial import DeviceSerials, NODE


STATUS_PATH = "/meta/status"
ACTIONS_PATH = "/storage?wait=false"
STORAGE_PATH = "/storage/v2?wait=false"
METHOD = "subiquity-applied-actions-v1"
MIB = 1024**2
ID = re.compile(r"[a-zA-Z0-9._:+-]{1,128}")
DISK_KEYS = {
    "type", "id", "path", "serial", "wwn", "multipath", "nvme_controller", "ptable",
    "wipe", "preserve", "name", "grub_device", "device_id", "info", "is_in_use",
    "has_in_use_partition",
}
PARTITION_KEYS = {
    "type", "id", "device", "size", "wipe", "flag", "number", "preserve", "grub_device",
    "name", "multipath", "offset", "resize", "partition_type", "partition_name", "path",
    "uuid", "info", "is_in_use",
}
FORMAT_KEYS = {"type", "id", "volume", "fstype", "label", "uuid", "preserve", "extra_options"}
MOUNT_KEYS = {"type", "id", "path", "device"}
CONTROLLER_KEYS = {"type", "id", "transport", "preserve"}
ACTIVE_KEYS = {
    "disk": DISK_KEYS, "partition": PARTITION_KEYS, "format": FORMAT_KEYS,
    "mount": MOUNT_KEYS, "nvme_controller": CONTROLLER_KEYS,
}
PARTITION_PLAN_KEYS = {
    "type", "id", "device", "size", "offset", "number", "flag", "wipe", "preserve",
    "grub_device", "is_in_use",
}
ReadJSON = Callable[[str], dict[str, Any]]
ReadInventory = Callable[[], dict[str, Any]]


class AppliedPlanError(ValueError):
    """Fixed diagnostic only; response bodies must not leave the helper."""


@dataclass(frozen=True)
class Baseline:
    binding: DeviceSerials
    size: int
    firmware: str
    target_id: str
    original: dict[str, Any]
    applied: dict[str, Any]


def running_firmware() -> str:
    return "UEFI" if Path("/sys/firmware/efi").is_dir() else "BIOS"


def stable_waiting(status: dict[str, Any], *, post: bool) -> bool:
    return (status.get("state") == ("NEEDS_CONFIRMATION" if post else "WAITING")
            and status.get("interactive") is (not post))


def _named_actions(value: Any, *, active: bool) -> dict[str, Any]:
    if not isinstance(value, list) or not 1 <= len(value) <= 512:
        raise AppliedPlanError("Storage action graph is absent or out of bounds")
    actions: dict[str, Any] = {}
    disk_paths: set[str] = set()
    for row in value:
        if not isinstance(row, dict):
            raise AppliedPlanError("Malformed storage action")
        key, kind = row.get("id"), row.get("type")
        if (not isinstance(key, str) or not ID.fullmatch(key) or key in actions
                or not isinstance(kind, str)):
            raise AppliedPlanError("Ambiguous storage action ID or type")
        if active and (kind not in ACTIVE_KEYS or set(row) - ACTIVE_KEYS[kind]):
            raise AppliedPlanError("Unsupported active storage action")
        if kind == "disk":
            path = row.get("path")
            if not isinstance(path, str) or not NODE.fullmatch(path) or path in disk_paths:
                raise AppliedPlanError("Ambiguous disk path in storage action graph")
            disk_paths.add(path)
        # The pinned renderer emits dependencies before their children.
        if active:
            for field, expected_kind in {
                "device": "disk" if kind == "partition" else "format",
                "volume": None, "nvme_controller": "nvme_controller",
            }.items():
                required = (kind, field) in {
                    ("partition", "device"), ("format", "volume"), ("mount", "device"),
                }
                if field not in row and not required:
                    continue
                target = row.get(field)
                dependency = actions.get(target) if isinstance(target, str) else None
                if (dependency is None
                        or (expected_kind is not None and dependency["type"] != expected_kind)
                        or (field == "volume" and dependency["type"] not in {"disk", "partition"})):
                    raise AppliedPlanError("Storage action has a missing or unexpected dependency")
        actions[key] = row
    return actions


def _payload(value: dict[str, Any], firmware: str) -> tuple[dict[str, Any], dict[str, Any]]:
    if (value.get("status") != "DONE" or value.get("storage_version") != 2
            or firmware not in {"UEFI", "BIOS"} or value.get("bootloader") != firmware
            or value.get("error_report") is not None):
        raise AppliedPlanError("Storage model is incomplete or does not match the firmware")
    return (_named_actions(value.get("orig_config"), active=False),
            _named_actions(value.get("config"), active=True))


def _binding_size(inventory: dict[str, Any], binding: DeviceSerials) -> int:
    rows = inventory.get("blockdevices")
    if not isinstance(rows, list) or not all(isinstance(row, dict) for row in rows):
        raise AppliedPlanError("Incomplete physical disk inventory")
    physical = [row for row in rows if row.get("type") == "disk"]
    same_path = [row for row in physical if row.get("path") == binding.path]
    same_serial = [row for row in physical if row.get("serial") == binding.observed]
    same_number = [row for row in physical if row.get("maj:min") == binding.device_number]
    if (len(same_path) != 1 or len(same_serial) != 1 or len(same_number) != 1
            or same_path[0] is not same_serial[0] or same_path[0] is not same_number[0]):
        raise AppliedPlanError("Storage target is not the selected physical disk")
    row = same_path[0]
    size = row.get("size")
    if (type(size) is not int or size < 4 * MIB or row.get("ro") is not False
            or row.get("children") not in (None, [])
            or any(field not in row or row.get(field) not in (None, "")
                   for field in ("pttype", "fstype", "uuid", "partuuid"))):
        raise AppliedPlanError("Storage target is no longer a confirmed blank disk")
    return size


def baseline_plan(value: dict[str, Any], inventory: dict[str, Any],
                  binding: DeviceSerials, firmware: str) -> Baseline:
    original, applied = _payload(value, firmware)
    size = _binding_size(inventory, binding)
    inventory_paths = {row.get("path") for row in inventory["blockdevices"]
                       if row.get("type") == "disk" and isinstance(row.get("path"), str)}
    target = [row for row in applied.values() if row["type"] == "disk"
              and row["path"] == binding.path]
    if (len(target) != 1 or target[0].get("serial") != binding.canonical
            or target[0].get("ptable") is not None or target[0].get("is_in_use") is not False
            or target[0].get("has_in_use_partition") is not False):
        raise AppliedPlanError("Blank target does not match the backend probe")
    target_id = target[0]["id"]
    origin = original.get(target_id)
    if (not origin or origin["type"] != "disk" or origin.get("path") != binding.path
            or origin.get("serial") != binding.canonical or origin.get("ptable") is not None):
        raise AppliedPlanError("Backend original probe does not match the blank target")
    for row in applied.values():
        kind = row["type"]
        if (kind == "mount" or row.get("preserve") is not True
                or row.get("wipe") is not None or (row.get("resize") is not None and row.get("resize") is not False)
                or (row.get("grub_device") is not None and row.get("grub_device") is not False)
                or (kind == "disk" and row["path"] not in inventory_paths)
                or (kind == "nvme_controller" and row.get("transport") != "pcie")
                or (kind == "format" and row.get("extra_options") not in (None, []))
                or target_id in (row.get("device"), row.get("volume"))):
            raise AppliedPlanError("Backend baseline is not an unmodified disk graph")
    return Baseline(binding, size, firmware, target_id, original, applied)


def _verify_projection(storage: dict[str, Any], baseline: Baseline,
                       boot: dict[str, Any], root: dict[str, Any]) -> None:
    if (storage.get("status") != "DONE" or storage.get("error_report") is not None
            or storage.get("need_root") is not False or storage.get("need_boot") is not False):
        raise AppliedPlanError("Storage projection has no completed root and boot plan")
    disks = storage.get("disks")
    if not isinstance(disks, list) or not all(isinstance(row, dict) for row in disks):
        raise AppliedPlanError("Malformed storage projection disks")
    actual = [(row.get("id"), row.get("path")) for row in disks]
    expected = [(row["id"], row["path"]) for row in baseline.applied.values()
                if row["type"] == "disk"]
    if (not all(isinstance(key, str) and isinstance(path, str) for key, path in actual)
            or len(actual) != len(expected) or set(actual) != set(expected)):
        raise AppliedPlanError("Storage projection disagrees with exact disk identities")
    selected = next(row for row in disks if row["id"] == baseline.target_id)
    if (selected.get("ptable") != "gpt" or selected.get("boot_device") is not True
            or selected.get("preserve") is not False or selected.get("size") != baseline.size):
        raise AppliedPlanError("Storage projection does not mark the selected disk for boot")
    partitions = selected.get("partitions")
    if (not isinstance(partitions, list) or len(partitions) != 2
            or not all(isinstance(row, dict) and row.get("$type") == "Partition"
                       for row in partitions)):
        raise AppliedPlanError("Unexpected partitions in the storage projection")
    by_number = {row.get("number"): row for row in partitions if type(row.get("number")) is int}
    for graph, mount, fstype in ((root, "/", "ext4"), (boot, None, None)):
        if graph is boot and baseline.firmware == "UEFI":
            mount, fstype = "/boot/efi", "fat32"
        row = by_number.get(graph["number"], {})
        if (not all(row.get(key) == graph[key] for key in ("number", "size", "offset"))
                or row.get("mount") != mount or row.get("format") != fstype
                or row.get("preserve") is not False or row.get("boot") is not (graph is boot)
                or row.get("effectively_encrypted") is not False):
            raise AppliedPlanError("Storage projection disagrees with the applied partition plan")


def applied_plan(value: dict[str, Any], projection: dict[str, Any], inventory: dict[str, Any],
                 baseline: Baseline) -> dict[str, Any]:
    original, applied = _payload(value, baseline.firmware)
    target_id = baseline.target_id
    if (_binding_size(inventory, baseline.binding) != baseline.size
            or baseline.original != original or target_id not in applied):
        raise AppliedPlanError("Probe or selected identity changed since review")
    for key, previous in baseline.applied.items():
        if key != target_id and applied.get(key) != previous:
            raise AppliedPlanError("A protected storage action changed")
    target = applied[target_id]
    uefi = baseline.firmware == "UEFI"
    expected_disk = dict(baseline.applied[target_id]) | {
        "ptable": "gpt", "wipe": "superblock-recursive", "preserve": False,
        "grub_device": not uefi,
    }
    if (target != expected_disk or target.get("preserve") is not False
            or target.get("grub_device") is not (not uefi)):
        raise AppliedPlanError("Wrong disk action for the reviewed DIRECT layout")
    extra = [row for key, row in applied.items() if key not in baseline.applied]
    parts = [row for row in extra if row["type"] == "partition"]
    formats = [row for row in extra if row["type"] == "format"]
    mounts = [row for row in extra if row["type"] == "mount"]
    count = 2 if uefi else 1
    if (len(extra) != 2 + 2 * count or len(parts) != 2
            or len(formats) != count or len(mounts) != count):
        raise AppliedPlanError("Unexpected action in the exact DIRECT layout")
    if any(row["device"] != target_id or type(row.get("number")) is not int
           or type(row.get("size")) is not int or type(row.get("offset")) is not int
           or row["size"] <= 0 or row["size"] % MIB or row["offset"] % MIB
           or row.get("preserve") is not False or row.get("is_in_use") is not False
           or set(row) - PARTITION_PLAN_KEYS for row in parts):
        raise AppliedPlanError("Unexpected target partition action")
    boot, root = sorted(parts, key=lambda row: row["number"])
    if (boot["number"] != 1 or root["number"] != 2 or boot["offset"] != MIB
            or root["offset"] != boot["offset"] + boot["size"]
            or root["offset"] + root["size"] != baseline.size // MIB * MIB - MIB
            or root.get("flag") is not None or root.get("grub_device") is not None
            or root.get("wipe") != "superblock"
            or boot.get("flag") != ("boot" if uefi else "bios_grub")
            or boot.get("grub_device") is not (True if uefi else None)
            or boot.get("wipe") != ("superblock" if uefi else None)
            or (not uefi and boot["size"] != MIB)
            or (uefi and not 538 * MIB <= boot["size"] <= 1075 * MIB)):
        raise AppliedPlanError("Partition bounds do not match the GPT root and firmware boot plan")
    filesystems = {row["volume"]: row for row in formats}
    specifications = [(root, "ext4", "/")]
    if uefi:
        specifications.append((boot, "fat32", "/boot/efi"))
    for part, fstype, mount in specifications:
        fs = filesystems.get(part["id"])
        if (fs is None or fs.get("fstype") != fstype or fs.get("preserve") is not False
                or set(fs) != {"type", "id", "volume", "fstype", "preserve"}
                or sum(row["path"] == mount and row["device"] == fs["id"] for row in mounts) != 1):
            raise AppliedPlanError("Unexpected root or firmware mount action")
    _verify_projection(projection, baseline, boot, root)
    return {
        "attestation": METHOD, "configured_disk_id": target_id,
        "configured_target_count": 1, "target_serial": baseline.binding.observed,
        "partition_table": "gpt", "bootloader": baseline.firmware,
        "partitions": [{"role": "efi-system" if uefi else "bios-grub",
                        "number": boot["number"], "size_bytes": boot["size"]},
                       {"role": "ext4-root", "number": root["number"], "size_bytes": root["size"]}],
    }


def attest_pending(read: ReadJSON, read_inventory: ReadInventory,
                   baseline: Baseline) -> dict[str, Any]:
    """Independently verify and bracket the same current plan; no mutating call."""
    if not stable_waiting(read(STATUS_PATH), post=True):
        raise AppliedPlanError("Backend did not enter the pending review state")
    first = read_inventory()
    graph, projection = read(ACTIONS_PATH), read(STORAGE_PATH)
    result = applied_plan(graph, projection, first, baseline)
    if graph != read(ACTIONS_PATH) or projection != read(STORAGE_PATH):
        raise AppliedPlanError("Applied model changed during review verification")
    if first != read_inventory():
        raise AppliedPlanError("Physical disk inventory changed during review verification")
    if not stable_waiting(read(STATUS_PATH), post=True):
        raise AppliedPlanError("Backend left the verified pending review")
    return result

"""Bind Subiquity's exact udev ID_SERIAL to a disk seen by lsblk."""

from __future__ import annotations

from dataclasses import dataclass
import re
import subprocess
import time
from typing import Any, Callable


class SerialBindingError(ValueError):
    """The reviewed and backend disk identities cannot be bound safely."""


NODE = re.compile(r"/dev/[a-zA-Z0-9_-]+")
DEVICE_NUMBER = re.compile(r"(0|[1-9][0-9]*):(0|[1-9][0-9]*)")
LITERAL_MATCH = re.compile(r"[a-zA-Z0-9._:+-]{1,256}")
IDENTITY_PROPERTIES = {
    "DEVNAME", "DEVTYPE", "MAJOR", "MINOR", "ID_SERIAL", "ID_SERIAL_SHORT", "ID_SCSI_SERIAL",
}
PROBE_BUDGET = 5.0
PropertyReader = Callable[[str, float], dict[str, str]]


@dataclass(frozen=True)
class DeviceSerials:
    path: str
    device_number: str
    observed: str
    canonical: str
    unit_serial: str


def read_device_properties(path: str, timeout: float) -> dict[str, str]:
    """Read identity properties only, not disk contents or arbitrary commands."""
    if not isinstance(path, str) or not NODE.fullmatch(path):
        raise SerialBindingError("Unsupported device path for udev identity verification")
    try:
        process = subprocess.run(
            ["udevadm", "info", "--query=property", "--name", path],
            check=True, capture_output=True, text=True, timeout=timeout,
        )
    except (OSError, subprocess.SubprocessError, UnicodeError) as error:
        raise SerialBindingError("Could not read the disk identity from udev") from error
    if len(process.stdout) > 65536:
        raise SerialBindingError("udev identity response exceeded the limit")
    result: dict[str, str] = {}
    for line in process.stdout.split("\n"):
        key, separator, value = line.partition("=")
        if key in IDENTITY_PROPERTIES:
            if not separator or key in result:
                raise SerialBindingError("Duplicate or malformed udev identity property")
            result[key] = value
    return result


def disk_serials(payload: dict[str, Any],
                 read_properties: PropertyReader | None = None) -> list[DeviceSerials]:
    """Observe the canonical ID on the exact kernel node for each physical disk."""
    source = payload.get("blockdevices")
    if not isinstance(source, list) or not all(isinstance(item, dict) for item in source):
        raise SerialBindingError("Disk inventory does not include verified kernel device numbers")
    physical = [row for row in source if row.get("type") == "disk"]
    if not physical or len(physical) > 64:
        raise SerialBindingError("Disk identity inventory is empty or too large")
    deadline = time.monotonic() + PROBE_BUDGET
    read = read_properties if read_properties is not None else read_device_properties
    rows: list[DeviceSerials] = []
    paths: set[str] = set()
    numbers: set[str] = set()
    for disk in physical:
        path = disk.get("path")
        number = disk.get("maj:min")
        if (not isinstance(path, str) or not NODE.fullmatch(path)
                or not isinstance(number, str) or not DEVICE_NUMBER.fullmatch(number)
                or path in paths or number in numbers):
            raise SerialBindingError("Physical disk kernel device number or path is invalid or ambiguous")
        paths.add(path)
        numbers.add(number)
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise SerialBindingError("Timed out reading disk identities from udev")
        properties = read(path, min(2.0, remaining))
        if (not isinstance(properties, dict)
                or not all(isinstance(v, str) for v in properties.values())
                or properties.get("DEVTYPE") != "disk"
                or properties.get("DEVNAME") != path
                or f"{properties.get('MAJOR')}:{properties.get('MINOR')}" != number):
            raise SerialBindingError("udev disk node or major:minor changed during verification")
        observed = disk.get("serial")
        rows.append(DeviceSerials(
            path=path, device_number=number,
            observed=observed.strip() if isinstance(observed, str) else "",
            canonical=properties.get("ID_SERIAL", ""),
            # SCSI ID_SCSI_SERIAL is the VPD unit serial; ID_SERIAL_SHORT can
            # be a distinct shortened VPD identifier. Virtio can expose neither.
            unit_serial=properties.get("ID_SCSI_SERIAL") or properties.get("ID_SERIAL_SHORT", ""),
        ))
    return rows


def bind_serial(rows: list[DeviceSerials], observed: str) -> DeviceSerials:
    """Require one observed serial and one literal canonical udev matcher."""
    matches = [row for row in rows if row.observed == observed]
    if not observed or len(matches) != 1:
        raise SerialBindingError("Observed disk serial is missing or ambiguous")
    row = matches[0]
    if not LITERAL_MATCH.fullmatch(row.canonical):
        raise SerialBindingError("Exact canonical udev disk serial is missing or unsupported")
    if sum(other.canonical == row.canonical for other in rows) != 1:
        raise SerialBindingError("Canonical udev disk serial is not unique")
    if (row.unit_serial or row.canonical) != observed:
        raise SerialBindingError("Observed disk serial does not equal the verified udev serial property")
    return row

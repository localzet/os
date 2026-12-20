"""Pure target binding for the partition-only prototype.

This policy compares normalized observations only; it performs no probing,
writes, or boot configuration and is not wired into the live installer.
"""

from dataclasses import dataclass
from uuid import UUID


@dataclass(frozen=True)
class Extent:
    parent_identity: str
    partuuid: UUID
    offset_bytes: int
    length_bytes: int


@dataclass(frozen=True)
class Observation:
    extent: Extent
    # True is required evidence from the fixture, not a default.
    prepared_root: bool | None = None
    idle: bool | None = None
    writable: bool | None = None


def target_matches(reviewed: Extent, observed: list[Observation]) -> bool:
    """Compare normalized fixture facts; no I/O, allocation, or fallback."""
    scheme, sep, value = reviewed.parent_identity.partition(":")
    if (scheme not in {"serial", "wwn"} or not sep or not value.strip()
            or reviewed.partuuid.int == 0
            or reviewed.offset_bytes <= 0 or reviewed.length_bytes <= 0):
        return False
    matches = [row for row in observed if row.extent.partuuid == reviewed.partuuid]
    if len(matches) != 1:
        return False
    row = matches[0]
    # The reviewed extent is unsafe if the same parent has ambiguous GPT
    # geometry. Touching a sibling is not fixed by matching PARTUUID alone.
    end = reviewed.offset_bytes + reviewed.length_bytes
    for sibling in observed:
        extent = sibling.extent
        if sibling is row or extent.parent_identity != reviewed.parent_identity:
            continue
        if extent.offset_bytes <= 0 or extent.length_bytes <= 0:
            return False
        sibling_end = extent.offset_bytes + extent.length_bytes
        if extent.offset_bytes < end and sibling_end > reviewed.offset_bytes:
            return False
    return (row.extent == reviewed and row.prepared_root is True
            and row.idle is True and row.writable is True)

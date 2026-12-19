"""Synthetic acceptance oracle; not an installer or a live inventory reader."""
from dataclasses import dataclass, replace
import unittest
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
    return (row.extent == reviewed and row.prepared_root is True
            and row.idle is True and row.writable is True)


class PartitionOnlyTargetContractTests(unittest.TestCase):
    def setUp(self):
        mib = 1024**2
        disk = "serial:SYNTHETIC-SSD"
        self.root = Extent(disk, UUID(int=1), 65536*mib, 32768*mib)
        self.prepared = Observation(self.root, True, True, True)
        self.protected = [
            Observation(Extent(disk, UUID(int=2), mib, 512*mib), False, True, True),
            Observation(Extent(disk, UUID(int=3), 513*mib, 32768*mib), False, True, True),
            Observation(Extent(disk, UUID(int=4), 33281*mib, 32768*mib-513*mib), False, True, True),
        ]

    def test_existing_esp_ubuntu_and_data_are_not_selection_candidates(self):
        self.assertTrue(target_matches(self.root, [*self.protected, self.prepared]))
        for sibling in self.protected:
            self.assertFalse(target_matches(sibling.extent, [*self.protected, self.prepared]))

    def test_renumbering_observation_does_not_change_extent_identity(self):
        self.assertTrue(target_matches(self.root, [self.prepared, *reversed(self.protected)]))

    def test_drift_or_disappearance_is_not_replaced_by_another_partition(self):
        for changes in ({"offset_bytes": self.root.offset_bytes + 4096},
                        {"length_bytes": self.root.length_bytes + 4096},
                        {"parent_identity": "serial:OTHER-SSD"},
                        {"partuuid": UUID(int=5)}):
            with self.subTest(changes=changes):
                changed = replace(self.prepared, extent=replace(self.root, **changes))
                self.assertFalse(target_matches(self.root, [*self.protected, changed]))
        self.assertFalse(target_matches(self.root, self.protected))

    def test_duplicate_partuuid_even_on_another_disk_is_refused(self):
        duplicate = replace(self.prepared, extent=replace(self.root, parent_identity="serial:OTHER"))
        self.assertFalse(target_matches(self.root, [self.prepared, duplicate]))

    def test_busy_read_only_or_unknown_target_is_refused(self):
        for field in ("prepared_root", "idle", "writable"):
            for value in (False, None):
                with self.subTest(field=field, value=value):
                    self.assertFalse(target_matches(self.root, [replace(self.prepared, **{field: value})]))

    def test_device_path_is_not_a_stable_identity(self):
        wrong = replace(self.root, parent_identity="/dev/nvme0n1")
        self.assertFalse(target_matches(wrong, [replace(self.prepared, extent=wrong)]))


if __name__ == "__main__":
    unittest.main()

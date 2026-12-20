"""Synthetic acceptance oracle; not an installer or a live inventory reader."""
from dataclasses import dataclass, replace
import hashlib
import json
import os
from pathlib import Path
import shutil
import stat
import subprocess
import sys
import tempfile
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

    def test_overlap_with_same_parent_is_refused_even_under_different_partuuid(self):
        for start in (self.root.offset_bytes - 1, self.root.offset_bytes,
                      self.root.offset_bytes + self.root.length_bytes - 1):
            with self.subTest(start=start):
                alias = Extent(self.root.parent_identity, UUID(int=6), start, 2)
                self.assertFalse(target_matches(self.root, [self.prepared, Observation(alias)]))

    def test_adjacent_extents_and_same_offsets_on_a_different_disk_are_allowed(self):
        end = self.root.offset_bytes + self.root.length_bytes
        adjacent = Extent(self.root.parent_identity, UUID(int=6), end, 4096)
        other = replace(self.root, parent_identity="serial:OTHER", partuuid=UUID(int=7))
        self.assertTrue(target_matches(self.root, [self.prepared, Observation(adjacent),
                                                   Observation(other)]))

    def test_unknown_same_parent_geometry_is_refused(self):
        sibling = replace(self.protected[0], extent=replace(self.protected[0].extent,
                                                            length_bytes=0))
        self.assertFalse(target_matches(self.root, [self.prepared, sibling]))

    def test_device_path_is_not_a_stable_identity(self):
        wrong = replace(self.root, parent_identity="/dev/nvme0n1")
        self.assertFalse(target_matches(wrong, [replace(self.prepared, extent=wrong)]))


    def test_real_synthetic_gpt_observation_rejects_recreated_target(self):
        if not shutil.which("sfdisk") and os.environ.get("GITHUB_ACTIONS") != "true":
            self.skipTest("sfdisk is required for GPT fixture generation")
        scripts = Path(__file__).resolve().parents[1] / "scripts"
        with tempfile.TemporaryDirectory(prefix="localzet-identity-fixture-") as tmp:
            out = subprocess.check_output(
                [sys.executable, str(scripts / "build-partition-only-gpt-fixture.py"),
                 "--scratch-parent", tmp], text=True, timeout=150,
            )
            root = Path(out.strip())
            manifest = json.loads((root / "manifest.json").read_text())
            self.assertEqual(root.resolve().parent, Path(tmp).resolve())
            image = root / "fixture.raw"
            self.assertTrue(stat.S_ISREG(image.lstat().st_mode))
            parent = "serial:SYNTHETIC-GPT-SCRATCH"

            def observations(rows):
                return [
                    Observation(Extent(parent, UUID(row["uuid"]), row["start"] * 512,
                                       row["size"] * 512),
                                row["name"] == "prepared-root", True, True)
                    for row in rows
                ]

            reviewed = observations(manifest["partitions"])[-1].extent
            # Re-read the on-disk table rather than trusting the original manifest.
            def reprobe():
                raw = subprocess.check_output(["sfdisk", "--json", str(image)],
                                              text=True, timeout=10)
                table = json.loads(raw)["partitiontable"]
                self.assertEqual(table["label"], "gpt")
                self.assertEqual(table["sectorsize"], 512)
                return observations(table["partitions"])

            def partition_payloads():
                digests = []
                with image.open("rb") as source:
                    for part in manifest["partitions"]:
                        source.seek(part["start"] * 512)
                        remaining = part["size"] * 512
                        digest = hashlib.sha256()
                        while remaining:
                            chunk = source.read(min(remaining, 1024 * 1024))
                            self.assertTrue(chunk, "unexpected end of scratch image")
                            digest.update(chunk)
                            remaining -= len(chunk)
                        digests.append(digest.hexdigest())
                return digests

            self.assertTrue(target_matches(reviewed, reprobe()))
            payloads_before = partition_payloads()
            new_id = UUID(int=99)
            self.assertNotEqual(reviewed.partuuid, new_id)
            # Change only a freshly generated disposable regular fixture file.
            subprocess.run(["sfdisk", "--no-reread", "--no-tell-kernel",
                            "--part-uuid", str(image), "4", str(new_id)],
                           check=True, capture_output=True, timeout=15)
            changed = reprobe()
            self.assertEqual(changed[-1].extent.partuuid, new_id)
            self.assertEqual(changed[-1].extent.offset_bytes, reviewed.offset_bytes)
            self.assertEqual(changed[-1].extent.length_bytes, reviewed.length_bytes)
            self.assertFalse(target_matches(reviewed, changed))
            self.assertEqual(partition_payloads(), payloads_before)


if __name__ == "__main__":
    unittest.main()

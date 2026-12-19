"""Exercise read-only protected-range evidence on disposable regular files."""
from __future__ import annotations

import hashlib
import importlib.util
from pathlib import Path
import tempfile
import unittest


SCRIPT = Path(__file__).resolve().parents[1] / "scripts/capture-partition-fixture-evidence.py"
SPEC = importlib.util.spec_from_file_location("partition_fixture_evidence", SCRIPT)
assert SPEC is not None and SPEC.loader is not None
evidence = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(evidence)


class PartitionFixtureEvidenceTests(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.directory = Path(scratch.name)
        self.image = self.directory / "fixture.raw"
        self.prefix = b"GPT + existing ESP and Ubuntu".ljust(1024, b"\0")
        self.target = b"root target".ljust(4096, b"\0")
        self.suffix = b"protected data + backup GPT".ljust(1024, b"\0")
        self.image.write_bytes(self.prefix + self.target + self.suffix)

    def capture(self):
        return evidence.capture(str(self.image), len(self.prefix), len(self.target))

    def test_hashes_include_all_bytes_outside_selected_extent(self):
        report = self.capture()
        self.assertEqual(report["before_root_sha256"], hashlib.sha256(self.prefix).hexdigest())
        self.assertEqual(report["after_root_sha256"], hashlib.sha256(self.suffix).hexdigest())
        self.assertEqual(self.image.read_bytes(), self.prefix + self.target + self.suffix)

    def test_root_only_change_keeps_protected_evidence_identical(self):
        before = self.capture()
        self.image.write_bytes(self.prefix + b"R" * len(self.target) + self.suffix)
        self.assertEqual(self.capture(), before)

    def test_first_and_last_byte_changes_are_detected(self):
        before = self.capture()
        self.image.write_bytes(b"X" + self.prefix[1:] + self.target + self.suffix)
        after = self.capture()
        self.assertNotEqual(after["before_root_sha256"], before["before_root_sha256"])
        self.assertEqual(after["after_root_sha256"], before["after_root_sha256"])
        self.image.write_bytes(self.prefix + self.target + self.suffix[:-1] + b"X")
        after = self.capture()
        self.assertEqual(after["before_root_sha256"], before["before_root_sha256"])
        self.assertNotEqual(after["after_root_sha256"], before["after_root_sha256"])

    def test_invalid_bounds_qcow_and_symlink_are_refused(self):
        for offset, length in ((0, 100), (100, 0), (100, 99999), (True, 20)):
            with self.subTest(offset=offset, length=length), self.assertRaises(ValueError):
                evidence.capture(str(self.image), offset, length)
        alias = self.directory / "alias.raw"
        alias.symlink_to(self.image)
        with self.assertRaises(ValueError):
            evidence.capture(str(alias), 1024, 4096)
        self.image.write_bytes(b"QFI\xfb" + self.image.read_bytes()[4:])
        with self.assertRaises(ValueError):
            self.capture()

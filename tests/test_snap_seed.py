import sys
import tempfile
import unittest
from pathlib import Path

import yaml


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import snap_seed


class SnapSeedTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name) / "rootfs"
        self.root.mkdir()
        self.snap = Path(self.temporary.name) / "ubuntu-desktop-bootstrap_123.snap"
        self.assertion = Path(self.temporary.name) / "ubuntu-desktop-bootstrap_123.assert"
        self.snap.write_bytes(b"asserted snap payload")
        self.assertion.write_text("asserted snap metadata\n", encoding="utf-8")

    def tearDown(self):
        self.temporary.cleanup()

    def test_adds_classic_snap_payload_assertion_and_manifest_entry(self):
        snap_seed.add_snap(
            self.root, self.snap, self.assertion, "ubuntu-desktop-bootstrap", "latest/stable", classic=True
        )

        seed = self.root / "var/lib/snapd/seed"
        document = yaml.safe_load((seed / "seed.yaml").read_text(encoding="utf-8"))
        self.assertEqual(document["snaps"], [{
            "name": "ubuntu-desktop-bootstrap",
            "channel": "latest/stable",
            "classic": True,
            "file": self.snap.name,
        }])
        self.assertEqual((seed / "snaps" / self.snap.name).read_bytes(), self.snap.read_bytes())
        self.assertEqual((seed / "assertions" / self.assertion.name).read_text(encoding="utf-8"),
                         self.assertion.read_text(encoding="utf-8"))

    def test_base_snap_is_not_marked_classic(self):
        core = Path(self.temporary.name) / "core22_1.snap"
        assertion = Path(self.temporary.name) / "core22_1.assert"
        core.write_bytes(b"core payload")
        assertion.write_text("core assertion\n", encoding="utf-8")
        snap_seed.add_snap(self.root, core, assertion, "core22")
        entries = yaml.safe_load((self.root / "var/lib/snapd/seed/seed.yaml").read_text())["snaps"]
        self.assertEqual(entries, [{"name": "core22", "channel": "stable", "file": core.name}])

    def test_preserves_existing_seed_entries(self):
        manifest = self.root / "var/lib/snapd/seed/seed.yaml"
        manifest.parent.mkdir(parents=True)
        manifest.write_text(
            "snaps:\n- name: core24\n  channel: stable\n  file: core24_1.snap\n",
            encoding="utf-8",
        )

        snap_seed.add_snap(self.root, self.snap, self.assertion, "ubuntu-desktop-bootstrap", classic=True)

        entries = yaml.safe_load(manifest.read_text(encoding="utf-8"))["snaps"]
        self.assertEqual([entry["name"] for entry in entries], ["core24", "ubuntu-desktop-bootstrap"])

    def test_refuses_duplicate_name_and_does_not_change_manifest(self):
        manifest = self.root / "var/lib/snapd/seed/seed.yaml"
        manifest.parent.mkdir(parents=True)
        manifest.write_text("snaps:\n- name: ubuntu-desktop-bootstrap\n", encoding="utf-8")

        with self.assertRaisesRegex(snap_seed.SeedError, "already present"):
            snap_seed.add_snap(
                self.root, self.snap, self.assertion, "ubuntu-desktop-bootstrap"
            )
        self.assertEqual(manifest.read_text(encoding="utf-8"), "snaps:\n- name: ubuntu-desktop-bootstrap\n")

    def test_rejects_mismatched_download_pair_before_writing(self):
        other_assertion = Path(self.temporary.name) / "ubuntu-desktop-bootstrap_124.assert"
        other_assertion.write_text("different revision\n", encoding="utf-8")

        with self.assertRaisesRegex(snap_seed.SeedError, "matching name and revision"):
            snap_seed.add_snap(self.root, self.snap, other_assertion, "ubuntu-desktop-bootstrap")
        self.assertFalse((self.root / "var/lib/snapd/seed/seed.yaml").exists())

    def test_rejects_symlinked_seed_manifest(self):
        seed = self.root / "var/lib/snapd/seed"
        seed.mkdir(parents=True)
        target = Path(self.temporary.name) / "external.yaml"
        target.write_text("snaps: []\n", encoding="utf-8")
        (seed / "seed.yaml").symlink_to(target)

        with self.assertRaisesRegex(snap_seed.SeedError, "Unsafe snap seed manifest"):
            snap_seed.add_snap(self.root, self.snap, self.assertion, "ubuntu-desktop-bootstrap")


if __name__ == "__main__":
    unittest.main()

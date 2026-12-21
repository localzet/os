"""Integration check for the synthetic same-disk GPT fixture."""
import json
import os
from pathlib import Path
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest


SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"


class SyntheticPartitionGptTests(unittest.TestCase):
    def test_partition_only_mutation_preserves_same_disk_canaries(self):
        missing = [tool for tool in ("sfdisk", "mke2fs", "e2fsck") if not shutil.which(tool)]
        if missing and os.environ.get("GITHUB_ACTIONS") != "true":
            self.skipTest("Missing integration-check dependencies: " + ", ".join(missing))
        self.assertEqual(missing, [], "Missing CI fixture tools")
        with tempfile.TemporaryDirectory(prefix="localzet-gpt-test-") as tmp:
            result = subprocess.run(
                [sys.executable, str(SCRIPTS / "build-partition-only-gpt-fixture.py"),
                 "--scratch-parent", tmp], capture_output=True, text=True, timeout=150,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            directory = Path(result.stdout.strip())
            self.assertEqual(directory.resolve().parent, Path(tmp).resolve())
            image = directory / "fixture.raw"
            self.assertTrue(stat.S_ISREG(image.lstat().st_mode))
            manifest = json.loads((directory / "manifest.json").read_text())
            self.assertEqual(manifest["purpose"], "synthetic-gpt-fixture-not-a-bootable-os")
            self.assertEqual(manifest["disk"], image.name)
            rows = manifest["partitions"]
            self.assertEqual([row["name"] for row in rows],
                             ["protected-esp", "protected-ubuntu", "protected-data", "prepared-root"])
            offset = rows[-1]["start"] * 512
            length = rows[-1]["size"] * 512

            def evidence():
                out = subprocess.check_output(
                    [sys.executable, str(SCRIPTS / "capture-partition-fixture-evidence.py"),
                     str(image), str(offset), str(length)], text=True, timeout=90,
                )
                return json.loads(out)

            before = evidence()
            self.assertEqual(before, manifest["protected_evidence"])
            with image.open("r+b") as f:
                for row in rows[:-1]:
                    marker = ("LZ-FIXTURE-CANARY:" + row["name"]).encode()
                    f.seek(row["start"] * 512 + 8192)
                    self.assertEqual(f.read(len(marker)), marker)
                f.seek(offset)
                f.write(b"R")
                f.seek(offset + length - 1)
                f.write(b"R")
            self.assertEqual(evidence(), before)

            # Build a real filesystem in a separate new regular file, then put
            # its bytes strictly inside the synthetic target. No loop or mounts.
            payload = Path(tmp) / "root.ext4"
            with payload.open("xb") as f:
                f.truncate(length)
            subprocess.run(
                ["mke2fs", "-q", "-F", "-t", "ext4", "-L", "localzet-scratch", str(payload)],
                check=True, capture_output=True, text=True, timeout=30,
            )
            subprocess.run(["e2fsck", "-fn", str(payload)], check=True,
                           capture_output=True, text=True, timeout=30)
            self.assertEqual(payload.stat().st_size, length)
            self.assertLess(offset + length, image.stat().st_size)
            with image.open("r+b") as dst, payload.open("rb") as src:
                dst.seek(offset)
                shutil.copyfileobj(src, dst, length=1024 * 1024)
                self.assertEqual(dst.tell(), offset + length)
                # Prove the whole selected extent contains the checked payload.
                dst.seek(offset)
                src.seek(0)
                for chunk in iter(lambda: src.read(1024 * 1024), b""):
                    self.assertEqual(dst.read(len(chunk)), chunk)
            self.assertEqual(evidence(), before)

            # A damaged sibling partition must not be mistaken for a root-only write.
            with image.open("r+b") as f:
                f.seek(rows[2]["start"] * 512 + 8192)
                f.write(b"X")
            after = evidence()
            self.assertNotEqual(after["before_root_sha256"], before["before_root_sha256"])
            self.assertEqual(after["after_root_sha256"], before["after_root_sha256"])


if __name__ == "__main__":
    unittest.main()

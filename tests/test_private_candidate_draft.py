from __future__ import annotations

import hashlib
import importlib.util
import json
from pathlib import Path
import subprocess
import tempfile
import unittest
import zipfile
from unittest.mock import patch


SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "ci" / "create-private-candidate-draft.py"
SPEC = importlib.util.spec_from_file_location("private_candidate_draft", SCRIPT)
MODULE = importlib.util.module_from_spec(SPEC)
assert SPEC and SPEC.loader
SPEC.loader.exec_module(MODULE)


class PrivateCandidateDraftTests(unittest.TestCase):
    def make_fixture(self, root: Path, *, approved: bool = False, status: str = "review-required"):
        dist = root / "dist"
        logs = dist / "candidate-logs"
        logs.mkdir(parents=True)
        iso = dist / MODULE.ISO_NAME
        iso.write_bytes(bytes(range(64)))
        digest = hashlib.sha256(iso.read_bytes()).hexdigest()
        checksum = dist / f"{MODULE.ISO_NAME}.sha256"
        checksum.write_text(f"{digest}  {MODULE.ISO_NAME}\n", encoding="utf-8")
        inventory = {
            "status": "reviewed" if approved else status,
            "redistribution_approved": approved,
            "package_count": 3,
            "license_review_required": [] if approved else ["bash:amd64"],
        }
        inventory_path = dist / "package-inventory.json"
        inventory_path.write_text(json.dumps(inventory), encoding="utf-8")
        (dist / "BUILD-COMMIT").write_text("a" * 40 + "\n", encoding="utf-8")
        (dist / "REDISTRIBUTION-BLOCKED.txt").write_text(
            "BLOCKED: package inventory has not received human license review.\n",
            encoding="utf-8",
        )
        (dist / "license-analysis.json").write_text('{"schema": 1}\n', encoding="utf-8")
        (dist / "bios.log").write_text("PASS: BIOS boot\n", encoding="utf-8")
        (logs / "installed.png").write_bytes(b"PNG fixture")
        (logs / "installed.serial.log").write_text("PASS: installed guest\n", encoding="utf-8")
        (logs / "id_rsa").write_text("must not be included", encoding="utf-8")
        (dist / "localzet-aurora-complete-rc.iso").with_suffix(".deb").write_bytes(b"must not be included")
        return dist, iso, checksum, inventory_path

    def run_dry(self, dist: Path, iso: Path, checksum: Path, inventory: Path, output: Path, chunk_bytes: int = 13):
        from unittest.mock import patch as mock_patch
        env = {
            "GITHUB_REPOSITORY": "localzet/os",
            "GITHUB_SHA": "a" * 40,
            "GITHUB_REF_NAME": "integration/aurora-professional-candidate",
        }
        with mock_patch.dict("os.environ", env, clear=False):
            return MODULE.main_from_args([
                "--iso", str(iso),
                "--sha256-file", str(checksum),
                "--inventory", str(inventory),
                "--blocked-report", str(dist / "REDISTRIBUTION-BLOCKED.txt"),
                "--evidence-root", str(dist),
                "--output-dir", str(output),
                "--chunk-bytes", str(chunk_bytes),
                "--dry-run",
            ])

    def test_dry_run_splits_reassembles_and_records_exact_digest(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            dist, iso, checksum, inventory = self.make_fixture(root)
            output = root / "private-release"
            with patch("sys.argv", ["create-private-candidate-draft.py"]):
                # Exercise the same public CLI entry point without invoking GitHub.
                result = MODULE.prepare_candidate(
                    iso=iso,
                    checksum_file=checksum,
                    inventory_path=inventory,
                    blocked_report=dist / "REDISTRIBUTION-BLOCKED.txt",
                    evidence_root=dist,
                    output_dir=output,
                    chunk_bytes=13,
                    commit="a" * 40,
                )
            parts = sorted(output.glob(f"{MODULE.ISO_NAME}.part-*"))
            self.assertEqual(len(parts), 5)
            self.assertEqual(b"".join(p.read_bytes() for p in parts), iso.read_bytes())
            self.assertTrue(all(p.stat().st_size <= 13 for p in parts))
            self.assertEqual(
                (output / "PARTS.sha256").read_text().count("\n"), 5
            )
            self.assertEqual(result["plan"]["iso_sha256"], hashlib.sha256(iso.read_bytes()).hexdigest())
            self.assertEqual(result["tag"], "private-aurora-professional-rc-aaaaaaaaaaaa")
            self.assertIn("DO NOT PUBLISH OR REDISTRIBUTE", (output / "PRIVATE-ENGINEERING-NOTICE.md").read_text())
            self.assertIn("QEMU/CI only", (output / "PRIVATE-ENGINEERING-NOTICE.md").read_text())
            with zipfile.ZipFile(output / "aurora-complete-rc-evidence.zip") as archive:
                names = archive.namelist()
            self.assertIn("candidate-logs/installed.png", names)
            self.assertIn("bios.log", names)
            self.assertFalse(any(name.endswith(".iso") or ".part-" in name for name in names))
            self.assertFalse(any(name.endswith("id_rsa") for name in names))
            self.assertFalse(any(name.endswith(".deb") for name in names))

    def test_refuses_inventory_that_claims_approval(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            dist, iso, checksum, inventory = self.make_fixture(root, approved=True, status="reviewed")
            with self.assertRaises(ValueError):
                MODULE.require_blocked_inventory(inventory, dist / "REDISTRIBUTION-BLOCKED.txt")

    def test_refuses_wrong_candidate_branch(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            dist, iso, checksum, inventory = self.make_fixture(root)
            with patch.dict("os.environ", {
                "GITHUB_REPOSITORY": "localzet/os",
                "GITHUB_SHA": "a" * 40,
                "GITHUB_REF_NAME": "main",
            }, clear=False):
                with self.assertRaises(ValueError):
                    MODULE.validate_context("localzet/os", "a" * 40, "main")

    def test_upload_uses_unpublished_draft_and_never_publish(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            notes = root / "RELEASE-NOTES.md"
            notes.write_text("PRIVATE DRAFT", encoding="utf-8")
            assets = []
            for name, data in (("part-00", b"part zero"), ("part-01", b"part one"), ("evidence.zip", b"evidence")):
                path = root / name
                path.write_bytes(data)
                assets.append(path)
            commit = "b" * 40
            tag = f"private-aurora-professional-rc-{commit[:12]}"
            created = False
            calls = []

            def fake_run(command, **kwargs):
                nonlocal created
                calls.append(command)
                if command[:2] == ["gh", "api"]:
                    endpoint = command[2]
                    if "/releases/tags/" in endpoint:
                        if not created:
                            return subprocess.CompletedProcess(command, 1, "", "HTTP 404: Not Found")
                        payload = {
                            "draft": True,
                            "tag_name": tag,
                            "html_url": f"https://github.com/localzet/os/releases/tag/{tag}",
                            "assets": [{"name": p.name, "size": p.stat().st_size} for p in assets],
                        }
                        return subprocess.CompletedProcess(command, 0, json.dumps(payload), "")
                    if "/git/ref/tags/" in endpoint:
                        if not created:
                            return subprocess.CompletedProcess(command, 1, "", "HTTP 404: Not Found")
                        payload = {"object": {"type": "commit", "sha": commit}}
                        return subprocess.CompletedProcess(command, 0, json.dumps(payload), "")
                if command[:3] == ["gh", "release", "create"]:
                    created = True
                    return subprocess.CompletedProcess(command, 0, "created", "")
                if command[:3] == ["gh", "release", "upload"]:
                    return subprocess.CompletedProcess(command, 0, "uploaded", "")
                return subprocess.CompletedProcess(command, 0, "", "")

            with patch("subprocess.run", side_effect=fake_run):
                url = MODULE.upload_private_draft(
                    "localzet/os", tag, commit, "Private candidate", notes, assets
                )
            self.assertEqual(url, f"https://github.com/localzet/os/releases/tag/{tag}")
            create = next(command for command in calls if command[:3] == ["gh", "release", "create"])
            self.assertIn("--draft", create)
            self.assertIn("--target", create)
            self.assertIn(commit, create)
            self.assertFalse(any(command[:3] == ["gh", "release", "publish"] for command in calls))


if __name__ == "__main__":
    unittest.main()

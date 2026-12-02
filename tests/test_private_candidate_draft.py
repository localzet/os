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
    def make_fixture(self, root: Path, *, approved: bool = False):
        dist = root / "dist"
        logs = dist / "candidate-logs"
        logs.mkdir(parents=True)
        iso = dist / MODULE.ISO_NAME
        iso.write_bytes(bytes(range(64)))
        digest = hashlib.sha256(iso.read_bytes()).hexdigest()
        checksum = dist / f"{MODULE.ISO_NAME}.sha256"
        checksum.write_text(f"{digest}  {MODULE.ISO_NAME}\n", encoding="utf-8")
        inventory = {
            "status": "reviewed" if approved else "review-required",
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
        (dist / "localzet-aurora-complete-rc.deb").write_bytes(b"must not be included")
        return dist, iso, checksum, inventory_path

    def test_preparation_hashes_parts_without_copying_iso(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            dist, iso, checksum, inventory = self.make_fixture(root)
            output = root / "private-release"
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
            parts = result["parts"]
            self.assertEqual(len(parts), 5)
            self.assertEqual(sum(part["size"] for part in parts), iso.stat().st_size)
            with iso.open("rb") as source:
                for part in parts:
                    data = source.read(13)
                    self.assertEqual(len(data), part["size"])
                    self.assertEqual(hashlib.sha256(data).hexdigest(), part["sha256"])
            self.assertFalse(list(output.glob(f"{MODULE.ISO_NAME}.part-*")))
            self.assertEqual((output / "PARTS.sha256").read_text().count("\n"), 5)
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
            self.assertTrue((output / "private-candidate-release-plan.json").is_file())

    def test_refuses_inventory_that_claims_approval(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            dist, iso, checksum, inventory = self.make_fixture(root, approved=True)
            with self.assertRaises(ValueError):
                MODULE.require_blocked_inventory(inventory, dist / "REDISTRIBUTION-BLOCKED.txt")

    def test_refuses_wrong_candidate_branch(self):
        with self.assertRaises(ValueError):
            MODULE.validate_context("localzet/os", "a" * 40, "main")

    def test_upload_streams_parts_and_keeps_release_unpublished(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            iso = root / MODULE.ISO_NAME
            iso.write_bytes(bytes(range(23)))
            chunk_bytes = 9
            part_specs = MODULE.hash_iso_parts(iso, chunk_bytes)
            output_dir = root / "streamed-parts"
            output_dir.mkdir()
            notes = root / "RELEASE-NOTES.md"
            notes.write_text("PRIVATE DRAFT", encoding="utf-8")
            static_assets = []
            for name, data in (
                ("PARTS.sha256", b"parts"),
                ("ISO.sha256", b"iso"),
                ("REASSEMBLE.txt", b"reassemble"),
                ("NOTICE.md", b"notice"),
                ("evidence.zip", b"evidence"),
                ("plan.json", b"plan"),
            ):
                path = root / name
                path.write_bytes(data)
                static_assets.append(path)
            commit = "b" * 40
            tag = f"private-aurora-professional-rc-{commit[:12]}"
            created = False
            uploaded = []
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
                            "assets": uploaded,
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
                    for item in command[4:-1]:
                        path = Path(item)
                        data = path.read_bytes()
                        uploaded.append({
                            "name": path.name,
                            "size": len(data),
                            "digest": "sha256:" + hashlib.sha256(data).hexdigest(),
                        })
                    return subprocess.CompletedProcess(command, 0, "uploaded", "")
                return subprocess.CompletedProcess(command, 0, "", "")

            with patch("subprocess.run", side_effect=fake_run):
                url = MODULE.upload_private_draft(
                    "localzet/os", tag, commit, "Private candidate", notes,
                    iso, chunk_bytes, part_specs, output_dir, static_assets,
                )
            self.assertEqual(url, f"https://github.com/localzet/os/releases/tag/{tag}")
            create = next(command for command in calls if command[:3] == ["gh", "release", "create"])
            self.assertIn("--draft", create)
            self.assertIn("--target", create)
            self.assertIn(commit, create)
            self.assertFalse(any(command[:3] == ["gh", "release", "publish"] for command in calls))
            self.assertEqual({item["name"] for item in uploaded}, {p["name"] for p in part_specs} | {p.name for p in static_assets})
            self.assertFalse(list(output_dir.iterdir()), "streamed ISO part files must be deleted after upload")


if __name__ == "__main__":
    unittest.main()

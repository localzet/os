import hashlib
import importlib.util
import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch
import zipfile

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location(
    "redistribution_review", ROOT / "scripts/ci/export-redistribution-review.py"
)
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)


class RedistributionReviewPacketTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name)
        self.root = self.base / "rootfs"
        self.root.mkdir()
        self.notice = self.root / "usr/share/doc/fixture/copyright"
        self.notice.parent.mkdir(parents=True)
        self.notice_data = (
            b"Format: https://www.debian.org/doc/packaging-manuals/copyright-format/1.0/\n"
            b"License: MIT\n"
        )
        self.notice.write_bytes(self.notice_data)
        self.inventory_path = self.base / "package-inventory.json"
        self.analysis_path = self.base / "license-analysis.json"
        self.output = self.base / "review.zip"
        self.summary = self.base / "summary.json"
        notice_hash = hashlib.sha256(self.notice_data).hexdigest()
        self.inventory = {
            "schema": 1,
            "status": "review-required",
            "redistribution_approved": False,
            "package_count": 1,
            "copyright_review_required": [],
            "license_review_required": ["fixture"],
            "packages": [{
                "binary": "fixture",
                "package": "fixture",
                "version": "1.0-1",
                "architecture": "amd64",
                "source_package": "fixture-src",
                "source_version": "1.0-1",
                "copyright": {
                    "path": "usr/share/doc/fixture/copyright",
                    "resolved_path": "usr/share/doc/fixture/copyright",
                    "sha256": notice_hash,
                    "size": len(self.notice_data),
                    "status": "present-unreviewed",
                },
            }],
        }
        inventory_hash = hashlib.sha256(
            json.dumps(self.inventory, sort_keys=True, separators=(",", ":")).encode()
        ).hexdigest()
        self.analysis = {
            "schema": 1,
            "status": "machine-assisted-review-required",
            "legal_review_completed": False,
            "redistribution_approved": False,
            "package_count": 1,
            "source_inventory_sha256": inventory_hash,
            "packages": [{
                "binary": "fixture",
                "version": "1.0-1",
                "source_package": "fixture-src",
                "source_version": "1.0-1",
                "notice_path": "usr/share/doc/fixture/copyright",
                "notice_sha256": notice_hash,
                "license_expressions": ["MIT"],
                "machine_assessment": "recognized-open-license-candidate",
                "reason": "Human review is still required",
                "assessments": [{
                    "status": "recognized-open-license-candidate",
                    "spdx_ids": ["MIT"],
                    "spdx_exceptions": [],
                    "legacy_tags": [],
                    "legacy_exceptions": [],
                    "not_preapproved": [],
                    "unknown_tokens": [],
                    "reason": "Human review is still required",
                }],
            }],
            "license_expressions": [{
                "expression": "MIT",
                "package_count": 1,
                "assessment": {
                    "status": "recognized-open-license-candidate",
                    "spdx_ids": ["MIT"],
                    "spdx_exceptions": [],
                    "legacy_tags": [],
                    "legacy_exceptions": [],
                    "not_preapproved": [],
                    "unknown_tokens": [],
                    "reason": "Human review is still required",
                },
            }],
            "summary": {
                "recognized_open_license_candidates": 1,
                "needs_human_review": 1,
                "unmapped_or_unparseable": 0,
            },
        }
        self.write_inputs()

    def write_inputs(self):
        self.inventory_path.write_text(json.dumps(self.inventory), encoding="utf-8")
        self.analysis_path.write_text(json.dumps(self.analysis), encoding="utf-8")

    def build(self, output=None, summary=None):
        return module.build_packet(
            self.root, self.inventory_path, self.analysis_path,
            output or self.output, summary or self.summary,
        )

    def test_signed_inrelease_without_package_indexes_is_incomplete(self):
        source = self.root / "etc/apt/sources.list.d/ubuntu.sources"
        source.parent.mkdir(parents=True)
        source.write_text("Types: deb\\nURIs: https://archive.ubuntu.com/ubuntu\\nSuites: resolute\\nComponents: main universe\\n")
        keyring = self.root / "usr/share/keyrings/ubuntu-archive-keyring.gpg"
        keyring.parent.mkdir(parents=True)
        keyring.write_bytes(b"test keyring")
        release_dir = self.root / "var/lib/apt/lists"
        release_dir.mkdir(parents=True)
        (release_dir / "archive_ubuntu_dists_resolute_InRelease").write_bytes(b"signed metadata")
        fake = subprocess.CompletedProcess(
            ["gpgv"], 0, "[GNUPG:] VALIDSIG AABBCCDDEEFF00112233445566778899AABBCCDD\\n", ""
        )
        with patch.object(module, "shutil_which", return_value="/usr/bin/gpgv"), \\
             patch.object(module.subprocess, "run", return_value=fake):
            report, _ = module.archive_evidence(self.root)
        self.assertEqual(report["valid_inrelease_signatures"], 1)
        self.assertFalse(report["package_index_evidence_complete"])
        self.assertEqual(report["status"], "signature-evidence-incomplete")

    def test_packet_is_deterministic_and_never_approves(self):
        first = self.build()
        second_path = self.base / "review-second.zip"
        self.build(second_path, self.base / "summary-second.json")
        self.assertEqual(self.output.read_bytes(), second_path.read_bytes())
        self.assertFalse(first["redistribution_approved"])
        self.assertEqual(first["status"], "review-required")
        with zipfile.ZipFile(self.output) as bundle:
            names = set(bundle.namelist())
            self.assertIn("notices/" + hashlib.sha256(self.notice_data).hexdigest() + ".txt", names)
            self.assertIn("review-manifest.template.json", names)
            self.assertIn("packages.tsv", names)
            self.assertIn("expressions.tsv", names)
            self.assertIn("archive-evidence.json", names)
            manifest = json.loads(bundle.read("review-manifest.template.json"))
            self.assertFalse(manifest["redistribution_approved"])
            self.assertEqual(manifest["status"], "review-required")
            self.assertEqual(manifest["items"][0]["review_status"], "pending")
            self.assertFalse(manifest["items"][0]["redistribution_approved"])
            self.assertIsNone(manifest["items"][0]["reviewer"])
            archive = json.loads(bundle.read("archive-evidence.json"))
            self.assertEqual(archive["status"], "signature-evidence-incomplete")
            self.assertFalse(archive["package_deb_payload_hashes_verified"])

    def test_tampered_copyright_notice_fails_closed(self):
        self.notice.write_bytes(b"changed")
        with self.assertRaisesRegex(ValueError, "digest mismatch"):
            self.build()

    def test_inventory_and_analysis_must_match_exactly(self):
        self.analysis["source_inventory_sha256"] = "0" * 64
        self.write_inputs()
        with self.assertRaisesRegex(ValueError, "exact package inventory"):
            self.build()

    def test_missing_package_license_mapping_fails_closed(self):
        self.analysis["packages"] = []
        self.write_inputs()
        with self.assertRaisesRegex(ValueError, "do not cover the same binaries"):
            self.build()

    def test_notice_symlink_cannot_escape_rootfs(self):
        outside = self.base / "outside-copyright"
        outside.write_bytes(self.notice_data)
        self.notice.unlink()
        self.notice.symlink_to(outside)
        with self.assertRaisesRegex(ValueError, "escapes root"):
            self.build()

    def test_output_symlink_is_rejected(self):
        target = self.base / "target.zip"
        target.write_bytes(b"keep")
        link = self.base / "review-link.zip"
        link.symlink_to(target)
        with self.assertRaisesRegex(ValueError, "symlinked review packet output"):
            self.build(link, self.summary)
        self.assertEqual(target.read_bytes(), b"keep")

    def test_signed_inrelease_fingerprint_is_recorded(self):
        source = self.root / "etc/apt/sources.list.d/ubuntu.sources"
        source.parent.mkdir(parents=True)
        source.write_text("Types: deb\nURIs: https://archive.ubuntu.com/ubuntu\nSuites: resolute\nComponents: main universe\n")
        keyring = self.root / "usr/share/keyrings/ubuntu-archive-keyring.gpg"
        keyring.parent.mkdir(parents=True)
        keyring.write_bytes(b"test keyring")
        release_dir = self.root / "var/lib/apt/lists"
        release_dir.mkdir(parents=True)
        (release_dir / "archive_ubuntu_dists_resolute_InRelease").write_bytes(b"signed metadata")
        package_index = release_dir / "archive_ubuntu_dists_resolute_main_binary-amd64_Packages.lz4"
        package_index.write_bytes(b"fixture package index")
        fake = subprocess.CompletedProcess(
            ["gpgv"], 0, "[GNUPG:] VALIDSIG AABBCCDDEEFF00112233445566778899AABBCCDD\n", ""
        )
        with patch.object(module, "shutil_which", return_value="/usr/bin/gpgv"), \
             patch.object(module.subprocess, "run", return_value=fake):
            report, files = module.archive_evidence(self.root)
        self.assertEqual(report["status"], "verified-signatures-present")
        self.assertEqual(report["valid_inrelease_signatures"], 1)
        self.assertTrue(report["package_index_evidence_complete"])
        self.assertEqual(report["package_indexes"][0]["status"], "captured")
        self.assertEqual(report["package_indexes"][0]["sha256"], hashlib.sha256(b"fixture package index").hexdigest())
        self.assertEqual(report["inrelease"][0]["signer_fingerprints"], ["AABBCCDDEEFF00112233445566778899AABBCCDD"])
        self.assertIn("apt-sources/sources.list.d/ubuntu.sources", files)
        self.assertIn("apt-inrelease/archive_ubuntu_dists_resolute_InRelease", files)


if __name__ == "__main__":
    unittest.main()

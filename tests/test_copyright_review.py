import hashlib
import importlib.util
from pathlib import Path
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location(
    "copyright_review", ROOT / "scripts/review-deb-copyrights.py")
reviewer = importlib.util.module_from_spec(spec)
spec.loader.exec_module(reviewer)


class Dep5ParsingTests(unittest.TestCase):
    def test_extracts_license_fields_from_multiple_paragraphs(self):
        text = """Format: https://www.debian.org/doc/packaging-manuals/copyright-format/1.0/
Upstream-Name: fixture

Files: src/*
Copyright: 2026 Fixture Authors
License: GPL-2+ with OpenSSL exception
 This is the full license text.

Files: docs/*
Copyright: 2026 Fixture Authors
License: CC-BY-SA-4.0
 More license text.
"""
        self.assertEqual(reviewer.license_expressions(text), [
            "GPL-2+ with OpenSSL exception", "CC-BY-SA-4.0"])

    def test_recognizes_common_debian_spellings_without_approving_them(self):
        for expression in ("GPL-2+", "LGPL-2.1+", "MIT", "Expat",
                           "BSD-3-clause", "Apache-2.0", "GPL-2+ or Artistic",
                           "GPL-2+ with OpenSSL exception", "public domain"):
            with self.subTest(expression=expression):
                result = reviewer.classify_expression(expression)
                self.assertEqual(result["status"], "recognized-open-license-candidate")
        self.assertFalse(any(reviewer.classify_expression(x).get("redistribution_approved") is True
                             for x in ("GPL-2+", "MIT")))

    def test_openssl_exception_is_not_misclassified_as_a_license(self):
        result = reviewer.classify_expression("GPL-2+ with OpenSSL exception")
        self.assertEqual(result["status"], "recognized-open-license-candidate")
        self.assertIn("exception:openssl-exception", result["recognized"])
        self.assertNotIn("OpenSSL", result["recognized"])

    def test_unknown_and_restrictive_identifiers_need_human_review(self):
        unknown = reviewer.classify_expression("Custom-Vendor-License-1.0")
        restrictive = reviewer.classify_expression("Proprietary; all rights reserved")
        self.assertEqual(unknown["status"], "needs-human-review")
        self.assertEqual(restrictive["status"], "explicit-restriction")


class RootfsReviewTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name)
        self.root = self.base / "rootfs"
        self.root.mkdir()
        self.notice = self.root / "usr/share/doc/fixture/copyright"
        self.notice.parent.mkdir(parents=True)
        self.notice.write_text(
            "Format: https://www.debian.org/doc/packaging-manuals/copyright-format/1.0/\n\n"
            "Files: *\nCopyright: 2026 Fixture\nLicense: MIT\n", encoding="utf-8")
        self.digest = hashlib.sha256(self.notice.read_bytes()).hexdigest()
        self.inventory = {"schema": 1, "packages": [{
            "binary": "fixture", "source_package": "fixture-src", "source_version": "1.0-1",
            "version": "1.0-1", "copyright": {
                "status": "present-unreviewed", "path": "usr/share/doc/fixture/copyright",
                "sha256": self.digest,
            },
        }]}

    def test_machine_assessment_never_approves_redistribution(self):
        report = reviewer.review(self.root, self.inventory)
        self.assertEqual(report["status"], "machine-assessment-only")
        self.assertEqual(report["summary"]["recognized_open_license_candidates"], 1)
        self.assertFalse(report["redistribution_approved"])
        self.assertFalse(report["legal_review_completed"])
        self.assertIn("human review is still required", report["packages"][0]["reason"])

    def test_notice_hash_mismatch_fails_closed_for_that_package(self):
        self.notice.write_text("Format: x\n\nFiles: *\nLicense: GPL-2+\n", encoding="utf-8")
        report = reviewer.review(self.root, self.inventory)
        self.assertEqual(report["summary"]["needs_human_review"], 1)
        self.assertEqual(report["packages"][0]["reason"], "notice-hash-mismatch")

    def test_notice_path_cannot_escape_rootfs(self):
        self.inventory["packages"][0]["copyright"]["path"] = "../../outside/copyright"
        report = reviewer.review(self.root, self.inventory)
        self.assertEqual(report["packages"][0]["reason"], "unsafe-notice-path")
        self.assertFalse(report["redistribution_approved"])

    def test_missing_license_field_is_not_guessed(self):
        self.notice.write_text("Format: x\n\nFiles: *\nCopyright: Fixture\n", encoding="utf-8")
        self.inventory["packages"][0]["copyright"]["sha256"] = hashlib.sha256(self.notice.read_bytes()).hexdigest()
        report = reviewer.review(self.root, self.inventory)
        self.assertEqual(report["packages"][0]["reason"], "no DEP-5 License field found")
        self.assertEqual(report["summary"]["needs_human_review"], 1)

    def test_host_root_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "not the host"):
            reviewer.review(Path("/"), self.inventory)


if __name__ == "__main__":
    unittest.main()

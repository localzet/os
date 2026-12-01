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

    def test_spdx_catalog_is_pinned_and_complete(self):
        self.assertEqual(reviewer.SPDX_SOURCE["commit"],
                         "cc4fe1ac462bd3ad3c81a07234baf7d9541ee871")
        self.assertEqual(reviewer.SPDX_SOURCE["license_list_version"], "4103e93")
        self.assertEqual(len(reviewer.SPDX_LICENSES), 745)
        self.assertEqual(len(reviewer.SPDX_EXCEPTIONS), 86)

    def test_recognizes_common_debian_spellings_without_approving_them(self):
        for expression in (
            "GPL-2+", "LGPL-2+", "LGPL-2.1+", "MIT", "Expat",
            "BSD-3-clause", "Apache-2.0", "GPL-2+ or Artistic",
            "GPL-2+ with OpenSSL exception", "FSFAP",
            "0BSD", "AFL-2.1", "W3C", "ZPL-2.1",
            "BSD-2-Clause-Patent", "SIL-1.1", "PostgreSQL",
        ):
            with self.subTest(expression=expression):
                result = reviewer.classify_expression(expression)
                self.assertEqual(result["status"], "recognized-open-license-candidate")
                self.assertFalse(result.get("redistribution_approved", False))

    def test_identified_but_not_preapproved_spdx_ids_still_need_human_review(self):
        for expression in ("GPL-1+", "GFDL-NIV-1.3", "FSFUL", "FSFULLR", "public domain"):
            with self.subTest(expression=expression):
                result = reviewer.classify_expression(expression)
                self.assertEqual(result["status"], "spdx-identified-needs-human-review")
                self.assertTrue(result["recognized"])
        for expression in ("FSFUL", "FSFULLR"):
            self.assertIn(expression,
                          reviewer.classify_expression(expression)["not_preapproved"])

    def test_fsf_libre_metadata_is_a_candidate_not_an_approval(self):
        result = reviewer.classify_expression("CC-BY-SA-4.0")
        self.assertEqual(result["status"], "recognized-open-license-candidate")
        self.assertIn("CC-BY-SA-4.0", result["recognized"])
        self.assertFalse(result.get("redistribution_approved", False))

    def test_unknown_debian_tags_are_not_guessed(self):
        for expression in ("Unicode", "Hybrid-BSD", "GPL-3+ with Bison exception",
                           "Custom-Vendor-License-1.0"):
            with self.subTest(expression=expression):
                self.assertEqual(
                    reviewer.classify_expression(expression)["status"],
                    "needs-human-review")

    def test_spdx_exceptions_are_normalized_exactly(self):
        qt = reviewer.classify_expression("GPL-3+ with Qt-1.0 exception")
        llvm = reviewer.classify_expression("Apache-2.0 with LLVM exception")
        libtool = reviewer.classify_expression("GPL-2+ with Libtool exception")
        self.assertEqual(qt["status"], "recognized-open-license-candidate")
        self.assertIn("Qt-GPL-exception-1.0", qt["spdx_exceptions"])
        self.assertEqual(llvm["status"], "recognized-open-license-candidate")
        self.assertIn("LLVM-exception", llvm["spdx_exceptions"])
        self.assertEqual(libtool["status"], "recognized-open-license-candidate")
        self.assertIn("Libtool-exception", libtool["spdx_exceptions"])

    def test_openssl_exception_is_not_misclassified_as_a_license(self):
        result = reviewer.classify_expression("GPL-2+ with OpenSSL exception")
        self.assertEqual(result["status"], "recognized-open-license-candidate")
        self.assertIn("exception:openssl-exception", result["recognized"])
        self.assertNotIn("OpenSSL", result["recognized"])
        self.assertIn("openssl-exception", result["legacy_exceptions"])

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
        self.assertEqual(report["summary"]["needs_human_review"], 0)
        self.assertEqual(report["summary"]["unique_source_packages"], 1)
        self.assertEqual(report["summary"]["unique_notice_hashes"], 1)
        self.assertFalse(report["redistribution_approved"])
        self.assertFalse(report["legal_review_completed"])
        self.assertIn("human review is still required", report["packages"][0]["reason"])
        self.assertEqual(report["spdx_catalog"]["commit"],
                         "cc4fe1ac462bd3ad3c81a07234baf7d9541ee871")

    def test_non_preapproved_spdx_metadata_remains_a_manual_gate(self):
        self.notice.write_text(
            "Format: x\n\nFiles: *\nCopyright: Fixture\nLicense: GFDL-NIV-1.3\n",
            encoding="utf-8")
        self.inventory["packages"][0]["copyright"]["sha256"] = hashlib.sha256(
            self.notice.read_bytes()).hexdigest()
        report = reviewer.review(self.root, self.inventory)
        self.assertEqual(
            report["packages"][0]["machine_assessment"],
            "spdx-identified-needs-human-review")
        self.assertEqual(report["summary"]["needs_human_review"], 1)
        self.assertFalse(report["redistribution_approved"])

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
        self.inventory["packages"][0]["copyright"]["sha256"] = hashlib.sha256(
            self.notice.read_bytes()).hexdigest()
        report = reviewer.review(self.root, self.inventory)
        self.assertEqual(report["packages"][0]["reason"], "no DEP-5 License field found")
        self.assertEqual(report["summary"]["needs_human_review"], 1)

    def test_host_root_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "not the host"):
            reviewer.review(Path("/"), self.inventory)


if __name__ == "__main__":
    unittest.main()

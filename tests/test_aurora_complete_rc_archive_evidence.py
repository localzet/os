from pathlib import Path
import unittest


ROOT = Path(__file__).resolve().parents[1]
WORKFLOW = (ROOT / ".github/workflows/aurora-complete-rc.yml").read_text(encoding="utf-8")


class AuroraCompleteArchiveEvidenceWorkflowTests(unittest.TestCase):
    def test_signed_apt_indexes_are_captured_before_image_cleanup(self):
        update = WORKFLOW.index('sudo chroot "$RUNNER_TEMP/candidate-root" apt-get')
        inventory = WORKFLOW.index("scripts/collect-release-inventory.py")
        export = WORKFLOW.index("scripts/ci/export-redistribution-review.py")
        verify = WORKFLOW.index("archive_evidence_status")
        cleanup = WORKFLOW.index('find "$root/var/lib/apt/lists"')
        assemble = WORKFLOW.index("scripts/assemble-live-iso.sh")
        self.assertLess(update, inventory)
        self.assertLess(inventory, export)
        self.assertLess(export, verify)
        self.assertLess(verify, cleanup)
        self.assertLess(cleanup, assemble)
        self.assertIn("gpgv", WORKFLOW)

    def test_iso_manifest_matches_the_inventory_manifest(self):
        self.assertIn("dpkg-query --admindir=", WORKFLOW)
        self.assertIn("-extract /casper/filesystem.manifest dist/iso-filesystem.manifest", WORKFLOW)
        self.assertIn("cmp dist/filesystem.manifest dist/iso-filesystem.manifest", WORKFLOW)

    def test_firmware_and_installed_smokes_require_the_final_iso(self):
        self.assertIn("steps.iso.outcome == 'success'", WORKFLOW)
        self.assertIn("Require complete signed Ubuntu archive evidence", WORKFLOW)
        self.assertIn("package_index_evidence_complete", WORKFLOW)


if __name__ == "__main__":
    unittest.main()

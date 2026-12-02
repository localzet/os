from pathlib import Path
import unittest


ROOT = Path(__file__).resolve().parents[1]


class CandidatePackageWorkflowDedupTests(unittest.TestCase):
    def test_nautilus_package_workflow_skips_duplicate_candidate_pr_build(self):
        workflow = (ROOT / ".github/workflows/nautilus-package.yml").read_text(encoding="utf-8")
        self.assertIn("github.head_ref != 'fix/aurora-complete-candidate-ready'", workflow)
        self.assertIn("  installed-image:\n    needs: package", workflow)

    def test_control_center_package_workflow_skips_duplicate_candidate_pr_iso(self):
        workflow = (ROOT / ".github/workflows/control-center-package.yml").read_text(encoding="utf-8")
        self.assertIn("github.head_ref != 'fix/aurora-complete-candidate-ready'", workflow)
        self.assertIn("  installed-image:\n    needs: package", workflow)

    def test_workflow_dispatch_remains_available(self):
        for path in [
            ".github/workflows/nautilus-package.yml",
            ".github/workflows/control-center-package.yml",
        ]:
            workflow = (ROOT / path).read_text(encoding="utf-8")
            self.assertIn("workflow_dispatch:", workflow)
            self.assertIn("github.event_name == 'workflow_dispatch'", workflow)


if __name__ == "__main__":
    unittest.main()

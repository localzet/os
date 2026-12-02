import re
from pathlib import Path
import subprocess
import unittest

ROOT = Path(__file__).resolve().parents[1]
WORKFLOW = (ROOT / ".github/workflows/aurora-complete-rc.yml").read_text()


class AuroraCompleteRcTriggerTests(unittest.TestCase):
    def test_professional_candidate_push_runs_exact_complete_rc(self):
        self.assertRegex(
            WORKFLOW,
            r"(?ms)^  push:\n    branches: \[integration/aurora-professional-candidate\]",
        )
        self.assertIn(
            "github.ref == 'refs/heads/integration/aurora-professional-candidate'",
            WORKFLOW,
        )
        self.assertIn("cancel-in-progress: true", WORKFLOW)
        self.assertEqual(WORKFLOW.count("github.event_name == 'push'"), 4)
        self.assertEqual(WORKFLOW.count("LOCALZET_EXPERIMENTAL_TELEGRAM=1"), 1)
        self.assertNotIn("LOCALZET_EXPERIMENTAL_NETWORK=1", WORKFLOW)
        self.assertNotIn("LOCALZET_EXPERIMENTAL_ONLYOFFICE=1", WORKFLOW)
        self.assertEqual(
            WORKFLOW.count('if [[ "$GITHUB_REF_NAME" == integration/aurora-professional-candidate ]]'),
            3,
        )
        self.assertIn("preload=(--expect-preloaded-telegram)", WORKFLOW)
        self.assertNotIn("--expect-network-preload", WORKFLOW)
        self.assertIn("--expect-archive-profile complete", WORKFLOW)
        self.assertIn("--expect-containers --expect-executive-review", WORKFLOW)
        self.assertNotIn("--expect-office", WORKFLOW)
        self.assertIn("--expect-foreign-disk", WORKFLOW)
        self.assertEqual(
            WORKFLOW.count("github.head_ref == 'design/aurora-glass-installed-acceptance' && github.base_ref == 'integration/aurora-professional-candidate'"),
            2,
        )
        self.assertEqual(
            WORKFLOW.count("github.head_ref == 'ci/aurora-professional-current-candidate' && github.base_ref == 'integration/aurora-professional-candidate'"),
            2,
        )
        self.assertEqual(
            WORKFLOW.count("github.head_ref == 'test/containers-compose-studio-installed' && github.base_ref == 'integration/aurora-professional-candidate'"),
            2,
        )
        self.assertEqual(
            WORKFLOW.count("github.head_ref == 'fix/aurora-installed-control-center-panel-ids' && github.base_ref == 'integration/aurora-professional-candidate'"),
            2,
        )

    def test_candidate_push_uses_preloads_only_on_the_integrated_branch(self):
        self.assertIn("github.base_ref == 'integration/aurora-professional-candidate'", WORKFLOW)
        self.assertEqual(WORKFLOW.count("GITHUB_BASE_REF"), 0)
        self.assertIn('if [[ "$GITHUB_REF_NAME" == integration/aurora-professional-candidate ]]', WORKFLOW)
        self.assertIn("integration/aurora-professional-candidate]", WORKFLOW)

    def test_workflow_yaml_parses(self):
        result = subprocess.run(
            ["ruby", "-e", "require 'yaml'; YAML.parse_file(ARGV.fetch(0))", str(ROOT / ".github/workflows/aurora-complete-rc.yml")],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(result.returncode, 0, result.stderr)

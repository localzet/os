"""Keep expensive ISO/QEMU workflows on the one integrated candidate SHA."""
from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parents[1]
CANDIDATE = "refs/heads/integration/aurora-professional-candidate"
MANUAL_ONLY = f"if: ${{{{ github.ref == '{CANDIDATE}' && github.event_name == 'workflow_dispatch' }}}}"


def job_condition(path: str, job: str) -> str:
    lines = (ROOT / path).read_text(encoding="utf-8").splitlines()
    start = lines.index(f"  {job}:")
    for line in lines[start + 1:]:
        if line.startswith("  ") and not line.startswith("    "):
            break
        if line.strip().startswith("if:"):
            if not line.startswith("    if:"):
                raise AssertionError(
                    f"{path}:{job} condition is not indented inside the job"
                )
            return line.strip()
    raise AssertionError(f"{path}:{job} has no job-level condition")


class CandidateWorkflowGateTests(unittest.TestCase):
    def test_unified_candidate_is_the_only_automatic_iso_pipeline(self):
        path = ".github/workflows/aurora-complete-rc.yml"
        workflow = (ROOT / path).read_text(encoding="utf-8")
        self.assertIn("  workflow_dispatch:", workflow)
        self.assertIn("branches: [integration/aurora-professional-candidate]", workflow)
        condition = job_condition(path, "installed-image")
        self.assertIn(CANDIDATE, condition)
        self.assertIn("github.event_name == 'push'", condition)
        self.assertIn("github.event_name == 'workflow_dispatch'", condition)
        self.assertNotIn("pull_request", condition)
        self.assertNotIn("test/containers-compose-studio-installed", workflow.split("jobs:", 1)[0])

    def test_specialized_iso_diagnostics_are_manual_on_candidate_branch(self):
        workflows = {
            ".github/workflows/live-iso.yml": "live",
            ".github/workflows/interactive-install-candidate.yml": "candidate",
            ".github/workflows/uefi-install-smoke.yml": "install",
            ".github/workflows/profile-archive-image.yml": "standard",
            ".github/workflows/onlyoffice-installed-image.yml": "candidate",
            ".github/workflows/containers-installed.yml": "installed",
        }
        for path, job in workflows.items():
            with self.subTest(path=path):
                self.assertIn("  workflow_dispatch:", (ROOT / path).read_text(encoding="utf-8"))
                self.assertEqual(job_condition(path, job), MANUAL_ONLY)

    def test_redistribution_review_packet_is_evidence_only(self):
        workflow = (ROOT / ".github/workflows/aurora-complete-rc.yml").read_text(encoding="utf-8")
        self.assertIn("scripts/ci/export-redistribution-review.py", workflow)
        distributable = workflow.split(
            "name: Upload distributable Complete RC image", 1
        )[1].split("name: Upload non-distributable Complete RC evidence", 1)[0]
        non_distributable = workflow.split(
            "name: Upload non-distributable Complete RC evidence", 1
        )[1]
        self.assertNotIn("redistribution-review-packet.zip", distributable)
        self.assertIn("redistribution-review-packet.zip", non_distributable)
        self.assertIn("redistribution-review-summary.json", non_distributable)

    def test_network_and_telegram_iso_diagnostics_are_manual_or_called_on_candidate(self):
        for path, job in (
            (".github/workflows/network-preloaded.yml", "installed"),
            (".github/workflows/telegram-preloaded.yml", "installed"),
        ):
            with self.subTest(path=path):
                workflow = (ROOT / path).read_text(encoding="utf-8")
                condition = job_condition(path, job)
                self.assertIn(CANDIDATE, condition)
                self.assertIn("github.event_name == 'workflow_dispatch'", condition)
                self.assertIn("github.event_name == 'workflow_call'", condition)
                self.assertIn("  workflow_dispatch:", workflow)


if __name__ == "__main__":
    unittest.main()

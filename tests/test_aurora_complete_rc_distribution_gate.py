import re
from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parents[1]
WORKFLOW = (ROOT / ".github/workflows/aurora-complete-rc.yml").read_text(encoding="utf-8")
GATE = (ROOT / "scripts/ci/check-redistribution-eligibility.py").read_text(encoding="utf-8")


class AuroraCompleteRcDistributionGateTests(unittest.TestCase):
    def test_iso_artifact_requires_verified_distribution_gate(self):
        blocks = re.findall(
            r"(?ms)^      - name: Upload distributable Complete RC image\n(.*?)(?=^      - |\Z)",
            WORKFLOW,
        )
        self.assertEqual(len(blocks), 1)
        self.assertIn("steps.distribution.outputs.allowed == 'true'", blocks[0])
        self.assertIn("dist/localzet-aurora-complete-rc.iso", blocks[0])

    def test_unverified_office_uploads_evidence_without_iso(self):
        self.assertIn('source.get("mapping_status") == "verified"', GATE)
        self.assertIn('licensing.get("redistribution_status") == "verified"', GATE)
        self.assertIn('updates.get("status") == "verified"', GATE)
        blocks = re.findall(
            r"(?ms)^      - name: Upload non-distributable Complete RC evidence \(without ISO(?: parts)?\)\n(.*?)(?=^      - |\Z)",
            WORKFLOW,
        )
        self.assertEqual(len(blocks), 1)
        self.assertIn("dist/REDISTRIBUTION-BLOCKED.txt", blocks[0])
        self.assertIn("!cancelled() && steps.distribution.outputs.allowed != 'true'", blocks[0])
        self.assertNotIn("dist/private-release/localzet-aurora-complete-rc.iso.part-", blocks[0])
        self.assertNotIn("dist/localzet-aurora-complete-rc.iso\n", blocks[0])


    def test_unreviewed_usernet_and_missing_copyright_block_iso(self):
        self.assertIn('source.get("build_mapping_status") == "verified"', GATE)
        self.assertIn('licensing.get("license_review_status") == "verified"', GATE)
        self.assertIn('licensing.get("redistribution_status") == "verified"', GATE)
        self.assertIn("copyright_review_required", GATE)
        self.assertIn("Installed packages missing a Debian copyright notice", GATE)
        self.assertIn("UserNet Linux DEB redistribution is blocked", GATE)


    def test_usernet_blocker_reports_actual_gpl_incompatibility(self):
        import importlib.util

        path = ROOT / "scripts/ci/check-redistribution-eligibility.py"
        spec = importlib.util.spec_from_file_location("redistribution_gate", path)
        gate = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(gate)

        manifest = {
            "source": {"build_mapping_status": "verified"},
            "source_build": {"debian_package_version": "0.5.12.2026110805+localzet1"},
            "licensing": {
                "license_review_status": "blocked-license-compatibility",
                "redistribution_status": "not-approved-license-incompatibility",
                "reason": (
                    "FlClashCore links github.com/rasky/go-lzo under GPL-2.0-only; "
                    "UserNet is GPL-3.0-only."
                ),
            },
        }
        packages = [{
            "package": "usernet",
            "version": "0.5.12.2026110805+localzet1",
        }]
        message = gate.usernet_blocker_message(packages, manifest)
        self.assertIn("GPL-2.0-only", message)
        self.assertIn("GPL-3.0-only", message)
        self.assertNotIn("source/build mapping is not verified", message)
        self.assertNotIn("pinned GPL-3.0 source tag", message)

    def test_usernet_blocker_reports_version_and_mapping_failures(self):
        import importlib.util

        path = ROOT / "scripts/ci/check-redistribution-eligibility.py"
        spec = importlib.util.spec_from_file_location("redistribution_gate", path)
        gate = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(gate)

        manifest = {
            "source": {"build_mapping_status": "pending"},
            "source_build": {"debian_package_version": "2.0"},
            "licensing": {
                "license_review_status": "pending",
                "redistribution_status": "pending",
            },
        }
        message = gate.usernet_blocker_message(
            [{"package": "usernet", "version": "1.0"}],
            manifest,
        )
        self.assertIn("does not match the pinned source-build version", message)
        self.assertIn("source/build mapping is not verified", message)
        self.assertIn("license and redistribution review are not verified", message)

    def test_telegram_flatpak_identity_license_origin_and_commit_are_checked(self):
        self.assertIn("--telegram-review dist/telegram-review", WORKFLOW)
        self.assertIn('fields.get("License") != "GPL-3.0"', GATE)
        self.assertIn('fields.get("Origin") != "flathub"', GATE)
        self.assertIn('fields.get("ID") != "org.telegram.desktop"', GATE)
        self.assertIn('fields.get("Ref") != app_ref', GATE)
        self.assertIn('refs.get(app_ref) != (commit, "flathub")', GATE)
        self.assertIn('provenance[app_ref]["license"] != "GPL-3.0"', GATE)
        self.assertIn('re.fullmatch(r"[a-f0-9]{64}", commit)', GATE)
        self.assertIn("def safe_root_file", GATE)
        self.assertIn('installed_review = root / "usr/share/localzet/telegram-review"', GATE)
        self.assertIn('receipt_names = ("app-commit"', GATE)
        self.assertIn('file_sha256(source) != file_sha256(installed)', GATE)
        self.assertIn('payload_manifest = payload_root / "manifest.json"', GATE)
        self.assertIn("licenses.tsv", GATE)
        self.assertIn("freedesktop-sdk/freedesktop-sdk", GATE)
        self.assertIn("gitlab_commit_verified", GATE)
        self.assertIn("elements/flatpak-images/mesa.bst", GATE)
        self.assertIn("org.freedesktop.Platform.GL.default", GATE)
        self.assertIn("org.freedesktop.Platform.codecs-extra", GATE)
        self.assertIn("masks.txt", GATE)
        self.assertIn("patent-restricted Flatpak codec extensions", GATE)
        self.assertIn("runtime/org.freedesktop.Platform.codecs-extra/x86_64/*-extra", GATE)

    def test_cached_netbird_debs_require_source_license_and_update_review(self):
        self.assertIn("--netbird config/upstream/netbird.json", WORKFLOW)
        self.assertIn("def netbird_state", GATE)
        self.assertIn("netbird_bundled", GATE)
        self.assertIn("netbird_installed", GATE)
        self.assertIn("netbird_present", GATE)
        self.assertIn('source.get("mapping_status") == "verified"', GATE)
        self.assertIn('licensing.get("license_review_status") == "verified"', GATE)
        self.assertIn('licensing.get("redistribution_status") == "verified"', GATE)
        self.assertIn('updates.get("status") == "verified"', GATE)
        self.assertIn("NetBird is installed or bundled in the offline cache", GATE)

    def test_legacy_cleanup_is_scoped_to_one_known_artifact(self):
        self.assertIn("actions: write", WORKFLOW)
        self.assertIn("actions/runs/46046427962/artifacts", WORKFLOW)
        self.assertIn('select(.name == "aurora-complete-rc-engineering-image")', WORKFLOW)
        self.assertIn("actions/\u0061rtifacts/${artifact_id}", WORKFLOW)
        self.assertIn("github.ref == 'refs/heads/integration/aurora-professional-candidate'", WORKFLOW)

    def test_evidence_artifact_is_not_the_iso(self):
        self.assertIn("aurora-complete-rc-non-distributable-evidence", WORKFLOW)
        self.assertIn("dist/localzet-aurora-complete-rc.iso.sha256", WORKFLOW)
        self.assertIn("The ISO artifact is enabled only when", (ROOT / "docs/design/ONLYOFFICE.md").read_text(encoding="utf-8"))

    def test_default_complete_iso_keeps_unreviewed_clients_external(self):
        self.assertIn("LOCALZET_EXPERIMENTAL_TELEGRAM=1", WORKFLOW)
        self.assertNotIn("LOCALZET_EXPERIMENTAL_NETWORK=1", WORKFLOW)
        self.assertNotIn("LOCALZET_EXPERIMENTAL_ONLYOFFICE=1", WORKFLOW)
        self.assertNotIn("--expect-network-preload", WORKFLOW)
        self.assertNotIn("--expect-office", WORKFLOW)
        self.assertIn("cp config/upstream/netbird.json dist/netbird.json", WORKFLOW)
        self.assertIn("cp config/upstream/usernet.json dist/usernet.json", WORKFLOW)
        catalog = (ROOT / "src/localzet/app_catalog.py").read_text(encoding="utf-8")
        self.assertIn('flatpak_id="org.onlyoffice.desktopeditors"', catalog)
        self.assertIn('flatpak_id="org.telegram.desktop"', catalog)

if __name__ == "__main__":
    unittest.main()

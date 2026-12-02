import csv
import hashlib
import importlib.util
import json
import subprocess
from pathlib import Path
import tempfile
import unittest

from localzet.usernet import classify, policy_notice

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("fetch_usernet", ROOT / "scripts/fetch-usernet.py")
fetcher = importlib.util.module_from_spec(spec)
spec.loader.exec_module(fetcher)

audit_spec = importlib.util.spec_from_file_location("audit_usernet_licenses", ROOT / "scripts/ci/audit-usernet-licenses.py")
license_audit = importlib.util.module_from_spec(audit_spec)
audit_spec.loader.exec_module(license_audit)

flutter_report_spec = importlib.util.spec_from_file_location("flutter_license_report", ROOT / "scripts/ci/flutter-license-report.py")
flutter_license_report = importlib.util.module_from_spec(flutter_report_spec)
flutter_report_spec.loader.exec_module(flutter_license_report)


class UserNetTests(unittest.TestCase):
    def test_pin(self):
        manifest = json.loads((ROOT / "config/upstream/usernet.json").read_text())
        url, asset = fetcher.spec(manifest)
        self.assertEqual(url, "https://github.com/localzet/UserNet/releases/download/v0.5.12/UserNet-linux.deb")
        self.assertEqual(len(asset["sha256"]), 64)
        self.assertEqual(manifest["deb_version"], "0.5.12.2026110805")
        manifest["version"] = "../bad"
        with self.assertRaises(ValueError):
            fetcher.spec(manifest)

    def test_localzet_source_patch_is_pinned_and_covers_both_races(self):
        manifest = json.loads((ROOT / "config/upstream/usernet.json").read_text())
        patches = manifest["source_build"]["localzet_patches"]
        self.assertEqual(len(patches), 1)
        record = patches[0]
        patch_path = ROOT / record["file"]
        self.assertTrue(patch_path.is_file())
        self.assertEqual(hashlib.sha256(patch_path.read_bytes()).hexdigest(), record["sha256"])
        patch = patch_path.read_text()
        self.assertIn("safeDelete", patch)
        self.assertIn("latest.url != before.url", patch)
        self.assertIn("0001-localzet-runtime-race-fixes.patch", record["file"])

    def test_go_license_report_uses_documented_package_url_license_order(self):
        with tempfile.TemporaryDirectory() as directory:
            report = Path(directory) / "go-licenses.csv"
            with report.open("w", newline="", encoding="utf-8") as stream:
                csv.writer(stream).writerow([
                    "github.com/example/library",
                    "https://github.com/example/library/blob/v1/LICENSE",
                    "MIT",
                ])
            self.assertEqual(license_audit.read_go_license_rows(report), [{
                "package": "github.com/example/library",
                "license": "MIT",
                "url": "https://github.com/example/library/blob/v1/LICENSE",
            }])

    def test_flutter_placeholder_license_is_not_treated_as_a_grant(self):
        self.assertTrue(flutter_license_report.is_placeholder_license(b"TODO: Add your license here.\n"))
        self.assertFalse(flutter_license_report.is_placeholder_license(b"MIT License\nPermission is hereby granted...\n"))

    def test_metacubex_chacha_license_evidence_is_pinned_and_pending(self):
        manifest = json.loads((ROOT / "config/upstream/usernet-go-license-overrides.json").read_text())
        self.assertEqual(manifest["status"], "pending-manual-review")
        record, = manifest["overrides"]
        license_path = ROOT / record["license_file"]
        self.assertEqual(hashlib.sha256(license_path.read_bytes()).hexdigest(), record["license_sha256"])
        self.assertEqual(record["version"], "v0.1.5")
        self.assertEqual(record["license_commit_parent"], record["source_tag_commit"])
        self.assertEqual(record["license_commit_files"], ["LICENSE"])

    def test_go_license_report_does_not_publish_unknown_as_a_source_url(self):
        with tempfile.TemporaryDirectory() as directory:
            report = Path(directory) / "go-licenses.csv"
            with report.open("w", newline="", encoding="utf-8") as stream:
                csv.writer(stream).writerow(["github.com/example/local", "Unknown", "GPL-3.0"])
            self.assertEqual(license_audit.read_go_license_rows(report), [{
                "package": "github.com/example/local",
                "license": "GPL-3.0",
                "url": None,
            }])

    def test_classification_does_not_leak_addresses(self):
        self.assertEqual(classify("manual", [("127.0.0.1", 7890), ("::1", 7891),
            ("LOCALHOST", 8080), ("proxy.example", 3128), ("", 1234), ("other", 0)]),
            {"mode": "manual", "local": 3, "remote": 1})
        self.assertEqual(classify("auto", [("127.0.0.1", 7890)]),
            {"mode": "auto", "local": 0, "remote": 0})
        self.assertEqual(classify("none", ()), {"mode": "none", "local": 0, "remote": 0})
        self.assertEqual(classify("invalid", ())["mode"], "unavailable")

    def test_policy_notice_never_implies_enforcement(self):
        manual = classify("manual", [("localhost", 7890)])
        self.assertIn("Proxy Only не применяется", policy_notice("Connected", manual))
        self.assertIn("Статус VPN недоступен", policy_notice(None, manual))
        self.assertIn("Статус VPN недоступен", policy_notice("unavailable", manual))
        self.assertIn("без настроенных адресов", policy_notice("Connected", classify("manual", ())))
        self.assertIn("Настройки прокси недоступны", policy_notice("Connected", classify(None, ())))
        self.assertIn("Proxy Only не применяется", policy_notice("Idle", manual))
        self.assertIn("Proxy Only не применяется", policy_notice("Connected", classify("auto", ())))
    def test_source_package_license_helpers_resolve_from_os_repo_after_chdir(self):
        script = (ROOT / "scripts/ci/build-usernet-source-package.sh").read_text()
        self.assertIn('repo_root="$(realpath "$(dirname "$0")/../..")"', script)
        self.assertIn('python3 "$repo_root/scripts/ci/flutter-license-report.py"', script)
        self.assertIn('python3 "$repo_root/scripts/ci/audit-usernet-licenses.py"', script)
        self.assertNotIn('python3 "$(dirname "$0")/flutter-license-report.py"', script)
        self.assertNotIn('python3 "$(dirname "$0")/audit-usernet-licenses.py"', script)
        for relative in (
            "scripts/ci/build-usernet-source-package.sh",
            "scripts/ci/audit-usernet-licenses.py",
            "scripts/ci/flutter-license-report.py",
            "config/upstream/usernet.json",
        ):
            self.assertIn('cp "$repo_root/' + relative + '"', script)
        self.assertNotIn('cp "$(dirname "$0")/', script)

    def test_source_package_copyright_globs_are_relative_to_package_root(self):
        script = (ROOT / "scripts/ci/build-usernet-source-package.sh").read_text()
        self.assertIn("Files: opt/UserNet/*", script)
        self.assertNotIn("Files: /opt/UserNet/*", script)
        self.assertIn("grep -nE '^Files: /'", script)
        self.assertIn("Debian copyright contains an invalid absolute Files pattern", script)


    def test_gpl2_only_go_dependency_is_blocked_against_gpl3_only(self):
        manifest = json.loads((ROOT / "config/upstream/usernet-go-license-compatibility.json").read_text())
        removed = manifest["removed_dependency"]
        replacement = manifest["replacement"]
        patched = manifest["patched_upstream"]
        rows = [
            {"package": removed["module"], "license": "GPL-2.0-only", "url": "https://example.invalid/go-lzo"},
            {"package": replacement["module"], "license": replacement["license"], "url": "https://example.invalid/lzo"},
            {"package": patched["module"] + "/transport/openvpn", "license": "GPL-3.0-only", "url": "https://example.invalid/mihomo"},
        ]
        blockers = license_audit.go_license_compatibility_blockers(rows, manifest)
        self.assertEqual(len(blockers), 1)
        self.assertEqual(blockers[0]["compatibility"], "blocked")
        self.assertEqual(blockers[0]["normalized_license"], "GPL-2.0-only")
        self.assertEqual(blockers[0]["project_license"], "GPL-3.0-only")

    def test_gpl2_or_later_is_not_misclassified_as_gpl2_only(self):
        manifest = json.loads((ROOT / "config/upstream/usernet-go-license-compatibility.json").read_text())
        replacement = manifest["replacement"]
        patched = manifest["patched_upstream"]
        rows = [
            {"package": "github.com/example/gpl2-or-later", "license": "GPL-2.0-or-later", "url": "https://example.invalid/LICENSE"},
            {"package": replacement["module"], "license": replacement["license"], "url": "https://example.invalid/lzo"},
            {"package": patched["module"] + "/transport/openvpn", "license": "GPL-3.0-only", "url": "https://example.invalid/mihomo"},
        ]
        blockers = license_audit.go_license_compatibility_blockers(rows, manifest)
        self.assertEqual(blockers, [])

    def test_wrong_lzo_replacement_license_fails_closed(self):
        manifest = json.loads((ROOT / "config/upstream/usernet-go-license-compatibility.json").read_text())
        replacement = manifest["replacement"]
        patched = manifest["patched_upstream"]
        rows = [
            {"package": replacement["module"], "license": "MIT", "url": "https://example.invalid/lzo"},
            {"package": patched["module"] + "/transport/openvpn", "license": "GPL-3.0-only", "url": "https://example.invalid/mihomo"},
        ]
        with self.assertRaises(SystemExit):
            license_audit.go_license_compatibility_blockers(rows, manifest)

    def test_usernet_manifest_remains_pending_manual_review_after_lzo_replacement(self):
        manifest = json.loads((ROOT / "config/upstream/usernet.json").read_text())
        self.assertEqual(manifest["source"]["build_mapping_status"], "verified")
        self.assertEqual(manifest["licensing"]["license_review_status"], "pending-manual-license-review")
        self.assertEqual(manifest["licensing"]["redistribution_status"], "not-approved-manual-license-review")
        self.assertEqual(manifest["source_build"]["status"], "permissive-lzo-replacement-pending-ci")
        patch, = manifest["source_build"]["dependency_patches"]
        self.assertEqual(patch["replacement_module"], "github.com/go-compressions/lzo")
        self.assertEqual(patch["replacement_version"], "v0.4.1")
        self.assertEqual(patch["replacement_license"], "BSD-3-Clause")
        self.assertEqual(manifest["license"], "GPL-3.0-only")

    def test_lzo_replacement_patch_is_pinned_and_bounded(self):
        manifest = json.loads((ROOT / "config/upstream/usernet-go-license-compatibility.json").read_text())
        record = manifest["patched_upstream"]
        replacement = manifest["replacement"]
        patch_path = ROOT / record["patch_file"]
        self.assertTrue(patch_path.is_file())
        self.assertEqual(hashlib.sha256(patch_path.read_bytes()).hexdigest(), record["patch_sha256"])
        patch = patch_path.read_text()
        self.assertIn("github.com/go-compressions/lzo", patch)
        self.assertIn("maxOpenVPNDecompressedPacketSize", patch)
        self.assertIn("TestLzo1xDecompressSafeBoundsExpansion", patch)
        self.assertEqual(replacement["license"], "BSD-3-Clause")
        self.assertEqual(replacement["source_commit"], "7078fdbdeade92b3e620d793e9f4a999ac9bbccf")

    def test_mihomo_lzo_preparation_script_is_single_and_shell_valid(self):
        script = ROOT / "scripts/ci/prepare-usernet-mihomo-lzo.sh"
        source = script.read_text(encoding="utf-8")
        subprocess.run(["bash", "-n", str(script)], check=True)
        self.assertEqual(source.count('go test -tags purego ./...'), 1)
        self.assertEqual(source.count('patch --dry-run -d "$destination" -p1'), 1)
        self.assertNotIn("\\t' read -r module", source)
        self.assertTrue(source.rstrip().endswith(
            'echo "Prepared pinned Mihomo $version with BSD-3-Clause LZO decoder; GPL-2.0-only go-lzo removed."'
        ))

    def test_build_script_records_actual_flclashcore_linked_modules(self):
        script = (ROOT / "scripts/ci/build-usernet-source-package.sh").read_text()
        self.assertIn('go version -m "$core_binary"', script)
        self.assertIn('go_lzo_module="github.com/rasky/go-lzo"', script)
        self.assertIn('go_lzo_replacement_module="github.com/go-compressions/lzo"', script)
        self.assertIn('go_lzo_replacement_version="v0.4.1"', script)
        self.assertIn('if grep -Fq "$go_lzo_module" "$out_dir/FlClashCore-buildinfo.txt"', script)
        self.assertIn('awk -v module="$go_lzo_replacement_module" -v version="$go_lzo_replacement_version"', script)
        self.assertIn('"redistribution_status": "not-approved-manual-license-review"', script)
        self.assertNotIn('go_lzo_version="v0.0.0-20200203143853-96a758eda86e"', script)

    def test_usernet_source_package_checksums_cover_lzo_patch_and_license_evidence(self):
        script = (ROOT / "scripts/ci/build-usernet-source-package.sh").read_text()
        self.assertIn("0002-mihomo-permissive-lzo-decoder.patch", script)
        self.assertIn("mihomo-source-manifest.json", script)
        self.assertIn("mihomo-LICENSE", script)
        self.assertIn("mihomo-go.mod", script)
        self.assertIn("mihomo-go.sum", script)


    def test_usernet_source_package_workflow_is_path_scoped_to_candidate_prs(self):
        workflow = (ROOT / ".github/workflows/usernet-source-package.yml").read_text()
        self.assertIn("pull_request:", workflow)
        self.assertIn('"integration/aurora-professional-candidate"', workflow)
        self.assertIn('"patches/usernet/**"', workflow)
        self.assertIn("workflow_dispatch", workflow)
        prepare = workflow.index("name: Prepare pinned Mihomo with permissive LZO decoder")
        build = workflow.index("name: Build, package, and audit the source-built DEB")
        self.assertLess(prepare, build)
        self.assertIn("bash scripts/ci/prepare-usernet-mihomo-lzo.sh", workflow)

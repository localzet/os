from __future__ import annotations

import ast
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
CONFIG_PATH = ROOT / "config/upstream/onlyoffice-flathub.json"
WORKFLOW = (ROOT / ".github/workflows/onlyoffice-flathub-acceptance.yml").read_text(encoding="utf-8")
SMOKE = ROOT / "scripts/ci/onlyoffice-flathub-smoke.sh"
AUDIT = ROOT / "scripts/ci/audit-onlyoffice-flathub.py"


class OnlyOfficeFlathubTests(unittest.TestCase):
    def setUp(self):
        self.config = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))

    def test_app_center_keeps_explicit_official_user_install(self):
        sys.path.insert(0, str(ROOT / "src"))
        from localzet import app_catalog

        app = app_catalog.APPS["office"]
        self.assertEqual(app.flatpak_id, self.config["app_id"])
        self.assertEqual(app.license, self.config["manifest"]["app_license"])
        self.assertIn("host filesystem", app.note)
        self.assertIn("network", app.note)
        self.assertIn("display, audio and GPU access", app.note)
        self.assertEqual(
            app.permissions,
            ("host filesystem", "network", "X11/Wayland display", "PulseAudio audio", "GPU/DRI", "IPC"),
        )
        self.assertEqual(
            app_catalog.install_command("office"),
            (
                "/usr/bin/flatpak",
                "install",
                "--user",
                "--from",
                "https://dl.flathub.org/repo/appstream/org.onlyoffice.desktopeditors.flatpakref",
            ),
        )

    def test_manifest_pin_and_distribution_boundary_are_explicit(self):
        pin = self.config["manifest"]
        self.assertEqual(pin["app_license"], "AGPL-3.0-only")
        self.assertEqual(pin["runtime"], "org.freedesktop.Platform")
        self.assertEqual(pin["runtime_version"], "25.08")
        self.assertEqual(pin["upstream_payload"]["version"], "10.0.0")
        self.assertEqual(len(pin["upstream_payload"]["sha256"]), 64)
        self.assertFalse(self.config["distribution"]["localzet_bundles_payload"])
        self.assertIn("explicit user action", self.config["distribution"]["installation"])
        permissions = self.config["upstream_permissions"]
        self.assertEqual(set(permissions["shared"]), {"network", "ipc"})
        self.assertEqual(set(permissions["sockets"]), {"x11", "wayland", "pulseaudio"})
        self.assertEqual(set(permissions["devices"]), {"dri"})
        self.assertIn("host", permissions["filesystems"])
        self.assertFalse(self.config["review"]["localzet_permission_overrides"])
        tool = json.loads((ROOT / "config/test-tools/python-pptx.json").read_text(encoding="utf-8"))
        self.assertEqual(tool["license"], "MIT")
        self.assertEqual(tool["tag"], "v1.0.2")
        self.assertEqual(len(tool["commit"]), 40)

    def test_pinned_manifest_audit_accepts_exact_permissions_and_rejects_drift(self):
        pin = self.config["manifest"]
        permissions = self.config["upstream_permissions"]
        finish_args = []
        for key in ("shared", "sockets", "devices", "filesystems", "talk_names", "environment"):
            option = {
                "shared": "--share=",
                "sockets": "--socket=",
                "devices": "--device=",
                "filesystems": "--filesystem=",
                "talk_names": "--talk-name=",
                "environment": "--env=",
            }[key]
            finish_args.extend(option + value for value in permissions[key])
        manifest = {
            "app-id": self.config["app_id"],
            "command": pin["command"],
            "runtime": pin["runtime"],
            "runtime-version": pin["runtime_version"],
            "base": pin["base"],
            "base-version": pin["base_version"],
            "finish-args": finish_args,
            "modules": [{
                "name": "desktopeditors",
                "sources": [
                    {
                        "type": "archive",
                        "only-arches": ["x86_64"],
                        "url": pin["upstream_payload"]["url"],
                        "sha256": pin["upstream_payload"]["sha256"],
                    },
                    {"type": "archive", "only-arches": ["aarch64"],
                     "url": "https://download.onlyoffice.com/arm64.tar.xz", "sha256": "a" * 64},
                ],
            }],
        }
        metainfo = (
            "<component><id>org.onlyoffice.desktopeditors</id>"
            "<project_license>AGPL-3.0-only</project_license></component>"
        )
        with tempfile.TemporaryDirectory() as directory:
            directory = Path(directory)
            manifest_path = directory / "manifest.json"
            meta_path = directory / "metainfo.xml"
            manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
            meta_path.write_text(metainfo, encoding="utf-8")
            command = [sys.executable, str(AUDIT), str(CONFIG_PATH), str(manifest_path), str(meta_path)]
            subprocess.run(command, cwd=ROOT, check=True, capture_output=True, text=True)
            manifest["finish-args"].append("--filesystem=/")
            manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
            result = subprocess.run(command, cwd=ROOT, capture_output=True, text=True)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("permission set changed", result.stderr)

    def test_workflow_requires_signed_remote_and_offline_document_test(self):
        for required in (
            "https://dl.flathub.org/repo/flathub.flatpakrepo",
            "gpg-verify=true",
            "flatpak remote-info --user --show-commit",
            "flatpak install --user --noninteractive --assumeyes flathub",
            "remote-commit-after",
            "test \"$installed_commit\" = \"$remote_commit_after\"",
            "flatpak info --user --show-permissions",
            "sudo unshare --net",
            "onlyoffice-flathub-offline-evidence",
            "office_ocr.py",
            "scanny/python-pptx",
            "refs/tags/$pptx_tag:refs/tags/$pptx_tag",
            "PYTHONPATH=$RUNNER_TEMP/python-pptx/src",
        ):
            self.assertIn(required, WORKFLOW)
        for forbidden in ("--no-gpg-verify", "--no-sandbox", "flatpak override"):
            self.assertNotIn(forbidden, WORKFLOW)
        subprocess.run(["bash", "-n", str(SMOKE)], check=True)

    def test_smoke_waits_for_real_document_content_before_capture(self):
        source = SMOKE.read_text(encoding="utf-8")
        self.assertIn("wait_for_rendered_document", source)
        self.assertIn("wait_for_app_exit", source)
        self.assertIn("flatpak ps --columns=application", source)
        self.assertIn('flatpak kill "$app_id"', source)
        self.assertNotIn("flatpak ps --user", source)
        self.assertNotIn("flatpak kill --user", source)
        self.assertIn("for attempt in $(seq 1 120)", source)
        self.assertIn('if ocr_has_marker "$pending_ocr" "$marker"; then', source)
        self.assertIn("FAIL: rendered text not found after 120 seconds", source)
        self.assertLess(
            source.index('wait_for_rendered_document "$window" "$marker" "$stem"'),
            source.index("metrics = module.visual_metrics(Path(sys.argv[2]))"),
        )

    def test_smoke_opens_four_formats_and_reopens_saved_docx(self):
        source = SMOKE.read_text(encoding="utf-8")
        self.assertIn("wait_for_app_exit", source)
        self.assertIn("FAIL: ONLYOFFICE remained alive", source)
        for marker in (
            "Localzet-offline-review.docx",
            "Localzet-offline-review.xlsx",
            "Localzet-offline-review.pptx",
            "Localzet-offline-review.pdf",
            "LOCALZET OFFICE ROUNDTRIP",
            'archive.read("word/document.xml")',
            'normalize "$out/$file-ocr.txt" "$roundtrip"',
            "flatpak info --user --show-permissions",
            "filesystems",
            "network",
        ):
            self.assertIn(marker, source)
        for forbidden in ("--no-sandbox", "--disable-sandbox", "flatpak override"):
            self.assertNotIn(forbidden, source)

    def test_smoke_checks_edit_save_reopen_for_xlsx_and_pptx_and_pdf_print(self):
        source = SMOKE.read_text(encoding="utf-8")
        for required in (
            "wait_for_archive_marker",
            'ocr_has_marker "$1" "$2"',
            "LOCALZET XLSX ROUNDTRIP",
            "LOCALZET PPTX ROUNDTRIP",
            "office-roundtrip-check.py",
            "pdf-print-dialog.png",
            "ctrl+p",
            "print range|all pages",
            "physical print output remains untested",
            "DOCX/XLSX/PPTX edit-save-reopen verified",
            "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            "application/vnd.openxmlformats-officedocument.presentationml.presentation",
        ):
            self.assertIn(required, source)

    def test_fixtures_include_cyrillic_and_distinct_render_markers(self):
        docx = (ROOT / "scripts/ci/office-flatpak-docx-fixture.py").read_text(encoding="utf-8")
        formats = (ROOT / "scripts/ci/office-formats-fixture.py").read_text(encoding="utf-8")
        for marker in ("LOCALZET DOCX RENDER", "Привет, мир"):
            self.assertIn(marker, docx)
        for marker in ("LOCALZET XLSX RENDER", "LOCALZET PPTX RENDER", "LOCALZET PDF RENDER", "Привет, мир"):
            self.assertIn(marker, formats)
        ast.parse(docx)
        ast.parse(formats)


if __name__ == "__main__":
    unittest.main()

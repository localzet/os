import hashlib
import importlib.util
from pathlib import Path
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts/ci/check-redistribution-eligibility.py"
SPEC = importlib.util.spec_from_file_location("redistribution_gate", SCRIPT)
gate = importlib.util.module_from_spec(SPEC)
assert SPEC.loader is not None
SPEC.loader.exec_module(gate)


class RedistributionGateTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name) / "root"
        self.root.mkdir()
        self.inventory = {"packages": [], "copyright_review_required": []}
        self.office = {
            "source": {"mapping_status": "verified"},
            "licensing": {"redistribution_status": "verified"},
            "updates": {"status": "verified"},
        }
        self.usernet = {
            "source": {"build_mapping_status": "verified"},
            "licensing": {"license_review_status": "verified", "redistribution_status": "verified"},
        }
        self.netbird = {
            "assets": {
                "netbird": {"name": "netbird_0.83.1_linux_amd64.deb", "size": 4,
                            "sha256": hashlib.sha256(b"cli!").hexdigest()},
                "netbird-ui": {"name": "netbird-ui_0.83.1_linux_amd64.deb", "size": 3,
                               "sha256": hashlib.sha256(b"ui!").hexdigest()},
            },
            "source": {"mapping_status": "verified"},
            "licensing": {"license_review_status": "verified", "redistribution_status": "verified"},
            "updates": {"status": "verified"},
        }
        self.telegram = Path(self.temp.name) / "telegram"
        self.telegram.mkdir()
        (self.telegram / "app-info.txt").write_text(
            "ID: org.telegram.desktop\n"
            "Ref: app/org.telegram.desktop/x86_64/stable\n"
            "License: GPL-3.0\n"
            "Origin: flathub\n"
            "Commit: " + "a" * 64 + "\n",
            encoding="utf-8",
        )
        (self.telegram / "refs.tsv").write_text(
            "app/org.telegram.desktop/x86_64/stable\t" + "a" * 64 + "\tflathub\n",
            encoding="utf-8",
        )
        installed_review = self.root / "usr/share/localzet/telegram-review"
        installed_review.mkdir(parents=True)
        (installed_review / "app-commit").write_text("a" * 64 + "\n", encoding="utf-8")
        (installed_review / "refs.tsv").write_text(
            (self.telegram / "refs.tsv").read_text(encoding="utf-8"), encoding="utf-8"
        )
        desktop = self.root / "var/lib/flatpak/exports/share/applications/org.telegram.desktop.desktop"
        desktop.parent.mkdir(parents=True)
        desktop.write_text("[Desktop Entry]\nName=Telegram\n", encoding="utf-8")

    def evaluate(self):
        return gate.evaluate(self.root, self.inventory, self.office, self.usernet,
                             self.netbird, self.telegram)

    def test_verified_minimal_inventory_is_allowed(self):
        self.assertTrue(self.evaluate()["allowed"])

    def test_cached_netbird_debs_block_when_source_or_license_unverified(self):
        cache = self.root / "usr/share/localzet/network-preload/netbird"
        cache.mkdir(parents=True)
        (cache / "netbird_0.83.1_linux_amd64.deb").write_bytes(b"cli!")
        (cache / "netbird-ui_0.83.1_linux_amd64.deb").write_bytes(b"ui!")
        self.netbird["source"]["mapping_status"] = "unverified"
        result = self.evaluate()
        self.assertTrue(result["netbird_bundled"])
        self.assertFalse(result["allowed"])
        self.assertTrue(any("NetBird is installed or bundled" in item for item in result["blockers"]))

    def test_cached_netbird_requires_exact_complete_package_set(self):
        cache = self.root / "usr/share/localzet/network-preload/netbird"
        cache.mkdir(parents=True)
        (cache / "netbird_0.83.1_linux_amd64.deb").write_bytes(b"cli!")
        self.assertFalse(self.evaluate()["allowed"])

    def test_cached_netbird_requires_exact_hashes(self):
        cache = self.root / "usr/share/localzet/network-preload/netbird"
        cache.mkdir(parents=True)
        (cache / "netbird_0.83.1_linux_amd64.deb").write_bytes(b"evil")
        (cache / "netbird-ui_0.83.1_linux_amd64.deb").write_bytes(b"ui!")
        self.assertFalse(self.evaluate()["allowed"])

    def test_cached_netbird_symlink_blocks(self):
        cache = self.root / "usr/share/localzet/network-preload/netbird"
        cache.mkdir(parents=True)
        target = self.root / "target.deb"
        target.write_bytes(b"cli!")
        (cache / "netbird_0.83.1_linux_amd64.deb").symlink_to(target)
        self.assertFalse(self.evaluate()["allowed"])

    def test_installed_usernet_blocks_until_mapping_and_license_review(self):
        self.inventory["packages"] = [{"binary": "usernet"}]
        self.usernet["licensing"]["license_review_status"] = "pending"
        self.assertFalse(self.evaluate()["allowed"])

    def test_installed_onlyoffice_blocks_until_source_and_updates_verified(self):
        office = self.root / "opt/onlyoffice/desktopeditors"
        office.mkdir(parents=True)
        self.office["source"]["mapping_status"] = "unverified"
        self.assertFalse(self.evaluate()["allowed"])

    def test_installed_package_inventory_detects_onlyoffice_without_payload_paths(self):
        self.inventory["packages"] = [{
            "binary": "onlyoffice-desktopeditors:amd64",
            "package": "onlyoffice-desktopeditors",
            "version": "10.0.0-169",
        }]
        result = self.evaluate()
        self.assertTrue(result["office_installed"])
        self.office["source"]["mapping_status"] = "unverified"
        self.assertFalse(self.evaluate()["allowed"])

    def test_installed_netbird_packages_block_without_corresponding_source_and_license_review(self):
        self.inventory["packages"] = [{
            "binary": "netbird:amd64", "package": "netbird", "version": "0.83.1",
        }]
        result = self.evaluate()
        self.assertTrue(result["netbird_installed"])
        self.assertTrue(result["netbird_present"])
        self.assertFalse(result["allowed"])
        self.assertTrue(any("NetBird is installed or bundled" in item for item in result["blockers"]))

    def test_missing_copyright_blocks(self):
        self.inventory["copyright_review_required"] = ["example-package"]
        self.assertFalse(self.evaluate()["allowed"])


    def test_missing_installed_telegram_app_blocks_even_with_valid_review_metadata(self):
        desktop = self.root / "var/lib/flatpak/exports/share/applications/org.telegram.desktop.desktop"
        desktop.unlink()
        self.assertFalse(self.evaluate()["allowed"])

    def test_installed_telegram_commit_must_match_reviewed_commit(self):
        commit = self.root / "usr/share/localzet/telegram-review/app-commit"
        commit.write_text("b" * 64 + "\n", encoding="utf-8")
        self.assertFalse(self.evaluate()["allowed"])

    def test_missing_telegram_identity_blocks(self):
        (self.telegram / "refs.tsv").write_text("", encoding="utf-8")
        self.assertFalse(self.evaluate()["allowed"])


if __name__ == "__main__":
    unittest.main()

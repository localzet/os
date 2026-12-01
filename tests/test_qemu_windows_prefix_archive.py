"""Guard the installed-image Wine prefix archive acceptance path."""
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
import unittest


SCRIPT = Path(__file__).resolve().parents[1] / "scripts/qemu-interactive-install-smoke.py"
SPEC = spec_from_file_location("qemu_interactive_install_smoke", SCRIPT)
if SPEC is None or SPEC.loader is None:
    raise RuntimeError("Cannot load installed-image QEMU smoke script")
SMOKE = module_from_spec(SPEC)
SPEC.loader.exec_module(SMOKE)


class InstalledWinePrefixArchiveSmokeTests(unittest.TestCase):
    def test_candidate_script_checks_backup_restore_hashes_and_no_overwrite(self):
        script = SMOKE.installed_script(windows_matrix=True, windows_prefix_archive=True)
        for marker in (
            'backup_prefix(data_home, "ci-smoke", archive)',
            'restore_prefix(data_home, archive, "ci-smoke-restored")',
            'digest(path) == entry["sha256"]',
            "Wine prefix backup overwrote an existing archive",
            "Wine prefix restore overwrote an existing profile",
            "LOCALZET_CANDIDATE_WINDOWS_PREFIX_ARCHIVE_READY",
        ):
            with self.subTest(marker=marker):
                self.assertIn(marker, script)

    def test_archive_gate_requires_the_x86_and_msi_matrix(self):
        with self.assertRaisesRegex(ValueError, "x86/MSI matrix"):
            SMOKE.installed_script(windows_prefix_archive=True)


if __name__ == "__main__":
    unittest.main()

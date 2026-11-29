from pathlib import Path
import unittest


ROOT = Path(__file__).resolve().parents[1]


class InstallerTestDependencyTests(unittest.TestCase):
    def test_gui_inspection_tools_require_a_disposable_candidate(self):
        script = (ROOT / "scripts/build-live-rootfs.sh").read_text(encoding="utf-8")
        installer_marker = 'if [[ "${LOCALZET_INSTALL_TEST:-0}" == 1 || "${LOCALZET_INSTALLER:-0}" == 1 ]]; then'
        installer_block = script.split(installer_marker, 1)[1].split("\nfi", 1)[0]
        self.assertNotIn("x11-utils", installer_block)
        self.assertNotIn("xdotool", installer_block)
        self.assertNotIn("imagemagick", installer_block)

        ci_marker = 'if [[ "${LOCALZET_CI_GUI_TEST:-0}" == 1 ]]; then'
        self.assertIn(ci_marker, script)
        ci_block = script.split(ci_marker, 1)[1].split("\nfi", 1)[0]
        for package in ("x11-utils", "xdotool", "imagemagick"):
            self.assertIn(package, ci_block)
        self.assertIn('"${LOCALZET_DISPOSABLE_VM:-0}" == 1', ci_block)
        self.assertIn('"${LOCALZET_INSTALLER:-0}" == 1', ci_block)
        self.assertIn('"${LOCALZET_INSTALL_TEST:-0}" == 1', ci_block)

    def test_installed_image_workflows_explicitly_request_test_tools(self):
        for name in ("aurora-complete-rc.yml", "interactive-install-candidate.yml"):
            workflow = (ROOT / ".github/workflows" / name).read_text(encoding="utf-8")
            build_line = next(line for line in workflow.splitlines() if "bash scripts/build-live-rootfs.sh" in line)
            self.assertIn("LOCALZET_CI_GUI_TEST=1", build_line)


if __name__ == "__main__":
    unittest.main()

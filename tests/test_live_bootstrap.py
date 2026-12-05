import os
from pathlib import Path
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "packaging/live/install-desktop-bootstrap.sh"


class LiveBootstrapTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name)
        self.seed = self.root / "seed"
        (self.seed / "snaps").mkdir(parents=True)
        (self.seed / "assertions").mkdir()
        (self.seed / "snaps/ubuntu-desktop-bootstrap_433.snap").write_bytes(b"snap")
        (self.seed / "assertions/ubuntu-desktop-bootstrap_433.assert").write_text(
            "signed assertion", encoding="utf-8"
        )
        (self.seed / "snaps/core22_1.snap").write_bytes(b"core")
        (self.seed / "assertions/core22_1.assert").write_text("signed core", encoding="utf-8")
        self.snap = self.root / "snap"
        self.log = self.root / "snap.log"
        self.marker = self.root / "installed-bootstrap"
        self.core_marker = self.root / "installed-core"
        self.snap.write_text(
            "#!/bin/bash\n"
            "set -eu\n"
            "printf '%s\\n' \"$*\" >> \"$SNAP_LOG\"\n"
            "if [[ $1 == list ]]; then\n"
            "  case $2 in ubuntu-desktop-bootstrap) [[ -e $SNAP_MARKER ]];; core22) [[ -e $CORE_MARKER ]];; esac\n"
            "  exit\n"
            "fi\n"
            "if [[ $1 == install ]]; then\n"
            "  case $2 in --classic) touch \"$SNAP_MARKER\";; *) touch \"$CORE_MARKER\";; esac\n"
            "fi\n",
            encoding="utf-8",
        )
        self.snap.chmod(0o755)
        self.env = os.environ.copy()
        self.env.update(SNAP_LOG=str(self.log), SNAP_MARKER=str(self.marker), CORE_MARKER=str(self.core_marker))

    def tearDown(self):
        self.temporary.cleanup()

    def run_installer(self):
        return subprocess.run(
            ["bash", str(SCRIPT), str(self.seed), str(self.snap)],
            env=self.env, capture_output=True, text=True, check=False,
        )

    def test_installs_exact_seeded_asserted_snap_before_cloud_init(self):
        result = self.run_installer()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(self.log.read_text(encoding="utf-8").splitlines(), [
            "wait system seed.loaded",
            "list ubuntu-desktop-bootstrap",
            "list core22",
            f"ack {self.seed}/assertions/core22_1.assert",
            f"install {self.seed}/snaps/core22_1.snap",
            "list core22",
            f"ack {self.seed}/assertions/ubuntu-desktop-bootstrap_433.assert",
            f"install --classic {self.seed}/snaps/ubuntu-desktop-bootstrap_433.snap",
            "list ubuntu-desktop-bootstrap",
        ])

    def test_is_idempotent_when_bootstrap_is_already_installed(self):
        self.marker.touch()
        result = self.run_installer()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(self.log.read_text(encoding="utf-8").splitlines(), [
            "wait system seed.loaded",
            "list ubuntu-desktop-bootstrap",
        ])

    def test_refuses_symlinked_seed_payload(self):
        payload = self.seed / "snaps/ubuntu-desktop-bootstrap_433.snap"
        payload.unlink()
        payload.symlink_to(self.root / "outside.snap")
        result = self.run_installer()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("regular files", result.stderr)
        self.assertEqual(self.log.read_text(encoding="utf-8").splitlines(), [
            "wait system seed.loaded",
            "list ubuntu-desktop-bootstrap",
        ])

    def test_cloud_init_bootstrap_helper_uses_only_staged_payload(self):
        helper = SCRIPT.read_text(encoding="utf-8")
        self.assertIn('seed_dir="${1:-/var/lib/snapd/seed}"', helper)
        self.assertIn('"$snap_cmd" ack "$assertion_file"', helper)
        self.assertIn('"$snap_cmd" install "$core_file"', helper)
        self.assertIn('"$snap_cmd" install --classic "$snap_file"', helper)
        self.assertNotIn("snap install ubuntu-desktop-bootstrap", helper)

    def test_bootstrap_does_not_depend_on_live_systemd_unit_dropins(self):
        customizer = (ROOT / "packaging/live/customize-rootfs.sh").read_text(encoding="utf-8")
        self.assertIn('"$root/usr/lib/localzet/install-desktop-bootstrap.sh"', customizer)
        self.assertNotIn("localzet-desktop-bootstrap.service", customizer)
        self.assertFalse((ROOT / "packaging/live/localzet-desktop-bootstrap.service").exists())
        self.assertFalse((ROOT / "packaging/live/cloud-init.service.d/localzet-desktop-bootstrap.conf").exists())


if __name__ == "__main__":
    unittest.main()

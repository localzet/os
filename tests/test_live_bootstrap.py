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
        self.snap = self.root / "snap"
        self.log = self.root / "snap.log"
        self.marker = self.root / "installed"
        self.snap.write_text(
            "#!/bin/bash\n"
            "set -eu\n"
            "printf '%s\\n' \"$*\" >> \"$SNAP_LOG\"\n"
            "if [[ $1 == list ]]; then [[ -e $SNAP_MARKER ]]; exit; fi\n"
            "if [[ $1 == install ]]; then touch \"$SNAP_MARKER\"; fi\n",
            encoding="utf-8",
        )
        self.snap.chmod(0o755)
        self.env = os.environ.copy()
        self.env.update(SNAP_LOG=str(self.log), SNAP_MARKER=str(self.marker))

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

    def test_unit_only_runs_in_casper_and_precedes_cloud_init(self):
        unit = (ROOT / "packaging/live/localzet-desktop-bootstrap.service").read_text(encoding="utf-8")
        self.assertIn("ConditionKernelCommandLine=boot=casper", unit)
        self.assertIn("Before=cloud-init.service", unit)
        drop_in = (
            ROOT / "packaging/live/cloud-init.service.d/localzet-desktop-bootstrap.conf"
        ).read_text(encoding="utf-8")
        self.assertIn("Requires=localzet-desktop-bootstrap.service", drop_in)
        self.assertIn("After=localzet-desktop-bootstrap.service", drop_in)
        self.assertNotIn("[Install]", unit)
        self.assertNotIn("WantedBy=multi-user.target", unit)


if __name__ == "__main__":
    unittest.main()

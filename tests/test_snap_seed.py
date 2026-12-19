import os
import sys
import tempfile
import unittest
from unittest.mock import patch
from pathlib import Path

import yaml


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import snap_seed


class SnapSeedTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name) / "rootfs"
        self.root.mkdir()
        self.snap = Path(self.temporary.name) / "ubuntu-desktop-bootstrap_123.snap"
        self.assertion = Path(self.temporary.name) / "ubuntu-desktop-bootstrap_123.assert"
        self.snap.write_bytes(b"asserted snap payload")
        self.assertion.write_text("asserted snap metadata\n", encoding="utf-8")

    def tearDown(self):
        self.temporary.cleanup()

    def test_adds_classic_snap_payload_assertion_and_manifest_entry(self):
        snap_seed.add_snap(
            self.root, self.snap, self.assertion, "ubuntu-desktop-bootstrap", "latest/stable", classic=True
        )

        seed = self.root / "var/lib/snapd/seed"
        document = yaml.safe_load((seed / "seed.yaml").read_text(encoding="utf-8"))
        self.assertEqual(document["snaps"], [{
            "name": "ubuntu-desktop-bootstrap",
            "channel": "latest/stable",
            "classic": True,
            "file": self.snap.name,
        }])
        self.assertEqual((seed / "snaps" / self.snap.name).read_bytes(), self.snap.read_bytes())
        self.assertEqual((seed / "assertions" / self.assertion.name).read_text(encoding="utf-8"),
                         self.assertion.read_text(encoding="utf-8"))

    def test_base_snap_is_not_marked_classic(self):
        core = Path(self.temporary.name) / "core22_1.snap"
        assertion = Path(self.temporary.name) / "core22_1.assert"
        core.write_bytes(b"core payload")
        assertion.write_text("core assertion\n", encoding="utf-8")
        snap_seed.add_snap(self.root, core, assertion, "core22")
        entries = yaml.safe_load((self.root / "var/lib/snapd/seed/seed.yaml").read_text())["snaps"]
        self.assertEqual(entries, [{"name": "core22", "channel": "stable", "file": core.name}])

    def test_preserves_existing_seed_entries(self):
        manifest = self.root / "var/lib/snapd/seed/seed.yaml"
        manifest.parent.mkdir(parents=True)
        manifest.write_text(
            "snaps:\n- name: core24\n  channel: stable\n  file: core24_1.snap\n",
            encoding="utf-8",
        )

        snap_seed.add_snap(self.root, self.snap, self.assertion, "ubuntu-desktop-bootstrap", classic=True)

        entries = yaml.safe_load(manifest.read_text(encoding="utf-8"))["snaps"]
        self.assertEqual([entry["name"] for entry in entries], ["core24", "ubuntu-desktop-bootstrap"])

    def test_refuses_duplicate_name_and_does_not_change_manifest(self):
        manifest = self.root / "var/lib/snapd/seed/seed.yaml"
        manifest.parent.mkdir(parents=True)
        manifest.write_text("snaps:\n- name: ubuntu-desktop-bootstrap\n", encoding="utf-8")

        with self.assertRaisesRegex(snap_seed.SeedError, "already present"):
            snap_seed.add_snap(
                self.root, self.snap, self.assertion, "ubuntu-desktop-bootstrap"
            )
        self.assertEqual(manifest.read_text(encoding="utf-8"), "snaps:\n- name: ubuntu-desktop-bootstrap\n")

    def test_preserves_upstream_seed_and_invokes_native_validator(self):
        snap_seed.add_snap(self.root, self.snap, self.assertion, "ubuntu-desktop-bootstrap", classic=True)
        seed = self.root / "var/lib/snapd/seed"
        before = {p.relative_to(seed): p.read_bytes() for p in seed.rglob("*") if p.is_file()}
        with patch.object(snap_seed.subprocess, "run") as run:
            payload = snap_seed.verify_existing_seed(self.root, "ubuntu-desktop-bootstrap")
            self.assertEqual(payload.name, self.snap.name)
            run.assert_called_once_with(["snap", "debug", "validate-seed", str(seed / "seed.yaml")],
                                        check=True, timeout=300)
        self.assertEqual(before, {p.relative_to(seed): p.read_bytes() for p in seed.rglob("*") if p.is_file()})

    def preview_cloud_marker(self, root=None):
        path = (self.root if root is None else root) / "etc/cloud/cloud-init.disabled"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.touch()
        return path

    def test_preview_removes_seeded_installer_but_preserves_unrelated_snap(self):
        self.preview_cloud_marker()
        snap_seed.add_snap(self.root, self.snap, self.assertion, "ubuntu-desktop-bootstrap", classic=True)
        core = Path(self.temporary.name) / "core22_1.snap"
        assertion = core.with_suffix(".assert")
        core.write_bytes(b"keep this system snap")
        assertion.write_bytes(b"keep this assertion")
        snap_seed.add_snap(self.root, core, assertion, "core22")
        seed = self.root / "var/lib/snapd/seed"
        with patch.object(snap_seed.subprocess, "run") as run:
            snap_seed.prepare_preview_seed(self.root)
        run.assert_called_once_with(["snap", "debug", "validate-seed", str(seed / "seed.yaml")],
                                    check=True, timeout=300)
        self.assertIsNone(snap_seed.existing_seed_payload(self.root, "ubuntu-desktop-bootstrap"))
        self.assertFalse((seed / "snaps" / self.snap.name).exists())
        self.assertEqual((seed / "snaps" / core.name).read_bytes(), core.read_bytes())
        self.assertEqual((seed / "assertions" / assertion.name).read_bytes(), assertion.read_bytes())

    def upstream_bootstrap_preseed(self, root=None):
        root = self.root if root is None else root
        self.preview_cloud_marker(root)
        source = self.snap.with_name("ubuntu-desktop-bootstrap_665.snap")
        assertion = source.with_suffix(".assert")
        source.write_bytes(self.snap.read_bytes())
        assertion.write_bytes(self.assertion.read_bytes())
        snap_seed.add_snap(root, source, assertion, "ubuntu-desktop-bootstrap", classic=True)
        seed = root / "var/lib/snapd/seed"
        installed = root / "var/lib/snapd/snaps" / source.name
        installed.parent.mkdir(parents=True, exist_ok=True)
        return seed / "snaps" / source.name, installed

    def test_preview_removes_exact_upstream_installed_seed_alias(self):
        for kind in ("absolute", "relative", "hardlink", "copy"):
            with self.subTest(kind=kind):
                root = self.root / kind
                payload, installed = self.upstream_bootstrap_preseed(root)
                if kind == "absolute":
                    installed.symlink_to("/var/lib/snapd/seed/snaps/ubuntu-desktop-bootstrap_665.snap")
                    self.assertTrue(installed.is_symlink())
                elif kind == "relative":
                    installed.symlink_to("../seed/snaps/ubuntu-desktop-bootstrap_665.snap")
                elif kind == "hardlink":
                    os.link(payload, installed)
                else:
                    installed.write_bytes(payload.read_bytes())
                unrelated = installed.with_name("core22_1.snap")
                unrelated.write_bytes(b"keep this installed snap")
                with patch.object(snap_seed.subprocess, "run") as run:
                    snap_seed.prepare_preview_seed(root)
                run.assert_called_once()
                self.assertFalse(installed.exists() or installed.is_symlink())
                self.assertFalse(payload.exists())
                self.assertEqual(unrelated.read_bytes(), b"keep this installed snap")

    def test_preview_refuses_unrelated_installed_blob_or_symlink(self):
        payload, installed = self.upstream_bootstrap_preseed()
        manifest = payload.parent.parent / "seed.yaml"
        manifest_before = manifest.read_bytes()
        outside = Path(self.temporary.name) / "outside.snap"
        outside.write_bytes(b"unrelated data")
        for kind in ("file", "symlink", "directory"):
            with self.subTest(kind=kind):
                if kind == "file":
                    installed.write_bytes(b"x" * payload.stat().st_size)
                elif kind == "symlink":
                    installed.symlink_to(outside)
                else:
                    installed.mkdir()
                with patch.object(snap_seed.subprocess, "run") as run:
                    with self.assertRaisesRegex(snap_seed.SeedError, "Installed installer snap|Unexpected installed"):
                        snap_seed.prepare_preview_seed(self.root)
                    run.assert_not_called()
                self.assertEqual(manifest.read_bytes(), manifest_before)
                self.assertTrue(payload.is_file())
                self.assertEqual(outside.read_bytes(), b"unrelated data")
                if kind == "directory":
                    installed.rmdir()
                else:
                    installed.unlink()

    def test_preview_does_not_follow_symlinked_installed_blob_directory(self):
        payload, installed = self.upstream_bootstrap_preseed()
        installed.parent.rmdir()
        outside = Path(self.temporary.name) / "external"
        outside.mkdir()
        (outside / installed.name).write_bytes(payload.read_bytes())
        installed.parent.symlink_to(outside, target_is_directory=True)
        with self.assertRaisesRegex(snap_seed.SeedError, "Unsafe preview snap directory"):
            snap_seed.prepare_preview_seed(self.root)
        self.assertTrue(payload.exists())
        self.assertEqual((outside / installed.name).read_bytes(), self.snap.read_bytes())

    def _upstream_mount_skeleton(self, root):
        payload, installed = self.upstream_bootstrap_preseed(root)
        mount = root / "snap/ubuntu-desktop-bootstrap"
        revision = mount / "665"
        revision.mkdir(parents=True)
        (mount / "current").symlink_to("665")
        return payload, installed, mount, revision

    def test_preview_removes_exact_preseeded_mount_skeleton_and_snap_launchers(self):
        payload, installed, mount, revision = self._upstream_mount_skeleton(self.root)
        os.link(payload, installed)
        bin_dir = mount.parent / "bin"
        bin_dir.mkdir()
        known_wrappers = ("ubuntu-desktop-bootstrap", "ubuntu-desktop-bootstrap.subiquity-loadkeys")
        for entry in (*known_wrappers, "firefox"):
            (bin_dir / entry).symlink_to("/usr/bin/snap")
        bare_kept = mount.parent / "firefox/current"
        bare_kept.parent.mkdir()
        bare_kept.symlink_to("100")
        desktop = self.root / "var/lib/snapd/desktop/applications/ubuntu-desktop-bootstrap_ubuntu-desktop-bootstrap.desktop"
        desktop.parent.mkdir(parents=True)
        desktop.write_text(
            "[Desktop Entry]\nX-SnapInstanceName=ubuntu-desktop-bootstrap\n"
            "X-SnapAppName=ubuntu-desktop-bootstrap\nExec=/snap/bin/ubuntu-desktop-bootstrap %U\n"
        )
        other_desktop = desktop.with_name("firefox_firefox.desktop")
        other_desktop.write_text("unrelated launcher")
        with patch.object(snap_seed.subprocess, "run") as run:
            snap_seed.prepare_preview_seed(self.root)
        run.assert_called_once()
        self.assertFalse(mount.exists() or mount.is_symlink())
        self.assertFalse(installed.exists())
        self.assertFalse(payload.exists())
        self.assertFalse(desktop.exists())
        self.assertEqual(other_desktop.read_text(), "unrelated launcher")
        self.assertEqual(os.readlink(bare_kept), "100")
        self.assertEqual(os.readlink(bin_dir / "firefox"), "/usr/bin/snap")
        for entry in known_wrappers:
            self.assertFalse((bin_dir / entry).is_symlink())

    def test_preview_refuses_nonempty_wrong_revision_or_symlinked_mount(self):
        outside = Path(self.temporary.name) / "external"
        outside.mkdir()
        (outside / "sentinel").write_bytes(b"untouched")
        for kind in ("nonempty", "wrong-current", "other-revision", "symlinked-revision", "symlinked-snap"):
            with self.subTest(kind=kind):
                root = self.root / kind
                payload, _installed, mount, revision = self._upstream_mount_skeleton(root)
                match = "mount skeleton"
                if kind == "nonempty":
                    (revision / "sentinel").write_bytes(b"keep me")
                    match = "Nonempty installer mount skeleton"
                elif kind == "wrong-current":
                    (mount / "current").unlink()
                    (mount / "current").symlink_to("666")
                elif kind == "other-revision":
                    (mount / "666").mkdir()
                elif kind == "symlinked-revision":
                    revision.rmdir()
                    revision.symlink_to(outside, target_is_directory=True)
                    match = "Unsafe Live preview directory.*symlink"
                else:
                    revision.rmdir()
                    (mount / "current").unlink()
                    mount.rmdir()
                    mount.symlink_to(outside, target_is_directory=True)
                    match = "Unsafe Live preview directory.*symlink"
                with patch.object(snap_seed.subprocess, "run") as run:
                    with self.assertRaisesRegex(snap_seed.SeedError, match):
                        snap_seed.prepare_preview_seed(root)
                    run.assert_not_called()
                self.assertTrue(payload.is_file())
                self.assertEqual((outside / "sentinel").read_bytes(), b"untouched")
                if kind == "nonempty":
                    self.assertEqual((revision / "sentinel").read_bytes(), b"keep me")

    def test_preview_refuses_bind_mount_evidence_even_when_revision_is_empty(self):
        payload, _installed, mount, revision = self._upstream_mount_skeleton(self.root)
        mount_id = snap_seed._preview_mount_id

        def pretend_bind_mount(fd):
            identity = mount_id(fd)
            if os.readlink(f"/proc/self/fd/{fd}") == str(revision):
                return identity + 1
            return identity

        with patch.object(snap_seed, "_preview_mount_id", side_effect=pretend_bind_mount):
            with self.assertRaisesRegex(snap_seed.SeedError, "Mounted Live preview directory"):
                snap_seed.prepare_preview_seed(self.root)
        self.assertTrue(revision.is_dir())
        self.assertEqual(os.readlink(mount / "current"), "665")
        self.assertTrue(payload.is_file())

    def test_preview_never_unlinks_unrecognized_app_or_desktop_launcher(self):
        payload, _installed = self.upstream_bootstrap_preseed()
        wrapper = self.root / "snap/bin/ubuntu-desktop-bootstrap"
        wrapper.parent.mkdir(parents=True)
        desktop = self.root / "var/lib/snapd/desktop/applications/ubuntu-desktop-bootstrap_ubuntu-desktop-bootstrap.desktop"
        desktop.parent.mkdir(parents=True)
        outside = Path(self.temporary.name) / "outside-launcher"
        outside.write_text("keep this")
        wrapper.symlink_to(outside)
        with self.assertRaisesRegex(snap_seed.SeedError, "Unexpected installer app wrapper"):
            snap_seed.prepare_preview_seed(self.root)
        self.assertEqual(os.readlink(wrapper), str(outside))
        wrapper.unlink()
        desktop.write_text(
            "[Desktop Entry]\nX-SnapInstanceName=ubuntu-desktop-bootstrap\nExec=/usr/bin/false\n"
        )
        with self.assertRaisesRegex(snap_seed.SeedError, "Unrecognized installer desktop launcher"):
            snap_seed.prepare_preview_seed(self.root)
        self.assertIn("Exec=/usr/bin/false", desktop.read_text())
        self.assertEqual(outside.read_text(), "keep this")
        self.assertTrue(payload.is_file())

    def test_preview_verifier_rejects_unmanifested_installer_subcommands(self):
        self.preview_cloud_marker()
        wrapper = self.root / "snap/bin/ubuntu-desktop-bootstrap.probert"
        wrapper.parent.mkdir(parents=True)
        wrapper.symlink_to("/usr/bin/snap")
        with self.assertRaisesRegex(snap_seed.SeedError, "Installer launcher forbidden"):
            snap_seed.verify_preview_has_no_installer(self.root)
        self.assertTrue(wrapper.is_symlink())

    def test_preview_never_removes_an_unlisted_installer_revision(self):
        payload, installed = self.upstream_bootstrap_preseed()
        unknown = installed.with_name("ubuntu-desktop-bootstrap_666.snap")
        unknown.write_bytes(b"unknown revision")
        with patch.object(snap_seed.subprocess, "run"):
            with self.assertRaisesRegex(snap_seed.SeedError, "payload forbidden"):
                snap_seed.prepare_preview_seed(self.root)
        self.assertEqual(unknown.read_bytes(), b"unknown revision")

    def test_preview_rejects_orphan_and_installed_snap_payloads(self):
        self.preview_cloud_marker()
        for directory in ("var/lib/snapd/seed/snaps", "var/lib/snapd/snaps"):
            with self.subTest(directory=directory):
                orphan = self.root / directory / self.snap.name
                orphan.parent.mkdir(parents=True, exist_ok=True)
                orphan.write_bytes(b"unexpected installer")
                with self.assertRaisesRegex(snap_seed.SeedError, "payload forbidden"):
                    snap_seed.verify_preview_has_no_installer(self.root)
                orphan.unlink()

    def test_preview_requires_cloud_init_disabled_and_rejects_privilege_residue(self):
        with self.assertRaisesRegex(snap_seed.SeedError, "disable cloud-init"):
            snap_seed.verify_preview_has_no_installer(self.root)
        self.preview_cloud_marker()
        sudoers = self.root / "etc/sudoers.d/localzet-installer"
        sudoers.parent.mkdir()
        sudoers.symlink_to(sudoers.parent / "missing")
        with self.assertRaisesRegex(snap_seed.SeedError, "artifact forbidden"):
            snap_seed.verify_preview_has_no_installer(self.root)

    def test_existing_seed_absence_and_missing_live_installer_fail_closed(self):
        self.assertIsNone(snap_seed.existing_seed_payload(self.root, "ubuntu-desktop-bootstrap"))
        with patch.object(snap_seed.subprocess, "run") as run:
            with self.assertRaisesRegex(snap_seed.SeedError, "lacks"):
                snap_seed.verify_existing_seed(self.root, "ubuntu-desktop-bootstrap")
            run.assert_not_called()

    def test_existing_seed_rejects_duplicate_unasserted_devmode_and_unsafe_payload(self):
        snap_seed.add_snap(self.root, self.snap, self.assertion, "ubuntu-desktop-bootstrap", classic=True)
        manifest = self.root / "var/lib/snapd/seed/seed.yaml"
        entry = yaml.safe_load(manifest.read_text())["snaps"][0]
        for entries in ([entry, entry], [entry | {"unasserted": True}],
                        [entry | {"devmode": True}], [entry | {"file": "../escape.snap"}]):
            with self.subTest(entries=entries):
                manifest.write_text(yaml.safe_dump({"snaps": entries}))
                with patch.object(snap_seed.subprocess, "run") as run:
                    with self.assertRaises(snap_seed.SeedError):
                        snap_seed.verify_existing_seed(self.root, "ubuntu-desktop-bootstrap")
                    run.assert_not_called()

    def test_native_validation_error_is_not_swallowed(self):
        snap_seed.add_snap(self.root, self.snap, self.assertion, "ubuntu-desktop-bootstrap", classic=True)
        with patch.object(snap_seed.subprocess, "run", side_effect=snap_seed.subprocess.CalledProcessError(1, ["snap"])):
            with self.assertRaises(snap_seed.subprocess.CalledProcessError):
                snap_seed.verify_existing_seed(self.root, "ubuntu-desktop-bootstrap")

    def test_rejects_mismatched_download_pair_before_writing(self):
        other_assertion = Path(self.temporary.name) / "ubuntu-desktop-bootstrap_124.assert"
        other_assertion.write_text("different revision\n", encoding="utf-8")

        with self.assertRaisesRegex(snap_seed.SeedError, "matching name and revision"):
            snap_seed.add_snap(self.root, self.snap, other_assertion, "ubuntu-desktop-bootstrap")
        self.assertFalse((self.root / "var/lib/snapd/seed/seed.yaml").exists())

    def test_rejects_symlinked_seed_manifest(self):
        seed = self.root / "var/lib/snapd/seed"
        seed.mkdir(parents=True)
        target = Path(self.temporary.name) / "external.yaml"
        target.write_text("snaps: []\n", encoding="utf-8")
        (seed / "seed.yaml").symlink_to(target)

        with self.assertRaisesRegex(snap_seed.SeedError, "Unsafe snap seed manifest"):
            snap_seed.add_snap(self.root, self.snap, self.assertion, "ubuntu-desktop-bootstrap")


if __name__ == "__main__":
    unittest.main()

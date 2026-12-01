import hashlib
import io
import json
import os
from pathlib import Path
import tarfile
import tempfile
import unittest

from localzet.windows_prefix_archive import backup_prefix, restore_prefix, prefix_exists, _validate_manifest


class PrefixArchiveTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.data = self.root / "data"
        self.data.mkdir(mode=0o700)
        self.prefix = self.data / "localzet/windows/prefixes/game"
        self.prefix.mkdir(mode=0o700, parents=True)
        (self.prefix / "system.reg").write_text("system registry\n")
        (self.prefix / "user.reg").write_text("user registry\n")
        drive = self.prefix / "drive_c/Program Files/Example"
        drive.mkdir(mode=0o700, parents=True)
        (drive / "game.exe").write_bytes(b"fixture executable")
        dos = self.prefix / "dosdevices"
        dos.mkdir(mode=0o700)
        os.symlink("../drive_c", dos / "c:")
        os.symlink("/", dos / "z:")

    def test_backup_restore_roundtrip_preserves_files_and_wine_links(self):
        archive = self.root / "game-backup.tar.gz"
        saved = backup_prefix(self.data, "game", archive)
        self.assertTrue(archive.is_file())
        self.assertGreater(saved["entries"], 4)
        self.assertTrue(prefix_exists(self.data, "game"))
        restored = restore_prefix(self.data, archive, "restored")
        target = Path(restored["path"])
        self.assertEqual((target / "user.reg").read_text(), "user registry\n")
        self.assertEqual((target / "drive_c/Program Files/Example/game.exe").read_bytes(),
                         b"fixture executable")
        self.assertEqual(os.readlink(target / "dosdevices/c:"), "../drive_c")
        self.assertEqual(os.readlink(target / "dosdevices/z:"), "/")
        self.assertTrue(prefix_exists(self.data, "restored"))

    def test_backup_restore_omits_host_specific_wine_device_mappings(self):
        dos = self.prefix / "dosdevices"
        os.symlink("/dev/ttyS0", dos / "com1")
        os.symlink("/dev/ttyS31", dos / "com32")
        os.symlink("/dev/sr0", dos / "d::")
        os.symlink("/dev/lp0", dos / "lpt1")
        os.symlink("/dev/lp1", dos / "lpt2")
        archive = self.root / "game-backup.tar.gz"
        saved = backup_prefix(self.data, "game", archive)
        self.assertEqual(saved["omitted_device_links"], 5)
        with tarfile.open(archive, "r:gz") as tar:
            manifest = json.load(tar.extractfile("manifest.json"))
        self.assertEqual(manifest["schema"], 2)
        self.assertEqual(manifest["omitted_device_links"], [
            {"path": "dosdevices/com1", "target": "/dev/ttyS0"},
            {"path": "dosdevices/com32", "target": "/dev/ttyS31"},
            {"path": "dosdevices/d::", "target": "/dev/sr0"},
            {"path": "dosdevices/lpt1", "target": "/dev/lp0"},
            {"path": "dosdevices/lpt2", "target": "/dev/lp1"},
        ])
        restored = restore_prefix(self.data, archive, "restored-devices")
        target = Path(restored["path"])
        self.assertEqual(restored["omitted_device_links"], 5)
        for name in ("com1", "com32", "d::", "lpt1", "lpt2"):
            self.assertFalse((target / "dosdevices" / name).is_symlink())
        self.assertEqual(os.readlink(target / "dosdevices/c:"), "../drive_c")
        self.assertEqual(os.readlink(target / "dosdevices/z:"), "/")

    def test_backup_rejects_unrecognized_parallel_device_mapping(self):
        os.symlink("/etc/passwd", self.prefix / "dosdevices/lpt1")
        with self.assertRaisesRegex(ValueError, "escapes"):
            backup_prefix(self.data, "game", self.root / "unsafe-parallel.tar.gz")

    def test_restore_rejects_unrecognized_parallel_device_mapping(self):
        digest = hashlib.sha256(b"").hexdigest()
        manifest = {
            "schema": 2,
            "profile": "game",
            "created_utc": "2026-11-30T00:00:00+00:00",
            "entries": [
                {"path": "dosdevices", "type": "dir", "mode": 0o700, "size": 0, "mtime": 0},
                {"path": "system.reg", "type": "file", "mode": 0o600,
                 "size": 0, "mtime": 0, "sha256": digest},
                {"path": "user.reg", "type": "file", "mode": 0o600,
                 "size": 0, "mtime": 0, "sha256": digest},
            ],
            "total_bytes": 0,
            "omitted_device_links": [{"path": "dosdevices/lpt1", "target": "/etc/passwd"}],
        }
        with self.assertRaisesRegex(ValueError, "omitted host-device"):
            _validate_manifest(manifest)

    def test_backup_rejects_unrecognized_optical_device_mapping(self):
        os.symlink("/etc/passwd", self.prefix / "dosdevices/d::")
        with self.assertRaisesRegex(ValueError, "escapes"):
            backup_prefix(self.data, "game", self.root / "unsafe-optical.tar.gz")

    def test_restore_rejects_unrecognized_omitted_device_mapping(self):
        digest = hashlib.sha256(b"").hexdigest()
        manifest = {
            "schema": 2,
            "profile": "game",
            "created_utc": "2026-11-30T00:00:00+00:00",
            "entries": [
                {"path": "system.reg", "type": "file", "mode": 0o600,
                 "size": 0, "mtime": 0, "sha256": digest},
                {"path": "user.reg", "type": "file", "mode": 0o600,
                 "size": 0, "mtime": 0, "sha256": digest},
            ],
            "total_bytes": 0,
            "omitted_device_links": [{"path": "dosdevices/com1", "target": "/etc/passwd"}],
        }
        with self.assertRaisesRegex(ValueError, "omitted host-device"):
            _validate_manifest(manifest)

    def test_restore_rejects_unrecognized_optical_device_mapping(self):
        digest = hashlib.sha256(b"").hexdigest()
        manifest = {
            "schema": 2,
            "profile": "game",
            "created_utc": "2026-11-30T00:00:00+00:00",
            "entries": [
                {"path": "dosdevices", "type": "dir", "mode": 0o700, "size": 0, "mtime": 0},
                {"path": "system.reg", "type": "file", "mode": 0o600,
                 "size": 0, "mtime": 0, "sha256": digest},
                {"path": "user.reg", "type": "file", "mode": 0o600,
                 "size": 0, "mtime": 0, "sha256": digest},
            ],
            "total_bytes": 0,
            "omitted_device_links": [{"path": "dosdevices/d::", "target": "/etc/passwd"}],
        }
        with self.assertRaisesRegex(ValueError, "omitted host-device"):
            _validate_manifest(manifest)

    def test_backup_never_overwrites_existing_archive(self):
        archive = self.root / "game-backup.tar.gz"
        archive.write_text("keep")
        with self.assertRaises(FileExistsError):
            backup_prefix(self.data, "game", archive)
        self.assertEqual(archive.read_text(), "keep")

    def test_restore_never_overwrites_existing_profile(self):
        archive = self.root / "game-backup.tar.gz"
        backup_prefix(self.data, "game", archive)
        existing = self.data / "localzet/windows/prefixes/restored"
        existing.mkdir()
        (existing / "keep").write_text("untouched")
        with self.assertRaises(FileExistsError):
            restore_prefix(self.data, archive, "restored")
        self.assertEqual((existing / "keep").read_text(), "untouched")

    def test_backup_rejects_symlink_escape_and_symlinked_prefix(self):
        escape = self.prefix / "outside"
        os.symlink("/etc/passwd", escape)
        with self.assertRaisesRegex(ValueError, "escapes"):
            backup_prefix(self.data, "game", self.root / "escape.tar.gz")
        escape.unlink()
        moved = self.prefix.with_name("moved")
        self.prefix.rename(moved)
        os.symlink(moved, self.prefix)
        with self.assertRaisesRegex(ValueError, "not a symlink"):
            backup_prefix(self.data, "game", self.root / "symlink.tar.gz")

    def test_restore_rejects_path_traversal_before_writing(self):
        archive = self.root / "malicious.tar.gz"
        manifest = {
            "schema": 1,
            "profile": "game",
            "created_utc": "2026-11-30T00:00:00+00:00",
            "entries": [{
                "path": "../escape", "type": "file", "mode": 0o600,
                "size": 1, "mtime": 0, "sha256": "0" * 64
            }, {
                "path": "system.reg", "type": "file", "mode": 0o600,
                "size": 1, "mtime": 0, "sha256": "0" * 64
            }, {
                "path": "user.reg", "type": "file", "mode": 0o600,
                "size": 1, "mtime": 0, "sha256": "0" * 64
            }],
            "total_bytes": 3
        }
        with tarfile.open(archive, "w:gz") as tar:
            encoded = json.dumps(manifest).encode()
            info = tarfile.TarInfo("manifest.json")
            info.size = len(encoded)
            tar.addfile(info, io.BytesIO(encoded))
            for name in ("prefix/../escape", "prefix/system.reg", "prefix/user.reg"):
                info = tarfile.TarInfo(name)
                info.size = 1
                tar.addfile(info, io.BytesIO(b"x"))
        with self.assertRaisesRegex(ValueError, "traversal"):
            restore_prefix(self.data, archive, "safe")
        self.assertFalse((self.data / "localzet/windows/prefixes/safe").exists())
        self.assertFalse((self.root / "escape").exists())

    def test_restore_checks_file_hashes(self):
        archive = self.root / "corrupt.tar.gz"
        manifest = {
            "schema": 1,
            "profile": "game",
            "created_utc": "2026-11-30T00:00:00+00:00",
            "entries": [{
                "path": "system.reg", "type": "file", "mode": 0o600,
                "size": 1, "mtime": 0, "sha256": "0" * 64
            }, {
                "path": "user.reg", "type": "file", "mode": 0o600,
                "size": 1, "mtime": 0, "sha256": "0" * 64
            }],
            "total_bytes": 2
        }
        with tarfile.open(archive, "w:gz") as tar:
            encoded = json.dumps(manifest).encode()
            info = tarfile.TarInfo("manifest.json")
            info.size = len(encoded)
            tar.addfile(info, io.BytesIO(encoded))
            for name in ("system.reg", "user.reg"):
                info = tarfile.TarInfo("prefix/" + name)
                info.size = 1
                tar.addfile(info, io.BytesIO(b"x"))
        with self.assertRaisesRegex(ValueError, "checksum mismatch"):
            restore_prefix(self.data, archive, "corrupt")
        self.assertFalse((self.data / "localzet/windows/prefixes/corrupt").exists())


    def test_restore_rejects_a_symlink_chain_through_wine_z_drive(self):
        archive = self.root / "host-link.tar.gz"
        manifest = {
            "schema": 1,
            "profile": "game",
            "created_utc": "2026-11-30T00:00:00+00:00",
            "entries": [
                {"path": "dosdevices", "type": "dir", "mode": 0o700, "size": 0, "mtime": 0},
                {"path": "dosdevices/z:", "type": "symlink", "mode": 0o777,
                 "size": 0, "mtime": 0, "target": "/"},
                {"path": "host-file", "type": "symlink", "mode": 0o777,
                 "size": 0, "mtime": 0, "target": "dosdevices/z:/etc/passwd"},
                {"path": "system.reg", "type": "file", "mode": 0o600,
                 "size": 1, "mtime": 0, "sha256": hashlib.sha256(b"x").hexdigest()},
                {"path": "user.reg", "type": "file", "mode": 0o600,
                 "size": 1, "mtime": 0, "sha256": hashlib.sha256(b"x").hexdigest()}
            ],
            "total_bytes": 2
        }
        with tarfile.open(archive, "w:gz") as tar:
            encoded = json.dumps(manifest).encode()
            info = tarfile.TarInfo("manifest.json")
            info.size = len(encoded)
            tar.addfile(info, io.BytesIO(encoded))
            directory = tarfile.TarInfo("prefix/dosdevices")
            directory.type = tarfile.DIRTYPE
            tar.addfile(directory)
            for name, target in (
                ("prefix/dosdevices/z:", "/"),
                ("prefix/host-file", "dosdevices/z:/etc/passwd")
            ):
                info = tarfile.TarInfo(name)
                info.type = tarfile.SYMTYPE
                info.linkname = target
                tar.addfile(info)
            for name in ("system.reg", "user.reg"):
                info = tarfile.TarInfo("prefix/" + name)
                info.size = 1
                tar.addfile(info, io.BytesIO(b"x"))
        with self.assertRaisesRegex(ValueError, "escapes"):
            restore_prefix(self.data, archive, "unsafe")
        self.assertFalse((self.data / "localzet/windows/prefixes/unsafe").exists())
        parent = self.data / "localzet/windows/prefixes"
        self.assertEqual(list(parent.glob(".localzet-wine-restore-*")), [])

    def test_invalid_profile_and_relative_data_home_are_rejected(self):
        with self.assertRaises(ValueError):
            backup_prefix(self.data, "../escape", self.root / "bad.tar.gz")
        archive = self.root / "game-backup.tar.gz"
        backup_prefix(self.data, "game", archive)
        with self.assertRaisesRegex(ValueError, "absolute"):
            restore_prefix(Path("relative"), archive, "safe")

    def test_restore_creates_a_missing_user_data_home(self):
        archive = self.root / "game-backup.tar.gz"
        backup_prefix(self.data, "game", archive)
        new_data = self.root / "fresh-data"
        result = restore_prefix(new_data, archive, "fresh")
        self.assertTrue(Path(result["path"]).is_dir())
        self.assertEqual((Path(result["path"]) / "system.reg").read_text(), "system registry\n")

    def test_backup_rejects_a_symlink_chain_through_wine_z_drive(self):
        os.symlink("dosdevices/z:/etc/passwd", self.prefix / "host-file")
        with self.assertRaisesRegex(ValueError, "escapes"):
            backup_prefix(self.data, "game", self.root / "chain.tar.gz")


if __name__ == "__main__":
    unittest.main()

import importlib.util
import io
from pathlib import Path
import tarfile
import tempfile
import unittest

SCRIPT = Path(__file__).resolve().parents[1] / "scripts/fetch-telegram.py"
SPEC = importlib.util.spec_from_file_location("fetch_telegram", SCRIPT)
MODULE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MODULE)


class TelegramManifestTests(unittest.TestCase):
    def test_pinned_release_identity(self):
        manifest = MODULE.load_manifest()
        self.assertEqual(manifest["version"], "7.4.7")
        self.assertEqual(manifest["source_commit"], "85d55638476185e9af32aac888371ef9da06cfb9")
        self.assertEqual(manifest["assets"]["linux-x64"]["size"], 93426244)
        self.assertEqual(manifest["assets"]["linux-x64"]["sha256"],
                         "c05120bc445ae35c5f401c38f37462681f6985172a73067890048ccbdee551eb")

    def test_rejects_mutated_release_url(self):
        manifest = MODULE.load_manifest()
        manifest["assets"]["linux-x64"]["url"] = "https://example.invalid/telegram.tar.xz"
        with self.assertRaisesRegex(ValueError, "URL"):
            MODULE.validate_manifest(manifest)

    def test_rejects_traversal_member(self):
        with tempfile.TemporaryDirectory() as directory:
            archive_path = Path(directory) / "bad.tar.xz"
            with tarfile.open(archive_path, "w:xz") as archive:
                item = tarfile.TarInfo("../outside")
                item.size = 1
                archive.addfile(item, io.BytesIO(b"x"))
            with self.assertRaisesRegex(ValueError, "traversal"):
                MODULE.inspect_archive(archive_path, "linux-x64")

    def test_rejects_absolute_member(self):
        with tempfile.TemporaryDirectory() as directory:
            archive_path = Path(directory) / "bad.tar.xz"
            with tarfile.open(archive_path, "w:xz") as archive:
                item = tarfile.TarInfo("/tmp/outside")
                item.size = 1
                archive.addfile(item, io.BytesIO(b"x"))
            with self.assertRaisesRegex(ValueError, "unsafe"):
                MODULE.inspect_archive(archive_path, "linux-x64")

    def test_rejects_symlink_escape(self):
        with tempfile.TemporaryDirectory() as directory:
            archive_path = Path(directory) / "bad.tar.xz"
            with tarfile.open(archive_path, "w:xz") as archive:
                item = tarfile.TarInfo("Telegram/escape")
                item.type = tarfile.SYMTYPE
                item.linkname = "../../outside"
                archive.addfile(item)
            with self.assertRaisesRegex(ValueError, "unsafe archive link|traversal|archive link escapes root"):
                MODULE.inspect_archive(archive_path, "linux-x64")

    def test_rejects_archive_without_executable(self):
        with tempfile.TemporaryDirectory() as directory:
            archive_path = Path(directory) / "bad.tar.xz"
            with tarfile.open(archive_path, "w:xz") as archive:
                item = tarfile.TarInfo("Telegram/readme.txt")
                item.size = 4
                archive.addfile(item, io.BytesIO(b"test"))
            with self.assertRaisesRegex(ValueError, "executable"):
                MODULE.inspect_archive(archive_path, "linux-x64")

    def test_allows_duplicate_directory_headers(self):
        with tempfile.TemporaryDirectory() as directory:
            archive_path = Path(directory) / "dirs.tar.xz"
            with tarfile.open(archive_path, "w:xz") as archive:
                for _ in range(2):
                    item = tarfile.TarInfo("Telegram/")
                    item.type = tarfile.DIRTYPE
                    archive.addfile(item)
                item = tarfile.TarInfo("Telegram/Telegram")
                item.mode = 0o755
                item.size = 1
                archive.addfile(item, io.BytesIO(b"x"))
            details = MODULE.inspect_archive(archive_path, "linux-x64")
            self.assertEqual(details["executable"], "Telegram/Telegram")

    def test_rejects_duplicate_file_paths(self):
        with tempfile.TemporaryDirectory() as directory:
            archive_path = Path(directory) / "duplicate.tar.xz"
            with tarfile.open(archive_path, "w:xz") as archive:
                for payload in (b"a", b"b"):
                    item = tarfile.TarInfo("Telegram/Telegram")
                    item.mode = 0o755
                    item.size = 1
                    archive.addfile(item, io.BytesIO(payload))
            with self.assertRaisesRegex(ValueError, "duplicate non-directory"):
                MODULE.inspect_archive(archive_path, "linux-x64")

    def test_source_archive_extracts_only_reviewed_files(self):
        required = [
            "tdesktop-7.4.7-full/LEGAL",
            "tdesktop-7.4.7-full/LICENSE",
            "tdesktop-7.4.7-full/Telegram/SourceFiles/core/update_verify.h",
            "tdesktop-7.4.7-full/Telegram/SourceFiles/core/update_keys.h",
            "tdesktop-7.4.7-full/Telegram/SourceFiles/_other/updater_linux.cpp",
            "tdesktop-7.4.7-full/Telegram/Resources/art/icon512.png",
            "tdesktop-7.4.7-full/Telegram/Resources/art/icon256.png",
        ]
        with tempfile.TemporaryDirectory() as directory:
            archive_path = Path(directory) / "source.tar.gz"
            with tarfile.open(archive_path, "w:gz") as archive:
                for name in required + ["tdesktop-7.4.7-full/unneeded.bin"]:
                    item = tarfile.TarInfo(name)
                    item.size = 4
                    archive.addfile(item, io.BytesIO(b"data"))
            destination = Path(directory) / "selected"
            details = MODULE.safe_extract(archive_path, destination, "source")
            self.assertEqual(len(details["required_source_files"]), 7)
            self.assertTrue((destination / "LEGAL").is_file())
            self.assertTrue((destination / "Telegram/SourceFiles/core/update_verify.h").is_file())
            self.assertFalse((destination / "unneeded.bin").exists())


if __name__ == "__main__":
    unittest.main()

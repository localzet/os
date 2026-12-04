from __future__ import annotations

import importlib.util
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import threading
import time
import unittest
from contextlib import redirect_stdout
from io import StringIO
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
MODULE_PATH = ROOT / "packaging" / "apt" / "build_repo.py"
spec = importlib.util.spec_from_file_location("localzet_apt_repo", MODULE_PATH)
repo = importlib.util.module_from_spec(spec)
assert spec and spec.loader
spec.loader.exec_module(repo)


REQUIRED_TOOLS = ("gpg", "gpgv", "dpkg-deb", "dpkg", "apt-get")


def make_deb(directory: Path, package: str, version: str, architecture: str = "all") -> Path:
    package_root = directory / f"{package}-{version}-{architecture}"
    control = package_root / "DEBIAN" / "control"
    control.parent.mkdir(parents=True)
    control.write_text(
        f"Package: {package}\n"
        f"Version: {version}\n"
        f"Architecture: {architecture}\n"
        "Maintainer: Test <test@example.invalid>\n"
        "Description: Localzet test package\n"
        " A package used only by the APT repository tests.\n",
        encoding="utf-8",
    )
    payload = package_root / "usr" / "share" / "localzet-test" / "version"
    payload.parent.mkdir(parents=True)
    payload.write_text(version, encoding="utf-8")
    deb = directory / f"{package}_{version}_{architecture}.deb"
    subprocess.run(["dpkg-deb", "--build", str(package_root), str(deb)],
                   check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    return deb


@unittest.skipUnless(all(shutil.which(tool) for tool in REQUIRED_TOOLS), "Debian package tools required")
class AptRepositoryTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="localzet-apt-test-")
        self.root = Path(self.temp.name)
        self.gnupg = self.root / "gnupg"
        self.gnupg.mkdir(mode=0o700)
        self.env = {**os.environ, "GNUPGHOME": str(self.gnupg), "SOURCE_DATE_EPOCH": str(int(time.time()))}
        subprocess.run(
            ["gpg", "--batch", "--passphrase", "", "--quick-generate-key",
             "Localzet APT Test <apt-test@example.invalid>", "ed25519", "sign", "0"],
            env=self.env, check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        )
        listing = subprocess.run(["gpg", "--batch", "--with-colons", "--list-secret-keys"],
                                 env=self.env, check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True).stdout
        fingerprints = [line.split(":")[9] for line in listing.splitlines() if line.startswith("fpr:")]
        self.assertTrue(fingerprints)
        self.key_id = fingerprints[0]

    def tearDown(self):
        self.temp.cleanup()

    def test_builds_signed_architecture_all_repository_and_client_config(self):
        deb = make_deb(self.root, "localzet-desktop", "0.1.0~dev2")
        output = self.root / "published"
        with patch.dict(os.environ, self.env):
            previous = repo.build([deb], output, "stable", "main", ["amd64", "arm64"],
                                  self.key_id, "https://packages.example.invalid/localzet")
        self.assertIsNone(previous)
        release = output / "dists" / "stable" / "Release"
        self.assertTrue(release.is_file())
        self.assertIn("Valid-Until:", release.read_text())
        self.assertTrue((release.parent / "Release.gpg").is_file())
        keyring = output / "client" / "usr" / "share" / "keyrings" / "localzet-archive-keyring.gpg"
        subprocess.run(["gpgv", "--keyring", str(keyring), str(release.parent / "InRelease")],
                       check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        for architecture in ("amd64", "arm64"):
            index = output / "dists" / "stable" / "main" / f"binary-{architecture}" / "Packages"
            compressed = index.with_name("Packages.gz")
            self.assertIn(b"Package: localzet-desktop\n", index.read_bytes())
            self.assertIn(b"Architecture: all\n", index.read_bytes())
            self.assertIn(b"SHA256: ", index.read_bytes())
            self.assertTrue((index.parent / "by-hash" / "SHA256" / repo.hash_file(index)).is_file())
            self.assertTrue((index.parent / "by-hash" / "SHA256" / repo.hash_file(compressed)).is_file())
        sources = output / "client" / "etc" / "apt" / "sources.list.d" / "localzet.sources"
        self.assertIn("Architectures: amd64 arm64", sources.read_text())
        self.assertIn("Signed-By: /usr/share/keyrings/localzet-archive-keyring.gpg", sources.read_text())
        self.assertNotIn("Private-Key", "".join(p.name for p in output.rglob("*")))

    def test_replacement_retains_previous_tree_and_it_can_be_rolled_back(self):
        old_deb = make_deb(self.root, "localzet-desktop", "0.1.0~dev1")
        new_deb = make_deb(self.root, "localzet-desktop", "0.1.0~dev2")
        output = self.root / "published"
        with patch.dict(os.environ, self.env):
            repo.build([old_deb], output, "stable", "main", ["amd64"], self.key_id, None)
            previous = repo.build([new_deb], output, "stable", "main", ["amd64"], self.key_id, None)
            self.assertIsNotNone(previous)
            self.assertTrue(previous.is_dir())
            current_index = output / "dists/stable/main/binary-amd64/Packages"
            old_index = previous / "dists/stable/main/binary-amd64/Packages"
            self.assertIn(b"0.1.0~dev2", current_index.read_bytes())
            self.assertIn(b"0.1.0~dev1", old_index.read_bytes())
            with redirect_stdout(StringIO()):
                self.assertEqual(repo.main([
                    "--output", str(output), "--signing-key", self.key_id,
                    "--rollback-from", str(previous),
                ]), 0)
            rollback_previous = next(self.root.glob(".published.previous.*"))
        self.assertIn(b"0.1.0~dev1", current_index.read_bytes())
        self.assertIsNotNone(rollback_previous)
        self.assertTrue(rollback_previous.is_dir())

    def test_rollback_rejects_tampered_previous_metadata(self):
        old_deb = make_deb(self.root, "localzet-desktop", "0.1.0~dev1")
        new_deb = make_deb(self.root, "localzet-desktop", "0.1.0~dev2")
        output = self.root / "published"
        with patch.dict(os.environ, self.env):
            repo.build([old_deb], output, "stable", "main", ["amd64"], self.key_id, None)
            previous = repo.build([new_deb], output, "stable", "main", ["amd64"], self.key_id, None)
            assert previous is not None
            old_release = previous / "dists/stable/Release"
            old_release.write_text(old_release.read_text() + "Tampered: yes\n", encoding="utf-8")
            with self.assertRaises(repo.RepoError):
                repo.rollback(previous, output, self.key_id)
        current_index = output / "dists/stable/main/binary-amd64/Packages"
        self.assertIn(b"0.1.0~dev2", current_index.read_bytes())

    def test_rollback_rejects_corrupted_package_in_signed_repository(self):
        old_deb = make_deb(self.root, "localzet-desktop", "0.1.0~dev1")
        new_deb = make_deb(self.root, "localzet-desktop", "0.1.0~dev2")
        output = self.root / "published"
        with patch.dict(os.environ, self.env):
            repo.build([old_deb], output, "stable", "main", ["amd64"], self.key_id, None)
            previous = repo.build([new_deb], output, "stable", "main", ["amd64"], self.key_id, None)
            assert previous is not None
            old_package = previous / "pool/main/localzet-desktop/0.1.0~dev1/all.deb"
            old_package.write_bytes(old_package.read_bytes() + b"corruption")
            with self.assertRaisesRegex(repo.RepoError, "Packages SHA256/size mismatch"):
                repo.rollback(previous, output, self.key_id)
        current_index = output / "dists/stable/main/binary-amd64/Packages"
        self.assertIn(b"0.1.0~dev2", current_index.read_bytes())

    def test_apt_rejects_expired_signed_repository_metadata(self):
        deb = make_deb(self.root, "localzet-desktop", "0.1.0~dev1")
        output = self.root / "published"
        expired_epoch = int(time.time()) - 31 * 24 * 60 * 60
        expired_date = time.strftime("%a, %d %b %Y %H:%M:%S UTC", time.gmtime(expired_epoch))
        expires = time.strftime("%a, %d %b %Y %H:%M:%S UTC", time.gmtime(expired_epoch + 30 * 24 * 60 * 60))
        with patch.dict(os.environ, self.env), patch.object(repo, "release_times", return_value=(expired_date, expires)):
            repo.build([deb], output, "stable", "main", ["amd64"], self.key_id, None)
        release = (output / "dists/stable/Release").read_text()
        self.assertIn("Valid-Until:", release)
        keyring = output / "client/usr/share/keyrings/localzet-archive-keyring.gpg"
        apt_root = self.root / "expired-apt-state"
        lists = apt_root / "lists"
        cache = apt_root / "cache"
        (lists / "partial").mkdir(parents=True)
        (cache / "archives" / "partial").mkdir(parents=True)
        status = apt_root / "status"
        status.write_text("", encoding="utf-8")
        sources = apt_root / "sources.list"
        sources.write_text(
            f"deb [signed-by={keyring}] file:{output} stable main\n", encoding="utf-8"
        )
        result = subprocess.run([
            "apt-get", "-o", f"Dir::Etc::sourcelist={sources}",
            "-o", "Dir::Etc::sourceparts=-", "-o", f"Dir::State::lists={lists}",
            "-o", f"Dir::State::status={status}", "-o", f"Dir::Cache={cache}",
            "-o", "Debug::NoLocking=1", "-o", "Acquire::Check-Valid-Until=true",
            "-o", "APT::Update::Error-Mode=any", "update",
        ], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, timeout=30)
        self.assertNotEqual(result.returncode, 0, result.stdout)
        self.assertRegex(result.stdout.lower(), "valid-until|expired")

    def test_rejects_duplicate_package_identity_before_publication(self):
        first = make_deb(self.root, "localzet-desktop", "0.1.0~dev1")
        second = self.root / "duplicate-package.deb"
        shutil.copyfile(first, second)
        output = self.root / "published"
        with patch.dict(os.environ, self.env), self.assertRaisesRegex(repo.RepoError, "duplicate package identity"):
            repo.build([first, second], output, "stable", "main", ["amd64"], self.key_id, None)
        self.assertFalse(output.exists())

    def test_requires_full_fingerprint_and_rejects_short_selectors(self):
        deb = make_deb(self.root, "localzet-desktop", "0.1.0~dev1")
        output = self.root / "published"
        for selector in (self.key_id[-16:], "Localzet APT Test"):
            with self.subTest(selector=selector), self.assertRaisesRegex(repo.RepoError, "full 40- or 64-character fingerprint"):
                repo.build([deb], output, "stable", "main", ["amd64"], selector, None)
        self.assertFalse(output.exists())

    def test_rejects_export_containing_multiple_primary_keys(self):
        first = self.key_id
        second = "A" * 40 if first != "A" * 40 else "B" * 40
        exported = b"-----BEGIN PGP PUBLIC KEY BLOCK-----\n"
        listing = (
            f"pub:::::::::\nfpr:::::::::{first}:\n"
            f"pub:::::::::\nfpr:::::::::{second}:\n"
        ).encode()
        stage = self.root / "stage"
        stage.mkdir()
        with patch.object(repo, "run", side_effect=[exported, listing]), self.assertRaisesRegex(
            repo.RepoError, "exactly the expected primary key"
        ):
            repo.export_keyring(stage, first)

    def test_publish_fsyncs_staged_files_and_directories_before_parent(self):
        stage = self.root / "stage"
        output = self.root / "published"
        (stage / "dists" / "stable").mkdir(parents=True)
        (stage / "dists" / "stable" / "Release").write_text("release", encoding="utf-8")
        (stage / "index").write_text("index", encoding="utf-8")
        (output / "old").mkdir(parents=True)
        expected_files = {path.resolve() for path in stage.rglob("*") if path.is_file()}
        expected_dirs = {stage.resolve(), *(path.resolve() for path in stage.rglob("*") if path.is_dir())}
        events = []
        real_fsync_path = repo.fsync_path

        def record_fsync(path: Path, *, directory: bool):
            events.append((path.resolve(), directory))
            return real_fsync_path(path, directory=directory)

        with patch.object(repo, "fsync_path", side_effect=record_fsync):
            repo.publish(stage, output)
        first_parent = next(index for index, (path, _) in enumerate(events) if path == output.parent.resolve())
        self.assertEqual({path for path, is_dir in events[:first_parent] if not is_dir}, expected_files)
        self.assertEqual({path for path, is_dir in events[:first_parent] if is_dir}, expected_dirs)
        self.assertTrue(all(path == output.parent.resolve() for path, _ in events[first_parent:]))
        self.assertTrue(output.is_dir())

    def test_publications_for_same_output_are_serialized(self):
        output = self.root / "published"
        output.mkdir()
        stages = []
        for name in ("first", "second"):
            stage = self.root / f"stage-{name}"
            stage.mkdir()
            (stage / "generation").write_text(name, encoding="utf-8")
            stages.append(stage)

        first_inside = threading.Event()
        release_first = threading.Event()
        second_lock_attempt = threading.Event()
        second_inside = threading.Event()
        original_publish = repo._publish_locked
        active = 0
        max_active = 0
        active_lock = threading.Lock()
        errors = []

        def guarded_publish(stage, destination):
            nonlocal active, max_active
            if stage == stages[1]:
                second_inside.set()
            with active_lock:
                active += 1
                max_active = max(max_active, active)
                first_call = active == 1 and not first_inside.is_set()
            if first_call:
                first_inside.set()
                if not release_first.wait(5):
                    raise TimeoutError("test did not release first publication")
            try:
                return original_publish(stage, destination)
            finally:
                with active_lock:
                    active -= 1

        def run_publish(stage):
            try:
                repo.publish(stage, output)
            except Exception as exc:  # surfaced on the main test thread
                errors.append(exc)

        original_flock = repo.fcntl.flock

        def observe_flock(fd, operation):
            if threading.current_thread().name == "second-publisher":
                second_lock_attempt.set()
            return original_flock(fd, operation)

        with patch.object(repo, "_publish_locked", side_effect=guarded_publish), \
             patch.object(repo.fcntl, "flock", side_effect=observe_flock):
            first = threading.Thread(target=run_publish, args=(stages[0],))
            second = threading.Thread(target=run_publish, args=(stages[1],), name="second-publisher")
            first.start()
            self.assertTrue(first_inside.wait(5))
            second.start()
            self.assertTrue(second_lock_attempt.wait(5))
            try:
                self.assertFalse(second_inside.wait(0.25))
            finally:
                release_first.set()
            first.join(5)
            second.join(5)

        self.assertFalse(first.is_alive())
        self.assertFalse(second.is_alive())
        self.assertEqual(errors, [])
        self.assertEqual(max_active, 1)
        self.assertIn((output / "generation").read_text(encoding="utf-8"), {"first", "second"})

    def test_failed_exchange_recovery_preserves_previous_tree(self):
        output = self.root / "published"
        stage = self.root / "stage"
        output.mkdir()
        stage.mkdir()
        (output / "generation").write_text("old", encoding="utf-8")
        (stage / "generation").write_text("new", encoding="utf-8")
        real_exchange = repo.atomic_exchange
        calls = 0

        def fail_recovery(source, destination):
            nonlocal calls
            calls += 1
            if calls == 1:
                return real_exchange(source, destination)
            raise OSError("simulated exchange recovery failure")

        with patch.object(repo, "atomic_exchange", side_effect=fail_recovery), \
             patch.object(repo, "fsync_directory", side_effect=[None, OSError("simulated fsync failure")]), \
             self.assertRaises(repo.PublicationRecoveryError) as raised:
            repo._publish_locked(stage, output)

        self.assertEqual(raised.exception.preserved_path, stage)
        self.assertEqual((stage / "generation").read_text(encoding="utf-8"), "old")
        self.assertEqual((output / "generation").read_text(encoding="utf-8"), "new")

    def test_final_sync_failure_reports_published_and_retained_paths(self):
        output = self.root / "published"
        stage = self.root / "stage"
        output.mkdir()
        stage.mkdir()
        (output / "generation").write_text("old", encoding="utf-8")
        (stage / "generation").write_text("new", encoding="utf-8")

        with patch.object(repo, "fsync_directory", side_effect=[None, None, OSError("simulated final fsync failure")]), \
             self.assertRaises(repo.PublicationSyncError) as raised:
            repo._publish_locked(stage, output)

        self.assertEqual(raised.exception.output, output)
        self.assertTrue(raised.exception.previous.is_dir())
        self.assertEqual((output / "generation").read_text(encoding="utf-8"), "new")
        self.assertEqual((raised.exception.previous / "generation").read_text(encoding="utf-8"), "old")
        self.assertIn(str(output), str(raised.exception))
        self.assertIn(str(raised.exception.previous), str(raised.exception))

    def test_build_keeps_stage_when_publish_requests_recovery(self):
        deb = make_deb(self.root, "localzet-desktop", "0.1.0~dev1")
        output = self.root / "published"
        preserved = []

        def fail_after_exchange(stage, destination):
            preserved.append(stage)
            raise repo.PublicationRecoveryError(stage, "simulated")

        with patch.dict(os.environ, self.env), patch.object(repo, "publish", side_effect=fail_after_exchange):
            with self.assertRaises(repo.PublicationRecoveryError):
                repo.build([deb], output, "stable", "main", ["amd64"], self.key_id, None)

        self.assertEqual(len(preserved), 1)
        self.assertTrue(preserved[0].is_dir())
        shutil.rmtree(preserved[0])

    def test_rejects_architecture_mismatch_and_non_https_uri(self):
        amd64_deb = make_deb(self.root, "localzet-tool", "1.0", "amd64")
        output = self.root / "published"
        with patch.dict(os.environ, self.env), self.assertRaisesRegex(repo.RepoError, "not selected"):
            repo.build([amd64_deb], output, "stable", "main", ["arm64"], self.key_id, None)
        with patch.dict(os.environ, self.env), self.assertRaisesRegex(repo.RepoError, "HTTPS"):
            repo.build([amd64_deb], output, "stable", "main", ["amd64"], self.key_id, "http://packages.invalid")
        with patch.dict(os.environ, self.env), self.assertRaisesRegex(repo.RepoError, "plain HTTPS"):
            repo.build([amd64_deb], output, "stable", "main", ["amd64"], self.key_id, "https://user@packages.invalid")
        self.assertFalse(output.exists())

    def test_refuses_to_replace_symlink_output(self):
        deb = make_deb(self.root, "localzet-desktop", "0.1.0~dev1")
        target = self.root / "do-not-touch"
        target.mkdir()
        output = self.root / "published"
        output.symlink_to(target, target_is_directory=True)
        with patch.dict(os.environ, self.env), self.assertRaisesRegex(repo.RepoError, "symlinks are refused"):
            repo.build([deb], output, "stable", "main", ["amd64"], self.key_id, None)
        self.assertEqual(list(target.iterdir()), [])

    def test_apt_consumes_signed_file_repository_without_network(self):
        deb = make_deb(self.root, "localzet-desktop", "0.1.0~dev1")
        output = self.root / "published"
        with patch.dict(os.environ, self.env):
            repo.build([deb], output, "stable", "main", ["amd64"], self.key_id, None)
        keyring = output / "client/usr/share/keyrings/localzet-archive-keyring.gpg"
        apt_root = self.root / "apt-state"
        lists = apt_root / "lists"
        cache = apt_root / "cache"
        (lists / "partial").mkdir(parents=True)
        (cache / "archives" / "partial").mkdir(parents=True)
        status = apt_root / "status"
        status.write_text("", encoding="utf-8")
        sources = apt_root / "sources.list"
        sources.write_text(
            f"deb [signed-by={keyring}] file:{output} stable main\n", encoding="utf-8"
        )
        common = [
            "apt-get", "-o", f"Dir::Etc::sourcelist={sources}",
            "-o", "Dir::Etc::sourceparts=-", "-o", f"Dir::State::lists={lists}",
            "-o", f"Dir::State::status={status}", "-o", f"Dir::Cache={cache}",
            "-o", "Debug::NoLocking=1",
        ]
        updated = subprocess.run(common + ["update"], stdout=subprocess.PIPE,
                                 stderr=subprocess.STDOUT, text=True, timeout=30)
        self.assertEqual(updated.returncode, 0, updated.stdout)
        simulated = subprocess.run(common + ["--simulate", "install", "localzet-desktop"],
                                   stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                   text=True, timeout=30)
        self.assertEqual(simulated.returncode, 0, simulated.stdout + "\nLists: " + repr([p.name for p in lists.iterdir()]))
        self.assertIn("localzet-desktop", simulated.stdout)

    def test_tampering_with_signed_release_is_detected(self):
        deb = make_deb(self.root, "localzet-desktop", "0.1.0~dev1")
        output = self.root / "published"
        with patch.dict(os.environ, self.env):
            repo.build([deb], output, "stable", "main", ["amd64"], self.key_id, None)
        release = output / "dists/stable/Release"
        release.write_text(release.read_text() + "Tampered: yes\n", encoding="utf-8")
        keyring = output / "client/usr/share/keyrings/localzet-archive-keyring.gpg"
        verified = subprocess.run(
            ["gpgv", "--keyring", str(keyring), str(release.parent / "Release.gpg"), str(release)],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        )
        self.assertNotEqual(verified.returncode, 0)


if __name__ == "__main__":
    unittest.main()

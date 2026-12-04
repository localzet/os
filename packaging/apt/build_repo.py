#!/usr/bin/env python3
"""Build a signed, local-only Debian repository tree from .deb inputs."""
from __future__ import annotations

import argparse
import ctypes
import datetime as dt
import email.parser
import email.policy
import fcntl
import gzip
import hashlib
import os
from pathlib import Path
from pathlib import PurePosixPath
import re
import shutil
import stat
import subprocess
import sys
import tempfile
from urllib.parse import urlsplit
import uuid
from contextlib import contextmanager
from typing import Iterable

PACKAGE_RE = re.compile(r"^[a-z0-9][a-z0-9+.-]{0,127}$")
ARCH_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,63}$")
TOKEN_RE = re.compile(r"^[a-z0-9][a-z0-9+.-]{0,63}$")
FINGERPRINT_RE = re.compile(r"^(?:[A-Fa-f0-9]{40}|[A-Fa-f0-9]{64})$")
SHA256_RE = re.compile(r"^[a-f0-9]{64}$")
DERIVED_FIELDS = {"filename", "size", "md5sum", "sha1", "sha256", "sha512", "directory"}
RELEASE_VALIDITY_DAYS = 30


class RepoError(ValueError):
    pass


class PublicationRecoveryError(RepoError):
    """A staging tree was retained after publication recovery failed."""

    def __init__(self, path: Path, detail: str):
        self.preserved_path = path
        super().__init__(f"publication recovery failed; retained staging tree: {path}: {detail}")


class PublicationSyncError(RepoError):
    """Publication is visible, but its final directory sync failed."""

    def __init__(self, output: Path, previous: Path | None, detail: str):
        self.output = output
        self.previous = previous
        retained = f", previous tree retained at {previous}" if previous else ""
        super().__init__(f"repository is published at {output}{retained}; final directory fsync failed: {detail}")


def run(args: list[str], *, input_data: bytes | None = None) -> bytes:
    try:
        proc = subprocess.run(args, input=input_data, stdout=subprocess.PIPE,
                              stderr=subprocess.PIPE, check=False, timeout=60)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise RepoError(f"command failed: {args[0]}: {exc}") from exc
    if proc.returncode:
        detail = proc.stderr.decode("utf-8", "replace").strip()
        raise RepoError(f"command failed ({proc.returncode}): {args[0]}: {detail}")
    return proc.stdout


def validate_component(value: str, label: str) -> str:
    if not TOKEN_RE.fullmatch(value):
        raise RepoError(f"invalid {label}: {value!r}")
    return value


def parse_control(path: Path) -> tuple[dict[str, str], list[str]]:
    raw = run(["dpkg-deb", "--field", str(path)]).decode("utf-8", "strict")
    lines = raw.splitlines()
    if not lines:
        raise RepoError(f"empty package control: {path.name}")
    keys: set[str] = set()
    current_key: str | None = None
    for line in lines:
        if line.startswith((" ", "\t")):
            if current_key is None:
                raise RepoError(f"orphan continuation in control: {path.name}")
            continue
        if not line or ":" not in line:
            raise RepoError(f"malformed control field in: {path.name}")
        key, _ = line.split(":", 1)
        if not re.fullmatch(r"[A-Za-z][A-Za-z0-9-]*", key):
            raise RepoError(f"invalid control field name in {path.name}: {key!r}")
        lowered = key.lower()
        if lowered in keys:
            raise RepoError(f"duplicate control field in {path.name}: {key}")
        keys.add(lowered)
        current_key = lowered
    message = email.parser.Parser(policy=email.policy.compat32).parsestr(raw)
    fields: dict[str, str] = {}
    for key in message.keys():
        values = message.get_all(key) or []
        if len(values) != 1:
            raise RepoError(f"duplicate control field in {path.name}: {key}")
        fields[key.lower()] = str(values[0]).strip()
    package = fields.get("package", "")
    version = fields.get("version", "")
    architecture = fields.get("architecture", "")
    if not PACKAGE_RE.fullmatch(package):
        raise RepoError(f"invalid or missing Package in {path.name}")
    if not version or any(char in version for char in "/\\\x00\n\r"):
        raise RepoError(f"invalid or missing Version in {path.name}")
    run(["dpkg", "--validate-version", version])
    if architecture != "all" and not ARCH_RE.fullmatch(architecture):
        raise RepoError(f"invalid or missing Architecture in {path.name}")
    if not fields.get("description"):
        raise RepoError(f"missing Description in {path.name}")
    return fields, lines


def package_entry(path: Path, fields: dict[str, str], lines: list[str], filename: str) -> bytes:
    body = [line for line in lines if not line.split(":", 1)[0].lower() in DERIVED_FIELDS]
    content = ("\n".join(body).rstrip() + "\n"
               f"Filename: {filename}\n"
               f"Size: {path.stat().st_size}\n"
               f"MD5sum: {hash_file(path, 'md5')}\n"
               f"SHA1: {hash_file(path, 'sha1')}\n"
               f"SHA256: {hash_file(path)}\n\n")
    return content.encode("utf-8")


def hash_file(path: Path, algorithm: str = "sha256") -> str:
    digest = hashlib.new(algorithm)
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def release_times() -> tuple[str, str]:
    # Repository metadata is publication-time state, independent of package build epochs.
    instant = dt.datetime.now(dt.timezone.utc)
    date_format = "%a, %d %b %Y %H:%M:%S UTC"
    return (instant.strftime(date_format),
            (instant + dt.timedelta(days=RELEASE_VALIDITY_DAYS)).strftime(date_format))


def write_release(stage: Path, suite: str, component: str, architectures: list[str]) -> Path:
    date, valid_until = release_times()
    relative_indexes = []
    for architecture in architectures:
        base = Path("dists") / suite / component / f"binary-{architecture}"
        packages = stage / base / "Packages"
        compressed = stage / base / "Packages.gz"
        entries = []
        for filename in sorted((stage / "pool" / component).rglob("*.deb")):
            fields, lines = parse_control(filename)
            if fields["architecture"] not in ("all", architecture):
                continue
            repo_filename = filename.relative_to(stage).as_posix()
            entries.append(package_entry(filename, fields, lines, repo_filename))
        if not entries:
            raise RepoError(f"repository contains no packages for {architecture}")
        packages.parent.mkdir(parents=True, exist_ok=True)
        packages.write_bytes(b"".join(entries))
        with compressed.open("wb") as raw:
            with gzip.GzipFile(fileobj=raw, mode="wb", filename="", mtime=0) as zipped:
                zipped.write(packages.read_bytes())
        relative_indexes.extend((packages.relative_to(stage), compressed.relative_to(stage)))

    for relative in relative_indexes:
        index_path = stage / relative
        by_hash = index_path.parent / "by-hash" / "SHA256"
        by_hash.mkdir(parents=True, exist_ok=True)
        digest_path = by_hash / hash_file(index_path)
        os.link(index_path, digest_path)

    lines = [
        "Origin: Localzet",
        "Label: Localzet OS",
        f"Suite: {suite}",
        f"Codename: {suite}",
        f"Date: {date}",
        f"Valid-Until: {valid_until}",
        "Architectures: " + " ".join(architectures),
        f"Components: {component}",
        "Description: Localzet OS packages",
        "Acquire-By-Hash: yes",
        "SHA256:",
    ]
    suite_root = stage / "dists" / suite
    for relative in relative_indexes:
        path = stage / relative
        release_path = path.relative_to(suite_root).as_posix()
        lines.append(f" {hash_file(path)} {path.stat().st_size} {release_path}")
    release = suite_root / "Release"
    release.parent.mkdir(parents=True, exist_ok=True)
    release.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return release


def require_fingerprint(value: str) -> str:
    if not FINGERPRINT_RE.fullmatch(value):
        raise RepoError("signing key must be selected by its full 40- or 64-character fingerprint")
    return value.upper()


def public_key_fingerprints(armored: bytes) -> tuple[list[str], set[str]]:
    listing = run(["gpg", "--batch", "--with-colons", "--show-keys"], input_data=armored)
    primary = []
    all_fingerprints = set()
    expect_primary_fingerprint = False
    for line in listing.decode("utf-8", "strict").splitlines():
        fields = line.split(":")
        if fields[0] == "pub":
            expect_primary_fingerprint = True
        elif fields[0] in {"sub", "sec", "ssb"}:
            expect_primary_fingerprint = False
        elif fields[0] == "fpr":
            fingerprint = fields[9].upper()
            all_fingerprints.add(fingerprint)
            if expect_primary_fingerprint:
                primary.append(fingerprint)
            expect_primary_fingerprint = False
    return primary, all_fingerprints


def export_keyring(stage: Path, fingerprint: str) -> tuple[Path, set[str]]:
    fingerprint = require_fingerprint(fingerprint)
    armored = run(["gpg", "--batch", "--armor", "--export", fingerprint])
    if not armored.startswith(b"-----BEGIN PGP PUBLIC KEY BLOCK-----"):
        raise RepoError("GPG fingerprint exported no public key")
    primary, signer_fingerprints = public_key_fingerprints(armored)
    if primary != [fingerprint] or not signer_fingerprints:
        raise RepoError("GPG export did not contain exactly the expected primary key")
    key_dir = stage / "client" / "usr" / "share" / "keyrings"
    key_dir.mkdir(parents=True, exist_ok=True)
    keyring = key_dir / "localzet-archive-keyring.gpg"
    run(["gpg", "--batch", "--dearmor", "--output", str(keyring)], input_data=armored)
    return keyring, signer_fingerprints


def verify_signature(args: list[str], keyring: Path, fingerprint: str,
                     signer_fingerprints: set[str]) -> None:
    status = run(["gpgv", "--status-fd=1", "--keyring", str(keyring), *args])
    valid = [line.split() for line in status.decode("utf-8", "strict").splitlines()
             if line.startswith("[GNUPG:] VALIDSIG ")]
    if len(valid) != 1:
        raise RepoError("GPG verification did not report exactly one valid signature")
    fields = valid[0]
    signer_fingerprint = fields[2].upper()
    primary_fingerprint = fields[-1].upper() if len(fields) >= 12 else signer_fingerprint
    if signer_fingerprint not in signer_fingerprints or primary_fingerprint != fingerprint:
        raise RepoError("GPG signature was not made by the expected primary key")


def sign_release(release: Path, fingerprint: str, keyring: Path,
                 signer_fingerprints: set[str]) -> None:
    fingerprint = require_fingerprint(fingerprint)
    suite_dir = release.parent
    run(["gpg", "--batch", "--yes", "--local-user", fingerprint,
         "--output", str(suite_dir / "InRelease"), "--clearsign", str(release)])
    run(["gpg", "--batch", "--yes", "--local-user", fingerprint,
         "--output", str(suite_dir / "Release.gpg"), "--detach-sign", str(release)])
    verify_signature([str(suite_dir / "InRelease")], keyring, fingerprint, signer_fingerprints)
    verify_signature([str(suite_dir / "Release.gpg"), str(release)], keyring,
                     fingerprint, signer_fingerprints)


def safe_regular_file(root: Path, relative: str) -> Path:
    item = PurePosixPath(relative)
    if item.is_absolute() or not item.parts or any(part in ("", ".", "..") for part in item.parts):
        raise RepoError(f"repository metadata contains an unsafe path: {relative!r}")
    current = root
    for index, part in enumerate(item.parts):
        current = current / part
        try:
            mode = current.lstat().st_mode
        except OSError as exc:
            raise RepoError(f"repository file is missing: {relative}") from exc
        if stat.S_ISLNK(mode):
            raise RepoError(f"repository path contains a symlink: {relative}")
        if index < len(item.parts) - 1 and not stat.S_ISDIR(mode):
            raise RepoError(f"repository path has a non-directory parent: {relative}")
        if index == len(item.parts) - 1 and not stat.S_ISREG(mode):
            raise RepoError(f"repository path is not a regular file: {relative}")
    return current


def release_hashes(release: Path) -> dict[str, tuple[str, int]]:
    hashes: dict[str, tuple[str, int]] = {}
    in_sha256 = False
    for line in release.read_text(encoding="utf-8", errors="strict").splitlines():
        if line == "SHA256:":
            in_sha256 = True
            continue
        if in_sha256 and line and line[0].isspace():
            fields = line.split()
            if len(fields) != 3 or not SHA256_RE.fullmatch(fields[0]) or not fields[1].isdigit():
                raise RepoError("signed Release contains malformed SHA256 metadata")
            relative = fields[2]
            if relative in hashes:
                raise RepoError(f"signed Release repeats an index path: {relative}")
            hashes[relative] = (fields[0], int(fields[1]))
        elif in_sha256:
            break
    if not hashes:
        raise RepoError("signed Release has no SHA256 index metadata")
    return hashes


def validate_repository_contents(repository: Path, suite_dir: Path) -> None:
    release = safe_regular_file(suite_dir, "Release")
    entries = release_hashes(release)
    package_indexes = []
    for relative, (expected_hash, expected_size) in entries.items():
        if relative.startswith("/") or ".." in PurePosixPath(relative).parts:
            raise RepoError(f"signed Release contains an unsafe index path: {relative!r}")
        path = safe_regular_file(suite_dir, relative)
        if path.stat().st_size != expected_size or hash_file(path) != expected_hash:
            raise RepoError(f"signed Release SHA256/size mismatch: {relative}")
        if relative.endswith("/Packages"):
            package_indexes.append(path)
    if not package_indexes:
        raise RepoError("signed Release has no Packages indexes")

    for index in package_indexes:
        raw_entries = index.read_bytes().strip().split(b"\n\n")
        if not raw_entries or raw_entries == [b""]:
            raise RepoError(f"empty Packages index: {index}")
        for raw in raw_entries:
            message = email.parser.BytesParser(policy=email.policy.compat32).parsebytes(raw + b"\n")
            values = {key.lower(): message.get_all(key) or [] for key in message.keys()}
            filename = values.get("filename", [])
            size = values.get("size", [])
            sha256 = values.get("sha256", [])
            if len(filename) != 1 or len(size) != 1 or len(sha256) != 1:
                raise RepoError("Packages stanza must contain exactly one Filename, Size, and SHA256")
            if not str(size[0]).isdigit() or not SHA256_RE.fullmatch(str(sha256[0]).lower()):
                raise RepoError("Packages stanza has invalid package size or SHA256")
            package = safe_regular_file(repository, str(filename[0]))
            if package.stat().st_size != int(size[0]) or hash_file(package) != str(sha256[0]).lower():
                raise RepoError(f"Packages SHA256/size mismatch: {filename[0]}")


def write_client_source(stage: Path, uri: str, suite: str, component: str, architectures: list[str]) -> None:
    if not uri.startswith("https://") or any(c.isspace() or ord(c) < 0x20 or ord(c) == 0x7f for c in uri):
        raise RepoError("client repository URI must be HTTPS and contain no whitespace or control characters")
    try:
        parsed = urlsplit(uri)
        hostname = parsed.hostname
        parsed.port
        if hostname:
            hostname.encode("idna")
    except (ValueError, UnicodeError) as exc:
        raise RepoError("client repository URI has an invalid authority") from exc
    if not hostname or parsed.username or parsed.password or parsed.query or parsed.fragment:
        raise RepoError("client repository URI must be a plain HTTPS origin/path")
    source_dir = stage / "client" / "etc" / "apt" / "sources.list.d"
    source_dir.mkdir(parents=True, exist_ok=True)
    (source_dir / "localzet.sources").write_text(
        "Types: deb\n"
        f"URIs: {uri.rstrip('/')}\n"
        f"Suites: {suite}\n"
        f"Components: {component}\n"
        "Architectures: " + " ".join(architectures) + "\n"
        "Signed-By: /usr/share/keyrings/localzet-archive-keyring.gpg\n",
        encoding="utf-8",
    )


def atomic_exchange(left: Path, right: Path) -> None:
    libc = ctypes.CDLL(None, use_errno=True)
    renameat2 = getattr(libc, "renameat2", None)
    if renameat2 is None:
        raise RepoError("atomic directory exchange requires Linux renameat2")
    renameat2.argtypes = [ctypes.c_int, ctypes.c_char_p, ctypes.c_int, ctypes.c_char_p, ctypes.c_uint]
    renameat2.restype = ctypes.c_int
    result = renameat2(-100, os.fsencode(left), -100, os.fsencode(right), 2)
    if result != 0:
        error = ctypes.get_errno()
        raise RepoError(f"atomic directory exchange failed: {os.strerror(error)}")


def fsync_path(path: Path, *, directory: bool) -> None:
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
    if directory:
        flags |= getattr(os, "O_DIRECTORY", 0)
    fd = os.open(path, flags)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def fsync_tree(root: Path) -> None:
    files = []
    directories = []
    for path in (root, *root.rglob("*")):
        mode = path.lstat().st_mode
        if stat.S_ISREG(mode):
            files.append(path)
        elif stat.S_ISDIR(mode):
            directories.append(path)
        else:
            raise RepoError(f"staged repository contains unsupported filesystem entry: {path}")
    for path in sorted(files):
        fsync_path(path, directory=False)
    for path in sorted(directories, key=lambda item: len(item.parts), reverse=True):
        fsync_path(path, directory=True)


def fsync_directory(path: Path) -> None:
    fsync_path(path, directory=True)


@contextmanager
def publication_lock(output: Path):
    """Serialize publication and rollback for one repository directory."""
    output = output.absolute()
    output.parent.mkdir(parents=True, exist_ok=True)
    lock_path = output.parent / f".{output.name}.publish.lock"
    flags = os.O_CREAT | os.O_RDWR | getattr(os, "O_CLOEXEC", 0) | getattr(os, "O_NOFOLLOW", 0)
    try:
        fd = os.open(lock_path, flags, 0o600)
    except OSError as exc:
        raise RepoError(f"cannot open repository publication lock: {exc}") from exc
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise RepoError("repository publication lock must be a regular file")
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield
    finally:
        os.close(fd)


def _publish_locked(stage: Path, output: Path) -> Path | None:
    output = output.absolute()
    output.parent.mkdir(parents=True, exist_ok=True)
    fsync_tree(stage)
    fsync_directory(stage.parent)
    if not output.exists() and not output.is_symlink():
        os.rename(stage, output)
        try:
            fsync_directory(output.parent)
        except Exception as exc:
            raise PublicationSyncError(output, None, str(exc)) from exc
        return None
    if output.is_symlink() or not output.is_dir():
        raise RepoError("output must be a real directory; symlinks are refused")
    atomic_exchange(output, stage)
    try:
        fsync_directory(output.parent)
    except Exception:
        try:
            atomic_exchange(output, stage)
            fsync_directory(output.parent)
        except Exception as recovery_error:
            raise PublicationRecoveryError(stage, str(recovery_error)) from recovery_error
        raise
    stamp = dt.datetime.now(dt.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    previous = output.parent / f".{output.name}.previous.{stamp}.{uuid.uuid4().hex[:8]}"
    try:
        os.rename(stage, previous)
    except OSError:
        try:
            atomic_exchange(output, stage)
            fsync_directory(output.parent)
        except Exception as recovery_error:
            raise PublicationRecoveryError(stage, str(recovery_error)) from recovery_error
        raise
    try:
        fsync_directory(output.parent)
    except Exception as exc:
        raise PublicationSyncError(output, previous, str(exc)) from exc
    return previous


def publish(stage: Path, output: Path) -> Path | None:
    with publication_lock(output):
        return _publish_locked(stage, output)


def build(inputs: Iterable[Path], output: Path, suite: str, component: str,
          architectures: list[str], fingerprint: str, uri: str | None) -> Path | None:
    fingerprint = require_fingerprint(fingerprint)
    input_paths = [Path(p).resolve(strict=True) for p in inputs]
    if not input_paths:
        raise RepoError("provide at least one .deb package")
    for path in input_paths:
        if not path.is_file() or path.suffix != ".deb":
            raise RepoError(f"not a .deb file: {path}")
    suite = validate_component(suite, "suite")
    component = validate_component(component, "component")
    architectures = sorted(set(validate_component(a, "architecture") for a in architectures))
    if not architectures:
        raise RepoError("at least one concrete target architecture is required")
    if "all" in architectures:
        raise RepoError("Architecture: all is not a target index architecture")
    packages: list[tuple[Path, dict[str, str], list[str]]] = []
    seen: set[tuple[str, str, str]] = set()
    for path in input_paths:
        fields, lines = parse_control(path)
        if fields["architecture"] != "all" and fields["architecture"] not in architectures:
            raise RepoError(f"package architecture {fields['architecture']} is not selected")
        identity = (fields["package"], fields["version"], fields["architecture"])
        if identity in seen:
            raise RepoError(f"duplicate package identity: {identity}")
        seen.add(identity)
        packages.append((path, fields, lines))

    output = output.absolute()
    output.parent.mkdir(parents=True, exist_ok=True)
    stage = Path(tempfile.mkdtemp(prefix=f".{output.name}.stage.", dir=output.parent))
    try:
        pool = stage / "pool" / component
        for path, fields, _ in packages:
            destination = pool / fields["package"] / fields["version"] / f"{fields['architecture']}.deb"
            destination.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(path, destination)
            destination.chmod(0o644)
        release = write_release(stage, suite, component, architectures)
        keyring, signer_fingerprints = export_keyring(stage, fingerprint)
        sign_release(release, fingerprint, keyring, signer_fingerprints)
        if uri:
            write_client_source(stage, uri, suite, component, architectures)
        try:
            previous = publish(stage, output)
        except PublicationRecoveryError:
            # Keep the old repository available for operator recovery.
            stage = None
            raise
        stage = None
        return previous
    finally:
        if stage is not None and stage.exists():
            shutil.rmtree(stage)


def rollback(previous: Path, output: Path, fingerprint: str) -> Path | None:
    with publication_lock(output):
        return _rollback_locked(previous, output, fingerprint)


def _rollback_locked(previous: Path, output: Path, fingerprint: str) -> Path | None:
    fingerprint = require_fingerprint(fingerprint)
    output = output.absolute()
    previous = previous.absolute()
    if previous.parent != output.parent:
        raise RepoError("rollback tree must be a sibling of the published repository")
    if previous.is_symlink() or not previous.is_dir():
        raise RepoError("rollback source must be a real directory")
    fsync_tree(previous)
    if output.is_symlink() or not output.is_dir():
        raise RepoError("published output must be a real directory")
    keyring = previous / "client" / "usr" / "share" / "keyrings" / "localzet-archive-keyring.gpg"
    if keyring.is_symlink() or not keyring.is_file():
        raise RepoError("rollback tree has no regular Localzet public keyring")
    primary, signer_fingerprints = public_key_fingerprints(keyring.read_bytes())
    if primary != [fingerprint]:
        raise RepoError("rollback tree keyring does not contain exactly the expected key")
    inreleases = sorted((previous / "dists").glob("*/InRelease"))
    detached = sorted((previous / "dists").glob("*/Release.gpg"))
    releases = sorted((previous / "dists").glob("*/Release"))
    if len(inreleases) != 1 or len(detached) != 1 or len(releases) != 1:
        raise RepoError("rollback tree must contain exactly one signed suite")
    verify_signature([str(inreleases[0])], keyring, fingerprint, signer_fingerprints)
    verify_signature([str(detached[0]), str(releases[0])], keyring,
                     fingerprint, signer_fingerprints)
    validate_repository_contents(previous, releases[0].parent)
    # A rollback republishes old package contents with fresh signed metadata.
    release = releases[0]
    lines = release.read_text(encoding="utf-8", errors="strict").splitlines()
    date, valid_until = release_times()
    replaced = {"Date": date, "Valid-Until": valid_until}
    seen = set()
    refreshed = []
    for line in lines:
        key, separator, _ = line.partition(":")
        if separator and key in replaced:
            refreshed.append(f"{key}: {replaced[key]}")
            seen.add(key)
        else:
            refreshed.append(line)
    if seen != set(replaced):
        raise RepoError("signed Release is missing Date or Valid-Until")
    release.write_text("\n".join(refreshed) + "\n", encoding="utf-8")
    sign_release(release, fingerprint, keyring, signer_fingerprints)
    return _publish_locked(previous, output)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--suite", default="stable")
    parser.add_argument("--component", default="main")
    parser.add_argument("--architecture", action="append", dest="architectures",
                        help="target architecture index; repeat for multi-arch (default: infer from debs)")
    parser.add_argument("--signing-key", required=True, help="existing GPG primary-key full fingerprint")
    parser.add_argument("--uri", help="optional HTTPS URI for client .sources file")
    parser.add_argument("--rollback-from", type=Path,
                        help="atomically restore a retained sibling repository after verifying its signatures")
    parser.add_argument("packages", nargs="*", type=Path)
    args = parser.parse_args(argv)
    try:
        if args.rollback_from:
            if args.packages or args.architectures or args.uri:
                raise RepoError("rollback cannot be combined with package, architecture, or URI arguments")
            previous = rollback(args.rollback_from, args.output, args.signing_key)
            print(f"Restored signed repository at {args.output.absolute()}")
        else:
            if not args.packages:
                raise RepoError("provide package files or --rollback-from")
            packages = [Path(p).resolve(strict=True) for p in args.packages]
            inferred = []
            for package in packages:
                fields, _ = parse_control(package)
                if fields["architecture"] != "all":
                    inferred.append(fields["architecture"])
            architectures = args.architectures or sorted(set(inferred))
            previous = build(packages, args.output, args.suite, args.component,
                             architectures, args.signing_key, args.uri)
            print(f"Published signed repository at {args.output.absolute()}")
        if previous:
            print(f"Previous repository retained at {previous}")
    except (OSError, RepoError, UnicodeError) as exc:
        print(f"APT repository build failed safely: {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

"""Safe, local-only backup and restore for individual Wine prefixes.

Archives are not encrypted or signed. Per-file SHA-256 values detect accidental
corruption, not malicious tampering. Close Windows applications before backup.
Never upload these archives or store them on an untrusted device.
"""
from __future__ import annotations

import ctypes
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import posixpath
import re
import shutil
import stat
import tarfile
import tempfile

PROFILE = re.compile(r"[a-z][a-z0-9-]{0,63}")
SCHEMA = 2
LEGACY_SCHEMA = 1
MAX_OMITTED_DEVICE_LINKS = 64
MAX_ENTRIES = 200_000
MAX_FILE_BYTES = 50 * 1024**3
MAX_TOTAL_BYTES = 200 * 1024**3
MAX_ARCHIVE_BYTES = 250 * 1024**3
MAX_MANIFEST_BYTES = 32 * 1024**2
CHUNK = 1024 * 1024


class _HashingReader:
    def __init__(self, stream):
        self.stream = stream
        self.digest = hashlib.sha256()
        self.count = 0

    def read(self, size=-1):
        chunk = self.stream.read(size)
        self.digest.update(chunk)
        self.count += len(chunk)
        return chunk


def _profile(value: str) -> str:
    if not isinstance(value, str) or not PROFILE.fullmatch(value):
        raise ValueError("Profile must use lowercase letters, digits and hyphens")
    return value


def _prefix_parent(data_home: Path, create: bool) -> Path:
    data_home = Path(data_home)
    if not data_home.is_absolute():
        raise ValueError("Data home must be absolute")
    if create:
        data_home.mkdir(mode=0o700, parents=True, exist_ok=True)
    root = data_home.resolve(strict=True)
    info = root.lstat()
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.geteuid() or info.st_mode & 0o022:
        raise ValueError("Wine data home must be a private user-owned directory")
    current = root
    for component in ("localzet", "windows", "prefixes"):
        current = current / component
        try:
            info = current.lstat()
        except FileNotFoundError:
            if not create:
                raise
            current.mkdir(mode=0o700)
            info = current.lstat()
        if (not stat.S_ISDIR(info.st_mode) or stat.S_ISLNK(info.st_mode)
                or info.st_uid != os.geteuid() or info.st_mode & 0o022):
            raise ValueError("Wine prefix directory is not a private user-owned directory")
    return current


def _prefix_path(data_home: Path, profile: str, create_parent: bool = False) -> Path:
    parent = _prefix_parent(data_home, create_parent)
    prefix = parent / _profile(profile)
    info = prefix.lstat()
    if (not stat.S_ISDIR(info.st_mode) or stat.S_ISLNK(info.st_mode)
            or info.st_uid != os.geteuid() or info.st_mode & 0o022):
        raise ValueError("Wine prefix must be a private user-owned directory, not a symlink")
    return prefix


def _validate_prefix(prefix: Path) -> None:
    for name in ("system.reg", "user.reg"):
        path = prefix / name
        info = path.lstat()
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid():
            raise ValueError(f"Wine prefix is missing a regular user-owned {name}")


def prefix_exists(data_home: Path, profile: str) -> bool:
    try:
        prefix = _prefix_path(data_home, profile)
    except FileNotFoundError:
        return False
    _validate_prefix(prefix)
    return True


def _safe_relative(value: str) -> str:
    if (not isinstance(value, str) or not value or value.startswith("/")
            or "\\" in value or "\x00" in value):
        raise ValueError("Archive contains an unsafe relative path")
    parts = value.split("/")
    if any(part in ("", ".", "..") for part in parts):
        raise ValueError("Archive path traversal is not allowed")
    return value


def _inside(prefix: Path, path: Path) -> bool:
    root = os.path.realpath(prefix)
    resolved = os.path.realpath(path)
    try:
        return os.path.commonpath((root, resolved)) == root and not Path(resolved).is_symlink()
    except ValueError:
        return False


def _is_wine_host_device_mapping(relative: str, target: str) -> bool:
    """Recognize only Wine's canonical host-device mappings, which are omitted."""
    match = re.fullmatch(r"dosdevices/com([1-9][0-9]{0,2})", relative)
    if match:
        port = int(match.group(1)) - 1
        return port <= 255 and target == f"/dev/ttyS{port}"
    match = re.fullmatch(r"dosdevices/lpt([1-9][0-9]{0,2})", relative)
    if match:
        port = int(match.group(1)) - 1
        return port <= 255 and target == f"/dev/lp{port}"
    if relative != "dosdevices/d::":
        return False
    # Wine's D: optical-drive mapping is host-specific. Never copy it into a
    # portable archive; accept only conventional optical device names.
    return (
        target in {"/dev/cdrom", "/dev/dvd", "/dev/cdrw", "/dev/dvdrw"}
        or bool(re.fullmatch(r"/dev/sr[0-9]{1,3}", target))
    )


def _validate_link(prefix: Path, relative: str, target: str) -> None:
    _safe_relative(relative)
    if not isinstance(target, str) or not target or "\x00" in target or "\\" in target:
        raise ValueError("Wine prefix contains an invalid symlink target")
    # Wine's standard Z: mapping deliberately exposes the host filesystem.
    # Preserve it as a symlink, never follow it while archiving or restoring.
    if relative == "dosdevices/z:" and target == "/":
        return
    if target.startswith("/"):
        raise ValueError(f"Wine prefix symlink {relative!r} -> {target!r} escapes the prefix directory")
    candidate = posixpath.normpath(posixpath.join(posixpath.dirname(relative), target))
    if candidate == ".." or candidate.startswith("../") or candidate.startswith("/"):
        raise ValueError(f"Wine prefix symlink {relative!r} -> {target!r} escapes the prefix directory")
    if not _inside(prefix, prefix / relative):
        raise ValueError(f"Wine prefix symlink {relative!r} -> {target!r} escapes the prefix directory")


def _hash_file(path: Path, expected: os.stat_result) -> str:
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
    fd = os.open(path, flags)
    digest = hashlib.sha256()
    try:
        actual = os.fstat(fd)
        if (not stat.S_ISREG(actual.st_mode)
                or (actual.st_dev, actual.st_ino, actual.st_size, actual.st_mtime_ns)
                != (expected.st_dev, expected.st_ino, expected.st_size, expected.st_mtime_ns)):
            raise ValueError("Wine prefix changed while it was being backed up")
        with os.fdopen(fd, "rb", closefd=False) as stream:
            while chunk := stream.read(CHUNK):
                digest.update(chunk)
        after = os.fstat(fd)
        if (after.st_size, after.st_mtime_ns) != (actual.st_size, actual.st_mtime_ns):
            raise ValueError("Wine prefix changed while it was being backed up")
    finally:
        os.close(fd)
    return digest.hexdigest()


def _collect(prefix: Path) -> tuple[list[dict], int, list[dict]]:
    entries: list[dict] = []
    omitted_device_links: list[dict] = []
    total = 0
    for current, dirnames, filenames in os.walk(prefix, topdown=True, followlinks=False):
        base = Path(current)
        dirnames.sort()
        filenames.sort()
        for name in list(dirnames):
            path = base / name
            relative = _safe_relative(path.relative_to(prefix).as_posix())
            info = path.lstat()
            if stat.S_ISLNK(info.st_mode):
                dirnames.remove(name)
                target = os.readlink(path)
                if _is_wine_host_device_mapping(relative, target):
                    omitted_device_links.append({"path": relative, "target": target})
                    continue
                _validate_link(prefix, relative, target)
                entries.append({"path": relative, "type": "symlink", "mode": 0o777,
                                "size": 0, "mtime": int(info.st_mtime), "target": target})
            elif stat.S_ISDIR(info.st_mode):
                entries.append({"path": relative, "type": "dir",
                                "mode": stat.S_IMODE(info.st_mode) & 0o755,
                                "size": 0, "mtime": int(info.st_mtime)})
            else:
                raise ValueError("Wine prefix contains a special filesystem object")
        for name in filenames:
            path = base / name
            relative = _safe_relative(path.relative_to(prefix).as_posix())
            info = path.lstat()
            if stat.S_ISLNK(info.st_mode):
                target = os.readlink(path)
                if _is_wine_host_device_mapping(relative, target):
                    omitted_device_links.append({"path": relative, "target": target})
                    continue
                _validate_link(prefix, relative, target)
                entries.append({"path": relative, "type": "symlink", "mode": 0o777,
                                "size": 0, "mtime": int(info.st_mtime), "target": target})
            elif stat.S_ISREG(info.st_mode):
                if info.st_size > MAX_FILE_BYTES:
                    raise ValueError("A Wine prefix file exceeds the backup size limit")
                total += info.st_size
                if total > MAX_TOTAL_BYTES:
                    raise ValueError("Wine prefix exceeds the backup size limit")
                entries.append({"path": relative, "type": "file",
                                "mode": stat.S_IMODE(info.st_mode) & 0o755,
                                "size": info.st_size, "mtime": int(info.st_mtime),
                                "sha256": _hash_file(path, info)})
            else:
                raise ValueError("Wine prefix contains a special filesystem object")
        if len(entries) + len(omitted_device_links) > MAX_ENTRIES or len(omitted_device_links) > MAX_OMITTED_DEVICE_LINKS:
            raise ValueError("Wine prefix contains too many filesystem entries or device mappings")
    paths = {entry["path"]: entry["type"] for entry in entries}
    for entry in entries:
        parent = PurePosixPath(entry["path"]).parent
        while str(parent) != ".":
            if paths.get(str(parent)) != "dir":
                raise ValueError("Wine prefix has a missing or non-directory parent")
            parent = parent.parent
    for required in ("system.reg", "user.reg"):
        if paths.get(required) != "file":
            raise ValueError(f"Wine prefix is missing {required}")
    return entries, total, omitted_device_links


def _tar_info(name: str, entry: dict) -> tarfile.TarInfo:
    info = tarfile.TarInfo(name)
    info.mode = entry["mode"]
    info.mtime = entry["mtime"]
    info.uid = 0
    info.gid = 0
    info.uname = ""
    info.gname = ""
    info.size = entry["size"]
    if entry["type"] == "dir":
        info.type = tarfile.DIRTYPE
    elif entry["type"] == "symlink":
        info.type = tarfile.SYMTYPE
        info.linkname = entry["target"]
    else:
        info.type = tarfile.REGTYPE
    return info


def _rename_noreplace(source: Path, destination: Path) -> None:
    libc = ctypes.CDLL(None, use_errno=True)
    renameat2 = getattr(libc, "renameat2", None)
    if renameat2 is None:
        raise RuntimeError("Kernel renameat2(RENAME_NOREPLACE) is required for safe atomic backup/restore")
    renameat2.argtypes = (ctypes.c_int, ctypes.c_char_p, ctypes.c_int, ctypes.c_char_p, ctypes.c_uint)
    renameat2.restype = ctypes.c_int
    result = renameat2(-100, os.fsencode(source), -100, os.fsencode(destination), 1)
    if result != 0:
        code = ctypes.get_errno()
        raise OSError(code, os.strerror(code), str(destination))


def backup_prefix(data_home: Path, profile: str, destination: Path) -> dict:
    profile = _profile(profile)
    prefix = _prefix_path(data_home, profile)
    _validate_prefix(prefix)
    entries, total, omitted_device_links = _collect(prefix)
    destination = Path(destination)
    if not destination.is_absolute():
        raise ValueError("Backup destination must be an absolute path")
    parent = destination.parent.resolve(strict=True)
    if not parent.is_dir() or not os.access(parent, os.W_OK):
        raise ValueError("Backup destination directory is not writable")
    destination = parent / destination.name
    if not destination.name or os.path.lexists(destination):
        raise FileExistsError("Backup destination already exists; refusing to overwrite")
    fd, temporary_name = tempfile.mkstemp(prefix=".localzet-wine-backup-", suffix=".tmp", dir=parent)
    temporary = Path(temporary_name)
    try:
        with os.fdopen(fd, "w+b") as raw:
            manifest = {
                "schema": SCHEMA,
                "profile": profile,
                "created_utc": datetime.now(timezone.utc).isoformat(),
                "entries": entries,
                "total_bytes": total,
                "omitted_device_links": omitted_device_links,
            }
            encoded = json.dumps(manifest, ensure_ascii=False, sort_keys=True,
                                separators=(",", ":")).encode("utf-8")
            if len(encoded) > MAX_MANIFEST_BYTES:
                raise ValueError("Wine prefix manifest exceeds the size limit")
            with tarfile.open(fileobj=raw, mode="w:gz", compresslevel=1) as archive:
                manifest_info = tarfile.TarInfo("manifest.json")
                manifest_info.mode = 0o600
                manifest_info.size = len(encoded)
                archive.addfile(manifest_info, __import__("io").BytesIO(encoded))
                for entry in entries:
                    name = "prefix/" + entry["path"]
                    info = _tar_info(name, entry)
                    path = prefix / entry["path"]
                    if entry["type"] == "dir":
                        actual = path.lstat()
                        if not stat.S_ISDIR(actual.st_mode) or stat.S_ISLNK(actual.st_mode):
                            raise ValueError("Wine prefix changed while it was being backed up")
                        archive.addfile(info)
                    elif entry["type"] == "symlink":
                        actual = path.lstat()
                        if not stat.S_ISLNK(actual.st_mode) or os.readlink(path) != entry["target"]:
                            raise ValueError("Wine prefix changed while it was being backed up")
                        archive.addfile(info)
                    else:
                        flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
                        file_fd = os.open(path, flags)
                        try:
                            actual = os.fstat(file_fd)
                            if not stat.S_ISREG(actual.st_mode) or actual.st_size != entry["size"]:
                                raise ValueError("Wine prefix changed while it was being backed up")
                            with os.fdopen(file_fd, "rb", closefd=False) as stream:
                                reader = _HashingReader(stream)
                                archive.addfile(info, reader)
                            after = os.fstat(file_fd)
                            if (reader.count != entry["size"] or reader.digest.hexdigest() != entry["sha256"]
                                    or (after.st_size, after.st_mtime_ns) != (actual.st_size, actual.st_mtime_ns)):
                                raise ValueError("Wine prefix changed while it was being backed up")
                        finally:
                            os.close(file_fd)
            raw.flush()
            os.fsync(raw.fileno())
        _rename_noreplace(temporary, destination)
    except Exception:
        temporary.unlink(missing_ok=True)
        raise
    return {"operation": "backup", "path": str(destination), "entries": len(entries), "bytes": total,
            "omitted_device_links": len(omitted_device_links)}


def _validate_manifest(data: dict) -> tuple[dict[str, dict], int, list[dict]]:
    legacy_keys = {"schema", "profile", "created_utc", "entries", "total_bytes"}
    current_keys = legacy_keys | {"omitted_device_links"}
    if not isinstance(data, dict):
        raise ValueError("Wine backup manifest has an invalid shape")
    schema = data.get("schema")
    if (not isinstance(schema, int) or isinstance(schema, bool)
            or (schema == LEGACY_SCHEMA and set(data) != legacy_keys)
            or (schema == SCHEMA and set(data) != current_keys)
            or schema not in (LEGACY_SCHEMA, SCHEMA)):
        raise ValueError("Unsupported Wine backup schema or manifest shape")
    omitted_device_links = [] if schema == LEGACY_SCHEMA else data["omitted_device_links"]
    if (not isinstance(omitted_device_links, list)
            or len(omitted_device_links) > MAX_OMITTED_DEVICE_LINKS):
        raise ValueError("Wine backup omitted-device list is invalid")
    _profile(data["profile"])
    if not isinstance(data["created_utc"], str):
        raise ValueError("Wine backup timestamp is invalid")
    entries = data["entries"]
    if not isinstance(entries, list) or len(entries) > MAX_ENTRIES:
        raise ValueError("Wine backup entry list is invalid")
    expected: dict[str, dict] = {}
    total = 0
    for entry in entries:
        if not isinstance(entry, dict):
            raise ValueError("Wine backup entry is invalid")
        kind = entry.get("type")
        required = ({"path", "type", "mode", "size", "mtime", "sha256"} if kind == "file"
                    else {"path", "type", "mode", "size", "mtime"} if kind == "dir"
                    else {"path", "type", "mode", "size", "mtime", "target"} if kind == "symlink"
                    else set())
        if not required or set(entry) != required:
            raise ValueError("Wine backup entry has an invalid shape")
        path = _safe_relative(entry["path"])
        if path in expected:
            raise ValueError("Wine backup contains duplicate paths")
        mode, size, mtime = entry["mode"], entry["size"], entry["mtime"]
        if (not isinstance(mode, int) or isinstance(mode, bool) or mode < 0 or mode > 0o777
                or not isinstance(size, int) or isinstance(size, bool) or size < 0
                or not isinstance(mtime, int) or isinstance(mtime, bool)):
            raise ValueError("Wine backup metadata is invalid")
        if kind == "file":
            digest = entry["sha256"]
            if not isinstance(digest, str) or not re.fullmatch(r"[0-9a-f]{64}", digest):
                raise ValueError("Wine backup file checksum is invalid")
            if size > MAX_FILE_BYTES:
                raise ValueError("Wine backup file exceeds the size limit")
            total += size
        elif kind == "dir" and size != 0:
            raise ValueError("Wine backup directory size is invalid")
        elif kind == "symlink":
            if size != 0 or not isinstance(entry["target"], str):
                raise ValueError("Wine backup symlink metadata is invalid")
        expected[path] = entry
    seen_omitted = set()
    for omitted in omitted_device_links:
        if not isinstance(omitted, dict) or set(omitted) != {"path", "target"}:
            raise ValueError("Wine backup omitted-device entry has an invalid shape")
        path = _safe_relative(omitted["path"])
        parent = str(PurePosixPath(path).parent)
        if (path in expected or path in seen_omitted
                or expected.get(parent, {}).get("type") != "dir"
                or not _is_wine_host_device_mapping(path, omitted["target"])):
            raise ValueError("Wine backup contains an invalid omitted host-device mapping")
        seen_omitted.add(path)
    if total > MAX_TOTAL_BYTES or data["total_bytes"] != total:
        raise ValueError("Wine backup total size does not match its manifest")
    for path in expected:
        parent = PurePosixPath(path).parent
        while str(parent) != ".":
            parent_entry = expected.get(str(parent))
            if not parent_entry or parent_entry["type"] != "dir":
                raise ValueError("Wine backup has a missing or non-directory parent")
            parent = parent.parent
    for required in ("system.reg", "user.reg"):
        if expected.get(required, {}).get("type") != "file":
            raise ValueError(f"Wine backup is missing {required}")
    return expected, total, omitted_device_links


def restore_prefix(data_home: Path, archive_path: Path, profile: str) -> dict:
    profile = _profile(profile)
    archive_path = Path(archive_path)
    info = archive_path.lstat()
    if not stat.S_ISREG(info.st_mode) or info.st_size > MAX_ARCHIVE_BYTES:
        raise ValueError("Wine backup must be a regular file within the archive size limit")
    archive_path = archive_path.resolve(strict=True)
    parent = _prefix_parent(data_home, create=True)
    destination = parent / profile
    if os.path.lexists(destination):
        raise FileExistsError("Wine profile already exists; restore never overwrites a profile")
    temporary = Path(tempfile.mkdtemp(prefix=".localzet-wine-restore-", dir=parent))
    try:
        with tarfile.open(archive_path, mode="r:gz") as archive:
            members = archive.getmembers()
            if len(members) > MAX_ENTRIES + 1:
                raise ValueError("Wine backup contains too many archive entries")
            by_name = {}
            for member in members:
                if member.name in by_name:
                    raise ValueError("Wine backup contains duplicate archive names")
                by_name[member.name] = member
            manifest_member = by_name.get("manifest.json")
            if not manifest_member or not manifest_member.isreg() or manifest_member.size > MAX_MANIFEST_BYTES:
                raise ValueError("Wine backup manifest is missing or too large")
            manifest_stream = archive.extractfile(manifest_member)
            if manifest_stream is None:
                raise ValueError("Wine backup manifest cannot be read")
            encoded = manifest_stream.read(MAX_MANIFEST_BYTES + 1)
            if len(encoded) > MAX_MANIFEST_BYTES:
                raise ValueError("Wine backup manifest exceeds the size limit")
            manifest = json.loads(encoded.decode("utf-8"))
            expected, total, omitted_device_links = _validate_manifest(manifest)
            wanted_names = {"manifest.json"} | {"prefix/" + path for path in expected}
            if set(by_name) != wanted_names:
                raise ValueError("Wine backup contains missing or unexpected archive members")
            files_written = 0
            for path, entry in expected.items():
                member = by_name["prefix/" + path]
                kind = entry["type"]
                if ((kind == "file" and not member.isreg())
                        or (kind == "dir" and not member.isdir())
                        or (kind == "symlink" and not member.issym())):
                    raise ValueError("Wine backup member type does not match its manifest")
                if kind in ("dir", "symlink") and member.size != 0:
                    raise ValueError("Wine backup non-file member has an unexpected size")
                if kind == "symlink":
                    _validate_link(temporary, path, entry["target"])
                    if member.linkname != entry["target"]:
                        raise ValueError("Wine backup symlink target does not match its manifest")
                elif member.size != entry["size"]:
                    raise ValueError("Wine backup member size does not match its manifest")
            directories = sorted(
                ((path, entry) for path, entry in expected.items() if entry["type"] == "dir"),
                key=lambda item: (item[0].count("/"), item[0]))
            for path, entry in directories:
                target = temporary / path
                target.mkdir(mode=0o700)
                os.chmod(target, entry["mode"] & 0o755)
            for path, entry in expected.items():
                if entry["type"] != "file":
                    continue
                member = by_name["prefix/" + path]
                target = temporary / path
                fd = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL |
                             getattr(os, "O_NOFOLLOW", 0), entry["mode"] & 0o755)
                digest = hashlib.sha256()
                count = 0
                source = archive.extractfile(member)
                if source is None:
                    os.close(fd)
                    raise ValueError("Wine backup file content cannot be read")
                try:
                    with os.fdopen(fd, "wb") as output:
                        while chunk := source.read(CHUNK):
                            count += len(chunk)
                            if count > entry["size"] or count > MAX_FILE_BYTES:
                                raise ValueError("Wine backup file exceeds its declared size")
                            digest.update(chunk)
                            output.write(chunk)
                        output.flush()
                        os.fchmod(output.fileno(), entry["mode"] & 0o755)
                        os.fsync(output.fileno())
                finally:
                    source.close()
                if count != entry["size"] or digest.hexdigest() != entry["sha256"]:
                    raise ValueError("Wine backup file checksum mismatch")
                os.utime(target, (entry["mtime"], entry["mtime"]))
                files_written += count
            if files_written != total:
                raise ValueError("Wine backup extracted byte count does not match its manifest")
            for path, entry in expected.items():
                if entry["type"] != "symlink":
                    continue
                target = temporary / path
                os.symlink(entry["target"], target)
            for path, entry in expected.items():
                if entry["type"] == "symlink":
                    _validate_link(temporary, path, entry["target"])
            for name in ("system.reg", "user.reg"):
                target = temporary / name
                info = target.lstat()
                if not stat.S_ISREG(info.st_mode):
                    raise ValueError(f"Restored Wine prefix is missing a regular {name}")
            for path, entry in sorted(directories, key=lambda item: (-item[0].count("/"), item[0])):
                target = temporary / path
                os.chmod(target, entry["mode"] & 0o755)
                os.utime(target, (entry["mtime"], entry["mtime"]))
        _rename_noreplace(temporary, destination)
    except Exception:
        shutil.rmtree(temporary, ignore_errors=True)
        raise
    return {"operation": "restore", "profile": profile, "path": str(destination),
            "entries": len(expected), "bytes": total,
            "omitted_device_links": len(omitted_device_links)}

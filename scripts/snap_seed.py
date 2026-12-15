#!/usr/bin/env python3
"""Maintain asserted snaps in a prepared root filesystem's first-boot seed."""

from __future__ import annotations

import argparse
import hashlib
import os
import posixpath
import re
import shutil
import stat
import subprocess
import tempfile
from contextlib import contextmanager
from pathlib import Path

import yaml


class SeedError(ValueError):
    pass


def _regular_file(path: Path, label: str) -> None:
    if path.is_symlink() or not path.is_file() or path.stat().st_size == 0:
        raise SeedError(f"{label} must be a non-empty regular file")


def _directory(path: Path) -> None:
    if path.is_symlink() or (path.exists() and not path.is_dir()):
        raise SeedError(f"Unsafe snap seed directory: {path}")
    path.mkdir(parents=True, exist_ok=True)


def add_snap(root: str | Path, snap_file: str | Path, assertion_file: str | Path,
             name: str, channel: str = "stable", classic: bool = False) -> None:
    if not re.fullmatch(r"[a-z0-9][a-z0-9+-]*", name):
        raise SeedError(f"Invalid snap name: {name!r}")
    if not re.fullmatch(r"(?:[a-z0-9-]+/)?(stable|candidate|beta|edge)", channel):
        raise SeedError(f"Invalid snap channel: {channel!r}")

    root_path = Path(root)
    snap_source = Path(snap_file)
    assertion_source = Path(assertion_file)
    _regular_file(snap_source, "Snap payload")
    _regular_file(assertion_source, "Snap assertion")
    if snap_source.suffix != ".snap" or assertion_source.suffix != ".assert":
        raise SeedError("Snap payload and assertion must use .snap and .assert extensions")
    if snap_source.stem != assertion_source.stem or not snap_source.stem.startswith(name + "_"):
        raise SeedError("Snap payload and assertion must have matching name and revision")

    seed_dir = root_path / "var/lib/snapd/seed"
    snaps_dir = seed_dir / "snaps"
    assertions_dir = seed_dir / "assertions"
    for path in (root_path / "var", root_path / "var/lib", root_path / "var/lib/snapd", seed_dir):
        if path.is_symlink() or (path.exists() and not path.is_dir()):
            raise SeedError(f"Unsafe snap seed path: {path}")
    _directory(snaps_dir)
    _directory(assertions_dir)

    manifest = seed_dir / "seed.yaml"
    if manifest.is_symlink() or (manifest.exists() and not manifest.is_file()):
        raise SeedError("Unsafe snap seed manifest")
    if manifest.exists():
        try:
            document = yaml.safe_load(manifest.read_text(encoding="utf-8"))
        except (OSError, yaml.YAMLError) as exc:
            raise SeedError(f"Cannot read snap seed manifest: {exc}") from exc
    else:
        document = {"snaps": []}
    if not isinstance(document, dict) or not isinstance(document.get("snaps"), list):
        raise SeedError("Snap seed manifest must contain a snaps list")
    if any(isinstance(entry, dict) and entry.get("name") == name for entry in document["snaps"]):
        raise SeedError(f"Snap {name!r} is already present in the seed manifest")

    snap_target = snaps_dir / snap_source.name
    assertion_target = assertions_dir / assertion_source.name
    if snap_target.exists() or snap_target.is_symlink() or assertion_target.exists() or assertion_target.is_symlink():
        raise SeedError("Snap seed payload or assertion already exists")

    entry = {"name": name, "channel": channel, "file": snap_source.name}
    if classic:
        entry["classic"] = True
    document["snaps"].append(entry)
    with tempfile.TemporaryDirectory(prefix="localzet-snap-seed-", dir=seed_dir) as temporary:
        staged = Path(temporary)
        staged_snap = staged / snap_source.name
        staged_assertion = staged / assertion_source.name
        shutil.copyfile(snap_source, staged_snap)
        shutil.copyfile(assertion_source, staged_assertion)
        os.chmod(staged_snap, 0o644)
        os.chmod(staged_assertion, 0o644)
        shutil.move(staged_snap, snap_target)
        shutil.move(staged_assertion, assertion_target)
        staged_manifest = staged / "seed.yaml"
        staged_manifest.write_text(
            yaml.safe_dump(document, allow_unicode=True, sort_keys=False), encoding="utf-8"
        )
        os.chmod(staged_manifest, 0o644)
        os.replace(staged_manifest, manifest)


def existing_seed_payload(root: str | Path, name: str) -> Path | None:
    """Inspect an existing signed-media seed without changing any files."""
    if not re.fullmatch(r"[a-z0-9][a-z0-9+-]*", name):
        raise SeedError("Invalid snap name")
    root_path = Path(root).resolve(strict=True)
    if root_path == Path("/") or not root_path.is_dir():
        raise SeedError("Expected a disposable rootfs, not the running host")
    seed = root_path / "var/lib/snapd/seed"
    for path in (root_path / "var", root_path / "var/lib", root_path / "var/lib/snapd", seed,
                 seed / "snaps", seed / "assertions"):
        if path.is_symlink() or (path.exists() and not path.is_dir()):
            raise SeedError(f"Unsafe existing seed path: {path}")
    manifest = seed / "seed.yaml"
    if manifest.is_symlink():
        raise SeedError("Unsafe snap seed manifest")
    if not manifest.exists():
        return None
    _regular_file(manifest, "Snap seed manifest")
    document = yaml.safe_load(manifest.read_text(encoding="utf-8"))
    if not isinstance(document, dict) or not isinstance(document.get("snaps"), list):
        raise SeedError("Snap seed manifest must contain a snaps list")
    names = set()
    selected = None
    for entry in document["snaps"]:
        if not isinstance(entry, dict):
            raise SeedError("Malformed existing seed entry")
        entry_name = entry.get("name")
        filename = entry.get("file")
        if not isinstance(entry_name, str) or not isinstance(filename, str):
            raise SeedError("Existing seed entry lacks name or file")
        if entry_name in names:
            raise SeedError(f"Duplicate snap name in existing seed: {entry_name}")
        names.add(entry_name)
        if not re.fullmatch(r"[A-Za-z0-9+_.-]+\.snap", filename):
            raise SeedError(f"Unsafe existing seed payload name: {filename!r}")
        payload = seed / "snaps" / filename
        _regular_file(payload, "Existing snap payload")
        if entry_name == name:
            if entry.get("unasserted", False) is not False or entry.get("devmode", False) is not False:
                raise SeedError(f"{name} must be asserted and not in devmode")
            if not re.fullmatch(re.escape(name) + r"_[0-9]+\.snap", filename):
                raise SeedError(f"{name} has no asserted revision filename")
            selected = payload
    return selected


def verify_existing_seed(root: str | Path, name: str) -> Path:
    payload = existing_seed_payload(root, name)
    if payload is None:
        raise SeedError(f"Verified upstream Live seed lacks {name}")
    seed = payload.parent.parent
    # Snapd verifies the assertion chain, payload digests, bases and content
    # providers. No running snapd state is changed and no network is needed.
    for assertion in (seed / "assertions").iterdir():
        _regular_file(assertion, "Existing snap assertion")
    subprocess.run(["snap", "debug", "validate-seed", str(seed / "seed.yaml")],
                   check=True, timeout=300)
    return payload


LIVE_INSTALLER_SNAPS = ("ubuntu-desktop-bootstrap", "ubuntu-desktop-installer", "subiquity")
PREVIEW_FORBIDDEN_PATHS = (
    "autoinstall.yaml",
    "usr/bin/localzet-installer",
    "usr/lib/localzet/localzet-installer.py",
    "usr/lib/localzet/localzet_installer_contract.py",
    "usr/lib/localzet/localzet-installer-helper",
    "usr/lib/localzet/install-desktop-bootstrap.sh",
    "usr/lib/localzet/vm-install-test.sh",
    "usr/lib/systemd/system/localzet-install-test.service",
    "usr/share/applications/com.localzet.installer.desktop",
    "usr/share/dbus-1/services/com.localzet.installer.service",
    "etc/sudoers.d/localzet-installer",
)


def _preview_root(root: str | Path) -> Path:
    root_path = Path(root).resolve(strict=True)
    if root_path == Path("/") or not root_path.is_dir():
        raise SeedError("Expected a disposable rootfs, not the running host")
    cloud_init_marker = root_path / "etc/cloud/cloud-init.disabled"
    if cloud_init_marker.is_symlink() or not cloud_init_marker.is_file():
        raise SeedError("The Live preview must disable cloud-init")
    return root_path


def _preview_entry(fd: int, name: str) -> os.stat_result | None:
    try:
        return os.stat(name, dir_fd=fd, follow_symlinks=False)
    except FileNotFoundError:
        return None


def _preview_mount_id(fd: int) -> int:
    # Unlike st_dev, Linux mount IDs also identify same-filesystem bind mounts.
    with open(f"/proc/self/fdinfo/{fd}", encoding="ascii") as info:
        for line in info:
            key, _, value = line.partition(":")
            if key == "mnt_id" and value.strip().isdigit():
                return int(value)
    raise SeedError("Cannot verify Live preview directory mount identity")


@contextmanager
def _preview_directory(root: Path, relative: str):
    """Open fixed copied-root components without traversing links or mounts."""
    path = Path(relative)
    if path.is_absolute() or ".." in path.parts:
        raise SeedError("Installer paths must stay inside the Live preview root")
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    fd = os.open(root, flags)
    try:
        for part in path.parts:
            entry = _preview_entry(fd, part)
            if entry is None:
                yield None
                return
            if not stat.S_ISDIR(entry.st_mode):
                kind = "symlink" if stat.S_ISLNK(entry.st_mode) else "not a directory"
                raise SeedError(f"Unsafe Live preview directory {relative}: {kind}")
            child = os.open(part, flags, dir_fd=fd)
            try:
                if not os.path.samestat(os.fstat(child), entry):
                    raise SeedError(f"Live preview directory changed: {relative}")
                if _preview_mount_id(child) != _preview_mount_id(fd):
                    raise SeedError(f"Mounted Live preview directory: {relative}")
            except BaseException:
                os.close(child)
                raise
            os.close(fd)
            fd = child
        yield fd
    finally:
        os.close(fd)


def _assert_same_preview_entry(fd: int, name: str, expected: os.stat_result) -> None:
    current = _preview_entry(fd, name)
    if current is None or not os.path.samestat(current, expected) or current.st_mode != expected.st_mode:
        raise SeedError(f"Installer artifact changed during Live preview build: {name}")


def _installer_wrapper_namespace(name: str, entry: str) -> bool:
    return entry == name or entry.startswith(name + ".")


def _known_installer_wrapper(name: str, entry: str) -> bool:
    return entry == name or re.fullmatch(re.escape(name) + r"\.[a-zA-Z0-9]+(?:-[a-zA-Z0-9]+)*", entry) is not None


def verify_preview_has_no_installer(root: str | Path) -> None:
    """Fail if a prepared preview can launch any of the built-in installers."""
    root_path = _preview_root(root)
    for relative in PREVIEW_FORBIDDEN_PATHS:
        path = root_path / relative
        if path.exists() or path.is_symlink():
            raise SeedError(f"Installer artifact forbidden in Live preview: {relative}")
    for name in LIVE_INSTALLER_SNAPS:
        if existing_seed_payload(root_path, name) is not None:
            raise SeedError(f"Installer seed entry forbidden in Live preview: {name}")
        for relative in ("var/lib/snapd/seed/snaps", "var/lib/snapd/snaps"):
            directory = root_path / relative
            if directory.is_symlink() or (directory.exists() and not directory.is_dir()):
                raise SeedError(f"Unsafe preview snap directory: {relative}")
            if any(directory.glob(f"{name}_*.snap")):
                raise SeedError(f"Installer snap payload forbidden in Live preview: {relative}/{name}")
        for relative in (
            f"usr/bin/{name}",
            f"usr/sbin/{name}",
            f"etc/xdg/autostart/{name}.desktop",
            f"usr/share/applications/{name}.desktop",
        ):
            path = root_path / relative
            if path.exists() or path.is_symlink():
                raise SeedError(f"Installer launcher forbidden in Live preview: {relative}")
        with _preview_directory(root_path, "snap") as snap_dir:
            if snap_dir is not None and _preview_entry(snap_dir, name) is not None:
                raise SeedError(f"Installer launcher forbidden in Live preview: snap/{name}")
        with _preview_directory(root_path, "snap/bin") as bin_dir:
            if bin_dir is not None and any(_installer_wrapper_namespace(name, entry)
                                           for entry in os.listdir(bin_dir)):
                raise SeedError(f"Installer launcher forbidden in Live preview: snap/bin/{name}")
        desktop_name = f"{name}_{name}.desktop"
        with _preview_directory(root_path, "var/lib/snapd/desktop/applications") as apps_dir:
            if apps_dir is not None and _preview_entry(apps_dir, desktop_name) is not None:
                raise SeedError(f"Installer desktop launcher forbidden in Live preview: {desktop_name}")


def _payload_digest(path: str | Path, *, dir_fd: int | None = None) -> bytes:
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=dir_fd)
    with os.fdopen(fd, "rb") as blob:
        if not stat.S_ISREG(os.fstat(blob.fileno()).st_mode):
            raise SeedError(f"Installer blob is not a regular file: {path}")
        return hashlib.file_digest(blob, "sha256").digest()


def _remove_installed_seed_blobs(root_path: Path, payloads: list[Path]) -> None:
    """Remove only installed copies or aliases of the manifest-identified snaps."""
    relative = "var/lib/snapd/snaps"
    directory = root_path / relative
    if directory.is_symlink() or (directory.exists() and not directory.is_dir()):
        raise SeedError(f"Unsafe preview snap directory: {relative}")
    if not directory.exists():
        return
    directory_fd = os.open(directory, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        verified = []
        for payload in payloads:
            name = payload.name
            try:
                entry = os.stat(name, dir_fd=directory_fd, follow_symlinks=False)
            except FileNotFoundError:
                continue
            if stat.S_ISLNK(entry.st_mode):
                # Live preseeding can leave an absolute guest link or a relative
                # link. Compare its text only; never resolve it against the host.
                link = os.readlink(name, dir_fd=directory_fd)
                target = posixpath.normpath(posixpath.join("/" + relative, link))
                if target != "/" + payload.relative_to(root_path).as_posix():
                    raise SeedError(f"Unexpected installed installer snap symlink: {relative}/{name}")
                kind = "seed symlink"
            elif stat.S_ISREG(entry.st_mode):
                source = payload.lstat()
                if (entry.st_dev, entry.st_ino) == (source.st_dev, source.st_ino):
                    kind = "seed hardlink"
                elif (entry.st_size == source.st_size and
                      _payload_digest(name, dir_fd=directory_fd) == _payload_digest(payload)):
                    kind = "identical seed copy"
                else:
                    raise SeedError(f"Installed installer snap differs from the seed: {relative}/{name}")
            else:
                raise SeedError(f"Unexpected installed installer snap type: {relative}/{name}")
            verified.append((name, entry, kind))
        for name, entry, kind in verified:
            current = os.stat(name, dir_fd=directory_fd, follow_symlinks=False)
            if (current.st_dev, current.st_ino, current.st_mode, current.st_size, current.st_mtime_ns) != (
                    entry.st_dev, entry.st_ino, entry.st_mode, entry.st_size, entry.st_mtime_ns):
                raise SeedError(f"Installed installer snap changed during preview build: {relative}/{name}")
            os.unlink(name, dir_fd=directory_fd)
            print(f"PASS: removed installer {kind} {relative}/{name}")
    finally:
        os.close(directory_fd)


def _remove_installer_mount_skeleton(root: Path, name: str, revision: str) -> None:
    relative = f"snap/{name}"
    with _preview_directory(root, "snap") as snap_dir:
        if snap_dir is None:
            return
        with _preview_directory(root, relative) as mount_dir:
            if mount_dir is None:
                return
            entries = set(os.listdir(mount_dir))
            if entries - {revision, "current"}:
                raise SeedError(f"Unexpected entries in installer mount skeleton: {relative}")
            current = _preview_entry(mount_dir, "current")
            if current is not None and (not stat.S_ISLNK(current.st_mode)
                                        or os.readlink("current", dir_fd=mount_dir) != revision):
                raise SeedError(f"Unexpected current link in installer mount skeleton: {relative}")
            with _preview_directory(root, f"{relative}/{revision}") as revision_dir:
                if revision_dir is not None and os.listdir(revision_dir):
                    raise SeedError(f"Nonempty installer mount skeleton: {relative}/{revision}")
                # rmdir also fails closed if a path has become mounted or nonempty.
                if revision_dir is not None:
                    _assert_same_preview_entry(mount_dir, revision, os.fstat(revision_dir))
                    os.rmdir(revision, dir_fd=mount_dir)
            if current is not None:
                _assert_same_preview_entry(mount_dir, "current", current)
                os.unlink("current", dir_fd=mount_dir)
            _assert_same_preview_entry(snap_dir, name, os.fstat(mount_dir))
            os.rmdir(name, dir_fd=snap_dir)
            layout = ("empty revision directory" if revision_dir is not None else "no revision directory")
            if current is not None:
                layout += ", current revision symlink"
            print(f"PASS: removed installer mount skeleton {relative}/{revision} ({layout})", flush=True)


def _remove_installer_launchers(root: Path, name: str) -> None:
    with _preview_directory(root, "snap/bin") as bin_dir:
        if bin_dir is not None:
            for entry in sorted(os.listdir(bin_dir)):
                if not _installer_wrapper_namespace(name, entry):
                    continue
                info = _preview_entry(bin_dir, entry)
                if (not _known_installer_wrapper(name, entry) or info is None
                        or not stat.S_ISLNK(info.st_mode)
                        or os.readlink(entry, dir_fd=bin_dir) != "/usr/bin/snap"):
                    raise SeedError(f"Unexpected installer app wrapper type or target: snap/bin/{name}")
                _assert_same_preview_entry(bin_dir, entry, info)
                os.unlink(entry, dir_fd=bin_dir)
                print(f"PASS: removed installer app wrapper symlink snap/bin/{entry}", flush=True)

    desktop_name = f"{name}_{name}.desktop"
    with _preview_directory(root, "var/lib/snapd/desktop/applications") as apps_dir:
        if apps_dir is None:
            return
        info = _preview_entry(apps_dir, desktop_name)
        if info is None:
            return
        if not stat.S_ISREG(info.st_mode) or info.st_size > 64 * 1024:
            raise SeedError(f"Unexpected installer desktop launcher type or size: {desktop_name}")
        fd = os.open(desktop_name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=apps_dir)
        with os.fdopen(fd, "rb") as launcher:
            held = os.fstat(launcher.fileno())
            if not stat.S_ISREG(held.st_mode) or not os.path.samestat(held, info):
                raise SeedError(f"Installer desktop launcher changed: {desktop_name}")
            raw = launcher.read(64 * 1024 + 1)
        if len(raw) > 64 * 1024:
            raise SeedError(f"Unexpected installer desktop launcher size: {desktop_name}")
        try:
            lines = raw.decode("utf-8").splitlines()
        except UnicodeDecodeError as exc:
            raise SeedError(f"Unrecognized installer desktop launcher: {desktop_name}") from exc
        marker = f"X-SnapInstanceName={name}"
        execs = [line.partition("=")[2].split(" ", 1)[0] for line in lines if line.startswith("Exec=")]
        if (lines.count(marker) != 1
                or not any(a == "[Desktop Entry]" and b == marker for a, b in zip(lines, lines[1:]))
                or not execs
                or any(not cmd.startswith("/snap/bin/")
                       or not _known_installer_wrapper(name, cmd.removeprefix("/snap/bin/"))
                       for cmd in execs)):
            raise SeedError(f"Unrecognized installer desktop launcher: {desktop_name}")
        _assert_same_preview_entry(apps_dir, desktop_name, info)
        os.unlink(desktop_name, dir_fd=apps_dir)
        print(f"PASS: removed installer Snapd desktop launcher {desktop_name}", flush=True)


def prepare_preview_seed(root: str | Path) -> None:
    """Remove only upstream installer payloads from a disposable, unbooted root."""
    root_path = _preview_root(root)
    payloads = {name: payload for name in LIVE_INSTALLER_SNAPS
                if (payload := existing_seed_payload(root_path, name)) is not None}
    if payloads:
        seed = root_path / "var/lib/snapd/seed"
        manifest = seed / "seed.yaml"
        document = yaml.safe_load(manifest.read_text(encoding="utf-8"))
        remaining = [entry for entry in document["snaps"] if entry["name"] not in payloads]
        filenames = {entry["file"] for entry in remaining}
        if any(payload.name in filenames for payload in payloads.values()):
            raise SeedError("An installer payload is also listed under another seed name")
        for name, payload in payloads.items():
            # existing_seed_payload has already checked the asserted <name>_<n>.snap filename.
            revision = payload.stem.removeprefix(name + "_")
            _remove_installer_mount_skeleton(root_path, name, revision)
            _remove_installer_launchers(root_path, name)
        _remove_installed_seed_blobs(root_path, list(payloads.values()))
        document["snaps"] = remaining
        # The root is disposable. A malformed seed or failed removal aborts the build.
        with tempfile.TemporaryDirectory(prefix="localzet-snap-seed-", dir=seed) as temporary:
            staged = Path(temporary) / "seed.yaml"
            staged.write_text(yaml.safe_dump(document, allow_unicode=True, sort_keys=False),
                              encoding="utf-8")
            staged.chmod(0o644)
            os.replace(staged, manifest)
        for payload in payloads.values():
            payload.unlink()
        # Keep assertions for unrelated snaps; assertions alone cannot run a snap.
        subprocess.run(["snap", "debug", "validate-seed", str(manifest)],
                       check=True, timeout=300)
    verify_preview_has_no_installer(root_path)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("rootfs")
    parser.add_argument("snap", nargs="?")
    parser.add_argument("assertion", nargs="?")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--verify-existing", action="store_true")
    mode.add_argument("--verify-absent", action="store_true")
    mode.add_argument("--prepare-preview", action="store_true")
    mode.add_argument("--verify-preview", action="store_true")
    parser.add_argument("--name")
    parser.add_argument("--channel", default="stable")
    parser.add_argument("--classic", action="store_true")
    args = parser.parse_args()
    try:
        if args.prepare_preview or args.verify_preview:
            if args.name is not None or args.snap is not None or args.assertion is not None:
                raise SeedError("The preview seed operation takes only a rootfs")
            if args.prepare_preview:
                prepare_preview_seed(args.rootfs)
            else:
                verify_preview_has_no_installer(args.rootfs)
            print("PASS: prepared Live preview has no installer artifacts")
            return
        if args.name is None:
            raise SeedError("Snap operation requires --name")
        if args.verify_existing or args.verify_absent:
            if args.snap is not None or args.assertion is not None:
                raise SeedError("Seed inspection cannot add a payload")
            if args.verify_existing:
                payload = verify_existing_seed(args.rootfs, args.name)
                print(f"PASS: preserved and validated upstream seed payload {payload.name}")
            else:
                if existing_seed_payload(args.rootfs, args.name) is not None:
                    raise SeedError(f"Live installer unexpectedly present in installed source: {args.name}")
                print(f"PASS: installed source has no {args.name} seed entry")
        else:
            if args.snap is None or args.assertion is None:
                raise SeedError("Snap payload and assertion are required")
            add_snap(args.rootfs, args.snap, args.assertion, args.name, args.channel, args.classic)
    except (OSError, SeedError, yaml.YAMLError, subprocess.SubprocessError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()

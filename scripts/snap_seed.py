#!/usr/bin/env python3
"""Add an asserted snap to a root filesystem's first-boot seed."""

from __future__ import annotations

import argparse
import os
import re
import shutil
import subprocess
import tempfile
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


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("rootfs")
    parser.add_argument("snap", nargs="?")
    parser.add_argument("assertion", nargs="?")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--verify-existing", action="store_true")
    mode.add_argument("--verify-absent", action="store_true")
    parser.add_argument("--name", required=True)
    parser.add_argument("--channel", default="stable")
    parser.add_argument("--classic", action="store_true")
    args = parser.parse_args()
    try:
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

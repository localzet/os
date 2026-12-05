#!/usr/bin/env python3
"""Add an asserted snap to a root filesystem's first-boot seed."""

from __future__ import annotations

import argparse
import os
import re
import shutil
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


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("rootfs")
    parser.add_argument("snap")
    parser.add_argument("assertion")
    parser.add_argument("--name", required=True)
    parser.add_argument("--channel", default="stable")
    parser.add_argument("--classic", action="store_true")
    args = parser.parse_args()
    try:
        add_snap(args.rootfs, args.snap, args.assertion, args.name, args.channel, args.classic)
    except (OSError, SeedError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()

#!/usr/bin/env python3
"""Fetch and inspect pinned official Telegram Desktop release assets."""
from __future__ import annotations
import argparse
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import posixpath
import re
import shutil
import tarfile
import tempfile
import urllib.request
from urllib.parse import urlparse

ROOT = Path(__file__).resolve().parents[1]
MANIFEST = ROOT / "config/upstream/telegram.json"
BASE = "https://github.com/telegramdesktop/tdesktop/releases/download"
MAX_ASSET_BYTES = 512 * 1024 * 1024
MAX_ARCHIVE_FILES = 250000
MAX_UNPACKED_BYTES = 4 * 1024 * 1024 * 1024
ALLOWED_REDIRECT_HOSTS = {"github.com", "release-assets.githubusercontent.com", "objects.githubusercontent.com"}


def validate_manifest(data: dict) -> dict:
    if data.get("schema") != 1 or data.get("project") != "telegramdesktop/tdesktop":
        raise ValueError("unexpected Telegram upstream manifest identity")
    version = data.get("version")
    if not isinstance(version, str) or not re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+", version):
        raise ValueError("invalid pinned Telegram version")
    tag = "v" + version
    if data.get("tag") != tag:
        raise ValueError("tag/version mismatch")
    if not re.fullmatch(r"[0-9a-f]{40}", data.get("source_commit", "")):
        raise ValueError("invalid upstream source commit")
    if data.get("source_commit_signature") != "unsigned":
        raise ValueError("manifest must disclose the unsigned upstream commit")
    assets = data.get("assets")
    if not isinstance(assets, dict) or set(assets) != {"linux-x64", "source"}:
        raise ValueError("unexpected Telegram asset set")
    expected_names = {
        "linux-x64": f"td-setup-linux-x64-{version}.tar.xz",
        "source": f"tdesktop-{version}-full.tar.gz",
    }
    for kind, asset in assets.items():
        if not isinstance(asset, dict) or asset.get("name") != expected_names[kind]:
            raise ValueError(f"unexpected {kind} asset")
        if asset.get("url") != f"{BASE}/{tag}/{expected_names[kind]}":
            raise ValueError(f"unexpected {kind} asset URL")
        if type(asset.get("size")) is not int or not 0 < asset["size"] <= MAX_ASSET_BYTES:
            raise ValueError(f"invalid {kind} asset size")
        if not re.fullmatch(r"[0-9a-f]{64}", asset.get("sha256", "")):
            raise ValueError(f"invalid {kind} SHA-256")
    license_data = data.get("license", {})
    if license_data.get("spdx") != "GPL-3.0-or-later" or license_data.get("exception") != "OpenSSL linking exception":
        raise ValueError("license metadata is incomplete")
    return data


def load_manifest() -> dict:
    return validate_manifest(json.loads(MANIFEST.read_text(encoding="utf-8")))


def _safe_member_path(name: str) -> str:
    if not isinstance(name, str) or not name or "\\" in name or name.startswith("/"):
        raise ValueError(f"unsafe archive member path: {name!r}")
    if any(part == ".." for part in name.split("/")):
        raise ValueError(f"archive traversal path: {name!r}")
    normalized = posixpath.normpath(name)
    if normalized in ("", ".", "..") or normalized.startswith("../") or normalized.startswith("/"):
        raise ValueError(f"unsafe normalized archive path: {name!r}")
    return normalized


def inspect_archive(path: Path, kind: str) -> dict:
    if kind not in ("linux-x64", "source"):
        raise ValueError("unknown Telegram archive kind")
    names = {}
    top_levels = set()
    members = []
    required_paths = {}
    icons = []
    unpacked = 0
    with tarfile.open(path, mode="r:*") as archive:
        for index, member in enumerate(archive):
            if index >= MAX_ARCHIVE_FILES:
                raise ValueError("Telegram archive contains too many entries")
            normalized = _safe_member_path(member.name)
            top_levels.add(PurePosixPath(normalized).parts[0])
            member_kind = "directory" if member.isdir() else "file" if member.isfile() else "link"
            if normalized in names:
                if names[normalized] == "directory" and member_kind == "directory":
                    continue
                raise ValueError(f"duplicate non-directory archive path: {normalized}")
            names[normalized] = member_kind
            if member.size < 0:
                raise ValueError(f"negative archive member size: {normalized}")
            unpacked += member.size
            if unpacked > MAX_UNPACKED_BYTES:
                raise ValueError("Telegram archive exceeds unpacked size limit")
            if member.isdir() or member.isfile():
                pass
            elif member.issym() or member.islnk():
                target = member.linkname
                if not target or "\\" in target or target.startswith("/"):
                    raise ValueError(f"unsafe archive link: {normalized}")
                resolved = (posixpath.normpath(posixpath.join(posixpath.dirname(normalized), target))
                            if member.issym() else posixpath.normpath(target))
                if resolved in ("", ".", "..") or resolved.startswith("../") or resolved.startswith("/"):
                    raise ValueError(f"archive link escapes root: {normalized}")
            else:
                raise ValueError(f"unsupported archive entry type: {normalized}")
            if kind == "linux-x64":
                members.append((normalized, member))
            elif member.isfile():
                if len(icons) < 40 and PurePosixPath(normalized).suffix.lower() in (".png", ".svg", ".xpm"):
                    if "/Telegram/Resources/" in "/" + normalized:
                        icons.append(normalized)

    if not names:
        raise ValueError("empty Telegram archive")
    if kind == "linux-x64":
        executables = [name for name, member in members
                       if member.isfile() and PurePosixPath(name).name == "Telegram" and member.mode & 0o111]
        if len(executables) != 1:
            raise ValueError("expected exactly one executable Telegram binary")
        root = PurePosixPath(executables[0]).parts[0]
        return {"kind": kind, "entries": len(names), "unpacked_bytes": unpacked,
                "root": root, "executable": executables[0], "icon_candidates": icons}
    if len(top_levels) != 1:
        raise ValueError("source archive must have exactly one top-level directory")
    root = next(iter(top_levels))
    required_paths = {
        "LEGAL": f"{root}/LEGAL",
        "LICENSE": f"{root}/LICENSE",
        "update_verify.h": f"{root}/Telegram/SourceFiles/core/update_verify.h",
        "update_keys.h": f"{root}/Telegram/SourceFiles/core/update_keys.h",
        "updater_linux.cpp": f"{root}/Telegram/SourceFiles/_other/updater_linux.cpp",
        "icon512.png": f"{root}/Telegram/Resources/art/icon512.png",
        "icon256.png": f"{root}/Telegram/Resources/art/icon256.png",
    }
    for label, exact_path in required_paths.items():
        if names.get(exact_path) != "file":
            raise ValueError(f"source archive is missing {label}")
    return {"kind": kind, "entries": len(names), "unpacked_bytes": unpacked,
            "required_source_files": required_paths, "icon_candidates": icons}


def safe_extract(path: Path, destination: Path, kind: str) -> dict:
    details = inspect_archive(path, kind)
    destination.mkdir(parents=True, exist_ok=False)
    if kind == "linux-x64":
        with tarfile.open(path, mode="r:*") as archive:
            archive.extractall(destination, filter="data")
        return details
    required = set(details["required_source_files"].values())
    with tarfile.open(path, mode="r:*") as archive:
        for member in archive:
            if not member.isfile():
                continue
            normalized = _safe_member_path(member.name)
            if normalized not in required:
                continue
            parts = PurePosixPath(normalized).parts
            relative = PurePosixPath(*parts[1:]) if len(parts) > 1 else PurePosixPath(parts[0])
            target = destination.joinpath(*relative.parts)
            target.parent.mkdir(parents=True, exist_ok=True)
            source = archive.extractfile(member)
            if source is None:
                raise ValueError(f"cannot read selected source file: {normalized}")
            with source, target.open("xb") as output:
                shutil.copyfileobj(source, output)
    return details


def download_asset(kind: str, output_dir: Path, extract_to: Path | None = None) -> dict:
    manifest = load_manifest()
    asset = manifest["assets"][kind]
    output_dir.mkdir(parents=True, exist_ok=True)
    destination = output_dir / asset["name"]
    if destination.exists() or destination.is_symlink():
        raise FileExistsError(destination)
    digest = hashlib.sha256()
    total = 0
    with tempfile.TemporaryDirectory(dir=output_dir) as temporary:
        staged = Path(temporary) / "asset"
        request = urllib.request.Request(asset["url"], headers={"User-Agent": "Localzet-OS-upstream-review/1"})
        with urllib.request.urlopen(request, timeout=120) as response, staged.open("xb") as target:
            final = urlparse(response.geturl())
            if final.scheme != "https" or final.hostname not in ALLOWED_REDIRECT_HOSTS:
                raise ValueError("Telegram asset redirected outside the approved HTTPS hosts")
            content_length = response.headers.get("Content-Length")
            if content_length is not None and int(content_length) != asset["size"]:
                raise ValueError("Telegram artifact Content-Length mismatch")
            while True:
                chunk = response.read(1024 * 1024)
                if not chunk:
                    break
                total += len(chunk)
                if total > asset["size"] or total > MAX_ASSET_BYTES:
                    raise ValueError("Telegram artifact exceeds its pinned size")
                digest.update(chunk)
                target.write(chunk)
        if total != asset["size"] or digest.hexdigest() != asset["sha256"]:
            raise ValueError("Telegram artifact size or SHA-256 mismatch")
        os.link(staged, destination)
    details = inspect_archive(destination, kind)
    if extract_to is not None:
        safe_extract(destination, extract_to, kind)
    return {
        "project": manifest["project"], "version": manifest["version"], "tag": manifest["tag"],
        "source_commit": manifest["source_commit"], "source_commit_signature": manifest["source_commit_signature"],
        "asset": asset["name"], "size": total, "sha256": digest.hexdigest(), "archive": details,
        "integrity_note": manifest["integrity_note"]
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--asset", choices=("linux-x64", "source"), required=True)
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--extract-to", type=Path)
    args = parser.parse_args()
    print(json.dumps(download_asset(args.asset, args.output_dir.resolve(), args.extract_to), indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

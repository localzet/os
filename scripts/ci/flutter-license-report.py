#!/usr/bin/env python3
"""Build a fail-closed license inventory from the exact resolved Flutter package graph."""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path
from urllib.parse import unquote, urlparse

import yaml

LICENSE_PATTERNS = ("LICENSE", "LICENSE.*", "COPYING", "COPYING.*", "NOTICE", "NOTICE.*", "COPYRIGHT", "COPYRIGHT.*")
SPDX_FILES = {
    "Apache-2.0": "Apache-2.0",
    "GPL-3.0-only": "GPL-3",
    "GPL-3.0-or-later": "GPL-3",
    "LGPL-3.0-only": "LGPL-3",
    "LGPL-3.0-or-later": "LGPL-3",
    "MPL-2.0": "MPL-2.0",
    "CC0-1.0": "CC0-1.0",
}

def fail(message: str) -> None:
    print(f"ERROR: {message}", file=sys.stderr)
    raise SystemExit(1)

def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()

def is_placeholder_license(data: bytes) -> bool:
    normalized = " ".join(data.decode("utf-8", errors="replace").split()).casefold()
    return normalized in {"todo: add your license here", "todo: add your license here."}

def resolve_root_uri(root_uri: str, base: Path) -> Path:
    parsed = urlparse(root_uri)
    if parsed.scheme == "file":
        return Path(unquote(parsed.path)).resolve()
    if parsed.scheme:
        fail(f"unsupported package root URI scheme: {root_uri}")
    return (base / unquote(root_uri)).resolve()

def license_files(root: Path) -> list[Path]:
    found: dict[str, Path] = {}
    for pattern in LICENSE_PATTERNS:
        for path in sorted(root.glob(pattern)):
            if path.is_file() and 0 < path.stat().st_size <= 5 * 1024 * 1024:
                found[str(path.resolve())] = path.resolve()
    return sorted(found.values(), key=lambda p: p.name.lower())

def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--lockfile", required=True, type=Path)
    parser.add_argument("--package-config", required=True, type=Path)
    parser.add_argument("--project-root", required=True, type=Path)
    parser.add_argument("--flutter-root", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--review-output", required=True, type=Path)
    args = parser.parse_args()

    lock_data = yaml.safe_load(args.lockfile.read_text(encoding="utf-8")) or {}
    lock_packages = lock_data.get("packages", {})
    package_config = json.loads(args.package_config.read_text(encoding="utf-8"))
    config_packages = {item["name"]: item for item in package_config.get("packages", [])}
    project_root = args.project_root.resolve()
    flutter_root = args.flutter_root.resolve()
    root_license = project_root / "LICENSE"
    flutter_license = flutter_root / "LICENSE"
    if not root_license.is_file() or not flutter_license.is_file():
        fail("project or Flutter SDK license file is missing")

    rows = []
    missing = []
    placeholder_packages = []
    placeholder_files = []
    unique_texts: dict[str, bytes] = {}
    for name, metadata in sorted(lock_packages.items()):
        source = metadata.get("source", "unknown")
        version = str(metadata.get("version", ""))
        config = config_packages.get(name)
        if config is None:
            missing.append(f"{name}@{version}: absent from package_config.json")
            continue
        root = resolve_root_uri(config["rootUri"], args.package_config.parent)
        if not root.is_dir():
            missing.append(f"{name}@{version}: package root does not exist: {root}")
            continue

        pubspec_path = root / "pubspec.yaml"
        pubspec = yaml.safe_load(pubspec_path.read_text(encoding="utf-8")) if pubspec_path.is_file() else {}
        pubspec = pubspec or {}
        expression = str(pubspec.get("license") or "").strip()
        candidates = license_files(root)
        inherited = None
        if not candidates and source == "path":
            candidates = [root_license]
            inherited = "GPL-3.0-only (inherited from pinned UserNet source)"
        elif not candidates and source == "sdk":
            candidates = [flutter_license]
            inherited = "BSD-3-Clause (Flutter SDK license)"
        elif not candidates and expression in SPDX_FILES:
            common = Path("/usr/share/common-licenses") / SPDX_FILES[expression]
            if common.is_file():
                candidates = [common]
        if not candidates:
            missing.append(f"{name}@{version}: no license text (declared={expression or 'NOASSERTION'}, source={source})")
            continue

        file_rows = []
        for candidate in candidates:
            data = candidate.read_bytes()
            digest = sha256(data)
            unique_texts.setdefault(digest, data)
            placeholder = is_placeholder_license(data)
            file_rows.append({
                "name": candidate.name,
                "sha256": digest,
                "inherited": bool(inherited),
                "placeholder": placeholder,
            })
            if placeholder:
                placeholder_files.append({
                    "package": name,
                    "version": version,
                    "file": candidate.name,
                    "sha256": digest,
                })
        placeholder_only = bool(file_rows) and all(item["placeholder"] for item in file_rows)
        if placeholder_only:
            placeholder_packages.append(f"{name}@{version}")
        if not expression:
            expression = inherited or "See included license text"
        if placeholder_only:
            expression = "UNRESOLVED: placeholder license file"
        if expression.upper() in {"NOASSERTION", "UNLICENSED", "UNKNOWN"}:
            missing.append(f"{name}@{version}: unrecognized license expression {expression}")
            continue
        rows.append({
            "name": name,
            "version": version,
            "source": source,
            "license": expression,
            "root": str(root),
            "license_files": file_rows,
        })

    if missing:
        fail("Flutter/Dart dependency license audit failed:\n" + "\n".join(missing))

    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.review_output.parent.mkdir(parents=True, exist_ok=True)
    review = {
        "schema": 1,
        "status": "generated-pending-manual-review",
        "package_count": len(lock_packages),
        "missing_license_packages": [],
        "placeholder_license_packages": placeholder_packages,
        "placeholder_license_files": placeholder_files,
        "unique_license_text_count": len(unique_texts),
        "packages": rows,
        "license_texts": [{"sha256": digest, "size": len(data)} for digest, data in sorted(unique_texts.items())],
    }
    args.review_output.write_text(json.dumps(review, indent=2) + "\n", encoding="utf-8")

    lines = [
        "# Flutter/Dart dependency license inventory",
        "",
        "Generated from pubspec.lock and .dart_tool/package_config.json for the pinned UserNet source tree.",
        "This inventory is evidence for manual review; it does not claim legal approval.",
        "",
        f"Packages: {len(rows)}; unique license texts: {len(unique_texts)}.",
        f"Placeholder license files requiring upstream clarification: {len(placeholder_files)} across {len(placeholder_packages)} package(s).",
        "",
        "## Package mapping",
        "",
        "| Package | Version | Source | License expression | License text SHA-256 |",
        "|---|---:|---|---|---|",
    ]
    for row in rows:
        hashes = ", ".join(item["sha256"] for item in row["license_files"])
        lines.append(f"| {row['name']} | {row['version']} | {row['source']} | {row['license']} | {hashes} |")
    if placeholder_files:
        lines += ["", "## Placeholder license files requiring upstream clarification", ""]
        for item in placeholder_files:
            lines.append(f"- {item['package']} {item['version']}: `{item['file']}` (SHA-256 `{item['sha256']}`); not a license grant.")
    lines += ["", "## Full license texts", ""]
    for digest, data in sorted(unique_texts.items()):
        lines += [f"### SHA-256 {digest}", "", data.decode("utf-8", errors="replace").rstrip(), ""]
    args.output.write_text("\n".join(lines) + "\n", encoding="utf-8")

if __name__ == "__main__":
    main()

#!/usr/bin/env python3
from __future__ import annotations

import csv
import hashlib
import json
import shutil
import sys
from pathlib import Path
import yaml

def fail(message: str) -> None:
    print(f"ERROR: {message}", file=sys.stderr)
    raise SystemExit(1)

def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()

def main() -> None:
    if len(sys.argv) != 8:
        fail("usage: audit-usernet-licenses.py CARGO_METADATA GO_REPORT FLUTTER_LICENSES PUBSPEC_LOCK CARGO_ROOT OUT_DIR SOURCE_LICENSE FLUTTER_REVIEW_JSON")

    cargo_metadata = Path(sys.argv[1])
    go_report = Path(sys.argv[2])
    flutter_licenses = Path(sys.argv[3])
    pubspec_lock = Path(sys.argv[4])
    cargo_root = Path(sys.argv[5])
    out_dir = Path(sys.argv[6])
    source_license = Path(sys.argv[7])
    flutter_review_path = Path(sys.argv[8])

    for path in (cargo_metadata, go_report, flutter_licenses, pubspec_lock, source_license, flutter_review_path):
        if not path.is_file() or path.stat().st_size == 0:
            fail(f"required license evidence is missing or empty: {path}")

    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "rust").mkdir(parents=True, exist_ok=True)
    (out_dir / "go").mkdir(parents=True, exist_ok=True)

    metadata = json.loads(cargo_metadata.read_text(encoding="utf-8"))
    rust_rows = []
    missing_rust_license = []
    missing_rust_text = []
    for package in metadata.get("packages", []):
        if package.get("source") is None:
            continue
        name = package.get("name", "")
        version = package.get("version", "")
        expression = package.get("license") or ""
        license_file = package.get("license_file")
        manifest_dir = Path(package["manifest_path"]).parent
        if not expression and not license_file:
            missing_rust_license.append(f"{name}@{version}")
        candidates: list[Path] = []
        if license_file:
            candidate = Path(license_file)
            if not candidate.is_absolute():
                candidate = manifest_dir / candidate
            if candidate.is_file():
                candidates.append(candidate)
        if not candidates:
            for pattern in ("LICENSE*", "COPYING*", "NOTICE*", "COPYRIGHT*"):
                candidates.extend(sorted(manifest_dir.glob(pattern)))
        copied = []
        for candidate in candidates:
            if not candidate.is_file():
                continue
            safe_name = candidate.name.replace("/", "_")
            target = out_dir / "rust" / f"{name}-{version}-{safe_name}"
            shutil.copyfile(candidate, target)
            copied.append(target.name)
        if not copied:
            missing_rust_text.append(f"{name}@{version} ({expression or 'NOASSERTION'})")
        rust_rows.append({
            "name": name,
            "version": version,
            "license": expression or None,
            "license_file": license_file,
            "license_texts": copied,
            "source": package.get("source"),
        })

    go_rows = []
    with go_report.open(newline="", encoding="utf-8") as stream:
        reader = csv.reader(stream)
        for row in reader:
            if not row or all(not value.strip() for value in row):
                continue
            if row[0].strip().lower() in {"package", "module", "import path"}:
                continue
            if len(row) < 2:
                fail(f"malformed go-licenses row: {row!r}")
            package_name = row[0].strip()
            license_name = row[1].strip()
            if not license_name or license_name.upper() in {"UNKNOWN", "NOASSERTION", "UNLICENSED"}:
                fail(f"Go dependency has no recognized license: {package_name}")
            go_rows.append({"package": package_name, "license": license_name, "url": row[2].strip() if len(row) > 2 else None})

    flutter_text = flutter_licenses.read_text(encoding="utf-8", errors="replace")
    if len(flutter_text.strip()) < 512:
        fail("flutter pub licenses produced an unexpectedly small report")
    shutil.copyfile(flutter_licenses, out_dir / "flutter-licenses.txt")
    shutil.copyfile(source_license, out_dir / "UserNet-GPL-3.0-only.txt")

    lock_data = yaml.safe_load(pubspec_lock.read_text(encoding="utf-8")) or {}
    flutter_packages = len(lock_data.get("packages", {}))
    flutter_review = json.loads(flutter_review_path.read_text(encoding="utf-8"))
    if flutter_review.get("status") != "generated-pending-manual-review":
        fail("Flutter license inventory did not complete successfully")
    if flutter_review.get("package_count") != flutter_packages:
        fail("Flutter license inventory package count does not match pubspec.lock")
    if flutter_review.get("missing_license_packages"):
        fail("Flutter packages are missing license texts: " + ", ".join(flutter_review["missing_license_packages"]))
    shutil.copyfile(flutter_review_path, out_dir / "flutter-license-review.json")

    report = {
        "status": "pending-manual-license-review",
        "rust_dependencies": rust_rows,
        "rust_missing_license_expression": missing_rust_license,
        "rust_missing_license_text": missing_rust_text,
        "go_dependencies": go_rows,
        "flutter_lock_package_count": flutter_packages,
        "flutter_license_review_sha256": sha256(flutter_review_path),
        "flutter_license_text_count": flutter_review.get("unique_license_text_count"),
        "flutter_pub_licenses_sha256": sha256(flutter_licenses),
        "pubspec_lock_sha256": sha256(pubspec_lock),
        "go_licenses_sha256": sha256(go_report),
        "cargo_metadata_sha256": sha256(cargo_metadata),
        "source_license_spdx": "GPL-3.0-only",
    }
    (out_dir / "license-review.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")

    if missing_rust_license:
        fail("Rust dependencies without SPDX license metadata: " + ", ".join(missing_rust_license))

    lines = [
        "# UserNet third-party notices",
        "",
        "This inventory was generated from the pinned UserNet source tree. It is evidence for review, not a claim that every license has already been legally approved.",
        "",
        "## Project license",
        "",
        "- UserNet source: GPL-3.0-only (UserNet-GPL-3.0-only.txt).",
        f"- Flutter/Dart lockfile packages: {flutter_packages}; full license texts and package mapping are in flutter-licenses.txt and flutter-license-review.json.",
        f"- Go modules: {len(go_rows)}; license files are in go/ and the machine-readable report is go-licenses.csv.",
        f"- Rust crates: {len(rust_rows)}; license files found for {len(rust_rows) - len(missing_rust_text)} crates; machine-readable metadata is license-review.json.",
        "",
        "## Rust dependency licenses",
        "",
        "| Crate | Version | SPDX license | License text copied |",
        "|---|---:|---|---|",
    ]
    for row in rust_rows:
        lines.append(f"| {row['name']} | {row['version']} | {row['license'] or 'NOASSERTION'} | {'yes' if row['license_texts'] else 'no'} |")
    lines += [
        "",
        "## Go dependency licenses",
        "",
        "| Module/package | License |",
        "|---|---|",
    ]
    for row in go_rows:
        lines.append(f"| {row['package']} | {row['license']} |")
    if missing_rust_text:
        lines += ["", "## License text still requiring retrieval", ""] + [f"- {item}" for item in missing_rust_text]
    (out_dir / "THIRD-PARTY-NOTICES.md").write_text("\n".join(lines) + "\n", encoding="utf-8")

if __name__ == "__main__":
    main()

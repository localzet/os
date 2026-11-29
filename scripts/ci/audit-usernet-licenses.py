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

def read_go_license_rows(path: Path) -> list[dict[str, str | None]]:
    """Parse go-licenses CSV in its documented package,url,license column order."""
    rows: list[dict[str, str | None]] = []
    with path.open(newline="", encoding="utf-8") as stream:
        for row in csv.reader(stream):
            if not row or all(not value.strip() for value in row):
                continue
            if row[0].strip().lower() in {"package", "module", "import path"}:
                continue
            if len(row) < 3:
                fail(f"malformed go-licenses row; expected package,url,license: {row!r}")
            package_name, license_url, license_name = (value.strip() for value in row[:3])
            if not license_name or license_name.upper() in {"UNKNOWN", "NOASSERTION", "UNLICENSED"}:
                fail(f"Go dependency has no recognized license: {package_name}")
            normalized_url = None if license_url.casefold() in {"unknown", "noassertion", "unavailable"} else (license_url or None)
            rows.append({
                "package": package_name,
                "license": license_name,
                "url": normalized_url,
            })
    return rows


def go_license_compatibility_blockers(
    rows: list[dict[str, str | None]],
    manifest: dict,
) -> list[dict[str, str]]:
    """Return pinned, source-evidenced GPL-2.0-only blockers for a GPL-3.0-only binary."""
    if manifest.get("schema") != 1 or manifest.get("status") != "blocked-pending-upstream-resolution":
        fail("Go license compatibility manifest is not the expected blocked schema")
    if manifest.get("base_project_license") != "GPL-3.0-only":
        fail("UserNet base project license changed; re-review compatibility policy")
    dependencies = manifest.get("dependencies")
    if not isinstance(dependencies, list) or len(dependencies) != 1:
        fail("Expected exactly one pinned GPL-2.0-only Go dependency")
    blockers = []
    for dependency in dependencies:
        module = dependency.get("module")
        expressions = dependency.get("go_licenses_expressions")
        if not isinstance(module, str) or not isinstance(expressions, list):
            fail("Malformed Go license compatibility dependency record")
        matches = [row for row in rows if row.get("package") == module]
        if len(matches) != 1 or matches[0].get("license") not in expressions:
            fail(f"Go license evidence for {module} no longer matches the pinned compatibility record")
        expression = matches[0]["license"]
        if expression in {"GPL-2.0", "GPL-2.0-only"}:
            blockers.append({
                "module": module,
                "version": dependency["version"],
                "go_licenses_expression": expression,
                "normalized_license": dependency["normalized_license"],
                "project_license": "GPL-3.0-only",
                "compatibility": "blocked",
                "reason": dependency["reason"],
                "source_readme_sha256": dependency["source_readme_sha256"],
                "source_license_sha256": dependency["source_license_sha256"],
            })
        elif expression == "GPL-2.0-or-later":
            continue
        else:
            fail(f"Unexpected license expression for pinned compatibility dependency {module}: {expression}")
    return blockers


def main() -> None:
    if len(sys.argv) != 11:
        fail("usage: audit-usernet-licenses.py CARGO_METADATA GO_REPORT FLUTTER_LICENSES PUBSPEC_LOCK CARGO_ROOT OUT_DIR SOURCE_LICENSE FLUTTER_REVIEW_JSON GO_LICENSE_OVERRIDE_MANIFEST GO_LICENSE_COMPATIBILITY_MANIFEST")

    cargo_metadata = Path(sys.argv[1])
    go_report = Path(sys.argv[2])
    flutter_licenses = Path(sys.argv[3])
    pubspec_lock = Path(sys.argv[4])
    cargo_root = Path(sys.argv[5])
    out_dir = Path(sys.argv[6])
    source_license = Path(sys.argv[7])
    flutter_review_path = Path(sys.argv[8])
    go_license_override_manifest = Path(sys.argv[9])
    go_license_compatibility_manifest = Path(sys.argv[10])

    for path in (cargo_metadata, go_report, flutter_licenses, pubspec_lock, source_license, flutter_review_path, go_license_override_manifest, go_license_compatibility_manifest):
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

    go_rows = read_go_license_rows(go_report)
    compatibility_manifest = json.loads(go_license_compatibility_manifest.read_text(encoding="utf-8"))
    compatibility_blockers = go_license_compatibility_blockers(go_rows, compatibility_manifest)
    dependency = compatibility_manifest["dependencies"][0]
    go_mod_path = out_dir.parent / "core-go.mod"
    if not go_mod_path.is_file():
        fail("Pinned Go module manifest is missing from the source-build evidence")
    go_mod_lines = [line.split() for line in go_mod_path.read_text(encoding="utf-8").splitlines()]
    if not any(len(parts) >= 2 and parts[0] == dependency["module"] and parts[1] == dependency["version"] for parts in go_mod_lines):
        fail("GPL-2.0-only dependency version does not match the pinned core/go.mod")
    go_lzo_dir = out_dir / "go" / "github.com" / "rasky" / "go-lzo"
    readme = go_lzo_dir / "README.md"
    license_text = go_lzo_dir / "LICENSE.gpl"
    if not readme.is_file() or sha256(readme) != dependency["source_readme_sha256"]:
        fail("go-lzo upstream README evidence is missing or has an unexpected SHA-256")
    if not license_text.is_file() or sha256(license_text) != dependency["source_license_sha256"]:
        fail("go-lzo GPLv2 license text is missing or has an unexpected SHA-256")
    shutil.copyfile(go_license_compatibility_manifest, out_dir / "go-license-compatibility.json")

    # go-licenses cannot infer a license for this module at the exact v0.1.5
    # tag: the repository added its root MIT LICENSE in a direct child commit.
    # Pin that supplemental evidence explicitly and keep the result pending review.
    override_manifest = json.loads(go_license_override_manifest.read_text(encoding="utf-8"))
    expected_override = {
        "module": "github.com/metacubex/chacha",
        "version": "v0.1.5",
        "license": "MIT",
        "license_sha256": "3fac516804d269e044c071507def0677d614793776ac506e630337c63f1dcb77",
        "source_tag_commit": "07294f500ca8384015f6cc21311de7b6f093607d",
        "license_commit": "7b981d42c3baca5a004e7b0ecfb9b67ee20e583a",
        "license_commit_parent": "07294f500ca8384015f6cc21311de7b6f093607d",
        "license_commit_files": ["LICENSE"],
        "source_repository": "https://github.com/MetaCubeX/chacha",
        "source_tag": "v0.1.5",
        "license_url": "https://github.com/MetaCubeX/chacha/blob/7b981d42c3baca5a004e7b0ecfb9b67ee20e583a/LICENSE",
    }
    overrides = override_manifest.get("overrides", [])
    if override_manifest.get("schema") != 1 or override_manifest.get("status") != "pending-manual-review" or len(overrides) != 1:
        fail("Go license override manifest is not the reviewed pending-evidence schema")
    override = overrides[0]
    for key, expected_value in expected_override.items():
        if override.get(key) != expected_value:
            fail(f"Go license override field {key!r} does not match the pinned upstream evidence")
    repo_root = Path(__file__).resolve().parents[2]
    override_license = repo_root / override["license_file"]
    if not override_license.is_file() or sha256(override_license) != override["license_sha256"]:
        fail("supplemental MetaCubeX/chacha MIT license text is missing or has an unexpected SHA-256")
    if any(row["package"] == override["module"] for row in go_rows):
        fail("MetaCubeX/chacha unexpectedly appeared in go-licenses output despite the explicit ignore")
    go_rows.append({
        "package": override["module"],
        "license": override["license"],
        "url": override["license_url"],
        "evidence": "supplemental post-tag license grant; manual review pending",
    })
    override_target = out_dir / "go" / "github.com" / "metacubex" / "chacha" / "LICENSE"
    override_target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(override_license, override_target)
    with go_report.open("a", newline="", encoding="utf-8") as stream:
        csv.writer(stream).writerow([override["module"], override["license_url"], override["license"]])
    shutil.copyfile(go_license_override_manifest, out_dir / "go-license-overrides.json")
    go_license_overrides = [{
        "module": override["module"],
        "version": override["version"],
        "license": override["license"],
        "license_sha256": override["license_sha256"],
        "source_tag_commit": override["source_tag_commit"],
        "license_commit": override["license_commit"],
        "license_commit_parent": override["license_commit_parent"],
        "license_commit_files": override["license_commit_files"],
        "license_url": override["license_url"],
        "review_status": "pending-manual-review",
    }]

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
    flutter_placeholder_packages = flutter_review.get("placeholder_license_packages", [])
    flutter_placeholder_files = flutter_review.get("placeholder_license_files", [])
    shutil.copyfile(flutter_review_path, out_dir / "flutter-license-review.json")

    report = {
        "status": "blocked-license-compatibility" if compatibility_blockers else "pending-manual-license-review",
        "license_compatibility_blockers": compatibility_blockers,
        "rust_dependencies": rust_rows,
        "rust_missing_license_expression": missing_rust_license,
        "rust_missing_license_text": missing_rust_text,
        "go_dependencies": go_rows,
        "go_manual_license_overrides": go_license_overrides,
        "flutter_lock_package_count": flutter_packages,
        "flutter_license_review_sha256": sha256(flutter_review_path),
        "flutter_license_text_count": flutter_review.get("unique_license_text_count"),
        "flutter_placeholder_license_packages": flutter_placeholder_packages,
        "flutter_placeholder_license_files": flutter_placeholder_files,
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
        f"- Flutter/Dart placeholder license files requiring upstream clarification: {len(flutter_placeholder_files)} across {len(flutter_placeholder_packages)} package(s); see flutter-license-review.json.",
        "",
        "## Flutter/Dart license placeholders requiring upstream clarification",
        "",
    ]
    for item in flutter_placeholder_files:
        lines.append(f"- {item['package']} {item['version']}: `{item['file']}` (SHA-256 `{item['sha256']}`); not a license grant.")
    lines += [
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
    lines += [
        "",
        "## License compatibility blockers",
        "",
    ]
    for blocker in compatibility_blockers:
        lines.append(
            f"- {blocker['module']} {blocker['version']} is GPL-2.0-only, while UserNet is GPL-3.0-only. "
            "The pinned upstream README explicitly declares GPLv2; do not redistribute the combined binary "
            "without an upstream exception or a compatible replacement."
        )
    lines += [
        "",
        "## Supplemental Go license evidence",
        "",
        "The MetaCubeX/chacha v0.1.5 tag has no root LICENSE file. Its direct child commit adds only the MIT LICENSE text recorded above; that commit is unsigned. This mapping is included for review and is not legal or redistribution approval.",
    ]
    if missing_rust_text:
        lines += ["", "## License text still requiring retrieval", ""] + [f"- {item}" for item in missing_rust_text]
    (out_dir / "THIRD-PARTY-NOTICES.md").write_text("\n".join(lines) + "\n", encoding="utf-8")

if __name__ == "__main__":
    main()

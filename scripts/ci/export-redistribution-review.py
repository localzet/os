#!/usr/bin/env python3
"""Build a deterministic human-review packet; never grant redistribution approval."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import stat
import subprocess
import tempfile
import zipfile


MAX_NOTICE = 16 * 1024 * 1024
MAX_EVIDENCE_FILE = 256 * 1024 * 1024


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def json_bytes(value: object) -> bytes:
    return (json.dumps(value, ensure_ascii=False, sort_keys=True, indent=2) + "\n").encode("utf-8")


def safe_relative(value: str) -> PurePosixPath:
    path = PurePosixPath(value)
    if not value or path.is_absolute() or any(part in ("", ".", "..") for part in path.parts):
        raise ValueError(f"Unsafe rootfs-relative path: {value!r}")
    return path


def read_root_file(root: Path, relative: str, limit: int = MAX_EVIDENCE_FILE) -> bytes:
    rel = safe_relative(relative)
    candidate = root.joinpath(*rel.parts)
    resolved = candidate.resolve(strict=True)
    if not resolved.is_relative_to(root):
        raise ValueError(f"Rootfs file escapes root: {relative}")
    info = resolved.lstat()
    if not stat.S_ISREG(info.st_mode) or info.st_size > limit:
        raise ValueError(f"Rootfs evidence is not a bounded regular file: {relative}")
    return resolved.read_bytes()


def notice_bytes(root: Path, package: dict, analysis: dict) -> bytes:
    copyright = package.get("copyright")
    if not isinstance(copyright, dict) or not str(copyright.get("status", "")).startswith("present"):
        raise ValueError(f"Copyright notice is not present for {package.get('binary')}")
    path = copyright.get("resolved_path") or copyright.get("path")
    if not isinstance(path, str):
        raise ValueError(f"Missing resolved copyright path for {package.get('binary')}")
    data = read_root_file(root, path, MAX_NOTICE)
    checksum = digest(data)
    if checksum != copyright.get("sha256") or checksum != analysis.get("notice_sha256"):
        raise ValueError(f"Copyright notice digest mismatch for {package.get('binary')}")
    if len(data) != copyright.get("size"):
        raise ValueError(f"Copyright notice size mismatch for {package.get('binary')}")
    if analysis.get("notice_path") != copyright.get("path"):
        raise ValueError(f"Copyright notice path mismatch for {package.get('binary')}")
    return data


def archive_evidence(root: Path) -> tuple[dict, dict[str, bytes]]:
    files: dict[str, bytes] = {}
    source_records = []
    inrelease_records = []
    index_records = []

    source_paths = []
    apt = root / "etc/apt"
    for candidate in (apt / "sources.list",):
        if candidate.exists() or candidate.is_symlink():
            source_paths.append(candidate)
    parts = apt / "sources.list.d"
    if parts.is_dir() and not parts.is_symlink():
        source_paths.extend(
            p for p in parts.iterdir()
            if p.suffix in (".list", ".sources") or p.name.endswith(".sources")
        )
    for candidate in sorted(source_paths):
        relative = candidate.relative_to(root).as_posix()
        try:
            if candidate.is_symlink():
                source_records.append({"path": relative, "status": "symlink-rejected"})
                continue
            data = read_root_file(root, relative, 1024 * 1024)
            archive_path = "apt-sources/" + relative.removeprefix("etc/apt/")
            files[archive_path] = data
            source_records.append({
                "path": relative, "archive_path": archive_path,
                "size": len(data), "sha256": digest(data), "status": "captured",
            })
        except (OSError, ValueError) as exc:
            source_records.append({"path": relative, "status": "unavailable", "reason": str(exc)[:240]})

    keyring_rel = "usr/share/keyrings/ubuntu-archive-keyring.gpg"
    keyring = root / keyring_rel
    keyring_ok = keyring.is_file() and not keyring.is_symlink()
    gpgv = shutil_which("gpgv")

    lists = root / "var/lib/apt/lists"
    if lists.is_dir() and not lists.is_symlink():
        for candidate in sorted(lists.iterdir()):
            if candidate.name.endswith("_Packages") or "_Packages." in candidate.name:
                try:
                    data = read_root_file(root, candidate.relative_to(root).as_posix(), MAX_EVIDENCE_FILE)
                    index_records.append({
                        "path": candidate.relative_to(root).as_posix(),
                        "size": len(data), "sha256": digest(data), "status": "captured",
                    })
                except (OSError, ValueError):
                    index_records.append({"path": candidate.relative_to(root).as_posix(), "status": "unavailable"})
        for candidate in sorted(lists.iterdir()):
            if not candidate.name.endswith("InRelease"):
                continue
            relative = candidate.relative_to(root).as_posix()
            try:
                data = read_root_file(root, relative, MAX_EVIDENCE_FILE)
            except (OSError, ValueError) as exc:
                inrelease_records.append({"path": relative, "status": "unavailable", "reason": str(exc)[:240]})
                continue
            archive_path = "apt-inrelease/" + candidate.name
            files[archive_path] = data
            fingerprints = []
            status = "unverified"
            reason = None
            if not gpgv:
                reason = "gpgv is unavailable on the build host"
            elif not keyring_ok:
                reason = "Ubuntu archive keyring is missing or unsafe in the target rootfs"
            else:
                result = subprocess.run(
                    [gpgv, "--status-fd", "1", "--keyring", str(keyring), str(root / relative)],
                    capture_output=True, text=True, timeout=30, check=False,
                )
                fingerprints = sorted({
                    line.split()[2] for line in result.stdout.splitlines()
                    if line.startswith("[GNUPG:] VALIDSIG ") and len(line.split()) >= 3
                })
                status = "valid" if result.returncode == 0 and fingerprints else "invalid"
                if status != "valid":
                    reason = (result.stderr or result.stdout or "signature verification failed").strip()[:500]
            inrelease_records.append({
                "path": relative, "archive_path": archive_path, "size": len(data),
                "sha256": digest(data), "signature_status": status,
                "signer_fingerprints": fingerprints, "reason": reason,
            })

    valid_signatures = sum(row.get("signature_status") == "valid" for row in inrelease_records)
    index_evidence_complete = bool(index_records) and all(
        row.get("status") == "captured" for row in index_records
    )
    if not inrelease_records or not index_evidence_complete:
        evidence_status = "signature-evidence-incomplete"
    elif valid_signatures == len(inrelease_records):
        evidence_status = "verified-signatures-present"
    elif valid_signatures:
        evidence_status = "partial-signature-verification"
    else:
        evidence_status = "signature-verification-failed"
    report = {
        "status": evidence_status,
        "apt_source_files": source_records,
        "inrelease": inrelease_records,
        "package_indexes": index_records,
        "package_index_evidence_complete": index_evidence_complete,
        "valid_inrelease_signatures": valid_signatures,
        "package_deb_payload_hashes_verified": False,
        "package_to_signed_index_mapping_verified": False,
        "note": "Signed InRelease evidence and index digests are recorded for review; this packet does not independently map every installed binary to an index record or verify downloaded .deb bytes.",
    }
    return report, files


def shutil_which(name: str) -> str | None:
    from shutil import which
    return which(name)


def build_packet(rootfs: Path, inventory_path: Path, analysis_path: Path,
                 output_path: Path, summary_path: Path) -> dict:
    root = rootfs.resolve(strict=True)
    if root == Path("/") or not root.is_dir():
        raise ValueError("Use a prepared disposable rootfs, not the host")
    raw_output = output_path.absolute()
    raw_summary = summary_path.absolute()
    if raw_output.is_symlink() or raw_summary.is_symlink():
        raise ValueError("Refusing symlinked review packet output")
    output = raw_output.resolve(strict=False)
    summary_file = raw_summary.resolve(strict=False)
    if output.is_relative_to(root) or summary_file.is_relative_to(root):
        raise ValueError("Review packet output must be outside the target rootfs")
    inventory = json.loads(inventory_path.read_text(encoding="utf-8"))
    analysis = json.loads(analysis_path.read_text(encoding="utf-8"))
    if not isinstance(inventory, dict) or not isinstance(analysis, dict):
        raise ValueError("Inventory and license analysis must be JSON objects")
    if inventory.get("schema") != 1 or analysis.get("schema") != 1:
        raise ValueError("Unsupported inventory or license analysis schema")
    packages = inventory.get("packages")
    license_packages = analysis.get("packages")
    if not isinstance(packages, list) or not isinstance(license_packages, list) or not packages:
        raise ValueError("Missing package rows")
    canonical_inventory = json.dumps(inventory, sort_keys=True, separators=(",", ":")).encode("utf-8")
    if digest(canonical_inventory) != analysis.get("source_inventory_sha256"):
        raise ValueError("License analysis does not describe this exact package inventory")
    if inventory.get("package_count") != len(packages) or analysis.get("package_count") != len(packages):
        raise ValueError("Package count mismatch")
    inventory_by_binary = {row.get("binary"): row for row in packages if isinstance(row, dict)}
    analysis_by_binary = {row.get("binary"): row for row in license_packages if isinstance(row, dict)}
    if len(inventory_by_binary) != len(packages) or len(analysis_by_binary) != len(license_packages):
        raise ValueError("Duplicate or malformed package rows")
    if set(inventory_by_binary) != set(analysis_by_binary):
        raise ValueError("Package inventory and license analysis do not cover the same binaries")

    entries: dict[str, bytes] = {}
    package_rows = []
    grouped = {}
    notice_count = 0
    for binary in sorted(inventory_by_binary):
        package = inventory_by_binary[binary]
        license_row = analysis_by_binary[binary]
        for field in ("version", "source_package", "source_version"):
            if package.get(field) != license_row.get(field):
                raise ValueError(f"{field} mismatch for {binary}")
        data = notice_bytes(root, package, license_row)
        notice_hash = digest(data)
        notice_name = f"notices/{notice_hash}.txt"
        entries.setdefault(notice_name, data)
        notice_count += 1
        expressions = sorted(set(license_row.get("license_expressions", [])))
        assessments = license_row.get("assessments", [])
        statuses = sorted({
            item.get("status", "unknown") for item in assessments if isinstance(item, dict)
        })
        unknown = sorted({
            token for item in assessments if isinstance(item, dict)
            for token in item.get("unknown_tokens", [])
        })
        review_key = (
            str(package["source_package"]), str(package["source_version"]), notice_hash,
        )
        item = grouped.setdefault(review_key, {
            "review_id": digest("\0".join(review_key).encode("utf-8")),
            "source_package": package["source_package"],
            "source_version": package["source_version"],
            "notice_sha256": notice_hash,
            "binaries": [],
            "license_expressions": set(),
            "machine_assessments": set(),
            "unknown_tokens": set(),
            "review_status": "pending",
            "redistribution_approved": False,
            "reviewer": None,
            "reviewed_at": None,
            "notes": None,
        })
        item["binaries"].append(binary)
        item["license_expressions"].update(expressions)
        item["machine_assessments"].update(statuses or [license_row.get("machine_assessment", "unknown")])
        item["unknown_tokens"].update(unknown)
        package_rows.append({
            "binary": binary,
            "version": package["version"],
            "source_package": package["source_package"],
            "source_version": package["source_version"],
            "notice_sha256": notice_hash,
            "license_expressions": expressions,
            "machine_assessment": license_row.get("machine_assessment", "unknown"),
            "machine_reason": license_row.get("reason", ""),
            "review_id": item["review_id"],
        })

    review_items = []
    for key in sorted(grouped):
        item = grouped[key]
        for field in ("binaries", "license_expressions", "machine_assessments", "unknown_tokens"):
            value = item[field]
            item[field] = sorted(value) if isinstance(value, set) else sorted(set(value))
        review_items.append(item)

    expression_rows = []
    for row in analysis.get("license_expressions", []):
        if not isinstance(row, dict):
            raise ValueError("Malformed license expression row")
        assessment = row.get("assessment", {})
        expression_rows.append({
            "expression": row.get("expression", ""),
            "package_count": row.get("package_count", 0),
            "status": assessment.get("status", "unknown"),
            "spdx_ids": assessment.get("spdx_ids", []),
            "spdx_exceptions": assessment.get("spdx_exceptions", []),
            "legacy_tags": assessment.get("legacy_tags", []),
            "legacy_exceptions": assessment.get("legacy_exceptions", []),
            "not_preapproved": assessment.get("not_preapproved", []),
            "unknown_tokens": assessment.get("unknown_tokens", []),
            "reason": assessment.get("reason", ""),
        })

    archive_report, archive_files = archive_evidence(root)
    entries.update(archive_files)
    review_manifest = {
        "schema": 1,
        "status": "review-required",
        "redistribution_approved": False,
        "source_inventory_sha256": digest(canonical_inventory),
        "items": review_items,
        "approval_instructions": "A qualified reviewer must inspect the exact notice and corresponding source for every item, then explicitly record reviewer, reviewed_at, notes and approval. This template is never an approval.",
    }
    unique_notice_count = len({row["notice_sha256"] for row in package_rows})
    readme = (
        "# Localzet OS redistribution review packet\n\n"
        "**This packet is not legal advice and does not approve redistribution.** "
        "Every package remains pending. Do not publish the ISO because this packet exists.\n\n"
        f"- Binary packages: {len(package_rows)}\n"
        f"- Grouped source/notice review items: {len(review_items)}\n"
        f"- Unique copyright notices: {unique_notice_count}\n"
        f"- SPDX expressions: {len(expression_rows)}\n"
        f"- Signed Ubuntu InRelease records verified: {archive_report['valid_inrelease_signatures']}\n"
        "- Exact installed package-to-index mapping and downloaded .deb payload hashes are not verified by this packet.\n"
        "- Machine classifications are discovery aids only; unknown identifiers and legacy license tags require human review.\n"
        "- The review manifest deliberately sets every approval to false and every review status to pending.\n"
    ).encode("utf-8")
    entries["README.md"] = readme
    entries["package-inventory.json"] = inventory_path.read_bytes()
    entries["license-analysis.json"] = analysis_path.read_bytes()
    entries["packages.tsv"] = (
        "binary\tversion\tsource_package\tsource_version\tnotice_sha256\tlicense_expressions\tmachine_assessment\treview_id\n"
        + "".join(
            "\t".join((
                row["binary"], row["version"], row["source_package"], row["source_version"],
                row["notice_sha256"], json.dumps(row["license_expressions"], separators=(",", ":")),
                row["machine_assessment"], row["review_id"],
            )) + "\n" for row in package_rows
        )
    ).encode("utf-8")
    entries["expressions.tsv"] = (
        "expression\tpackage_count\tstatus\tspdx_ids\tspdx_exceptions\tlegacy_tags\tlegacy_exceptions\tnot_preapproved\tunknown_tokens\treason\n"
        + "".join(
            "\t".join((
                row["expression"], str(row["package_count"]), row["status"],
                json.dumps(row["spdx_ids"], separators=(",", ":")),
                json.dumps(row["spdx_exceptions"], separators=(",", ":")),
                json.dumps(row["legacy_tags"], separators=(",", ":")),
                json.dumps(row["legacy_exceptions"], separators=(",", ":")),
                json.dumps(row["not_preapproved"], separators=(",", ":")),
                json.dumps(row["unknown_tokens"], separators=(",", ":")),
                " ".join(str(row["reason"]).split()),
            )) + "\n" for row in expression_rows
        )
    ).encode("utf-8")
    entries["review-manifest.template.json"] = json_bytes(review_manifest)
    entries["archive-evidence.json"] = json_bytes(archive_report)

    summary = {
        "schema": 1,
        "status": "review-required",
        "redistribution_approved": False,
        "package_count": len(package_rows),
        "source_package_count": len({row["source_package"] for row in package_rows}),
        "review_item_count": len(review_items),
        "unique_notice_count": len({row["notice_sha256"] for row in package_rows}),
        "license_expression_count": len(expression_rows),
        "machine_assessment_counts": analysis.get("summary", {}),
        "source_inventory_sha256": digest(canonical_inventory),
        "archive_evidence_status": archive_report["status"],
        "valid_inrelease_signatures": archive_report["valid_inrelease_signatures"],
        "package_index_evidence_complete": archive_report["package_index_evidence_complete"],
        "package_deb_payload_hashes_verified": False,
        "package_to_signed_index_mapping_verified": False,
    }
    entries["summary.json"] = json_bytes(summary)

    output.parent.mkdir(parents=True, exist_ok=True)
    summary_file.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(prefix=".redistribution-review-", suffix=".zip",
                                     dir=output.parent, delete=False) as temporary:
        temporary_path = Path(temporary.name)
    try:
        with zipfile.ZipFile(temporary_path, "w", compression=zipfile.ZIP_DEFLATED,
                             compresslevel=9) as bundle:
            for name in sorted(entries):
                info = zipfile.ZipInfo(name, date_time=(1980, 1, 1, 0, 0, 0))
                info.compress_type = zipfile.ZIP_DEFLATED
                info.external_attr = 0o100644 << 16
                bundle.writestr(info, entries[name])
        os.replace(temporary_path, output)
    finally:
        if temporary_path.exists():
            temporary_path.unlink()
    summary_file.write_bytes(json_bytes(summary))
    return summary


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rootfs", required=True, type=Path)
    parser.add_argument("--inventory", required=True, type=Path)
    parser.add_argument("--license-analysis", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--summary", required=True, type=Path)
    args = parser.parse_args()
    try:
        summary = build_packet(args.rootfs, args.inventory, args.license_analysis,
                               args.output, args.summary)
    except (OSError, ValueError, subprocess.SubprocessError, json.JSONDecodeError) as exc:
        parser.exit(1, f"Review packet failed: {exc}\n")
    print(json.dumps(summary, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

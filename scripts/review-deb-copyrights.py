#!/usr/bin/env python3
"""Create a machine-assisted DEP-5 license map for a prepared Debian rootfs.

This is an evidence organizer, not legal advice or a redistribution approval.
It never changes the release inventory's review status and always emits
redistribution_approved=false.
"""
from __future__ import annotations

import argparse
from collections import Counter
import hashlib
import json
from pathlib import Path
import re
import stat

MAX_NOTICE_BYTES = 16 * 1024 * 1024
TOKEN = re.compile(r"[A-Za-z0-9][A-Za-z0-9.+-]*")
RESTRICTIVE = re.compile(
    r"\b(non[- ]free|proprietary|all rights reserved|no redistribution|"
    r"redistribution prohibited|commercial use prohibited|non[- ]commercial|"
    r"not for commercial use|no commercial use)\b",
    re.IGNORECASE,
)

# The complete SPDX summary catalog is pinned in-tree. It is metadata for
# classification only; SPDX's FSF/OSI flags are not legal approval.
SPDX_EXPECTED_SOURCE = {
    "repository": "spdx/license-list-data",
    "commit": "cc4fe1ac462bd3ad3c81a07234baf7d9541ee871",
    "license_list_version": "4103e93",
    "release_date": "2026-11-25T00:00:00Z",
    "license_blob_sha": "3b3812e1bb7f9956a1574fb66daf00a9599b1478",
    "exception_blob_sha": "89de3ca34e2241cf1f67cbb768fed8515fd3f6e7",
}


def _load_spdx_catalog() -> tuple[dict, dict, dict]:
    path = Path(__file__).resolve().parents[1] / "data" / "spdx-license-list.json"
    payload = json.loads(path.read_text(encoding="utf-8"))
    source = payload.get("source")
    if payload.get("schema") != 1 or not isinstance(source, dict):
        raise ValueError("Unsupported pinned SPDX catalog schema")
    for key, expected in SPDX_EXPECTED_SOURCE.items():
        if source.get(key) != expected:
            raise ValueError(f"Pinned SPDX catalog source mismatch: {key}")
    license_rows = payload.get("licenses")
    exception_rows = payload.get("exceptions")
    if not isinstance(license_rows, list) or len(license_rows) != 745:
        raise ValueError("Pinned SPDX license count mismatch")
    if not isinstance(exception_rows, list) or len(exception_rows) != 86:
        raise ValueError("Pinned SPDX exception count mismatch")

    licenses: dict[str, dict] = {}
    exceptions: dict[str, dict] = {}
    for row in license_rows:
        if not isinstance(row, dict):
            raise ValueError("Malformed SPDX license row")
        identifier = row.get("id")
        if not isinstance(identifier, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9.+-]*", identifier):
            raise ValueError("Malformed SPDX license identifier")
        if identifier in licenses:
            raise ValueError(f"Duplicate SPDX license identifier: {identifier}")
        if any(type(row.get(key)) is not bool for key in ("fsf_libre", "osi_approved", "deprecated")):
            raise ValueError(f"Malformed SPDX license metadata: {identifier}")
        licenses[identifier] = row

    for row in exception_rows:
        if not isinstance(row, dict):
            raise ValueError("Malformed SPDX exception row")
        identifier = row.get("id")
        if not isinstance(identifier, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9.+-]*", identifier):
            raise ValueError("Malformed SPDX exception identifier")
        if identifier in exceptions:
            raise ValueError(f"Duplicate SPDX exception identifier: {identifier}")
        if type(row.get("deprecated")) is not bool:
            raise ValueError(f"Malformed SPDX exception metadata: {identifier}")
        exceptions[identifier] = row
    return licenses, exceptions, source


SPDX_LICENSES, SPDX_EXCEPTIONS, SPDX_SOURCE = _load_spdx_catalog()
SPDX_LICENSES_CASEFOLD = {key.casefold(): value for key, value in SPDX_LICENSES.items()}
SPDX_EXCEPTIONS_CASEFOLD = {key.casefold(): value for key, value in SPDX_EXCEPTIONS.items()}

# DEP-5 shorthand aliases are exact spellings, not fuzzy matches.
ALIASES = {
    "gpl-1+": "GPL-1.0-or-later",
    "gpl-1": "GPL-1.0-only",
    "gpl-2+": "GPL-2.0-or-later",
    "gpl-2.0+": "GPL-2.0-or-later",
    "gpl-2": "GPL-2.0-only",
    "gpl-2.0": "GPL-2.0-only",
    "gpl-3+": "GPL-3.0-or-later",
    "gpl-3.0+": "GPL-3.0-or-later",
    "gpl-3": "GPL-3.0-only",
    "gpl-3.0": "GPL-3.0-only",
    "lgpl-2+": "LGPL-2.0-or-later",
    "lgpl-2.0+": "LGPL-2.0-or-later",
    "lgpl-2": "LGPL-2.0-only",
    "lgpl-2.0": "LGPL-2.0-only",
    "lgpl-2.1+": "LGPL-2.1-or-later",
    "lgpl-2.1": "LGPL-2.1-only",
    "lgpl-3+": "LGPL-3.0-or-later",
    "lgpl-3.0+": "LGPL-3.0-or-later",
    "lgpl-3": "LGPL-3.0-only",
    "lgpl-3.0": "LGPL-3.0-only",
    "agpl-3+": "AGPL-3.0-or-later",
    "agpl-3": "AGPL-3.0-only",
    "expat": "MIT",
    "mit/x11": "MIT",
    "x11": "MIT",
    "bsd-3-clause": "BSD-3-Clause",
    "bsd-3-clause-license": "BSD-3-Clause",
    "bsd-2-clause": "BSD-2-Clause",
    "bsd-2-clause-license": "BSD-2-Clause",
    "bsd-4-clause": "BSD-4-Clause",
    "apache-2": "Apache-2.0",
    "apache2": "Apache-2.0",
    "public-domain": "Public-Domain",
    "publicdomain": "Public-Domain",
    "artistic": "Artistic-1.0",
    "cc0": "CC0-1.0",
    "ofl-1.1": "OFL-1.1",
    "sil-ofl-1.1": "OFL-1.1",
    "sil-1.1": "OFL-1.1",
    "0bsd": "0BSD",
    "afl-2.0": "AFL-2.0",
    "afl-2.1": "AFL-2.1",
    "w3c": "W3C",
    "zpl-2.1": "ZPL-2.1",
    "bsd-2-clause-patent": "BSD-2-Clause-Patent",
    "unicode-3.0": "Unicode-3.0",
    "postgresql": "PostgreSQL",
    "boost-1.0": "BSL-1.0",
    "lppl-1.0": "LPPL-1.0",
    "lppl-1.3c": "LPPL-1.3c",
    "fsfap": "FSFAP",
    "fsful": "FSFUL",
    "fsfullr": "FSFULLR",
    "gfdl-niv-1.1": "GFDL-1.1-no-invariants-only",
    "gfdl-niv-1.1+": "GFDL-1.1-no-invariants-or-later",
    "gfdl-niv-1.2": "GFDL-1.2-no-invariants-only",
    "gfdl-niv-1.2+": "GFDL-1.2-no-invariants-or-later",
    "gfdl-niv-1.3": "GFDL-1.3-no-invariants-only",
    "gfdl-niv-1.3+": "GFDL-1.3-no-invariants-or-later",
}

# These old Debian spellings are recognized as exception tags, but are not
# SPDX exception identifiers. They remain visible in the report.
LEGACY_EXCEPTION_TAGS = {
    "classpath-exception-2.0", "gcc-exception-3.1", "gcc-exception",
    "font-exception-2.0", "bison-exception-2.2", "autoconf-exception-3.0",
    "autoconf-exception-2.0", "openssl-exception",
    "linux-syscall-note", "universal-foss-exception-1.0",
}
LEGACY_LICENSE_TAGS = {"Public-Domain"}

CONNECTORS = {
    "and", "or", "with", "plus", "later", "only", "version", "v",
    "license", "exception", "the", "a", "an", "of", "for", "as",
    "published", "by", "free", "software", "foundation", "fsf",
}

def _paragraphs(text: str) -> list[dict[str, str]]:
    """Parse Debian copyright-format paragraphs and continuation fields."""
    result: list[dict[str, str]] = []
    normalized = text.replace("\r\n", "\n").replace("\r", "\n")
    for raw in re.split(r"\n[ \t]*\n", normalized):
        fields: dict[str, str] = {}
        current: str | None = None
        for line in raw.splitlines():
            if not line or line.lstrip().startswith("#"):
                continue
            if line[:1].isspace():
                if current is not None:
                    fields[current] += "\n" + line[1:]
                continue
            if ":" not in line:
                current = None
                continue
            name, value = line.split(":", 1)
            if not re.fullmatch(r"[A-Za-z][A-Za-z0-9-]*", name):
                current = None
                continue
            current = name.lower()
            fields[current] = value.strip()
        if fields:
            result.append(fields)
    return result


def license_expressions(text: str) -> list[str]:
    """Return unique first-line DEP-5 License identifiers, not license prose."""
    expressions: list[str] = []
    for paragraph in _paragraphs(text):
        value = paragraph.get("license", "").split("\n", 1)[0].strip()
        if value and value not in expressions:
            expressions.append(value)
    return expressions


def classify_expression(expression: str) -> dict:
    if RESTRICTIVE.search(expression):
        return {
            "status": "explicit-restriction",
            "recognized": [],
            "spdx_ids": [],
            "spdx_exceptions": [],
            "not_preapproved": [],
            "legacy_tags": [],
            "legacy_exceptions": [],
            "unknown_tokens": [],
            "reason": "license field contains a restrictive term",
        }

    normalized_text = expression.strip()
    normalized_text = re.sub(
        r"\bOpenSSL\s+exception\b", "openssl-exception", normalized_text,
        flags=re.IGNORECASE,
    )
    normalized_text = re.sub(
        r"\bQt-1\.0\s+exception\b", "Qt-GPL-exception-1.0", normalized_text,
        flags=re.IGNORECASE,
    )
    normalized_text = re.sub(
        r"\bLLVM\s+exception\b", "LLVM-exception", normalized_text,
        flags=re.IGNORECASE,
    )
    normalized_text = re.sub(
        r"\bLibtool\s+exception\b", "Libtool-exception", normalized_text,
        flags=re.IGNORECASE,
    )
    if re.fullmatch(r"public\s+domain", normalized_text, re.IGNORECASE):
        normalized_text = "Public-Domain"

    tokens = TOKEN.findall(normalized_text)
    if not tokens:
        return {
            "status": "needs-human-review",
            "recognized": [],
            "spdx_ids": [],
            "spdx_exceptions": [],
            "not_preapproved": [],
            "legacy_tags": [],
            "legacy_exceptions": [],
            "unknown_tokens": [],
            "reason": "license identifier is empty or unparseable",
        }

    recognized: list[str] = []
    spdx_ids: list[str] = []
    spdx_exceptions: list[str] = []
    not_preapproved: list[str] = []
    legacy_tags: list[str] = []
    legacy_exceptions: list[str] = []
    unknown: list[str] = []

    for token in tokens:
        lower = token.casefold()
        if lower in CONNECTORS:
            continue

        exception = SPDX_EXCEPTIONS_CASEFOLD.get(lower)
        if exception is not None:
            identifier = exception["id"]
            recognized.append("exception:" + identifier)
            spdx_exceptions.append(identifier)
            if exception["deprecated"]:
                not_preapproved.append(identifier)
            continue

        if lower in LEGACY_EXCEPTION_TAGS:
            recognized.append("exception:" + lower)
            legacy_exceptions.append(lower)
            continue

        canonical = ALIASES.get(lower, token)
        license_row = SPDX_LICENSES_CASEFOLD.get(canonical.casefold())
        if license_row is not None:
            identifier = license_row["id"]
            recognized.append(identifier)
            spdx_ids.append(identifier)
            if not (license_row["fsf_libre"] or license_row["osi_approved"]) or license_row["deprecated"]:
                not_preapproved.append(identifier)
            continue

        if canonical in LEGACY_LICENSE_TAGS:
            recognized.append(canonical)
            legacy_tags.append(canonical)
            continue

        unknown.append(token)

    if unknown:
        status = "needs-human-review"
        reason = "one or more identifiers are not mapped by the pinned SPDX catalog or conservative DEP-5 aliases"
    elif not_preapproved or legacy_tags:
        status = "spdx-identified-needs-human-review"
        reason = "identifiers are known, but one or more are not FSF Libre/OSI-approved in the pinned metadata or are non-SPDX Debian tags"
    elif not recognized:
        status = "needs-human-review"
        reason = "no recognized license or exception identifier"
    else:
        status = "recognized-open-license-candidate"
        reason = "all license identifiers are mapped to SPDX FSF Libre/OSI metadata or a known Debian exception; human review is still required"

    return {
        "status": status,
        "recognized": sorted(set(recognized)),
        "spdx_ids": sorted(set(spdx_ids)),
        "spdx_exceptions": sorted(set(spdx_exceptions)),
        "not_preapproved": sorted(set(not_preapproved)),
        "legacy_tags": sorted(set(legacy_tags)),
        "legacy_exceptions": sorted(set(legacy_exceptions)),
        "unknown_tokens": sorted(set(unknown)),
        "reason": reason,
    }

def _safe_notice(root: Path, row: dict) -> tuple[str | None, str | None]:
    copyright = row.get("copyright")
    if not isinstance(copyright, dict) or copyright.get("status") != "present-unreviewed":
        return None, "notice-not-present-in-inventory"
    relative = copyright.get("path")
    if not isinstance(relative, str) or not relative:
        return None, "notice-path-missing"
    path_value = Path(relative)
    if path_value.is_absolute() or ".." in path_value.parts:
        return None, "unsafe-notice-path"
    candidate = root / path_value
    try:
        resolved = candidate.resolve(strict=True)
    except (OSError, RuntimeError):
        return None, "notice-unreadable"
    if not resolved.is_relative_to(root):
        return None, "notice-escapes-rootfs"
    try:
        info = resolved.stat()
    except OSError:
        return None, "notice-unreadable"
    if not stat.S_ISREG(info.st_mode) or not 0 < info.st_size <= MAX_NOTICE_BYTES:
        return None, "notice-not-regular-or-out-of-bounds"
    data = resolved.read_bytes()
    digest = hashlib.sha256(data).hexdigest()
    if digest != copyright.get("sha256"):
        return None, "notice-hash-mismatch"
    try:
        return data.decode("utf-8"), None
    except UnicodeDecodeError:
        return None, "notice-not-utf8"


def review(root: Path, inventory: dict) -> dict:
    root = root.resolve(strict=True)
    if root == Path("/") or not root.is_dir():
        raise ValueError("Use a prepared disposable rootfs, not the host")
    if inventory.get("schema") != 1 or not isinstance(inventory.get("packages"), list):
        raise ValueError("Unsupported release inventory schema")

    packages = []
    counts: Counter[str] = Counter()
    expression_counts: Counter[str] = Counter()
    expression_assessments: dict[str, dict] = {}
    for row in inventory["packages"]:
        if not isinstance(row, dict) or not isinstance(row.get("binary"), str):
            raise ValueError("Malformed package inventory entry")
        binary = row["binary"]
        text, notice_error = _safe_notice(root, row)
        expressions = license_expressions(text) if text is not None else []
        assessments = [classify_expression(value) for value in expressions]
        if notice_error:
            status = "needs-human-review"
            reason = notice_error
        elif not expressions:
            status = "needs-human-review"
            reason = "no DEP-5 License field found"
        elif any(item["status"] == "explicit-restriction" for item in assessments):
            status = "explicit-restriction"
            reason = "at least one declared license contains an explicit restrictive term"
        elif any(item["status"] == "needs-human-review" for item in assessments):
            status = "needs-human-review"
            reason = "one or more declared license expressions contain unmapped identifiers"
        elif any(item["status"] == "spdx-identified-needs-human-review" for item in assessments):
            status = "spdx-identified-needs-human-review"
            reason = "all identifiers are mapped, but one or more require human license interpretation"
        else:
            status = "recognized-open-license-candidate"
            reason = "all identifiers are mapped; human review is still required"
        counts[status] += 1
        for expression, assessment in zip(expressions, assessments):
            expression_counts[expression] += 1
            expression_assessments[expression] = assessment
        notice = row.get("copyright")
        packages.append({
            "binary": binary,
            "source_package": row.get("source_package"),
            "source_version": row.get("source_version"),
            "version": row.get("version"),
            "notice_path": notice.get("path") if isinstance(notice, dict) else None,
            "notice_sha256": notice.get("sha256") if isinstance(notice, dict) else None,
            "license_expressions": expressions,
            "assessments": assessments,
            "machine_assessment": status,
            "reason": reason,
        })

    unique_sources = {
        (row.get("source_package"), row.get("source_version"))
        for row in inventory["packages"]
        if isinstance(row, dict) and isinstance(row.get("source_package"), str)
        and isinstance(row.get("source_version"), str)
    }
    unique_notices = {
        row.get("copyright", {}).get("sha256")
        for row in inventory["packages"]
        if isinstance(row, dict) and isinstance(row.get("copyright"), dict)
        and isinstance(row.get("copyright", {}).get("sha256"), str)
    }
    needs_human_review = (
        counts["needs-human-review"] +
        counts["spdx-identified-needs-human-review"]
    )

    return {
        "schema": 1,
        "status": "machine-assessment-only",
        "policy": "dep5-spdx-pinned-list-v2",
        "spdx_catalog": SPDX_SOURCE,
        "source_inventory_sha256": hashlib.sha256(
            json.dumps(inventory, sort_keys=True, separators=(",", ":")).encode("utf-8")
        ).hexdigest(),
        "package_count": len(packages),
        "summary": {
            "recognized_open_license_candidates": counts["recognized-open-license-candidate"],
            "spdx_identified_needs_human_review": counts["spdx-identified-needs-human-review"],
            "needs_human_review": needs_human_review,
            "unmapped_or_unparseable": counts["needs-human-review"],
            "explicit_restriction_indicators": counts["explicit-restriction"],
            "unique_source_packages": len(unique_sources),
            "unique_notice_hashes": len(unique_notices),
            "unique_license_expressions": len(expression_counts),
            "license_expression_occurrences": sum(expression_counts.values()),
        },
        "license_expressions": [
            {
                "expression": expression,
                "package_count": count,
                "assessment": expression_assessments[expression],
            }
            for expression, count in sorted(expression_counts.items())
        ],
        "redistribution_approved": False,
        "legal_review_completed": False,
        "packages": sorted(packages, key=lambda item: item["binary"]),
        "notice": (
            "Machine recognition is not legal advice, SPDX validation of the source text, "
            "corresponding-source verification, or redistribution approval. FSF Libre and "
            "OSI flags are metadata aids, not a legal decision. Every package still requires "
            "human review; the script never approves redistribution."
        ),
    }

def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("rootfs", type=Path)
    parser.add_argument("--inventory", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    try:
        if not args.inventory.is_file() or args.inventory.is_symlink():
            raise ValueError("Expected a regular release inventory JSON")
        inventory = json.loads(args.inventory.read_text(encoding="utf-8"))
        report = review(args.rootfs, inventory)
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    except (OSError, UnicodeError, json.JSONDecodeError, ValueError) as exc:
        parser.exit(1, f"License analysis failed: {exc}\n")
    print(json.dumps(report["summary"], sort_keys=True))
    print("Redistribution approval remains false; this report is evidence only.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

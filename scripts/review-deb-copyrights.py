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

# Common identifiers and Debian DEP-5 spellings. Recognition is deliberately
# conservative: an unknown identifier is sent to human review, never guessed.
ALIASES = {
    "gpl-2+": "GPL-2.0-or-later",
    "gpl-2.0+": "GPL-2.0-or-later",
    "gpl-2": "GPL-2.0-only",
    "gpl-2.0": "GPL-2.0-only",
    "gpl-3+": "GPL-3.0-or-later",
    "gpl-3.0+": "GPL-3.0-or-later",
    "gpl-3": "GPL-3.0-only",
    "gpl-3.0": "GPL-3.0-only",
    "lgpl-2.1+": "LGPL-2.1-or-later",
    "lgpl-2.1": "LGPL-2.1-only",
    "lgpl-3+": "LGPL-3.0-or-later",
    "lgpl-3.0+": "LGPL-3.0-or-later",
    "lgpl-3": "LGPL-3.0-only",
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
}

KNOWN_LICENSES = {
    "MIT", "BSD-2-Clause", "BSD-3-Clause", "BSD-4-Clause", "ISC", "Zlib",
    "Apache-2.0", "GPL-2.0-only", "GPL-2.0-or-later", "GPL-3.0-only",
    "GPL-3.0-or-later", "LGPL-2.1-only", "LGPL-2.1-or-later",
    "LGPL-3.0-only", "LGPL-3.0-or-later", "AGPL-3.0-only",
    "AGPL-3.0-or-later", "MPL-1.1", "MPL-2.0", "EPL-1.0", "EPL-2.0",
    "CDDL-1.0", "CDDL-1.1", "EUPL-1.1", "EUPL-1.2", "Artistic-1.0",
    "Artistic-2.0", "Python-2.0", "PSF-2.0", "CC0-1.0", "CC-BY-3.0",
    "CC-BY-4.0", "CC-BY-SA-2.5", "CC-BY-SA-3.0", "CC-BY-SA-4.0",
    "OFL-1.1", "GFDL-1.2", "GFDL-1.3", "Unicode-DFS-2016", "OpenSSL",
    "FTL", "ICU", "NCSA", "BSL-1.0", "Boost-1.0", "WTFPL",
    "Public-Domain", "Unlicense",
}

CONNECTORS = {
    "and", "or", "with", "plus", "later", "only", "version", "v",
    "license", "exception", "the", "a", "an", "of", "for", "as",
    "published", "by", "free", "software", "foundation", "fsf",
}
KNOWN_EXCEPTIONS = {
    "classpath-exception-2.0", "gcc-exception-3.1", "gcc-exception",
    "font-exception-2.0", "bison-exception-2.2", "autoconf-exception-3.0",
    "autoconf-exception-2.0", "llvm-exception", "openssl-exception",
    "linux-syscall-note", "universal-foss-exception-1.0",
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
        return {"status": "explicit-restriction", "recognized": [],
                "unknown_tokens": [], "reason": "license field contains a restrictive term"}

    normalized_text = expression.strip()
    normalized_text = re.sub(r"\bOpenSSL\s+exception\b", "openssl-exception", normalized_text, flags=re.IGNORECASE)
    if re.fullmatch(r"public\s+domain", normalized_text, re.IGNORECASE):
        normalized_text = "Public-Domain"

    tokens = TOKEN.findall(normalized_text)
    if not tokens:
        return {"status": "needs-human-review", "recognized": [],
                "unknown_tokens": [], "reason": "license identifier is empty or unparseable"}

    recognized: list[str] = []
    unknown: list[str] = []
    for token in tokens:
        lower = token.lower()
        if lower in CONNECTORS:
            continue
        if lower in KNOWN_EXCEPTIONS:
            recognized.append("exception:" + lower)
            continue
        canonical = ALIASES.get(lower, token)
        if canonical in KNOWN_LICENSES:
            recognized.append(canonical)
        else:
            unknown.append(token)

    if unknown:
        return {"status": "needs-human-review", "recognized": sorted(set(recognized)),
                "unknown_tokens": sorted(set(unknown)),
                "reason": "one or more license identifiers are outside the conservative recognition set"}
    if not recognized:
        return {"status": "needs-human-review", "recognized": [],
                "unknown_tokens": [], "reason": "no recognized license identifier"}
    return {"status": "recognized-open-license-candidate",
            "recognized": sorted(set(recognized)), "unknown_tokens": [],
            "reason": "known identifier only; this is not a legal review or redistribution approval"}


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
        elif any(item["status"] != "recognized-open-license-candidate" for item in assessments):
            status = "needs-human-review"
            reason = "one or more declared license expressions need manual interpretation"
        else:
            status = "recognized-open-license-candidate"
            reason = "all declared identifiers are recognized; human review is still required"
        counts[status] += 1
        for expression in expressions:
            expression_counts[expression] += 1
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

    return {
        "schema": 1,
        "status": "machine-assessment-only",
        "policy": "conservative-dep5-identifiers-v1",
        "source_inventory_sha256": hashlib.sha256(
            json.dumps(inventory, sort_keys=True, separators=(",", ":")).encode("utf-8")
        ).hexdigest(),
        "package_count": len(packages),
        "summary": {
            "recognized_open_license_candidates": counts["recognized-open-license-candidate"],
            "needs_human_review": counts["needs-human-review"],
            "explicit_restriction_indicators": counts["explicit-restriction"],
            "unique_license_expressions": len(expression_counts),
            "license_expression_occurrences": sum(expression_counts.values()),
        },
        "license_expressions": [
            {"expression": expression, "package_count": count}
            for expression, count in sorted(expression_counts.items())
        ],
        "redistribution_approved": False,
        "legal_review_completed": False,
        "packages": sorted(packages, key=lambda item: item["binary"]),
        "notice": "Machine recognition is not legal advice, SPDX validation, corresponding-source verification, or redistribution approval. Every package still requires human review.",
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

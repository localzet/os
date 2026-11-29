#!/usr/bin/env python3
"""Fail-closed redistribution gate for the exact assembled ISO rootfs."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path


def load_object(path: Path) -> dict:
    value = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(value, dict):
        raise ValueError(f"{path} must contain a JSON object")
    return value


def file_sha256(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def package_rows(packages: list, names: set[str]) -> list[dict]:
    return [
        row for row in packages
        if isinstance(row, dict)
        and (row.get("package") in names
             or str(row.get("binary", "")).split(":", 1)[0] in names)
    ]


def office_state(root: Path, manifest: dict, packages: list) -> tuple[bool, bool]:
    installed = bool(package_rows(packages, {"onlyoffice-desktopeditors"})) or (
        (root / "var/lib/dpkg/info/onlyoffice-desktopeditors.list").is_file()
        or (root / "opt/onlyoffice/desktopeditors").is_dir()
    )
    source = manifest.get("source")
    licensing = manifest.get("licensing")
    updates = manifest.get("updates")
    source = source if isinstance(source, dict) else {}
    licensing = licensing if isinstance(licensing, dict) else {}
    updates = updates if isinstance(updates, dict) else {}
    allowed = not installed or (
        source.get("mapping_status") == "verified"
        and licensing.get("redistribution_status") == "verified"
        and updates.get("status") == "verified"
    )
    return installed, allowed


def usernet_state(packages: list, manifest: dict) -> tuple[bool, bool]:
    rows = package_rows(packages, {"usernet"})
    installed = bool(rows)
    source = manifest.get("source")
    licensing = manifest.get("licensing")
    source_build = manifest.get("source_build")
    source = source if isinstance(source, dict) else {}
    licensing = licensing if isinstance(licensing, dict) else {}
    source_build = source_build if isinstance(source_build, dict) else {}
    expected_version = source_build.get("debian_package_version")
    version_match = bool(rows) and all(row.get("version") == expected_version for row in rows)
    allowed = not installed or (
        version_match
        and source.get("build_mapping_status") == "verified"
        and licensing.get("license_review_status") == "verified"
        and licensing.get("redistribution_status") == "verified"
    )
    return installed, allowed


def usernet_blocker_message(packages: list, manifest: dict) -> str:
    """Explain the actual failed UserNet redistribution predicates without stale claims."""
    rows = package_rows(packages, {"usernet"})
    source = manifest.get("source")
    licensing = manifest.get("licensing")
    source_build = manifest.get("source_build")
    source = source if isinstance(source, dict) else {}
    licensing = licensing if isinstance(licensing, dict) else {}
    source_build = source_build if isinstance(source_build, dict) else {}

    reasons = []
    expected_version = source_build.get("debian_package_version")
    version_match = bool(rows) and all(row.get("version") == expected_version for row in rows)
    if not version_match:
        reasons.append("the installed DEB version does not match the pinned source-build version")
    if source.get("build_mapping_status") != "verified":
        reasons.append("the source/build mapping is not verified")

    if (licensing.get("license_review_status") != "verified"
            or licensing.get("redistribution_status") != "verified"):
        detail = licensing.get("reason")
        if isinstance(detail, str) and detail.strip():
            # The manifest is repository data, but keep the plain-text report to
            # one bounded line so it cannot inject extra report sections.
            reasons.append(" ".join(detail.split()).rstrip(" .")[:1200])
        else:
            reasons.append("license and redistribution review are not verified")

    if not reasons:
        reasons.append("a required redistribution condition is not verified")
    return "UserNet Linux DEB redistribution is blocked: " + "; ".join(reasons) + "."


def netbird_state(root: Path, manifest: dict, packages: list) -> tuple[bool, bool, bool, list[str]]:
    installed_rows = package_rows(packages, {"netbird", "netbird-ui"})
    installed = bool(installed_rows)
    preload = root / "usr/share/localzet/network-preload"
    cache = preload / "netbird"
    if cache.is_symlink() or preload.is_symlink():
        names = [f"installed:{row.get('package')}@{row.get('version')}" for row in installed_rows]
        return installed, True, False, sorted(names + ["unsafe-symlink"])
    candidates = []
    if preload.is_dir():
        candidates.extend(preload.glob("netbird*.deb"))
        candidates.extend(cache.glob("*.deb"))
    bundled = bool(candidates)
    installed_names = [f"installed:{row.get('package')}@{row.get('version')}" for row in installed_rows]
    if not bundled and not installed:
        return False, False, True, []

    if any(path.is_symlink() or not path.is_file() for path in candidates):
        return installed, bundled, False, sorted(installed_names + [path.name for path in candidates])
    assets = manifest.get("assets")
    if not isinstance(assets, dict):
        return installed, bundled, False, sorted(installed_names + [path.name for path in candidates])
    expected = {
        spec.get("name"): spec
        for spec in assets.values()
        if isinstance(spec, dict) and isinstance(spec.get("name"), str)
    }
    actual_names = {path.name for path in candidates}
    exact = bool(expected) and actual_names == set(expected)
    digests_match = exact
    if exact:
        for path in candidates:
            spec = expected[path.name]
            if (type(spec.get("size")) is not int
                    or path.stat().st_size != spec["size"]
                    or file_sha256(path) != spec.get("sha256")):
                digests_match = False
                break

    expected_version = manifest.get("version")
    installed_match = not installed or all(row.get("version") == expected_version for row in installed_rows)
    source = manifest.get("source")
    licensing = manifest.get("licensing")
    updates = manifest.get("updates")
    source = source if isinstance(source, dict) else {}
    licensing = licensing if isinstance(licensing, dict) else {}
    updates = updates if isinstance(updates, dict) else {}
    reviewed = (
        source.get("mapping_status") == "verified"
        and licensing.get("license_review_status") == "verified"
        and licensing.get("redistribution_status") == "verified"
        and updates.get("status") == "verified"
    )
    allowed = bundled and exact and digests_match and installed_match and reviewed
    return installed, bundled, allowed, sorted(actual_names | set(installed_names))

def safe_root_file(root: Path, path: Path) -> bool:
    try:
        resolved = path.resolve(strict=True)
    except (OSError, RuntimeError):
        return False
    return resolved.is_relative_to(root) and resolved.is_file()


def telegram_state(root: Path, directory: Path) -> bool:
    info_path = directory / "app-info.txt"
    refs_path = directory / "refs.tsv"
    fields = {}
    if info_path.is_file():
        for line in info_path.read_text(encoding="utf-8").splitlines():
            if ":" in line:
                key, value = line.split(":", 1)
                fields[key.strip()] = value.strip()
    commit = fields.get("Commit", "")
    refs = []
    if refs_path.is_file():
        refs = [
            row.split("\t")
            for row in refs_path.read_text(encoding="utf-8").splitlines()
            if row.startswith("app/org.telegram.desktop/")
        ]
    import re
    identity_ok = (
        fields.get("ID") == "org.telegram.desktop"
        and fields.get("Ref") == "app/org.telegram.desktop/x86_64/stable"
        and fields.get("License") == "GPL-3.0"
        and fields.get("Origin") == "flathub"
        and re.fullmatch(r"[a-f0-9]{64}", commit) is not None
        and len(refs) == 1
        and len(refs[0]) == 3
        and refs[0][1] == commit
        and refs[0][2] == "flathub"
    )
    if not identity_ok:
        return False

    installed_review = root / "usr/share/localzet/telegram-review"
    installed_commit = installed_review / "app-commit"
    installed_refs = installed_review / "refs.tsv"
    desktop = root / "var/lib/flatpak/exports/share/applications/org.telegram.desktop.desktop"
    return (
        safe_root_file(root, installed_commit)
        and safe_root_file(root, installed_refs)
        and safe_root_file(root, desktop)
        and installed_commit.read_text(encoding="utf-8").strip() == commit
        and installed_refs.read_text(encoding="utf-8") == refs_path.read_text(encoding="utf-8")
    )

def evaluate(root: Path, inventory: dict, office: dict, usernet: dict,
             netbird: dict, telegram_review: Path) -> dict:
    root = root.resolve(strict=True)
    packages = inventory.get("packages")
    missing_copyright = inventory.get("copyright_review_required")
    if not isinstance(packages, list) or not isinstance(missing_copyright, list):
        raise ValueError("Package inventory is incomplete; refusing ISO publication")

    office_installed, office_allowed = office_state(root, office, packages)
    usernet_installed, usernet_allowed = usernet_state(packages, usernet)
    netbird_installed, netbird_bundled, netbird_allowed, netbird_files = netbird_state(root, netbird, packages)
    netbird_present = netbird_installed or netbird_bundled
    telegram_allowed = telegram_state(root, telegram_review)

    blockers = []
    if office_installed and not office_allowed:
        blockers.append(
            "ONLYOFFICE exact corresponding source/build mapping, redistribution status, "
            "and supported update channel are not verified."
        )
    if usernet_installed and not usernet_allowed:
        blockers.append(
            "UserNet Linux DEB has a pinned GPL-3.0 source tag, but its binary build-to-source "
            "mapping, complete dependency notices, and redistribution review are not verified."
        )
    if netbird_present and not netbird_allowed:
        blockers.append(
            "NetBird is installed or bundled in the offline cache; exact package hashes, corresponding "
            "source/build mapping, license review, and supported update channel must all be verified."
        )
    if missing_copyright:
        blockers.append(
            "Installed packages missing a Debian copyright notice: "
            + ", ".join(sorted(missing_copyright))
        )
    if not telegram_allowed:
        blockers.append(
            "Telegram Flatpak identity, GPL-3.0 license, Flathub origin, or exact app commit evidence is missing."
        )

    return {
        "allowed": not blockers,
        "office_installed": office_installed,
        "usernet_installed": usernet_installed,
        "netbird_installed": netbird_installed,
        "netbird_bundled": netbird_bundled,
        "netbird_present": netbird_present,
        "netbird_files": netbird_files,
        "telegram_verified": telegram_allowed,
        "blockers": blockers,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--inventory", type=Path, required=True)
    parser.add_argument("--office", type=Path, required=True)
    parser.add_argument("--usernet", type=Path, required=True)
    parser.add_argument("--netbird", type=Path, required=True)
    parser.add_argument("--telegram-review", type=Path, required=True)
    parser.add_argument("--blocked-report", type=Path, required=True)
    args = parser.parse_args()

    result = evaluate(
        args.root,
        load_object(args.inventory),
        load_object(args.office),
        load_object(args.usernet),
        load_object(args.netbird),
        args.telegram_review,
    )
    output_path = os.environ.get("GITHUB_OUTPUT")
    if output_path:
        with open(output_path, "a", encoding="utf-8") as output:
            for key in ("allowed", "office_installed", "usernet_installed",
                        "netbird_installed", "netbird_bundled", "netbird_present", "telegram_verified"):
                output.write(f"{key}={'true' if result[key] else 'false'}\n")

    if result["blockers"]:
        body = [
            "This Complete RC was installed and tested in disposable CI, but redistribution is blocked.",
            "The ISO is not a public release or a redistributable download.",
            "",
            "Unresolved redistribution gates:",
            *[f"- {reason}" for reason in result["blockers"]],
            "",
            "The checksum is evidence only; it is not a download.",
        ]
        args.blocked_report.write_text("\n".join(body) + "\n", encoding="utf-8")
        print("::notice::Complete RC redistribution gate is closed; the ISO will not be uploaded.")
    else:
        args.blocked_report.unlink(missing_ok=True)
        print("PASS: all bundled third-party redistribution gates are verified")
    print(json.dumps(result, ensure_ascii=False, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

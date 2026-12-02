#!/usr/bin/env python3
"""Create an unpublished GitHub draft for a verified but non-redistributable RC.

The public redistribution gate remains authoritative. This path is only for
private engineering evaluation after the exact installed-image tests succeed.
ISO parts are streamed one at a time to keep runner disk usage bounded.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import zipfile

MAX_RELEASE_ASSET_BYTES = 2 * 1024**3 - 1
DEFAULT_CHUNK_BYTES = 1_800_000_000
READ_BLOCK_BYTES = 4 * 1024 * 1024
ISO_NAME = "localzet-aurora-complete-rc.iso"
REFERENCE_SHA256 = "0352fc93154997b1bb7e3510a797f2fc74a257477957b9a023ab6fe1261622af"
SAFE_EVIDENCE_SUFFIXES = {".png", ".ppm", ".log", ".txt", ".json", ".md", ".zip", ".sha256", ".sig", ".asc"}
FORBIDDEN_PARTS = {"rootfs", "home", "secrets", "credentials", "tokens"}


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(READ_BLOCK_BYTES), b""):
            digest.update(chunk)
    return digest.hexdigest()


def read_iso_digest(checksum_file: Path, iso: Path) -> str:
    for line in checksum_file.read_text(encoding="utf-8").splitlines():
        fields = line.strip().split(maxsplit=1)
        if len(fields) != 2:
            continue
        name = fields[1].lstrip("*")
        if Path(name).name == iso.name and re.fullmatch(r"[0-9a-f]{64}", fields[0]):
            actual = sha256_file(iso)
            if actual != fields[0]:
                raise ValueError(f"ISO checksum mismatch: expected {fields[0]}, got {actual}")
            return actual
    raise ValueError(f"{checksum_file} does not contain a sha256 entry for {iso.name}")


def hash_iso_parts(iso: Path, chunk_bytes: int) -> list[dict]:
    if not 0 < chunk_bytes <= MAX_RELEASE_ASSET_BYTES:
        raise ValueError("Each split asset must remain below GitHub's 2 GiB release-asset limit")
    parts: list[dict] = []
    with iso.open("rb") as source:
        index = 0
        while True:
            remaining = chunk_bytes
            digest = hashlib.sha256()
            size = 0
            while remaining:
                data = source.read(min(READ_BLOCK_BYTES, remaining))
                if not data:
                    break
                digest.update(data)
                size += len(data)
                remaining -= len(data)
            if size == 0:
                break
            if size > MAX_RELEASE_ASSET_BYTES:
                raise ValueError("A split asset exceeds GitHub's 2 GiB limit")
            parts.append({
                "name": f"{ISO_NAME}.part-{index:02d}",
                "size": size,
                "sha256": digest.hexdigest(),
            })
            index += 1
            if size < chunk_bytes:
                break
    if not parts:
        raise ValueError("Cannot split an empty ISO")
    return parts


def require_blocked_inventory(inventory_path: Path, blocked_report: Path) -> dict:
    inventory = json.loads(inventory_path.read_text(encoding="utf-8"))
    if inventory.get("status") != "review-required":
        raise ValueError("Private draft is only permitted for an explicitly unreviewed package inventory")
    if inventory.get("redistribution_approved") is not False:
        raise ValueError("Private draft refused: package inventory is not explicitly unapproved")
    if not inventory.get("license_review_required"):
        raise ValueError("Private draft refused: no outstanding package license-review list was recorded")
    if not blocked_report.is_file() or blocked_report.is_symlink() or blocked_report.stat().st_size == 0:
        raise ValueError("Missing non-empty REDISTRIBUTION-BLOCKED report")
    return inventory


def write_checksums(parts: list[dict], iso_digest: str, output_dir: Path) -> tuple[Path, Path, Path]:
    parts_file = output_dir / "PARTS.sha256"
    parts_file.write_text(
        "".join(f"{part['sha256']}  {part['name']}\n" for part in parts),
        encoding="utf-8",
    )
    iso_file = output_dir / f"{ISO_NAME}.sha256"
    iso_file.write_text(f"{iso_digest}  {ISO_NAME}\n", encoding="utf-8")
    reassemble = output_dir / "REASSEMBLE.txt"
    reassemble.write_text(
        "Run these commands in the directory containing all downloaded part files:\n\n"
        "sha256sum -c PARTS.sha256\n"
        f"cat {ISO_NAME}.part-* > {ISO_NAME}\n"
        f"sha256sum -c {ISO_NAME}.sha256\n\n"
        "Do not boot or write the image until the final ISO checksum passes.\n",
        encoding="utf-8",
    )
    return parts_file, iso_file, reassemble


def safe_evidence_files(root: Path) -> list[tuple[Path, str]]:
    selected: list[tuple[Path, str]] = []

    def add(path: Path, arcname: str) -> None:
        if path.is_symlink() or not path.is_file():
            return
        if any(part.lower() in FORBIDDEN_PARTS for part in Path(arcname).parts):
            return
        if path.suffix.lower() not in SAFE_EVIDENCE_SUFFIXES:
            return
        selected.append((path, arcname))

    logs = root / "candidate-logs"
    if logs.is_dir() and not logs.is_symlink():
        for path in sorted(logs.rglob("*")):
            if path.is_file():
                add(path, str(Path("candidate-logs") / path.relative_to(logs)))

    fixed = (
        "bios.log", "uefi.log", "grub-bios.ppm", "grub-uefi.ppm",
        "plymouth-bios.ppm", "plymouth-uefi.ppm", "filesystem.manifest",
        "package-inventory.json", "license-analysis.json",
        "REDISTRIBUTION-BLOCKED.txt", "redistribution-review-packet.zip",
        "redistribution-review-summary.json", "archive-profile-plan.json",
        "BUILD-COMMIT", "netbird.json", "usernet.json",
    )
    for name in fixed:
        add(root / name, name)

    telegram = root / "telegram-review"
    if telegram.is_dir() and not telegram.is_symlink():
        for path in sorted(telegram.rglob("*")):
            if path.is_file():
                add(path, str(Path("telegram-review") / path.relative_to(telegram)))
    return selected


def write_evidence_zip(root: Path, output_dir: Path, extra_files: list[Path]) -> Path:
    evidence = output_dir / "aurora-complete-rc-evidence.zip"
    entries = safe_evidence_files(root)
    with zipfile.ZipFile(evidence, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as archive:
        seen: set[str] = set()
        for path, arcname in entries:
            if arcname not in seen:
                archive.write(path, arcname)
                seen.add(arcname)
        for path in extra_files:
            if path.is_file() and not path.is_symlink() and path.name not in seen:
                archive.write(path, path.name)
                seen.add(path.name)
    return evidence


def write_notice(output_dir: Path, commit: str, iso_digest: str, inventory: dict, part_count: int) -> Path:
    notice = output_dir / "PRIVATE-ENGINEERING-NOTICE.md"
    notice.write_text(
        "# PRIVATE ENGINEERING CANDIDATE — DO NOT PUBLISH OR REDISTRIBUTE\n\n"
        "This is an unpublished GitHub draft for the repository owner to inspect. "
        "It is not a stable release and is not approved for public redistribution.\n\n"
        f"- Candidate commit: `{commit}`\n"
        f"- ISO: `{ISO_NAME}`\n"
        f"- ISO SHA-256: `{iso_digest}`\n"
        f"- Split assets: {part_count} (each below 2 GiB)\n"
        f"- Installed package inventory: {inventory['package_count']} packages; "
        f"{len(inventory['license_review_required'])} still require human license review\n"
        "- Redistribution gate: BLOCKED; the ISO is available only as a private engineering draft.\n"
        "- Hardware validation: QEMU/CI only. No physical disks or physical machines were operated.\n"
        "- Installer scope: the disposable test accepts a blank dedicated SSD with its own ESP; "
        "existing/partitioned targets and same-disk dual boot remain unsupported.\n"
        f"- Approved visual reference SHA-256: `{REFERENCE_SHA256}`; the original PNG is absent, "
        "so visual equivalence is not claimed.\n"
        "- Wallpaper: Executive Dusk is a candidate draft, not a substitute for the missing reference.\n"
        "- ONLYOFFICE: consent-based signed Flathub offer; the payload is not bundled and its "
        "host-filesystem/network permissions must be disclosed.\n"
        "- UserNet/NetBird: on-demand only; not bundled. Proxy Only and leak-free routing are not certified.\n"
        "- Containers: tested rootless lifecycle; not Docker Desktop/Portainer parity. "
        "Remote rootless contexts and full installed-image resource administration remain open.\n"
        "- Windows: EXE/MSI and 32/64-bit smoke only; DXVK/VKD3D, Steam/Proton, GOG and Witcher 3 "
        "hardware validation remain open.\n\n"
        "Do not publish this draft, mirror its assets, or use it on a physical disk. "
        "The owner must review the exact installed screenshots and complete the physical QA and "
        "redistribution review before any public release.\n",
        encoding="utf-8",
    )
    return notice


def write_release_notes(output_dir: Path, commit: str, iso_digest: str, inventory: dict, part_count: int) -> Path:
    notes = output_dir / "RELEASE-NOTES.md"
    notes.write_text(
        "# Private Aurora Professional engineering candidate\n\n"
        "**DRAFT ONLY — NOT FOR PUBLIC DISTRIBUTION. Do not publish this release.**\n\n"
        f"Commit: `{commit}`\n\n"
        f"ISO SHA-256: `{iso_digest}`\n\n"
        f"The ISO is split into {part_count} assets below GitHub's per-asset size limit. "
        "Download every `localzet-aurora-complete-rc.iso.part-*` asset, then follow "
        "`REASSEMBLE.txt` and verify the final ISO checksum before booting.\n\n"
        "The installed-image job passed before this draft is created. Evidence is attached "
        "as `aurora-complete-rc-evidence.zip`, including actual installed screenshots, "
        "BIOS/UEFI logs, package inventory and the redistribution review packet.\n\n"
        "## Explicit limitations\n\n"
        f"- Redistribution is blocked: {len(inventory['license_review_required'])} package "
        "licenses still require human review. This is a private engineering artifact only.\n"
        "- No physical hardware or physical disk testing was performed; all installation evidence is QEMU-only.\n"
        "- The original approved PNG reference is absent (SHA-256 "
        f"`{REFERENCE_SHA256}`); the current wallpaper is a draft and no visual match is claimed.\n"
        "- Same-disk dual boot, Windows Boot Manager preservation on physical hardware, "
        "VMD/RST/NVMe/AHCI physical QA and recovery testing remain open.\n"
        "- UserNet/NetBird are on-demand and experimental; proxy-only routing is not certified.\n"
        "- ONLYOFFICE is a signed Flathub offer after explicit consent, not bundled; its broad "
        "filesystem/network permissions must be disclosed.\n"
        "- Containers are not Docker Desktop/Portainer parity; remote rootless contexts and "
        "full resource administration remain open.\n"
        "- DXVK/VKD3D, Steam/Proton, GOG and Witcher 3 hardware testing remain open.\n\n"
        "This draft is not a stable release. Do not publish or redistribute it.\n",
        encoding="utf-8",
    )
    return notes


def validate_context(repo: str, commit: str, ref_name: str) -> None:
    if repo != "localzet/os" or ref_name != "integration/aurora-professional-candidate":
        raise ValueError("Private draft upload is restricted to localzet/os on the exact candidate branch")
    if not re.fullmatch(r"[0-9a-f]{40}", commit):
        raise ValueError("GITHUB_SHA must be a full 40-character commit SHA")


def gh_run(args: list[str], *, allow_404: bool = False) -> subprocess.CompletedProcess[str]:
    result = subprocess.run(["gh", *args], text=True, capture_output=True, check=False)
    if result.returncode != 0 and not (allow_404 and ("404" in result.stderr or "Not Found" in result.stderr)):
        raise RuntimeError(f"GitHub CLI command failed: gh {' '.join(args)}\n{result.stderr[-4000:]}")
    return result


def gh_json(endpoint: str, *, optional: bool = False):
    result = gh_run(["api", endpoint], allow_404=optional)
    if result.returncode != 0:
        return None
    return json.loads(result.stdout)


def resolve_tag_commit(repo: str, tag: str) -> str | None:
    ref = gh_json(f"repos/{repo}/git/ref/tags/{tag}", optional=True)
    if ref is None:
        return None
    obj = ref["object"]
    if obj["type"] == "commit":
        return obj["sha"]
    if obj["type"] == "tag":
        tag_object = gh_json(f"repos/{repo}/git/tags/{obj['sha']}")
        return tag_object["object"]["sha"]
    raise ValueError(f"Unexpected tag object type: {obj['type']}")


def upload_private_draft(
    repo: str,
    tag: str,
    commit: str,
    title: str,
    notes: Path,
    iso: Path,
    chunk_bytes: int,
    part_specs: list[dict],
    output_dir: Path,
    static_assets: list[Path],
) -> str:
    release = gh_json(f"repos/{repo}/releases/tags/{tag}", optional=True)
    tag_commit = resolve_tag_commit(repo, tag)
    if tag_commit is not None and tag_commit != commit:
        raise ValueError("Refusing to reuse a tag that points at a different candidate commit")
    if release is not None and not release.get("draft"):
        raise ValueError("Refusing to modify a published release; private candidate must remain a draft")
    if release is None:
        gh_run([
            "release", "create", tag, "--draft", "--title", title,
            "--notes-file", str(notes), "--target", commit,
        ])
    else:
        gh_run(["release", "edit", tag, "--title", title, "--notes-file", str(notes)])

    if output_dir.is_symlink():
        raise ValueError("Temporary part directory must not be a symlink")
    output_dir.mkdir(parents=True, exist_ok=True)
    with iso.open("rb") as source:
        for spec in part_specs:
            part = output_dir / spec["name"]
            if part.is_symlink():
                raise ValueError(f"Refusing a pre-existing part symlink: {part.name}")
            digest = hashlib.sha256()
            remaining = spec["size"]
            try:
                with part.open("wb") as target:
                    while remaining:
                        data = source.read(min(READ_BLOCK_BYTES, remaining))
                        if not data:
                            raise ValueError(f"Unexpected end of ISO while streaming {part.name}")
                        target.write(data)
                        digest.update(data)
                        remaining -= len(data)
                if part.stat().st_size != spec["size"] or digest.hexdigest() != spec["sha256"]:
                    raise ValueError(f"ISO changed while preparing {part.name}")
                if part.stat().st_size > MAX_RELEASE_ASSET_BYTES:
                    raise ValueError(f"Release part exceeds GitHub's 2 GiB limit: {part.name}")
                gh_run(["release", "upload", tag, str(part), "--clobber"])
            finally:
                if part.exists() and not part.is_symlink():
                    part.unlink()

    gh_run(["release", "upload", tag, *[str(path) for path in static_assets], "--clobber"])
    final = gh_json(f"repos/{repo}/releases/tags/{tag}")
    if not final or final.get("draft") is not True:
        raise ValueError("GitHub did not retain the release as an unpublished draft")
    if final.get("tag_name") != tag or resolve_tag_commit(repo, tag) != commit:
        raise ValueError("Draft release tag does not resolve to the exact candidate commit")
    expected = {part["name"]: part for part in part_specs}
    expected.update({
        path.name: {"size": path.stat().st_size, "sha256": sha256_file(path)}
        for path in static_assets
    })
    actual_assets = {asset["name"]: asset for asset in final.get("assets", [])}
    for name, spec in expected.items():
        asset = actual_assets.get(name)
        if asset is None or asset.get("size") != spec["size"]:
            raise ValueError(f"Draft release asset missing or size mismatch: {name}")
        remote_digest = asset.get("digest")
        if remote_digest and remote_digest != f"sha256:{spec['sha256']}":
            raise ValueError(f"GitHub asset digest mismatch: {name}")
    return final["html_url"]


def prepare_candidate(
    *,
    iso: Path,
    checksum_file: Path,
    inventory_path: Path,
    blocked_report: Path,
    evidence_root: Path,
    output_dir: Path,
    chunk_bytes: int,
    commit: str,
) -> dict:
    if not iso.is_file() or iso.is_symlink() or iso.name != ISO_NAME:
        raise ValueError(f"Expected a regular {ISO_NAME}")
    if not checksum_file.is_file() or checksum_file.is_symlink():
        raise ValueError("Missing regular ISO checksum file")
    if not evidence_root.is_dir() or evidence_root.is_symlink():
        raise ValueError("Missing candidate evidence directory")
    if output_dir.is_symlink():
        raise ValueError("Output directory must not be a symlink")
    inventory = require_blocked_inventory(inventory_path, blocked_report)
    build_commit = (evidence_root / "BUILD-COMMIT").read_text(encoding="utf-8").strip()
    if build_commit != commit:
        raise ValueError("ISO provenance commit does not match the workflow SHA")
    iso_digest = read_iso_digest(checksum_file, iso)
    parts = hash_iso_parts(iso, chunk_bytes)

    output_dir.mkdir(parents=True, exist_ok=True)
    parts_file, iso_file, reassemble = write_checksums(parts, iso_digest, output_dir)
    notice = write_notice(output_dir, commit, iso_digest, inventory, len(parts))
    notes = write_release_notes(output_dir, commit, iso_digest, inventory, len(parts))
    evidence = write_evidence_zip(
        evidence_root, output_dir,
        [parts_file, iso_file, reassemble, notice, notes],
    )
    static_assets = [parts_file, iso_file, reassemble, notice, notes, evidence]
    for asset in static_assets:
        if asset.stat().st_size > MAX_RELEASE_ASSET_BYTES:
            raise ValueError(f"Release asset exceeds 2 GiB: {asset.name}")

    short = commit[:12]
    tag = f"private-aurora-professional-rc-{short}"
    title = f"Private Aurora Professional engineering candidate {short}"
    plan = {
        "schema": 1,
        "visibility": "unpublished-draft",
        "public_release": False,
        "tag": tag,
        "commit": commit,
        "iso": ISO_NAME,
        "iso_sha256": iso_digest,
        "package_count": inventory["package_count"],
        "license_review_required": len(inventory["license_review_required"]),
        "parts": parts,
        "assets": [{"name": p.name, "size": p.stat().st_size, "sha256": sha256_file(p)} for p in static_assets],
        "reassembly": reassemble.name,
        "notice": notice.name,
    }
    plan_path = output_dir / "private-candidate-release-plan.json"
    plan_path.write_text(json.dumps(plan, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    static_assets.append(plan_path)
    return {
        "plan": plan,
        "tag": tag,
        "title": title,
        "notes": notes,
        "parts": parts,
        "static_assets": static_assets,
        "iso_digest": iso_digest,
    }


def main_from_args(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--iso", required=True, type=Path)
    parser.add_argument("--sha256-file", required=True, type=Path)
    parser.add_argument("--inventory", required=True, type=Path)
    parser.add_argument("--blocked-report", required=True, type=Path)
    parser.add_argument("--evidence-root", required=True, type=Path)
    parser.add_argument("--output-dir", required=True, type=Path)
    parser.add_argument("--chunk-bytes", type=int, default=DEFAULT_CHUNK_BYTES)
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args(argv)

    try:
        repo = os.environ.get("GITHUB_REPOSITORY", "")
        commit = os.environ.get("GITHUB_SHA", "")
        ref_name = os.environ.get("GITHUB_REF_NAME", "")
        validate_context(repo, commit, ref_name)
        prepared = prepare_candidate(
            iso=args.iso,
            checksum_file=args.sha256_file,
            inventory_path=args.inventory,
            blocked_report=args.blocked_report,
            evidence_root=args.evidence_root,
            output_dir=args.output_dir,
            chunk_bytes=args.chunk_bytes,
            commit=commit,
        )
        if args.dry_run:
            print(json.dumps(prepared["plan"], indent=2, sort_keys=True))
            return 0
        if not os.environ.get("GH_TOKEN"):
            raise ValueError("GH_TOKEN is required for the private draft upload")
        url = upload_private_draft(
            repo, prepared["tag"], commit, prepared["title"], prepared["notes"],
            args.iso, args.chunk_bytes, prepared["parts"], args.output_dir,
            prepared["static_assets"],
        )
        output = os.environ.get("GITHUB_OUTPUT")
        if output:
            with open(output, "a", encoding="utf-8") as stream:
                stream.write(f"draft_url={url}\n")
                stream.write(f"draft_tag={prepared['tag']}\n")
                stream.write(f"iso_sha256={prepared['iso_digest']}\n")
        summary = os.environ.get("GITHUB_STEP_SUMMARY")
        if summary:
            with open(summary, "a", encoding="utf-8") as stream:
                stream.write("## Private engineering draft created\n\n")
                stream.write(f"[Open the unpublished draft release]({url})\n\n")
                stream.write(f"ISO SHA-256: `{prepared['iso_digest']}`\n\n")
                stream.write("The draft is not a public release. Do not publish or redistribute it.\n")
        print(f"PRIVATE_DRAFT_URL={url}")
        print(f"ISO_SHA256={prepared['iso_digest']}")
        return 0
    except (OSError, ValueError, RuntimeError, KeyError, json.JSONDecodeError) as exc:
        print(f"Private candidate draft failed closed: {exc}", file=sys.stderr)
        return 1


def main() -> int:
    return main_from_args()


if __name__ == "__main__":
    raise SystemExit(main())

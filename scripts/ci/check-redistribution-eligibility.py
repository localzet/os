#!/usr/bin/env python3
"""Fail-closed redistribution gate for the exact assembled ISO rootfs."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import stat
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


def resolve_flatpak_payload_file(files_root: Path, path: Path, kind: str) -> Path | None:
    """Resolve absolute links against Flatpak's /app or /usr mount, never the CI host root."""
    try:
        if files_root.is_symlink() or not files_root.is_dir():
            return None
        mount_prefix = "/app" if kind == "app" else "/usr" if kind == "runtime" else None
        if mount_prefix is None:
            return None
        root = files_root.resolve(strict=True)
        pending = list(path.relative_to(files_root).parts)
        resolved_parts: list[str] = []
        link_hops = 0
        while pending:
            part = pending.pop(0)
            if part in ("", "."):
                continue
            if part == "..":
                if not resolved_parts:
                    return None
                resolved_parts.pop()
                continue
            candidate = root.joinpath(*resolved_parts, part)
            mode = candidate.lstat().st_mode
            if stat.S_ISLNK(mode):
                link_hops += 1
                if link_hops > 40:
                    return None
                target = os.readlink(candidate)
                if not target or "\t" in target or "\n" in target:
                    return None
                target_parts = list(Path(target).parts)
                if os.path.isabs(target):
                    if target != mount_prefix and not target.startswith(mount_prefix + "/"):
                        return None
                    target_relative = target[len(mount_prefix):].lstrip("/")
                    target_parts = list(Path(target_relative).parts)
                    resolved_parts = []
                pending = target_parts + pending
                continue
            if pending and not stat.S_ISDIR(mode):
                return None
            if not pending and not stat.S_ISREG(mode):
                return None
            resolved_parts.append(part)
        resolved = root.joinpath(*resolved_parts)
        if not resolved.is_file() or resolved.stat().st_size <= 0:
            return None
        return resolved
    except (OSError, RuntimeError, ValueError):
        return None


EMPTY_BUILD_LICENSE_PLACEHOLDER = (
    "runtime/org.gnome.Platform/x86_64/51",
    "8aba85f0de529e165481ae5e7162643aae8b85ef3522e09680b7fb7fa277dcac",
    "share/licenses/freedesktop-sdk/zstd/build/LICENSE",
)
EMPTY_BUILD_LICENSE_PLACEHOLDERS = {
    EMPTY_BUILD_LICENSE_PLACEHOLDER,
    (
        "runtime/org.freedesktop.Platform/x86_64/26.08",
        "95c9b964fabab97a570f3f11660ff1590215c20a474b04bee37f15d7a394b631",
        "share/licenses/freedesktop-sdk/zstd/build/LICENSE",
    ),
}


def empty_build_license_placeholder(files_root: Path, path: Path, kind: str,
                                    ref: str, commit: str) -> bool:
    """Accept one pinned zero-byte BuildStream placeholder only beside real component license text."""
    try:
        relative = path.relative_to(files_root).as_posix()
        if (ref, commit, relative) not in EMPTY_BUILD_LICENSE_PLACEHOLDERS:
            return False
        parts = path.relative_to(files_root).parts
        if (len(parts) != 6
                or parts[:3] != ("share", "licenses", "freedesktop-sdk")
                or parts[4:] != ("build", "LICENSE")
                or path.is_symlink()):
            return False
        if not stat.S_ISREG(path.lstat().st_mode) or path.stat().st_size != 0:
            return False
        cursor = files_root
        for component in parts[:4]:
            cursor = cursor / component
            if cursor.is_symlink() or not cursor.is_dir():
                return False
        component_root = files_root.joinpath(*parts[:4])

        def onerror(error):
            raise error

        for current, directories, filenames in os.walk(
            component_root, topdown=True, followlinks=False, onerror=onerror
        ):
            base = Path(current)
            for name in directories:
                directory = base / name
                if directory.is_symlink() or not directory.is_dir():
                    return False
            directories[:] = [name for name in directories if name != "build"]
            for name in filenames:
                candidate = base / name
                if candidate == path:
                    continue
                mode = candidate.lstat().st_mode
                if stat.S_ISLNK(mode):
                    resolved = resolve_flatpak_payload_file(files_root, candidate, kind)
                elif stat.S_ISREG(mode) and candidate.stat().st_size > 0:
                    resolved = candidate
                else:
                    continue
                if resolved is not None and resolved.is_file() and resolved.stat().st_size > 0:
                    return True
        return False
    except (OSError, RuntimeError, ValueError):
        return False


def safe_license_target(files_root: Path, path: Path, entry_type: str,
                        link_target: str, kind: str, ref: str,
                        commit: str) -> Path | None:
    """Verify exact link text and resolve its target inside this Flatpak ref."""
    try:
        if files_root.is_symlink() or not files_root.is_dir():
            return None
        cursor = files_root
        for component in ("share", "licenses"):
            cursor = cursor / component
            if cursor.is_symlink():
                return None
        mode = path.lstat().st_mode
        if entry_type == "empty-placeholder":
            if link_target or not empty_build_license_placeholder(
                files_root, path, kind, ref, commit
            ):
                return None
            return path
        if entry_type == "file":
            if link_target or not stat.S_ISREG(mode) or path.stat().st_size <= 0:
                return None
        elif entry_type == "symlink":
            if (not stat.S_ISLNK(mode) or not link_target
                    or "\t" in link_target or "\n" in link_target
                    or os.readlink(path) != link_target):
                return None
        else:
            return None
        return resolve_flatpak_payload_file(files_root, path, kind)
    except (OSError, RuntimeError, ValueError):
        return None


def license_inventory(files_root: Path, license_root: Path, kind: str,
                      ref: str, commit: str) -> set[str] | None:
    """Return all license entries plus the one explicitly pinned empty build placeholder."""
    if license_root.is_symlink() or not license_root.is_dir():
        return None
    entries: set[str] = set()

    def onerror(error):
        raise error

    try:
        for current, directories, filenames in os.walk(
            license_root, topdown=True, followlinks=False, onerror=onerror
        ):
            base = Path(current)
            for name in directories:
                directory = base / name
                if directory.is_symlink() or not directory.is_dir():
                    return None
            for name in filenames:
                path = base / name
                relative = path.relative_to(license_root).as_posix()
                if not relative or "\t" in relative or "\n" in relative or relative in entries:
                    return None
                if path.is_symlink():
                    entry_type = "symlink"
                    target = os.readlink(path)
                else:
                    target = ""
                    mode = path.lstat().st_mode
                    if not stat.S_ISREG(mode):
                        return None
                    entry_type = "empty-placeholder" if path.stat().st_size == 0 else "file"
                if safe_license_target(
                    files_root, path, entry_type, target, kind, ref, commit
                ) is None:
                    return None
                entries.add(relative)
    except (OSError, RuntimeError, ValueError):
        return None
    return entries


def telegram_state(root: Path, directory: Path) -> bool:
    """Verify all preloaded Flatpak refs, including Freedesktop SDK BuildStream extensions."""
    import configparser
    import re

    def rows(path: Path, header: str, width: int):
        if not path.is_file():
            return None
        lines = path.read_text(encoding="utf-8").splitlines()
        if not lines or lines[0] != header:
            return None
        result = []
        for line in lines[1:]:
            if not line:
                continue
            fields = line.split("\t")
            if len(fields) != width:
                return None
            result.append(fields)
        return result

    def has_sources(value) -> bool:
        if isinstance(value, dict):
            sources = value.get("sources")
            if isinstance(sources, list) and sources:
                return True
            return any(has_sources(item) for item in value.values())
        if isinstance(value, list):
            return any(has_sources(item) for item in value)
        return False

    def parse_fields(path: Path) -> dict[str, str]:
        result = {}
        for line in path.read_text(encoding="utf-8").splitlines():
            if ":" in line:
                key, value = line.split(":", 1)
                result[key.strip()] = value.strip()
        return result

    if directory.is_symlink() or not directory.is_dir():
        return False
    info_path = directory / "app-info.txt"
    refs_path = directory / "refs.tsv"
    provenance_path = directory / "provenance.tsv"
    licenses_path = directory / "licenses.tsv"
    if not all(path.is_file() and not path.is_symlink()
               for path in (info_path, refs_path, provenance_path, licenses_path)):
        return False

    fields = parse_fields(info_path)
    commit = fields.get("Commit", "")
    runtime = fields.get("Runtime", "")
    ref_rows = rows(refs_path, "\t".join(("ref", "commit", "origin")), 3)
    provenance_rows = rows(
        provenance_path,
        "\t".join(("ref", "commit", "origin", "version", "license", "manifest_sha256", "license_file_count")),
        7,
    )
    license_rows = rows(licenses_path, "\t".join(("ref", "path", "type", "target", "sha256")), 5)
    if ref_rows is None or provenance_rows is None or license_rows is None:
        return False
    if not ref_rows or not provenance_rows or not license_rows:
        return False

    refs = {}
    for ref, ref_commit, origin in ref_rows:
        if (ref in refs or origin != "flathub"
                or re.fullmatch(r"(?:app|runtime)/[A-Za-z0-9._-]+/x86_64/[A-Za-z0-9._-]+", ref) is None
                or re.fullmatch(r"[a-f0-9]{64}", ref_commit) is None):
            return False
        refs[ref] = (ref_commit, origin)

    provenance = {}
    for ref, ref_commit, origin, version, license_id, manifest_hash, count in provenance_rows:
        if (ref in provenance or ref not in refs or refs[ref] != (ref_commit, origin)
                or not version or not license_id or license_id.lower() in {"unknown", "noassertion"}
                or re.fullmatch(r"[a-f0-9]{64}", manifest_hash) is None
                or not count.isdigit() or int(count) < 1):
            return False
        provenance[ref] = {
            "commit": ref_commit,
            "version": version,
            "license": license_id,
            "manifest_sha256": manifest_hash,
            "license_file_count": int(count),
        }
    if set(refs) != set(provenance):
        return False

    required_masks = {
        "runtime/org.freedesktop.Platform.GL.default/x86_64/*-extra",
        "runtime/org.freedesktop.Platform.codecs-extra/x86_64/*-extra",
    }
    try:
        masks = {
            line.strip()
            for line in (directory / "masks.txt").read_text(encoding="utf-8").splitlines()
            if line.strip()
        }
    except (OSError, UnicodeError):
        return False
    if not required_masks.issubset(masks):
        return False
    if any(
        ref.endswith("-extra") and ref.startswith((
            "runtime/org.freedesktop.Platform.GL.default/",
            "runtime/org.freedesktop.Platform.codecs-extra/",
        ))
        for ref in refs
    ):
        return False

    app_ref = "app/org.telegram.desktop/x86_64/stable"
    runtime_ref = "runtime/" + runtime
    if (fields.get("ID") != "org.telegram.desktop"
            or fields.get("Ref") != app_ref
            or fields.get("License") != "GPL-3.0"
            or fields.get("Origin") != "flathub"
            or re.fullmatch(r"[a-f0-9]{64}", commit) is None
            or refs.get(app_ref) != (commit, "flathub")
            or provenance[app_ref]["license"] != "GPL-3.0"
            or runtime_ref not in refs
            or not any(ref.startswith("runtime/") for ref in refs)):
        return False

    installed_review = root / "usr/share/localzet/telegram-review"
    desktop = root / "var/lib/flatpak/exports/share/applications/org.telegram.desktop.desktop"
    receipt_names = ("app-commit", "app-info.txt", "permissions.txt", "masks.txt", "refs.tsv",
                     "provenance.tsv", "licenses.tsv")
    for name in receipt_names:
        source = directory / name
        installed = installed_review / name
        if (not source.is_file() or source.is_symlink() or not safe_root_file(root, installed)
                or file_sha256(source) != file_sha256(installed)):
            return False
    if (not safe_root_file(root, desktop)
            or (installed_review / "app-commit").read_text(encoding="utf-8").strip() != commit):
        return False

    manifest_dir = directory / "manifests"
    source_dir = directory / "sources"
    info_dir = directory / "infos"
    metadata_dir = directory / "metadata"
    installed_manifest_dir = installed_review / "manifests"
    installed_source_dir = installed_review / "sources"
    installed_info_dir = installed_review / "infos"
    installed_metadata_dir = installed_review / "metadata"
    local_dirs = (manifest_dir, source_dir, info_dir, metadata_dir)
    installed_dirs = (installed_manifest_dir, installed_source_dir,
                      installed_info_dir, installed_metadata_dir)
    if any(path.is_symlink() or not path.is_dir() for path in local_dirs):
        return False
    if any(path.is_symlink() or not path.is_dir() for path in installed_dirs):
        return False

    license_counts = {ref: 0 for ref in refs}
    license_paths = {ref: set() for ref in refs}
    for ref, relative, entry_type, target, digest in license_rows:
        if ref not in provenance or re.fullmatch(r"[a-f0-9]{64}", digest) is None:
            return False
        if (relative.startswith("/")
                or any(part in {"", ".", ".."} for part in relative.split("/"))):
            return False
        parts = ref.split("/")
        if len(parts) != 4:
            return False
        kind, app_id, arch, ref_branch = parts
        commit_id = provenance[ref]["commit"]
        files_root = (
            root / "var/lib/flatpak" / kind / app_id / arch / ref_branch / commit_id
            / "files"
        )
        license_file = files_root / "share/licenses" / relative
        resolved = safe_license_target(files_root, license_file, entry_type, target, kind, ref, commit_id)
        if resolved is None or file_sha256(resolved) != digest:
            return False
        if relative in license_paths[ref]:
            return False
        license_paths[ref].add(relative)
        license_counts[ref] += 1

    expected_manifests = set()
    expected_sources = set()
    expected_infos = set()
    expected_metadata = set()
    for ref, receipt in provenance.items():
        if license_counts[ref] != receipt["license_file_count"]:
            return False
        parts = ref.split("/")
        if len(parts) != 4:
            return False
        kind, app_id, arch, ref_branch = parts
        commit_id = receipt["commit"]
        payload_root = (
            root / "var/lib/flatpak" / kind / app_id / arch / ref_branch / commit_id
            / "files"
        )
        license_root = payload_root / "share/licenses"
        actual_license_paths = license_inventory(payload_root, license_root, kind, ref, commit_id)
        if actual_license_paths is None or actual_license_paths != license_paths[ref]:
            return False

        slug = ref.translate(str.maketrans({"/": "_", ".": "_"}))
        installed_manifest = installed_manifest_dir / f"{slug}.json"
        extension_id = None
        expected_element = None
        if ref.startswith("runtime/org.freedesktop.Platform.GL.default/x86_64/"):
            extension_id = "org.freedesktop.Platform.GL.default"
            expected_element = (
                "elements/flatpak-images/mesa-extra.bst"
                if ref_branch.endswith("-extra")
                else "elements/flatpak-images/mesa.bst"
            )

        if extension_id is not None:
            manifest_name = f"{slug}.bst"
            source_name = f"{slug}.json"
            info_name = f"{slug}.txt"
            metadata_name = f"{slug}.ini"
            manifest = manifest_dir / manifest_name
            installed_manifest = installed_manifest_dir / manifest_name
            source = source_dir / source_name
            installed_source = installed_source_dir / source_name
            info = info_dir / info_name
            installed_info = installed_info_dir / info_name
            metadata = metadata_dir / metadata_name
            installed_metadata = installed_metadata_dir / metadata_name
            expected_manifests.add(manifest_name)
            expected_sources.add(source_name)
            expected_infos.add(info_name)
            expected_metadata.add(metadata_name)
            required_files = (manifest, source, info, metadata)
            installed_files = (installed_manifest, installed_source, installed_info, installed_metadata)
            if any(path.is_symlink() or not path.is_file() for path in required_files):
                return False
            if any(not safe_root_file(root, path) for path in installed_files):
                return False
            if any(file_sha256(local) != file_sha256(installed)
                   for local, installed in zip(required_files, installed_files)):
                return False

            element_hash = file_sha256(manifest)
            if element_hash != receipt["manifest_sha256"]:
                return False
            element_text = manifest.read_text(encoding="utf-8")
            if any(marker not in element_text for marker in
                   ("kind: flatpak_image", extension_id, "ExtensionOf", "build-depends:")):
                return False

            source_data = load_object(source)
            source_commit = source_data.get("source_commit")
            if (source_data.get("schema") != "localzet.flatpak.buildstream.v1"
                    or source_data.get("gitlab_commit_verified") is not True
                    or source_data.get("source_repository") !=
                       "https://gitlab.com/freedesktop-sdk/freedesktop-sdk"
                    or re.fullmatch(r"[a-f0-9]{40}", str(source_commit)) is None
                    or source_data.get("ref") != ref
                    or source_data.get("ostree_commit") != commit_id
                    or source_data.get("origin") != "flathub"
                    or source_data.get("version") != receipt["version"]
                    or source_data.get("license") != receipt["license"]
                    or source_data.get("element") != expected_element
                    or source_data.get("element_sha256") != element_hash):
                return False

            info_fields = parse_fields(info)
            subject = info_fields.get("Subject", "")
            subject_match = re.search(r"([a-f0-9]{40})\s*$", subject)
            info_version = info_fields.get("Version") or info_fields.get("Branch")
            if (info_fields.get("ID") != extension_id
                    or info_fields.get("Ref") != ref
                    or info_fields.get("Commit") != commit_id
                    or info_fields.get("Origin") != "flathub"
                    or info_version != receipt["version"]
                    or info_fields.get("License") != receipt["license"]
                    or subject_match is None
                    or subject_match.group(1) != source_commit):
                return False

            try:
                config = configparser.ConfigParser(interpolation=None)
                config.read(metadata, encoding="utf-8")
                runtime_base = ref_branch.removesuffix("-extra")
                runtime_id = f"org.freedesktop.Platform/x86_64/{runtime_base}"
                base_ref = f"runtime/{runtime_id}"
                if (config["Runtime"].get("name") != extension_id
                        or config["ExtensionOf"].get("ref") != base_ref
                        or base_ref not in refs):
                    return False
            except (OSError, KeyError, configparser.Error):
                return False
        else:
            manifest_name = f"{slug}.json"
            manifest = manifest_dir / manifest_name
            installed_manifest = installed_manifest_dir / manifest_name
            expected_manifests.add(manifest_name)
            payload_manifest = payload_root / "manifest.json"
            if (manifest.is_symlink() or not manifest.is_file()
                    or not safe_root_file(root, installed_manifest)
                    or not safe_root_file(root, payload_manifest)
                    or file_sha256(manifest) != receipt["manifest_sha256"]
                    or file_sha256(installed_manifest) != receipt["manifest_sha256"]
                    or file_sha256(payload_manifest) != receipt["manifest_sha256"]):
                return False
            try:
                data = json.loads(manifest.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                return False
            if not isinstance(data, dict) or not isinstance(data.get("modules"), list) or not data["modules"]:
                return False
            if not has_sources(data):
                return False

    def names(path: Path) -> set[str]:
        entries = list(path.iterdir())
        if any(item.is_symlink() or not item.is_file() for item in entries):
            return set()
        return {item.name for item in entries}

    if (names(manifest_dir) != expected_manifests
            or names(source_dir) != expected_sources
            or names(info_dir) != expected_infos
            or names(metadata_dir) != expected_metadata):
        return False
    return True

def evaluate(root: Path, inventory: dict, office: dict, usernet: dict,
             netbird: dict, telegram_review: Path) -> dict:
    root = root.resolve(strict=True)
    packages = inventory.get("packages")
    missing_copyright = inventory.get("copyright_review_required")
    license_review_required = inventory.get("license_review_required")
    inventory_status = inventory.get("status")
    redistribution_approved = inventory.get("redistribution_approved")
    if (not isinstance(packages, list)
            or not isinstance(missing_copyright, list)
            or not isinstance(license_review_required, list)
            or not isinstance(inventory_status, str)
            or not isinstance(redistribution_approved, bool)):
        raise ValueError("Package inventory is incomplete; refusing ISO publication")

    office_installed, office_allowed = office_state(root, office, packages)
    usernet_installed, usernet_allowed = usernet_state(packages, usernet)
    netbird_installed, netbird_bundled, netbird_allowed, netbird_files = netbird_state(root, netbird, packages)
    netbird_present = netbird_installed or netbird_bundled
    telegram_allowed = telegram_state(root, telegram_review)

    blockers = []
    if (inventory_status != "reviewed" or redistribution_approved is not True
            or license_review_required):
        blockers.append(
            "Ubuntu package inventory is not approved for redistribution: "
            f"status={inventory_status!r}, approved={redistribution_approved}, "
            f"packages_pending_license_review={len(license_review_required)}."
        )
    if office_installed and not office_allowed:
        blockers.append(
            "ONLYOFFICE exact corresponding source/build mapping, redistribution status, "
            "and supported update channel are not verified."
        )
    if usernet_installed and not usernet_allowed:
        blockers.append(usernet_blocker_message(packages, usernet))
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
            "Telegram Flathub source/license receipts are incomplete, or patent-restricted Flatpak codec extensions were not masked and excluded."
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

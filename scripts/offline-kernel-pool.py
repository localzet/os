#!/usr/bin/env python3
"""Read-only diagnostic for the authenticated disposable Ubuntu Desktop build."""
from __future__ import annotations

import argparse
from dataclasses import dataclass
import gzip
import hashlib
import json
import lzma
from pathlib import Path, PurePosixPath
import re
import stat
import subprocess
import tempfile

import yaml


KEYRING = Path("/usr/share/keyrings/ubuntu-archive-keyring.gpg")
SUITES = {"resolute", "resolute-updates", "resolute-security", "resolute-backports"}
COMPONENTS = {"main", "restricted", "universe", "multiverse"}
ARCHITECTURES = {"amd64", "amd64v3", "all"}
SHA256 = re.compile(r"[a-f0-9]{64}\Z")
SAFE_TOKEN = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9.+:~_-]{0,127}\Z")
SAFE_PATH = re.compile(r"/[a-zA-Z0-9][a-zA-Z0-9_/+.:~-]{0,1023}\Z")
KERNEL_META = re.compile(r"linux-(?:generic|image-generic|modules-generic|virtual|oem)(?:-[a-zA-Z0-9.+~-]+)?\Z")
FILE_LIMIT = 128 * 1024**2
INDEX_LIMIT = 64 * 1024**2
TEXT_LIMIT = 8 * 1024**2
DEPENDENCY_SCOPE = "exact-installed-kernel-package-availability-not-full-apt-closure"


class Unavailable(RuntimeError):
    """Fixed observation outcome, never a raw subprocess or filesystem error."""


def deb822(data: str):
    record = {}
    key = None
    for line in data.splitlines():
        if line.startswith("#"):
            continue
        if not line.strip():
            if record:
                yield record
            record = {}
            key = None
        elif line.startswith((" ", "\t")):
            if key is None:
                raise Unavailable("invalid-metadata")
            record[key] += "\n" + line.strip()
        else:
            field, colon, value = line.partition(":")
            key = field.lower()
            if not colon or not field or key in record:
                raise Unavailable("invalid-metadata")
            record[key] = value.lstrip()
    if record:
        yield record


def read_limited(path: Path, limit: int = TEXT_LIMIT) -> bytes:
    st = path.lstat()
    if not stat.S_ISREG(st.st_mode) or st.st_size > limit:
        raise Unavailable("unexpected-file-shape")
    with path.open("rb") as stream:
        data = stream.read(limit + 1)
    if len(data) > limit:
        raise Unavailable("observation-size-limit")
    return data


def installed_baked_kernels(root: Path) -> tuple[list[dict], list[tuple[str, str, str]]]:
    kernel_set = []
    for path in sorted((root / "boot").glob("vmlinuz-*")):
        release = path.name.removeprefix("vmlinuz-")
        if not SAFE_TOKEN.fullmatch(release):
            continue
        def file_ready(path):
            return path.is_file() and not path.is_symlink() and path.stat().st_size > 0
        kernel_set.append({
            "release": release,
            "vmlinuz": file_ready(path),
            "initrd": file_ready(root / "boot" / f"initrd.img-{release}"),
            "modules": (root / "usr/lib/modules" / release).is_dir(),
        })
    releases = {row["release"] for row in kernel_set if row["vmlinuz"] and row["initrd"] and row["modules"]}
    names = {prefix + release for release in releases for prefix in (
        "linux-image-", "linux-image-unsigned-", "linux-modules-", "linux-modules-extra-",
    )}
    status = root / "var/lib/dpkg/status"
    installed = []
    for row in deb822(read_limited(status).decode("utf-8")):
        if row.get("status") != "install ok installed":
            continue
        name, version, arch = (row.get(field, "") for field in ("package", "version", "architecture"))
        if name not in names and not KERNEL_META.fullmatch(name):
            continue
        if not SAFE_TOKEN.fullmatch(name) or not SAFE_TOKEN.fullmatch(version) or arch not in ARCHITECTURES:
            raise Unavailable("unexpected-kernel-package-metadata")
        installed.append((name, version, arch))
    if not releases or not installed:
        raise Unavailable("no-bootable-baked-kernel-package-set")
    return kernel_set, sorted(set(installed))


@dataclass(frozen=True, order=True)
class Source:
    suite: str
    components: tuple[str, ...]
    arches: tuple[str, ...]


def catalog_kernel(path: Path) -> tuple[str, str | None]:
    try:
        catalog = yaml.safe_load(read_limited(path, 512 * 1024))
    except yaml.YAMLError:
        raise Unavailable("invalid-kernel-source-catalog") from None
    if isinstance(catalog, list):
        return "legacy-list", None
    if not isinstance(catalog, dict) or type(catalog.get("version")) is not int:
        raise Unavailable("invalid-kernel-source-catalog")
    kernel = catalog.get("kernel")
    if kernel is None:
        return "versioned-catalog", None
    package = kernel.get("default") if isinstance(kernel, dict) else None
    if not isinstance(package, str) or not KERNEL_META.fullmatch(package):
        raise Unavailable("unrecognized-catalog-kernel-meta")
    return "versioned-catalog", package


def local_sources(root: Path) -> tuple[str, tuple[Source, ...]]:
    path = root / "etc/apt/sources.list.d/cdrom.sources"
    if not path.exists() and not path.is_symlink():
        # Subiquity Ubuntu 26.04's configure_for_install file:///cdrom fallback.
        return "subiquity-cdrom-fallback", (Source("resolute", ("main", "restricted"), ("amd64", "amd64v3", "all")),)
    stanzas = deb822(read_limited(path, 64 * 1024).decode("utf-8"))
    results = set()
    for row in stanzas:
        if row.get("enabled", "yes").lower() == "no" or "deb" not in row.get("types", "").split():
            continue
        uris = row.get("uris", "").split()
        if not uris or any(uri.rstrip("/") not in {"file:/cdrom", "file:///cdrom"} for uri in uris):
            raise Unavailable("unsupported-effective-cdrom-uri")
        if row.get("signed-by") not in (None, str(KEYRING)):
            raise Unavailable("unsupported-effective-cdrom-keyring")
        if any(key in row for key in ("architectures-add", "architectures-remove")):
            raise Unavailable("unsupported-effective-cdrom-index-options")
        if row.get("targets") not in (None, "Packages"):
            raise Unavailable("unsupported-effective-cdrom-index-options")
        suites = row.get("suites", "").split()
        comps = set(row.get("components", "").split())
        arches = set(row.get("architectures", "amd64 amd64v3 all").split())
        if not suites or not set(suites) <= SUITES or not comps or not comps <= COMPONENTS or not arches <= ARCHITECTURES:
            raise Unavailable("unsupported-effective-cdrom-selection")
        for suite in suites:
            results.add(Source(suite, tuple(sorted(comps)), tuple(sorted(arches))))
    if not results:
        raise Unavailable("no-effective-cdrom-source")
    return "cdrom-sources", tuple(sorted(results))


def safe_iso_name(path: str) -> bool:
    return bool(SAFE_PATH.fullmatch(path) and "//" not in path
                and all(part not in (".", "..") for part in path.split("/")))


class Iso:
    def __init__(self, path: Path, scratch: Path):
        self.path, self.scratch = path, scratch
        st = path.lstat()
        if not stat.S_ISREG(st.st_mode) or st.st_size <= 0:
            raise Unavailable("unexpected-iso-shape")
        output = subprocess.run(
            ["xorriso", "-indev", str(path), "-find", "/", "-type", "f"],
            check=True, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=30,
        ).stdout
        if len(output) > TEXT_LIMIT:
            raise Unavailable("iso-inventory-size-limit")
        # xorriso's -find reports quoted Rock Ridge paths. Ignore non-target
        # names with special characters rather than expanding or interpreting them.
        self.files = {line[1:-1] for line in output.decode("utf-8", "replace").splitlines()
                      if line.startswith("'") and line.endswith("'") and safe_iso_name(line[1:-1])}
        if "/casper/localzet.manifest" not in self.files:
            raise Unavailable("missing-repacked-localzet-manifest")
        self.sequence = 0

    def extract(self, path: str) -> Path:
        if not safe_iso_name(path) or path not in self.files:
            raise Unavailable("not-in-iso-inventory")
        self.sequence += 1
        output = self.scratch / f"object-{self.sequence}"
        subprocess.run(
            ["xorriso", "-osirrox", "on", "-indev", str(self.path),
             "-extract", path, str(output), "-end"],
            check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=25,
        )
        return output


def verify_release(media: Iso, suite: str) -> dict[str, tuple[int, str]]:
    prefix = f"/dists/{suite}"
    if f"{prefix}/InRelease" in media.files:
        signed = media.extract(f"{prefix}/InRelease")
        read_limited(signed)
        clear = media.scratch / f"release-{suite}"
        args = ["--output", str(clear), str(signed)]
    elif {f"{prefix}/Release", f"{prefix}/Release.gpg"} <= media.files:
        clear = media.extract(f"{prefix}/Release")
        signed = media.extract(f"{prefix}/Release.gpg")
        read_limited(clear)
        read_limited(signed)
        args = [str(signed), str(clear)]
    else:
        raise Unavailable("no-signed-release")
    result = subprocess.run(
        ["gpgv", "--homedir", str(media.scratch), "--keyring", str(KEYRING), *args],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=10,
    )
    if result.returncode:
        raise Unavailable("release-signature-invalid")
    records = list(deb822(read_limited(clear).decode("utf-8")))
    if len(records) != 1 or records[0].get("codename") != "resolute":
        raise Unavailable("unexpected-signed-release-identity")
    expected = {}
    for line in records[0].get("sha256", "").strip().splitlines():
        cols = line.split()
        if len(cols) != 3 or not SHA256.fullmatch(cols[0]) or not cols[1].isdigit():
            raise Unavailable("invalid-signed-release-index")
        digest, size, path = cols
        if not safe_iso_name("/" + path) or path in expected:
            raise Unavailable("invalid-signed-release-index")
        expected[path] = (int(size), digest)
    if not expected:
        raise Unavailable("missing-signed-sha256-index")
    return expected


def verified_file(path: Path, size: int, digest: str, limit: int) -> bool:
    metadata = path.lstat()
    if not stat.S_ISREG(metadata.st_mode) or metadata.st_size != size or size > limit:
        return False
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest() == digest


def read_package_index(path: Path, relative: str) -> bytes:
    opener = lzma.open if relative.endswith(".xz") else gzip.open if relative.endswith(".gz") else Path.open
    with opener(path, "rb") as stream:
        data = stream.read(INDEX_LIMIT + 1)
    if len(data) > INDEX_LIMIT:
        raise Unavailable("observation-size-limit")
    return data


def local_kernel_records(media: Iso, sources: tuple[Source, ...], requested, watch_names) -> tuple[list[dict], dict]:
    matched = {key: set() for key in requested}
    statuses = []
    release_cache = {}
    index_cache = set()
    for source in sources:
        if source.suite not in release_cache:
            try:
                release_cache[source.suite] = verify_release(media, source.suite)
            except Unavailable as issue:
                release_cache[source.suite] = str(issue)
        release = release_cache[source.suite]
        if isinstance(release, str):
            statuses.append({"suite": source.suite, "status": release})
            continue
        for component in source.components:
            observed = False
            for arch in source.arches:
                stem = f"{component}/binary-{arch}/Packages"
                available = [stem + suffix for suffix in (".xz", ".gz", "")
                             if stem + suffix in release and f"/dists/{source.suite}/{stem + suffix}" in media.files]
                if not available:
                    continue
                relative = available[0]
                identity = (source.suite, relative)
                if identity in index_cache:
                    observed = True
                    continue
                observed = True
                size, digest = release[relative]
                try:
                    path = media.extract(f"/dists/{source.suite}/{relative}")
                    if not verified_file(path, size, digest, INDEX_LIMIT):
                        raise Unavailable("package-index-hash-mismatch")
                    observed_records = {}
                    for row in deb822(read_package_index(path, relative).decode("utf-8")):
                        key = tuple(row.get(field, "") for field in ("package", "version", "architecture"))
                        if key not in matched and key[0] not in watch_names:
                            continue
                        name, size, digest = (row.get(field, "") for field in ("filename", "size", "sha256"))
                        if (not SAFE_TOKEN.fullmatch(key[1]) or key[2] not in ARCHITECTURES
                                or not name.startswith("pool/") or not safe_iso_name("/" + name)
                                or not size.isdigit() or not SHA256.fullmatch(digest)):
                            raise Unavailable("invalid-signed-kernel-package-record")
                        observed_records.setdefault(key, set()).add((name, int(size), digest))
                    for key, entries in observed_records.items():
                        matched.setdefault(key, set()).update(entries)
                    statuses.append({"suite": source.suite, "component": component,
                                     "architecture": arch, "status": "signed-index-verified"})
                    index_cache.add(identity)
                except (Unavailable, OSError, EOFError, UnicodeError, subprocess.SubprocessError, lzma.LZMAError) as issue:
                    statuses.append({"suite": source.suite, "component": component, "architecture": arch,
                                     "status": str(issue) if isinstance(issue, Unavailable) else "package-index-unreadable"})
            if not observed:
                statuses.append({"suite": source.suite, "component": component, "status": "no-declared-local-index"})
    return statuses, matched


def package_outcomes(media: Iso, matched: dict, all_indices_verified: bool) -> list[dict]:
    reports = []
    for (name, version, arch), entries in sorted(matched.items()):
        status = "not-in-signed-indices" if all_indices_verified else "index-coverage-unavailable"
        for relative, size, digest in sorted(entries):
            iso_path = "/" + relative
            if iso_path not in media.files:
                status = "indexed-payload-missing"
                continue
            if size > FILE_LIMIT:
                status = "indexed-payload-over-probe-limit"
                continue
            try:
                path = media.extract(iso_path)
                try:
                    matches = verified_file(path, size, digest, FILE_LIMIT)
                finally:
                    path.unlink()
                status = "signed-payload-verified" if matches else "indexed-payload-hash-mismatch"
                if matches:
                    break
            except (OSError, Unavailable, subprocess.SubprocessError):
                status = "indexed-payload-unreadable"
        reports.append({"package": name, "version": version, "architecture": arch, "status": status})
    return reports


def audit(root: Path, iso_path: Path, upstream_catalog: Path) -> dict:
    kernels, installed = installed_baked_kernels(root)
    report = {
        "scope": DEPENDENCY_SCOPE, "baked_kernels": kernels,
        "baked_installed": [{"package": name, "version": version, "architecture": arch}
                            for name, version, arch in installed],
        "exact_reinstall_set": "unavailable", "causality": "not-assessed",
    }
    try:
        with tempfile.TemporaryDirectory(prefix="localzet-offline-pool-") as directory:
            media = Iso(iso_path, Path(directory))
            manifest = {
                tuple(line.split()) for line in read_limited(media.extract("/casper/localzet.manifest"))
                .decode("utf-8").splitlines()
            }
            if any((name, version) not in manifest for name, version, _ in installed):
                raise Unavailable("prepared-root-and-repacked-manifest-disagree")
            report["repacked_manifest_match"] = True
            upstream_kind, upstream_default = catalog_kernel(upstream_catalog)
            repacked_kind, repacked_default = catalog_kernel(media.extract("/casper/install-sources.yaml"))
            report["kernel_catalog"] = {
                "upstream_format": upstream_kind, "upstream_default": upstream_default,
                "repacked_format": repacked_kind, "repacked_default": repacked_default,
            }
            watch = {name for name in (upstream_default, repacked_default) if name is not None}
            if repacked_kind == "legacy-list":
                # A curated comparison package, not proof Curtin tried it.
                report["kernel_catalog"]["legacy_reference"] = "linux-generic"
                watch.add("linux-generic")
            source_kind, sources = local_sources(root)
            indices, matched = local_kernel_records(media, sources, installed, watch)
            report["source"] = source_kind
            report["index_checks"] = indices
            complete = bool(indices) and all(row["status"] == "signed-index-verified" for row in indices)
            candidates = package_outcomes(media, matched, complete)
    except (Unavailable, OSError, EOFError, ValueError, UnicodeError, subprocess.SubprocessError) as issue:
        report["reason"] = str(issue) if isinstance(issue, Unavailable) else "observation-unavailable"
        return report
    by_key = {(row["package"], row["version"], row["architecture"]): row for row in candidates}
    packages = [by_key[key] for key in installed]
    if all(row["status"] == "signed-payload-verified" for row in packages):
        coverage = "available"
    elif complete and any(row["status"] in {
        "not-in-signed-indices", "indexed-payload-missing", "indexed-payload-hash-mismatch",
    } for row in packages):
        coverage = "incomplete"
    else:
        coverage = "unavailable"
    report["packages"] = packages
    report["exact_reinstall_set"] = coverage
    report["catalog_kernel_packages"] = [
        {"package": name, "installed": any(key[0] == name for key in installed),
         "candidates": [row for row in candidates if row["package"] == name],
         "index_coverage": "complete" if complete else "unavailable"}
        for name in sorted(watch)
    ]
    return report


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rootfs", type=Path, required=True)
    parser.add_argument("--iso", type=Path, required=True)
    parser.add_argument("--upstream-catalog", type=Path, required=True)
    args = parser.parse_args()
    try:
        report = audit(args.rootfs, args.iso, args.upstream_catalog)
    except (Unavailable, OSError, EOFError, ValueError, UnicodeError, subprocess.SubprocessError) as issue:
        report = {"scope": DEPENDENCY_SCOPE, "exact_reinstall_set": "unavailable",
                  "reason": str(issue) if isinstance(issue, Unavailable) else "observation-unavailable",
                  "causality": "not-assessed"}
    print(json.dumps(report, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

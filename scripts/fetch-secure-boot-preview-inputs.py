#!/usr/bin/env python3
"""Stage public Canonical inputs for the isolated Secure Boot CI job only."""
from __future__ import annotations

import argparse
import hashlib
import importlib.util
from io import StringIO
import json
import lzma
import os
from pathlib import Path
import re
import stat
import time
from urllib import error, request
from urllib.parse import urlsplit


def validator():
    path = Path(__file__).with_name("qemu-secure-boot-preview.py")
    spec = importlib.util.spec_from_file_location("secure_boot_preview_validator", path)
    result = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(result)
    return result


proof = validator()
Refused = proof.Refused
RELEASES_HOST = "releases.ubuntu.com"
ARCHIVE_HOST = "archive.ubuntu.com"
POCKET = "resolute-updates"
ARCH = "amd64v3"  # Exact archive target used by the Ubuntu 26.04 runner.
INDEX = f"main/binary-{ARCH}/Packages"
DIST_PATH = f"/ubuntu/dists/{POCKET}/"
CD_ASSETS = {"SHA256SUMS", "SHA256SUMS.gpg", proof.UBUNTU_ISO}
OVMF_FILENAME = re.compile(r"pool/main/e/edk2/ovmf-generic_[0-9A-Za-z.+~:-]+_all\.deb\Z")
MIB = 1024**2


def approved_url(url: str) -> bool:
    parts = urlsplit(url)
    if parts.scheme != "https" or parts.query or parts.fragment:
        return False
    if parts.netloc == RELEASES_HOST:
        match = re.fullmatch(r"/(?:26\.04\.1|26\.04|resolute)/([A-Za-z0-9_.-]+)", parts.path)
        return bool(match and match[1] in CD_ASSETS)
    return parts.netloc == ARCHIVE_HOST and (
        parts.path == DIST_PATH + "InRelease"
        or re.fullmatch(re.escape(DIST_PATH + INDEX.rsplit("/", 1)[0] + "/by-hash/SHA256/")
                        + r"[a-f0-9]{64}", parts.path) is not None
        or (parts.path.startswith("/ubuntu/") and OVMF_FILENAME.fullmatch(parts.path[8:]) is not None)
    )


def approved_redirect(source: str, dest: str) -> bool:
    # Only current and versioned CD paths for the same asset may redirect.
    return (approved_url(source) and approved_url(dest)
            and urlsplit(source).netloc == urlsplit(dest).netloc == RELEASES_HOST
            and urlsplit(source).path.rsplit("/", 1)[-1] == urlsplit(dest).path.rsplit("/", 1)[-1])


class RestrictedRedirects(request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if not approved_redirect(req.full_url, newurl):
            raise Refused("unapproved-canonical-redirect")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def copy_checked(source, destination: Path, *, maximum: int, deadline: float,
                 expected: tuple[int | None, str] | None = None) -> str:
    size, digest = 0, hashlib.sha256()
    created = False
    try:
        with destination.open("xb") as target:
            created = True
            while chunk := source.read(MIB):
                size += len(chunk)
                if size > maximum or time.monotonic() > deadline:
                    raise Refused("canonical-input-size-or-deadline")
                digest.update(chunk)
                target.write(chunk)
        actual = digest.hexdigest()
        if not size or (expected is not None and
                        ((expected[0] is not None and size != expected[0]) or actual != expected[1])):
            raise Refused("canonical-input-digest-mismatch")
        return actual
    except BaseException:
        if created:
            destination.unlink(missing_ok=True)
        raise


def fetch(url: str, destination: Path, *, maximum: int,
          expected: tuple[int | None, str] | None = None, duration: int = 120) -> str:
    if not approved_url(url):
        raise Refused("unapproved-canonical-endpoint")
    # Destination names are fixed by stage(), never taken from responses.
    asset = {
        "InRelease": "archive-release", "Packages.xz": "archive-index",
        "ovmf.deb": "ovmf-package", "SHA256SUMS": "cd-checksums",
        "SHA256SUMS.gpg": "cd-signature", proof.UBUNTU_ISO: "cd-iso",
    }.get(destination.name, "unknown")
    deadline = time.monotonic() + duration
    opener = request.build_opener(request.ProxyHandler({}), RestrictedRedirects())
    req = request.Request(url, method="GET", headers={"Accept-Encoding": "identity"})
    try:
        with opener.open(req, timeout=30) as response:
            if (response.status != 200 or
                    (response.geturl() != url and not approved_redirect(url, response.geturl())) or
                    response.headers.get("Content-Encoding", "identity") != "identity"):
                raise Refused("unexpected-canonical-response")
            return copy_checked(response, destination, maximum=maximum, deadline=deadline, expected=expected)
    except error.HTTPError as failure:
        status = failure.code
        kind = f"http-{status}" if isinstance(status, int) and 100 <= status <= 599 else "http"
        raise Refused(f"canonical-input-transport:{asset}:{kind}") from None
    except error.URLError:
        raise Refused(f"canonical-input-transport:{asset}:connection") from None
    except OSError:
        raise Refused(f"canonical-input-transport:{asset}:io") from None


def signed_index_checks(release: bytes) -> dict[str, tuple[int, str]]:
    rows = list(proof.records(StringIO(release.decode("utf-8"), newline=None)))
    if (len(rows) != 1 or rows[0].get("Origin") != "Ubuntu" or rows[0].get("Codename") != "resolute"
            or rows[0].get("Suite") != POCKET or rows[0].get("Acquire-By-Hash") != "yes"
            or ARCH not in rows[0].get("Architectures", "").split()
            or "main" not in rows[0].get("Components", "").split()):
        raise Refused("unexpected-canonical-archive-identity")
    expected = {}
    for line in rows[0].get("SHA256", "").strip().splitlines():
        fields = line.split()
        if len(fields) == 3 and fields[2] in {INDEX, INDEX + ".xz"}:
            digest, size, path = fields
            if (path in expected or not proof.DIGEST.fullmatch(digest) or not re.fullmatch(r"[1-9][0-9]{0,9}", size)
                    or int(size) > (16 if path.endswith(".xz") else 160) * MIB):
                raise Refused("unusable-canonical-archive-hash")
            expected[path] = (int(size), digest)
    if set(expected) != {INDEX, INDEX + ".xz"}:
        raise Refused("missing-canonical-compressed-or-raw-index")
    return expected


def ovmf_record(index: Path) -> tuple[str, str, int, str]:
    with index.open(encoding="utf-8") as stream:
        matches = [row for row in proof.records(stream)
                   if row.get("Package") == "ovmf-generic" and row.get("Architecture") == "all"]
    if len(matches) != 1:
        raise Refused("ambiguous-canonical-ovmf-package")
    row = matches[0]
    version, path, size, digest = (row.get(k, "") for k in ("Version", "Filename", "Size", "SHA256"))
    if (not re.fullmatch(r"[0-9][0-9A-Za-z.+~:-]{0,90}", version) or not OVMF_FILENAME.fullmatch(path)
            or not re.fullmatch(r"[1-9][0-9]{0,9}", size) or int(size) > 32 * MIB
            or not proof.DIGEST.fullmatch(digest)):
        raise Refused("invalid-canonical-ovmf-record")
    return version, path, int(size), digest


def stage(root: Path) -> dict:
    mode = root.lstat()
    if (not stat.S_ISDIR(mode.st_mode) or stat.S_IMODE(mode.st_mode) != 0o700
            or mode.st_uid != os.getuid() or any(root.iterdir())):
        raise Refused("require-empty-private-input-directory")

    inrelease, raw, compressed = root / "InRelease", root / "Packages", root / "Packages.xz"
    fetch(f"https://{ARCHIVE_HOST}{DIST_PATH}InRelease", inrelease, maximum=2 * MIB)
    clear = root / "download-selection-release"
    proof.verify_gpg(root, [inrelease], clear=clear)
    indexes = signed_index_checks(proof.limited(clear, 2 * MIB))
    size, digest = indexes[INDEX + ".xz"]
    hashed = f"https://{ARCHIVE_HOST}{DIST_PATH}{INDEX.rsplit('/', 1)[0]}/by-hash/SHA256/{digest}"
    fetch(hashed, compressed, maximum=size, expected=(size, digest))
    size, digest = indexes[INDEX]
    with lzma.open(compressed, "rb") as stream:
        copy_checked(stream, raw, maximum=size, deadline=time.monotonic() + 60, expected=(size, digest))
    version, path, size, digest = ovmf_record(raw)
    package = root / "ovmf.deb"
    fetch(f"https://{ARCHIVE_HOST}/ubuntu/{path}", package, maximum=size, expected=(size, digest))
    if proof.authenticate_ovmf(root, package, inrelease, raw) != (version, digest):
        raise Refused("canonical-ovmf-recheck-failed")

    cd = f"https://{RELEASES_HOST}/26.04.1/"
    sums, sig = root / "SHA256SUMS", root / "SHA256SUMS.gpg"
    fetch(cd + "SHA256SUMS", sums, maximum=256 * 1024)
    fetch(cd + "SHA256SUMS.gpg", sig, maximum=256 * 1024)
    proof.verify_gpg(root, [sig, sums], signers=proof.CD_SIGNERS)
    pattern = rb"(?m)^([a-f0-9]{64}) [ *]" + re.escape(proof.UBUNTU_ISO.encode("ascii")) + rb"$"
    match = re.findall(pattern, proof.limited(sums, 256 * 1024))
    if len(match) != 1:
        raise Refused("canonical-iso-checksum-ambiguous")
    iso_hash = match[0].decode("ascii")
    fetch(cd + proof.UBUNTU_ISO, root / proof.UBUNTU_ISO, maximum=12 * 1024**3,
          expected=(None, iso_hash), duration=1200)
    return {"result": "canonical-inputs-authenticated", "ovmf_package_version": version,
            "ovmf_package_sha256": proof.file_digest(package), "upstream_iso_sha256": iso_hash}


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--private-inputs", required=True, type=Path)
    p.add_argument("--disposable-ci", action="store_true", required=True)
    args = p.parse_args()
    if os.environ.get("GITHUB_ACTIONS") != "true" or os.geteuid() == 0:
        p.error("only for an unprivileged GitHub Actions runner")
    try:
        result = stage(args.private_inputs)
    except Refused as failure:
        print(json.dumps({"result": "refused", "reason": str(failure)}))
        return 1
    except (OSError, ValueError, EOFError, lzma.LZMAError):
        print(json.dumps({"result": "refused", "reason": "secure-input-acquisition-failed"}))
        return 1
    print(json.dumps(result, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

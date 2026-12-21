#!/usr/bin/env python3
"""Prove stock Ubuntu Secure Boot on a disposable Localzet preview, not on hardware.

The original ISO and OVMF package are authenticated offline. The assembled
preview is bound by its expected SHA-256, not signed by Canonical. No disk,
NIC, custom key enrollment, direct kernel boot or raw evidence upload.
"""
from __future__ import annotations

import argparse
from collections import Counter
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import stat
import struct
import subprocess
import tempfile
import time

from qemu_offline_installer import (
    Medium, QMP, Refused, blockdev_options, bounded_serial_lines, connect_monitor,
    file_digest, index_inventory, regular_identity, require_prelaunch, verify_attachment, verify_no_nic,
)
from ubuntu_iso_layers import IsoSourceError, compare_boot_catalogs


UBUNTU_ISO = "ubuntu-26.04.1-desktop-amd64.iso"
UBUNTU_KEYRING = "/usr/share/keyrings/ubuntu-archive-keyring.gpg"
CD_SIGNERS = {"843938DF228D22F7B3742BC0D94AA3F0EFE21092", "C5986B4F1257FFA86632CBA746181433FBB75451"}
SUITES = {"resolute", "resolute-updates", "resolute-security"}
INDICES = {f"main/binary-{arch}/Packages" for arch in ("amd64", "amd64v3", "all")}
DESCRIPTOR = "usr/share/qemu/firmware/40-edk2-x86_64-secure-enrolled.json"
CODE_FILES = {"/usr/share/OVMF/OVMF_CODE_4M.secboot.fd", "/usr/share/OVMF/OVMF_CODE_4M.ms.fd"}
VARS_FILE = "/usr/share/OVMF/OVMF_VARS_4M.ms.fd"
GLOBAL = "8be4df61-93ca-11d2-aa0d-00e098032b8c"
IMAGE_DB = "d719b2cb-3d3a-4596-a3bc-dad00e67656f"
KEYS = (("PK", GLOBAL), ("KEK", GLOBAL), ("db", IMAGE_DB), ("dbx", IMAGE_DB))
DIGEST = re.compile(r"[a-f0-9]{64}\Z")
RELEASE = re.compile(rb"[0-9][A-Za-z0-9._+-]{0,80}\Z")
PREVIEW_READY = b"LOCALZET_LIVE_NO_PACKAGED_INSTALLER"
ATTEST = b"LOCALZET_PREVIEW_SECURE_BOOT"
PROOF = re.compile(
    ATTEST + rb" state=enforcing lockdown=(integrity|confidentiality)"
    rb" kernel=([0-9][A-Za-z0-9._+-]{0,80}) PK=([a-f0-9]{64}) KEK=([a-f0-9]{64})"
    rb" db=([a-f0-9]{64}) dbx=([a-f0-9]{64})\Z"
)


def call(args: list[str], reason: str, *, wait: int = 30,
         limit: int = 4 * 1024**2, merged: bool = False) -> bytes:
    try:
        proc = subprocess.run(
            args, stdout=subprocess.PIPE, stderr=subprocess.STDOUT if merged else subprocess.DEVNULL,
            check=True, timeout=wait,
        )
    except (OSError, subprocess.SubprocessError):
        raise Refused(reason) from None
    if len(proc.stdout) > limit:
        raise Refused(reason)
    return proc.stdout


def input_file(path: Path) -> Path:
    regular_identity(path)
    return path.resolve(strict=True)


def limited(path: Path, size: int) -> bytes:
    with input_file(path).open("rb") as stream:
        data = stream.read(size + 1)
    if len(data) > size:
        raise Refused("proof-input-size")
    return data


def verify_gpg(root: Path, files: list[Path], *, clear: Path | None = None,
               signers: set[str] | None = None) -> None:
    args = ["gpgv", "--homedir", str(root), "--keyring", UBUNTU_KEYRING, "--status-fd", "1"]
    if clear is not None:
        args += ["--output", str(clear)]
    out = call([*args, *(str(input_file(p)) for p in files)], "ubuntu-signature-failed")
    valid = set(re.findall(rb"(?m)^\[GNUPG:\] VALIDSIG ([A-F0-9]{40,64}) ", out))
    if not valid or (signers and not (valid & {value.encode("ascii") for value in signers})):
        raise Refused("ubuntu-untrusted-signer")


def authenticate_iso(root: Path, iso: Path, sums: Path, sig: Path) -> str:
    verify_gpg(root, [sig, sums], signers=CD_SIGNERS)
    pattern = rb"(?m)^([a-f0-9]{64}) [ *]" + re.escape(UBUNTU_ISO.encode()) + rb"$"
    matches = re.findall(pattern, limited(sums, 256 * 1024))
    if len(matches) != 1 or file_digest(input_file(iso)).encode("ascii") != matches[0]:
        raise Refused("ubuntu-iso-checksum-failed")
    return matches[0].decode("ascii")


def records(stream):
    entry = {}
    key = None
    for raw in stream:
        line = raw.rstrip("\n")
        if not line:
            if entry:
                yield entry
            entry, key = {}, None
        elif line.startswith((" ", "\t")):
            if key is None:
                raise Refused("malformed-archive-index")
            entry[key] += "\n" + line.strip()
        else:
            key, sep, value = line.partition(":")
            if not sep or not re.fullmatch(r"[a-zA-Z0-9][-a-zA-Z0-9]*", key) or key in entry:
                raise Refused("malformed-archive-index")
            entry[key] = value.strip()
    if entry:
        yield entry


def authenticate_ovmf(root: Path, deb: Path, signed: Path, index: Path) -> tuple[str, str]:
    from io import StringIO

    release = root / "ubuntu-release"
    verify_gpg(root, [signed], clear=release)
    rows = list(records(StringIO(limited(release, 2 * 1024**2).decode("utf-8"))))
    if (len(rows) != 1 or rows[0].get("Origin") != "Ubuntu" or rows[0].get("Codename") != "resolute"
            or rows[0].get("Suite") not in SUITES):
        raise Refused("unexpected-ubuntu-archive-release")
    size = regular_identity(index)[2]
    if not 0 < size <= 160 * 1024**2:
        raise Refused("ubuntu-index-size")
    digest = file_digest(input_file(index))
    matched_index = False
    for line in rows[0].get("SHA256", "").strip().splitlines():
        fields = line.split()
        if len(fields) == 3 and fields[2] in INDICES and fields[:2] == [digest, str(size)]:
            matched_index = True
    if not matched_index:
        raise Refused("ubuntu-package-index-unverified")
    deb_size = regular_identity(deb)[2]
    if not 0 < deb_size <= 32 * 1024**2:
        raise Refused("ovmf-package-size")
    deb_digest = file_digest(input_file(deb))
    with index.open(encoding="utf-8") as stream:
        matches = [r for r in records(stream) if r.get("Package") == "ovmf-generic"
                   and r.get("Architecture") == "all" and r.get("Size") == str(deb_size)
                   and r.get("SHA256") == deb_digest
                   and re.fullmatch(r"pool/main/e/edk2/ovmf-generic_[0-9A-Za-z.+~:-]+_all\.deb",
                                    r.get("Filename", ""))]
    if len(matches) != 1 or not re.fullmatch(r"[0-9][0-9A-Za-z.+~:-]{0,90}", matches[0].get("Version", "")):
        raise Refused("ovmf-package-unverified")
    return matches[0]["Version"], deb_digest


def bundled_file(root: Path, relative: str, allowed_final: set[str]) -> Path:
    resolved = (root / relative.lstrip("/")).resolve(strict=True)
    if not resolved.is_relative_to(root) or str(resolved.relative_to(root)) not in allowed_final:
        raise Refused("firmware-package-path")
    return input_file(resolved)


def extract_firmware_payload(deb: Path, package: Path) -> None:
    from io import BytesIO
    import tarfile

    names = {path.lstrip("/") for path in CODE_FILES | {VARS_FILE, DESCRIPTOR}}
    archive = call(["dpkg-deb", "--fsys-tarfile", str(deb)], "ovmf-package-unpack", limit=64 * 1024**2)
    seen = set()
    try:
        with tarfile.open(fileobj=BytesIO(archive), mode="r:") as tar:
            for member in tar:
                relative = member.name.removeprefix("./")
                if relative not in names:
                    continue
                if relative in seen:
                    raise Refused("duplicate-ovmf-payload-role")
                seen.add(relative)
                output = package / relative
                output.parent.mkdir(parents=True, exist_ok=True)
                if member.issym():
                    # Only the vendor code alias may link to the other approved code filename.
                    if (relative != "usr/share/OVMF/OVMF_CODE_4M.ms.fd"
                            or member.linkname != "OVMF_CODE_4M.secboot.fd"):
                        raise Refused("unexpected-ovmf-payload-link")
                    output.symlink_to(member.linkname)
                elif member.isfile() and 0 < member.size <= 4 * 1024**2:
                    with tar.extractfile(member) as source, output.open("xb") as target:
                        shutil.copyfileobj(source, target)
                else:
                    raise Refused("unexpected-ovmf-payload-member")
    except tarfile.TarError:
        raise Refused("ovmf-package-unpack") from None


def firmware_files(root: Path, deb: Path) -> tuple[Path, Path]:
    package = root / "firmware-payload"
    extract_firmware_payload(deb, package)
    descriptor = bundled_file(package, DESCRIPTOR, {DESCRIPTOR})
    data = json.loads(limited(descriptor, 64 * 1024))
    if not isinstance(data, dict):
        raise Refused("unrecognized-enrolled-ovmf-descriptor")
    mapping = data.get("mapping")
    features = data.get("features")
    targets = data.get("targets")
    if (not isinstance(mapping, dict) or mapping.get("device") != "flash"
            or data.get("interface-types") != ["uefi"]
            or not isinstance(features, list)
            or not all(item in features for item in ("secure-boot", "enrolled-keys", "requires-smm"))
            or not isinstance(targets, list)
            or not any(isinstance(t, dict) and t.get("architecture") == "x86_64"
                       and isinstance(t.get("machines"), list) and "pc-q35-*" in t["machines"] for t in targets)):
        raise Refused("unrecognized-enrolled-ovmf-descriptor")
    code = mapping.get("executable", {})
    var = mapping.get("nvram-template", {})
    if (not isinstance(code, dict) or not isinstance(var, dict)
            or code.get("format") != "raw" or var.get("format") != "raw"
            or not isinstance(code.get("filename"), str) or code["filename"] not in CODE_FILES
            or var.get("filename") != VARS_FILE):
        raise Refused("nonstock-ovmf-roles")
    code_path = bundled_file(package, code["filename"], {p[1:] for p in CODE_FILES})
    var_path = bundled_file(package, VARS_FILE, {VARS_FILE[1:]})
    if code_path.stat().st_size + var_path.stat().st_size != 4 * 1024**2:
        raise Refused("unexpected-ovmf-flash-size")
    return code_path, var_path


def enrolled_keys(data: dict) -> dict[str, str]:
    if not isinstance(data, dict) or data.get("version") != 2 or not isinstance(data.get("variables"), list):
        raise Refused("unknown-stock-varstore-format")
    output = {}
    for name, guid in KEYS:
        matches = [v for v in data["variables"] if isinstance(v, dict) and v.get("name") == name
                   and v.get("guid") == guid]
        if len(matches) != 1 or type(matches[0].get("attr")) is not int or matches[0]["attr"] != 0x27:
            raise Refused("missing-stock-authenticated-enrollment")
        value = matches[0].get("data")
        if not isinstance(value, str) or len(value) % 2 or not re.fullmatch(r"[0-9a-f]{56,2097144}", value):
            raise Refused("invalid-stock-authenticated-enrollment")
        output[name] = hashlib.sha256(struct.pack("<I", 0x27) + bytes.fromhex(value)).hexdigest()
    return output


def signature_list_entries(data: bytes):
    """Parse EFI_SIGNATURE_LIST for diagnostics only, never for trust."""
    if not 28 <= len(data) <= 1024**2:
        raise ValueError("invalid signature database size")
    entries = Counter()
    offset = lists = count = 0
    while offset < len(data):
        if len(data) - offset < 28 or lists >= 2048:
            raise ValueError("invalid signature list header")
        size, header, entry = struct.unpack_from("<III", data, offset + 16)
        if not 28 <= size <= len(data) - offset or header > size - 28 or entry <= 16:
            raise ValueError("invalid signature list sizes")
        start, end = offset + 28 + header, offset + size
        if start == end or (end - start) % entry or count + (end - start) // entry > 32768:
            raise ValueError("invalid signature list entries")
        kind = data[offset:offset + 16]
        header_digest = hashlib.sha256(data[offset + 28:start]).digest()
        for pos in range(start, end, entry):
            # Include owner GUID and payload; use fixed-size internal keys.
            entries[(kind, header_digest, hashlib.sha256(data[pos:pos + entry]).digest())] += 1
            count += 1
        offset = end
        lists += 1
    return entries


def signature_db_change(before: bytes, after: bytes) -> str:
    """Return a fixed diagnostic label; never emit keys, owners or digests."""
    try:
        baseline, observed = signature_list_entries(before), signature_list_entries(after)
    except ValueError:
        return "db-structure-unreadable"
    if before == after:
        return "db-bytes-identical"
    if baseline == observed:
        return "db-order-or-grouping-changed"
    added, removed = bool(observed - baseline), bool(baseline - observed)
    if added and removed:
        return "db-records-added-and-removed"
    return "db-records-added" if added else "db-records-removed"


def catalog_extent(text: str, iso_size: int) -> tuple[int, int]:
    rows = []
    for line in text.splitlines():
        label, _, value = line.partition(":")
        fields = value.split()
        if label.strip() == "El Torito boot img" and len(fields) >= 2 and fields[1] == "UEFI":
            if (len(fields) != 8 or fields[2:4] != ["y", "none"]
                    or not all(re.fullmatch(r"[0-9]{1,14}", field) for field in fields[6:])):
                raise Refused("unsupported-efi-boot-catalog")
            sectors, lba = map(int, fields[6:])
            # El Torito reports load sectors in 512-byte units and ISO LBAs in 2048-byte units.
            rows.append((lba * 2048, sectors * 512))
    if len(rows) != 1:
        raise Refused("missing-unique-efi-boot-extent")
    start, size = rows[0]
    if start <= 0 or not 1024 <= size <= 32 * 1024**2 or start + size > iso_size:
        raise Refused("unsupported-efi-boot-extent")
    return start, size


def copy_efi_fat(iso: Path, start: int, available: int, output: Path) -> None:
    with iso.open("rb") as source:
        source.seek(start)
        head = source.read(512)
        if (len(head) != 512 or head[0] not in (0xEB, 0xE9) or head[510:] != b"\x55\xaa"
                or int.from_bytes(head[11:13], "little") != 512):
            raise Refused("unsupported-efi-fat-boot-sector")
        short = int.from_bytes(head[19:21], "little")
        long = int.from_bytes(head[32:36], "little")
        sectors = short or long
        if bool(short) == bool(long) or not 1024 <= sectors * 512 <= available:
            raise Refused("efi-fat-outside-boot-extent")
        # xorriso can pad the appended partition. Only its complete FAT volume must match.
        source.seek(start)
        with output.open("xb") as target:
            left = sectors * 512
            while left:
                chunk = source.read(min(left, 1024 * 1024))
                if not chunk:
                    raise Refused("short-efi-fat-volume")
                target.write(chunk)
                left -= len(chunk)


def authenticode_record(path: Path) -> None:
    size = regular_identity(path)[2]
    with path.open("rb") as stream:
        head = stream.read(4096)
        pe = int.from_bytes(head[60:64], "little")
        opt = pe + 24
        # These are the x86-64 PE/COFF certificate directory and PKCS#7
        # WIN_CERTIFICATE header. This is structural, not signer validation;
        # the authenticated source hashes and enforcing runtime bind the chain.
        if (not head.startswith(b"MZ") or pe < 64 or len(head) < opt + 152
                or head[pe:pe + 6] != b"PE\0\0\x64\x86"
                or int.from_bytes(head[pe + 20:pe + 22], "little") < 152
                or head[opt:opt + 2] != b"\x0b\x02"
                or int.from_bytes(head[opt + 108:opt + 112], "little") < 5):
            raise Refused("unrecognized-stock-efi-binary")
        address, length = struct.unpack_from("<II", head, opt + 144)
        if address < opt + 152 or length <= 8 or address + length > size:
            raise Refused("missing-stock-authenticode-table")
        stream.seek(address)
        cert_len, revision, kind = struct.unpack("<IHH", stream.read(8))
        if not 8 < cert_len <= length or (revision, kind) != (0x200, 2):
            raise Refused("unrecognized-stock-authenticode-record")


def kernel_release(path: Path) -> bytes:
    with path.open("rb") as stream:
        header = stream.read(4096)
        if len(header) < 0x210 or header[0x202:0x206] != b"HdrS":
            raise Refused("unrecognized-stock-kernel-image")
        pointer = int.from_bytes(header[0x20e:0x210], "little")
        if not 0 < pointer < 0x200 * (header[0x1f1] or 4):
            raise Refused("unrecognized-stock-kernel-version")
        stream.seek(pointer + 0x200)
        field = stream.read(256)
    value, zero, _ = field.partition(b"\0")
    release = value.split(b" ", 1)[0]
    if not zero or not RELEASE.fullmatch(release):
        raise Refused("unrecognized-stock-kernel-version")
    return release


def iso_extract(iso: Path, relative: str, output: Path) -> Path:
    call(["xorriso", "-osirrox", "on", "-indev", str(iso), "-extract", relative, str(output), "-end"],
         "cannot-extract-stock-iso-path", wait=60)
    regular_identity(output)
    return output


def iso_efi_paths(iso: Path) -> list[str]:
    listing = call(["xorriso", "-indev", str(iso), "-find", "/", "-type", "f"], "cannot-list-iso")
    paths = []
    for raw in listing.splitlines():
        if raw.lower().startswith(b"'/efi/"):
            m = re.fullmatch(rb"'(/[a-zA-Z0-9_.-]+(?:/[a-zA-Z0-9_.-]+)*)'", raw)
            if not m or any(part in (b".", b"..") for part in m[1].split(b"/")):
                raise Refused("unrecognized-stock-iso-efi-path")
            if m[1].lower().endswith(b".efi"):
                paths.append(m[1].decode("ascii"))
    if len(paths) > 24 or len(set(p.lower() for p in paths)) != len(paths):
        raise Refused("ambiguous-stock-iso-efi-paths")
    return sorted(paths)


def stock_chain(root: Path, stock: Path, preview: Path) -> tuple[bytes, dict]:
    reports, fat = [], []
    stock_efi_paths = iso_efi_paths(stock)
    if iso_efi_paths(preview) != stock_efi_paths:
        raise Refused("changed-stock-iso-efi-paths")
    efi_digests = {}
    for idx, iso in enumerate((stock, preview)):
        output = root / f"catalog-{idx}"
        report = call(["xorriso", "-indev", str(iso), "-report_el_torito", "plain"],
                      "cannot-read-efi-boot-catalog", merged=True).decode("utf-8")
        output.write_text(report, encoding="utf-8")
        reports.append(output)
        start, size = catalog_extent(report, iso.stat().st_size)
        image = root / f"efi-fat-{idx}"
        copy_efi_fat(iso, start, size, image)
        fat.append(file_digest(image))
        if idx == 0:
            stock_image = image
        for seq, relative in enumerate(stock_efi_paths):
            exported = iso_extract(iso, relative, root / f"efi-tree-{idx}-{seq}")
            digest = file_digest(exported)
            if idx == 0:
                efi_digests[relative] = (exported, digest)
            elif digest != efi_digests[relative][1]:
                raise Refused("changed-stock-iso-efi-binary")
    try:
        compare_boot_catalogs(*reports)
    except IsoSourceError:
        raise Refused("changed-stock-boot-catalog") from None
    if fat[0] != fat[1]:
        raise Refused("changed-stock-efi-fat-volume")
    # Require the fixed x64 removable-media entry. Known Ubuntu layouts can
    # additionally supply GRUB in the matching ISO filesystem rather than FAT.
    artifact = {}
    for key, name in (("shim", "BOOTX64.EFI"), ("grub", "GRUBX64.EFI")):
        path = root / f"stock-{key}"
        try:
            call(["mcopy", "-i", str(stock_image), "::/EFI/BOOT/" + name, str(path)],
                 "missing-stock-efi-loader")
        except Refused:
            if key != "grub":
                raise
            candidates = [data[0] for relative, data in efi_digests.items()
                          if relative.lower() == "/efi/boot/grubx64.efi"]
            if len(candidates) != 1:
                raise
            path = candidates[0]
        authenticode_record(path)
        artifact[key + "_sha256"] = file_digest(path)
        for relative, (exported, _) in efi_digests.items():
            if relative.lower() == "/efi/boot/" + name.lower():
                authenticode_record(exported)
    stock_kernel = iso_extract(stock, "/casper/vmlinuz", root / "stock-vmlinuz")
    if file_digest(stock_kernel) != file_digest(iso_extract(preview, "/casper/vmlinuz", root / "preview-vmlinuz")):
        raise Refused("changed-stock-casper-kernel")
    authenticode_record(stock_kernel)
    if file_digest(iso_extract(stock, "/casper/initrd", root / "stock-initrd")) != file_digest(
            iso_extract(preview, "/casper/initrd", root / "preview-initrd")):
        raise Refused("changed-stock-casper-initrd")
    return kernel_release(stock_kernel), {
        **artifact, "kernel_sha256": file_digest(stock_kernel), "efi_fat_sha256": fat[0],
    }


def preview_command(root: Path, iso: Path, accel: str) -> tuple[list[str], tuple[Medium, ...]]:
    media = (
        Medium("preview-iso", iso, True, "localzet-cd"),
        Medium("firmware-code", root / "ovmf-code.fd", True, "/machine/system.flash0"),
        Medium("firmware-vars", root / "ovmf-vars.fd", False, "/machine/system.flash1"),
    )
    command = [
        "qemu-system-x86_64", "-machine", "q35,smm=on,pflash0=firmware-code,pflash1=firmware-vars",
        "-global", "driver=cfi.pflash01,property=secure,value=on", "-accel", accel, "-cpu",
        "host" if accel == "kvm" else "max", "-m", "6144", "-smp", "2", "-S", "-nodefaults",
        "-no-user-config", "-nic", "none", "-monitor", "none", "-display", "none", "-no-reboot",
        "-boot", "strict=on", "-device", "virtio-vga",
        "-qmp", f"unix:{root / 'qmp.sock'},server=on,wait=off", "-serial", f"file:{root / 'guest.serial'}",
    ]
    for disk in media:
        command += blockdev_options(disk)
    command += ["-device", "ide-cd,id=localzet-cd,drive=preview-iso,bootindex=1"]
    return command, media


def prove_paused_preview(qmp, media: tuple[Medium, ...], initial: tuple) -> None:
    require_prelaunch(qmp)
    frontends = index_inventory(qmp.request("query-block"), "qdev")
    nodes = index_inventory(qmp.request("query-named-block-nodes"), "node-name")
    if (set(frontends) != {"localzet-cd", "/machine/system.flash0", "/machine/system.flash1"}
            or {item.name for item in media if not item.read_only} != {"firmware-vars"}
            or set(nodes) != {part for item in media for part in (item.name, f"{item.name}-file")}):
        raise Refused("unexpected-preview-storage-topology")
    for item in media:
        verify_attachment(item, nodes[f"{item.name}-file"], nodes[item.name],
                          frontends[item.frontend].get("inserted"))
    verify_no_nic(qmp.request("query-pci"))
    if tuple(regular_identity(item.path) for item in media) != initial:
        raise Refused("preview-backing-replaced")
    qmp.request("cont")


def preview_evidence(lines: list[bytes | None], release: bytes, trusted: dict[str, str]) -> str | None:
    proofs = [line for line in lines if line is not None and line.startswith(ATTEST)]
    if not proofs:
        return None
    if len(proofs) != 1 or lines.count(PREVIEW_READY) != 1 or lines.index(PREVIEW_READY) >= lines.index(proofs[0]):
        raise Refused("unexpected-preview-evidence-order")
    proof = PROOF.fullmatch(proofs[0])
    if not proof:
        raise Refused("guest-secure-boot-unproven")
    # Report only fixed categories, never guest-provided values or key digests.
    differences = ["kernel"] if proof[2] != release else []
    differences.extend(name for i, (name, _) in enumerate(KEYS, 3)
                       if proof[i].decode("ascii") != trusted[name])
    if differences:
        raise Refused("guest-kernel-or-enrollment-mismatch:" + ",".join(differences))
    return proof[1].decode("ascii")


def preview_serial_phase(lines: list[bytes | None]) -> int:
    # Только фиксированные стадии; содержимое гостевой консоли не выводится.
    if PREVIEW_READY in lines:
        return 2
    return 1 if lines else 0


def run_guest(root: Path, iso: Path, accel: str, timeout: int, release: bytes,
              trusted: dict[str, str]) -> str:
    command, media = preview_command(root, iso, accel)
    initial = tuple(regular_identity(item.path) for item in media)
    if len(set(entry[:2] for entry in initial)) != 3:
        raise Refused("aliased-preview-backings")
    deadline = time.monotonic() + timeout
    serial_phase = 0
    with subprocess.Popen(command, cwd=root, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL) as process:
        try:
            with connect_monitor(root / "qmp.sock", process) as monitor, monitor.makefile("rwb") as stream:
                prove_paused_preview(QMP(stream), media, initial)
            while time.monotonic() < deadline:
                if process.poll() is not None:
                    raise Refused("secure-preview-qemu-exited")
                lines = bounded_serial_lines(root / "guest.serial")
                serial_phase = max(serial_phase, preview_serial_phase(lines))
                result = preview_evidence(lines, release, trusted)
                if result:
                    break
                time.sleep(1)
            else:
                phase = ("no-complete-serial", "serial-without-preview", "preview-without-proof")[serial_phase]
                raise Refused(f"secure-preview-proof-timeout:{phase}")
        finally:
            if process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait()
    if tuple(regular_identity(item.path) for item in media) != initial:
        raise Refused("preview-backing-replaced")
    return result


def varstore_keys(root: Path, store: Path, label: str) -> dict[str, str]:
    output = root / f"decoded-{label}.json"
    call(["virt-fw-vars", "--input", str(store), "--output-json", str(output)],
         "cannot-decode-stock-varstore")
    return enrolled_keys(json.loads(limited(output, 4 * 1024**2)))


def db_refusal_detail(root: Path, trusted: dict[str, str]) -> str:
    # Called only after QEMU stops on a db mismatch. Never promote this copy
    # to the trust reference or report variable contents, paths or digests.
    try:
        stored = varstore_keys(root, root / "ovmf-vars.fd", "db-refusal")
    except (Refused, OSError, ValueError):
        return "post-stop-varstore-unreadable"
    if stored == trusted:
        return "post-stop-varstore-matches-stock"
    if all(stored[name] == trusted[name] for name, _ in KEYS if name != "db"):
        return "post-stop-varstore-db-differs"
    return "post-stop-varstore-other-difference"


def execute(args) -> dict:
    stock, preview = input_file(args.upstream), input_file(args.preview)
    if stock == preview or file_digest(preview) != args.iso_sha256:
        raise Refused("assembled-preview-checksum-failed")
    with tempfile.TemporaryDirectory(prefix="localzet-sb-", dir="/tmp") as work:
        root = Path(work)
        # Bind every small trust input once inside this private directory; none
        # of the sources or signing material are ever passed to the guest.
        sums, signature = root / "SHA256SUMS", root / "SHA256SUMS.gpg"
        sums.write_bytes(limited(args.sums, 256 * 1024))
        signature.write_bytes(limited(args.sums_signature, 256 * 1024))
        authentic = authenticate_iso(root, stock, sums, signature)
        package, inrelease, packages = root / "ovmf.deb", root / "InRelease", root / "Packages"
        for original, copy, maximum in (
            (args.ovmf_deb, package, 32 * 1024**2), (args.inrelease, inrelease, 2 * 1024**2),
            (args.packages, packages, 160 * 1024**2),
        ):
            if regular_identity(original)[2] > maximum:
                raise Refused("proof-input-size")
            shutil.copyfile(input_file(original), copy)
        version, package_hash = authenticate_ovmf(root, package, inrelease, packages)
        code, template = firmware_files(root, package)
        trusted = varstore_keys(root, template, "stock")
        kernel, chain = stock_chain(root, stock, preview)
        if file_digest(stock) != authentic or file_digest(preview) != args.iso_sha256:
            raise Refused("verified-iso-changed-during-inspection")
        shutil.copyfile(code, root / "ovmf-code.fd")
        shutil.copyfile(template, root / "ovmf-vars.fd")
        try:
            lockdown = run_guest(root, preview, args.accel, args.timeout, kernel, trusted)
        except Refused as failure:
            if str(failure) != "guest-kernel-or-enrollment-mismatch:db":
                raise
            raise Refused(f"{failure}:{db_refusal_detail(root, trusted)}") from None
        if varstore_keys(root, root / "ovmf-vars.fd", "after") != trusted:
            raise Refused("firmware-enrollment-changed")
        if file_digest(preview) != args.iso_sha256 or file_digest(root / "ovmf-code.fd") != file_digest(code):
            raise Refused("readonly-preview-media-changed")
    return {
        "result": "stock-secure-boot-preview", "firmware": "uefi", "secure_boot": "enforcing",
        "setup_mode": False, "shim_override": False, "kernel_lockdown": lockdown,
        "kernel_release": kernel.decode("ascii"), "enrollment_matches_stock": True,
        "guest_disks": 0, "nic": "none", "ubuntu_release_iso_sha256": authentic,
        "assembled_preview_sha256": args.iso_sha256, "ovmf_package_version": version,
        "ovmf_package_sha256": package_hash, **chain,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("preview", type=Path)
    parser.add_argument("--iso-sha256", required=True)
    parser.add_argument("--upstream", type=Path, required=True)
    parser.add_argument("--sums", type=Path, required=True)
    parser.add_argument("--sums-signature", type=Path, required=True)
    parser.add_argument("--ovmf-deb", type=Path, required=True)
    parser.add_argument("--inrelease", type=Path, required=True)
    parser.add_argument("--packages", type=Path, required=True, help="Raw Packages index authenticated by InRelease")
    parser.add_argument("--accel", choices=("kvm", "tcg"), required=True)
    parser.add_argument("--disposable-ci", action="store_true", required=True)
    parser.add_argument("--timeout", type=int, default=540)
    args = parser.parse_args()
    if os.environ.get("GITHUB_ACTIONS") != "true" or os.geteuid() == 0:
        parser.error("this no-disk prototype requires an unprivileged GitHub Actions runner")
    if not DIGEST.fullmatch(args.iso_sha256) or not 0 < args.timeout <= 900:
        parser.error("expected a lowercase assembled ISO SHA-256 and a bounded timeout")
    try:
        report = execute(args)
    except Refused as failure:
        print(json.dumps({"result": "refused", "reason": str(failure)}))
        return 1
    except (OSError, ValueError, struct.error):
        print(json.dumps({"result": "refused", "reason": "secure-preview-input-or-transport-unavailable"}))
        return 1
    print(json.dumps(report, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

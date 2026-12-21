#!/usr/bin/env python3
"""Read-only, disposable Live evidence; this never enrolls keys or changes EFI."""
import hashlib
import os
from pathlib import Path
import re
import stat


GLOBAL = "8be4df61-93ca-11d2-aa0d-00e098032b8c"
IMAGE_DB = "d719b2cb-3d3a-4596-a3bc-dad00e67656f"
SHIM = "605dab50-e046-4300-abb6-3dd810dd8b23"
KEYS = (("PK", GLOBAL), ("KEK", GLOBAL), ("db", IMAGE_DB), ("dbx", IMAGE_DB))
RELEASE = re.compile(r"[0-9][A-Za-z0-9._+-]{0,80}\Z")
PREFIX = "LOCALZET_PREVIEW_SECURE_BOOT"
AUTHENTICATED = 0x27  # nonvolatile, boot service, runtime, time-based authenticated write


class Unproven(RuntimeError):
    pass


def read_efivar(root: Path, name: str, guid: str, *, optional: bool = False) -> bytes | None:
    try:
        fd = os.open(root / f"{name}-{guid}", os.O_RDONLY | os.O_NOFOLLOW)
    except FileNotFoundError:
        if optional:
            return None
        raise Unproven("missing-firmware-variable") from None
    with os.fdopen(fd, "rb") as source:
        if not stat.S_ISREG(os.fstat(source.fileno()).st_mode):
            raise Unproven("unexpected-firmware-variable-type")
        data = source.read(1024 * 1024 + 1)
    if not 5 <= len(data) <= 1024 * 1024:
        raise Unproven("invalid-firmware-variable-length")
    return data


def mounted_fstype(mounts: str, mountpoint: str) -> str | None:
    types = []
    for line in mounts.splitlines():
        fixed, separator, extra = line.partition(" - ")
        fields, rest = fixed.split(), extra.split()
        if separator and len(fields) >= 5 and rest and fields[4] == mountpoint:
            types.append(rest[0])
    return types[0] if types and len(set(types)) == 1 else None


def attest(root: Path, kernel: str) -> str:
    if (root / "usr/lib/localzet/live-installer-mode").read_text().strip() != "none":
        raise Unproven("not-noninstalling-preview")
    flags = (root / "proc/cmdline").read_text().split()
    if not {"boot=casper", "localzet.visual-test=1", "cloud-init=disabled",
            "BOOT_IMAGE=/casper/vmlinuz"} <= set(flags):
        raise Unproven("unexpected-preview-boot")
    mounts = (root / "proc/self/mountinfo").read_text()
    if (mounted_fstype(mounts, "/sys/firmware/efi/efivars") != "efivarfs"
            or mounted_fstype(mounts, "/sys/kernel/security") != "securityfs"):
        raise Unproven("firmware-runtime-unavailable")
    variables = root / "sys/firmware/efi/efivars"
    if (read_efivar(variables, "SecureBoot", GLOBAL)[4:] != b"\x01"
            or read_efivar(variables, "SetupMode", GLOBAL)[4:] != b"\x00"):
        raise Unproven("not-enforcing-firmware")
    audit = read_efivar(variables, "AuditMode", GLOBAL, optional=True)
    if audit is not None and audit[4:] != b"\x00":
        raise Unproven("firmware-audit-mode")
    # Any runtime shim bypass variable, regardless of its alleged value, fails.
    for name in ("MokSBStateRT", "MokSBState", "MokIgnoreDBRT", "MokIgnoreDB"):
        if read_efivar(variables, name, SHIM, optional=True) is not None:
            raise Unproven("shim-validation-override")
    tokens = (root / "sys/kernel/security/lockdown").read_text().split()
    active = [part for part in tokens if part.startswith("[") and part.endswith("]")]
    if active not in (["[integrity]"], ["[confidentiality]"]):
        raise Unproven("kernel-lockdown-inactive")
    if not RELEASE.fullmatch(kernel):
        raise Unproven("unexpected-kernel-release")
    digests = []
    for name, guid in KEYS:
        value = read_efivar(variables, name, guid)
        if int.from_bytes(value[:4], "little") != AUTHENTICATED or len(value) < 32:
            raise Unproven("invalid-authenticated-enrollment")
        digests.append(hashlib.sha256(value).hexdigest())
    keys = " ".join(f"{name}={value}" for (name, _), value in zip(KEYS, digests))
    return f"{PREFIX} state=enforcing lockdown={active[0][1:-1]} kernel={kernel} {keys}"


def main() -> int:
    result = 0
    try:
        evidence = attest(Path("/"), os.uname().release)
    except Unproven as failure:
        evidence, result = f"{PREFIX} state=refused reason={failure}", 1
    except (OSError, ValueError):
        evidence, result = f"{PREFIX} state=refused reason=observable-state-unavailable", 1
    payload = ("\n" + evidence + "\n").encode("ascii")
    try:
        fd = os.open("/dev/ttyS0", os.O_WRONLY | os.O_NOCTTY | os.O_NONBLOCK | os.O_NOFOLLOW)
        try:
            if not stat.S_ISCHR(os.fstat(fd).st_mode) or os.write(fd, payload) != len(payload):
                return 1
        finally:
            os.close(fd)
    except OSError:
        return 1
    return result


if __name__ == "__main__":
    raise SystemExit(main())

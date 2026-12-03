"""Select QEMU acceleration without silently starting CPU-heavy TCG."""
from __future__ import annotations

import os
import re
import subprocess


_VALID_LOCAL_USERNAME = re.compile(r"[A-Za-z_][A-Za-z0-9_.-]{0,31}\$?\Z")


def validate_kvm_acl_user(username: str) -> str:
    """Validate the unprivileged user receiving temporary /dev/kvm access."""
    if not isinstance(username, str) or not _VALID_LOCAL_USERNAME.fullmatch(username):
        raise ValueError("KVM ACL username contains unsupported characters")
    return username


def ensure_kvm_access_for_user(username: str) -> None:
    """Reapply a narrow device ACL before a QEMU process starts."""
    username = validate_kvm_acl_user(username)
    subprocess.run(
        ["sudo", "setfacl", "-m", f"u:{username}:rw", "/dev/kvm"],
        check=True, timeout=15, stdout=subprocess.DEVNULL,
    )
    if not os.access("/dev/kvm", os.R_OK | os.W_OK):
        raise RuntimeError("/dev/kvm remains inaccessible after applying its ACL")


def choose_acceleration(requested: str, *, kvm_available: bool | None = None) -> str:
    if requested not in {"auto", "kvm", "tcg"}:
        raise ValueError("acceleration must be auto, kvm, or tcg")
    if requested == "tcg":
        return "tcg"
    if kvm_available is None:
        kvm_available = os.access("/dev/kvm", os.R_OK | os.W_OK)
    if requested == "kvm":
        if not kvm_available:
            raise ValueError("KVM is unavailable; pass --accel tcg to opt into CPU emulation")
        return "kvm"
    if kvm_available:
        return "kvm"
    raise ValueError(
        "KVM is unavailable; refusing to start CPU-heavy TCG automatically. "
        "Pass --accel tcg only when CPU emulation is acceptable."
    )

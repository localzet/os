"""Select QEMU acceleration without silently starting CPU-heavy TCG."""
from __future__ import annotations

import os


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

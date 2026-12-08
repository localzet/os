"""Helpers for exact readiness markers in QEMU serial output."""
import re
from pathlib import Path


_ANSI_CONTROL_SEQUENCE = re.compile(
    rb"\x1b(?:"
    rb"\[[0-?]*[ -/]*[@-~]"
    rb"|\][^\x07]*?(?:\x07|\x1b\\)"
    rb"|[PX^_][^\x1b]*?(?:\x1b\\)"
    rb"|[@-_]"
    rb")"
)
_LINE_ENDINGS = re.compile(rb"\r\n?|\n")


def normalized_serial_lines(data: bytes) -> list[bytes]:
    """Remove ANSI sequences and normalize terminal line endings."""
    plain = _ANSI_CONTROL_SEQUENCE.sub(b"", data)
    return _LINE_ENDINGS.split(plain)


def has_serial_marker(data: bytes, marker: bytes) -> bool:
    """Match a complete normalized serial line, never a substring."""
    return any(line == marker for line in normalized_serial_lines(data))


def serial_integer(data: bytes, key: bytes) -> int | None:
    """Read a single integer from an exact KEY=value serial line."""
    prefix = key + b"="
    values = {
        line[len(prefix):]
        for line in normalized_serial_lines(data)
        if line.startswith(prefix) and line[len(prefix):].isdigit()
    }
    if len(values) != 1:
        return None
    return int(values.pop())


INSTALLED_EVIDENCE_PORT = "org.localzet.installed-evidence"
INSTALLED_FAILURE_PREFIX = b"LOCALZET_INSTALLED_FAILED"


def installed_evidence_args(log: Path) -> list[str]:
    """One-way, non-console result channel for the detached test VM."""
    if log.exists() or log.is_symlink() or "," in str(log):
        raise ValueError("expected a fresh installed evidence log path")
    return ["-device", "virtio-serial-pci",
            "-chardev", f"file,id=installed-evidence,path={log}",
            "-device", f"virtserialport,chardev=installed-evidence,name={INSTALLED_EVIDENCE_PORT}"]


def installed_failure(data: bytes) -> bytes | None:
    return next((line for line in normalized_serial_lines(data)
                 if line.startswith(INSTALLED_FAILURE_PREFIX + b" ")), None)

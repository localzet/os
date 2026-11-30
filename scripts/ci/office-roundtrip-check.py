#!/usr/bin/env python3
"""Check that an ONLYOFFICE edit was persisted inside the original OOXML archive."""
from __future__ import annotations

from pathlib import Path
import sys
from zipfile import BadZipFile, ZipFile

MEMBERS = {
    "xlsx": ("xl/worksheets/sheet1.xml", "xl/sharedStrings.xml"),
    "pptx": ("ppt/slides/slide1.xml",),
}


def contains_marker(path: Path, kind: str, marker: str) -> bool:
    if kind not in MEMBERS or not marker:
        return False
    try:
        with ZipFile(path) as archive:
            names = set(archive.namelist())
            payload = b"\n".join(
                archive.read(name) for name in MEMBERS[kind] if name in names
            )
    except (BadZipFile, OSError, KeyError):
        return False
    return marker.encode("utf-8") in payload


def main() -> int:
    if len(sys.argv) != 4:
        print("usage: office-roundtrip-check.py FILE (xlsx|pptx) MARKER", file=sys.stderr)
        return 2
    path, kind, marker = Path(sys.argv[1]), sys.argv[2], sys.argv[3]
    if not contains_marker(path, kind, marker):
        return 1
    print(f"PASS: {kind.upper()} saved marker in the original OOXML archive")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

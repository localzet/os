#!/usr/bin/env python3
"""Bounded OCR marker matcher for real ONLYOFFICE window captures."""
from __future__ import annotations

import re
import sys
from pathlib import Path


def edit_distance_at_most_one(left: str, right: str) -> bool:
    if left == right:
        return True
    if abs(len(left) - len(right)) > 1:
        return False

    i = j = edits = 0
    while i < len(left) and j < len(right):
        if left[i] == right[j]:
            i += 1
            j += 1
            continue
        edits += 1
        if edits > 1:
            return False
        if len(left) > len(right):
            i += 1
        elif len(right) > len(left):
            j += 1
        else:
            i += 1
            j += 1

    edits += (len(left) - i) + (len(right) - j)
    return edits <= 1


def contains_marker(text: str, marker: str) -> bool:
    actual = re.findall(r"[A-Z0-9]+", text.upper())
    expected = re.findall(r"[A-Z0-9]+", marker.upper())
    if len(expected) < 2 or not actual:
        return False

    for offset in range(len(actual) - len(expected) + 1):
        token_errors = 0
        for got, want in zip(actual[offset:offset + len(expected)], expected):
            if got == want:
                continue
            if edit_distance_at_most_one(got, want):
                token_errors += 1
                if token_errors > 1:
                    break
            else:
                break
        else:
            if token_errors <= 1:
                return True
    return False


def main() -> int:
    if len(sys.argv) != 3:
        print("usage: office_ocr.py OCR_FILE MARKER", file=sys.stderr)
        return 2
    text = Path(sys.argv[1]).read_text(encoding="utf-8", errors="replace")
    return 0 if contains_marker(text, sys.argv[2]) else 1


if __name__ == "__main__":
    raise SystemExit(main())

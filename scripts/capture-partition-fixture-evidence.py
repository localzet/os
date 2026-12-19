#!/usr/bin/env python3
"""Read-only pre/post evidence for a disposable raw VM disk image.

Hash the entire complement of the reviewed root extent, including GPT, gaps,
the existing ESP and all sibling partitions. This is post-state evidence only:
it cannot detect transient writes or replace tracing and boot verification.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import stat


def digest_extent(image, offset: int, length: int) -> str:
    image.seek(offset)
    digest = hashlib.sha256()
    remaining = length
    while remaining:
        block = image.read(min(remaining, 1024 * 1024))
        if not block:
            raise ValueError("Raw fixture ended before the reviewed boundary")
        remaining -= len(block)
        digest.update(block)
    return digest.hexdigest()


def capture(path: str, offset: int, length: int) -> dict:
    if type(offset) is not int or type(length) is not int or offset <= 0 or length <= 0:
        raise ValueError("Root extent needs a positive byte offset and length")
    # Refuse non-regular paths before open; check the resulting descriptor as well.
    expected = os.lstat(path)
    if not stat.S_ISREG(expected.st_mode):
        raise ValueError("Only a regular raw VM fixture image is permitted")
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as image:
        before = os.fstat(image.fileno())
        if not stat.S_ISREG(before.st_mode) or (
            before.st_dev, before.st_ino
        ) != (expected.st_dev, expected.st_ino):
            raise ValueError("Fixture changed while opening")
        if image.read(4) == b"QFI\xfb":
            raise ValueError("Use a raw fixture, not a qcow2 container")
        end = offset + length
        if end >= before.st_size:
            raise ValueError("Root extent must leave protected bytes at both ends")
        snapshot = {
            "version": 1,
            "size_bytes": before.st_size,
            "root_offset_bytes": offset,
            "root_length_bytes": length,
            "before_root_sha256": digest_extent(image, 0, offset),
            "after_root_sha256": digest_extent(image, end, before.st_size - end),
        }
        after = os.fstat(image.fileno())
        if (before.st_size, before.st_mtime_ns, before.st_ctime_ns) != (
            after.st_size, after.st_mtime_ns, after.st_ctime_ns
        ):
            raise ValueError("Fixture changed during capture; stop the VM first")
        return snapshot


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("raw_fixture")
    parser.add_argument("root_offset_bytes", type=int)
    parser.add_argument("root_length_bytes", type=int)
    args = parser.parse_args()
    try:
        evidence = capture(args.raw_fixture, args.root_offset_bytes, args.root_length_bytes)
    except (OSError, ValueError) as error:
        parser.exit(1, f"Could not capture fixture: {error.strerror if isinstance(error, OSError) else error}\n")
    print(json.dumps(evidence, sort_keys=True))


if __name__ == "__main__":
    main()

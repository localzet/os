#!/usr/bin/env python3
"""Build a disposable same-disk GPT fixture; no mounts or block-device writes.

The ESP, Ubuntu and data partitions contain synthetic canaries, not operating
systems. The fixture proves disk geometry and protected byte checks only.
"""
import argparse
import json
from pathlib import Path
import subprocess
import sys
import tempfile


DISK_SIZE = 256 * 1024**2
GPT = """label: gpt
unit: sectors

start=2048, size=65536, type=C12A7328-F81F-11D2-BA4B-00A0C93EC93B, name="protected-esp"
start=67584, size=131072, type=0FC63DAF-8483-4772-8E79-3D69D8477DE4, name="protected-ubuntu"
start=198656, size=131072, type=0FC63DAF-8483-4772-8E79-3D69D8477DE4, name="protected-data"
start=329728, size=131072, type=0FC63DAF-8483-4772-8E79-3D69D8477DE4, name="prepared-root"
"""
NAMES = ["protected-esp", "protected-ubuntu", "protected-data", "prepared-root"]
EXPECTED = [(2048, 65536), (67584, 131072), (198656, 131072), (329728, 131072)]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--scratch-parent", required=True, type=Path)
    args = parser.parse_args()
    directory = Path(tempfile.mkdtemp(prefix="partition-only-", dir=args.scratch_parent.resolve(strict=True)))
    image = directory / "fixture.raw"
    with image.open("xb") as f:
        f.truncate(DISK_SIZE)
    subprocess.run(["sfdisk", "--no-reread", "--no-tell-kernel", str(image)],
                   input=GPT, text=True, capture_output=True, check=True, timeout=30)
    actual = subprocess.run(["sfdisk", "--json", str(image)], text=True,
                            capture_output=True, check=True, timeout=10)
    table = json.loads(actual.stdout)["partitiontable"]
    rows = table["partitions"]
    if (table["label"] != "gpt" or table["sectorsize"] != 512
            or [(row["start"], row["size"]) for row in rows] != EXPECTED
            or [row["name"] for row in rows] != NAMES
            or len({row["uuid"] for row in rows}) != len(NAMES)):
        raise RuntimeError("Unexpected GPT on the disposable fixture")
    with image.open("r+b") as f:
        for i, row in enumerate(rows[:-1]):
            marker = ("LZ-FIXTURE-CANARY:" + NAMES[i]).encode()
            f.seek(row["start"] * 512 + 8192)
            f.write(marker)
    target = rows[-1]
    helper = Path(__file__).with_name("capture-partition-fixture-evidence.py")
    output = subprocess.run([sys.executable, str(helper), str(image),
                             str(target["start"] * 512), str(target["size"] * 512)],
                            check=True, capture_output=True, text=True, timeout=90)
    with (directory / "manifest.json").open("x") as f:
        json.dump({"purpose": "synthetic-gpt-fixture-not-a-bootable-os", "disk": image.name,
                   "partitions": rows, "protected_evidence": json.loads(output.stdout)}, f, indent=2)
        f.write("\n")
    print(directory)


if __name__ == "__main__":
    main()

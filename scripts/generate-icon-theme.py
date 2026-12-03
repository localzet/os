#!/usr/bin/env python3
"""Install the approved Localzet brand marks into an icon theme."""
from __future__ import annotations

import argparse
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
BRAND_MARKS = ("localzet-brand.svg", "localzet-symbol.svg")


def generate(theme_root: Path) -> list[Path]:
    source = ROOT / "assets/icons/aurora"
    destination = theme_root / "scalable/apps"
    destination.mkdir(parents=True, exist_ok=True)

    written: list[Path] = []
    for name in BRAND_MARKS:
        source_path = source / name
        destination_path = destination / name
        destination_path.write_bytes(source_path.read_bytes())
        written.append(destination_path)
    return written


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--theme-root", type=Path, default=ROOT / "theme/icons/Localzet")
    args = parser.parse_args()
    files = generate(args.theme_root)
    print(f"Installed {len(files)} approved Localzet brand marks in {args.theme_root}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

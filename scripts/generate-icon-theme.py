#!/usr/bin/env python3
"""Install the approved Localzet brand marks into an icon theme."""
from __future__ import annotations

import argparse
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
BRAND_MARKS = ("localzet-brand.svg", "localzet-symbol.svg")
THEME_INHERITS = {
    "Localzet": "Yaru-blue,Yaru,Adwaita,hicolor",
    "Localzet-Purple": "Yaru-purple,Yaru,Adwaita,hicolor",
    "Localzet-Black": "Yaru-purple-dark,Yaru-dark,Yaru,Adwaita,hicolor",
}


def _write_theme(theme_root: Path, inherits: str, name: str) -> list[Path]:
    destination = theme_root / "scalable/apps"
    destination.mkdir(parents=True, exist_ok=True)
    index = theme_root / "index.theme"
    index.write_text(
        "[Icon Theme]\n"
        f"Name={name}\n"
        "Comment=Localzet brand marks with upstream Yaru and Adwaita fallback\n"
        f"Inherits={inherits}\n"
        "Example=localzet-brand\n"
        "Directories=scalable/apps\n\n"
        "[scalable/apps]\n"
        "Size=48\n"
        "Type=Scalable\n"
        "MinSize=16\n"
        "MaxSize=256\n"
        "Context=Applications\n",
        encoding="utf-8",
    )
    written = [index]
    for name in BRAND_MARKS:
        source_path = ROOT / "assets/icons/aurora" / name
        destination_path = destination / name
        destination_path.write_bytes(source_path.read_bytes())
        written.append(destination_path)
    return written


def generate(theme_root: Path) -> list[Path]:
    if theme_root.name != "Localzet":
        raise ValueError("theme root must be named Localzet")
    written: list[Path] = []
    for theme_name, inherits in THEME_INHERITS.items():
        destination = theme_root if theme_name == "Localzet" else theme_root.with_name(theme_name)
        written.extend(_write_theme(destination, inherits, theme_name))
    return written


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--theme-root", type=Path, default=ROOT / "theme/icons/Localzet")
    args = parser.parse_args()
    generate(args.theme_root)
    print(
        "Generated Localzet Aurora icon themes: "
        "Localzet, Localzet-Purple, Localzet-Black"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

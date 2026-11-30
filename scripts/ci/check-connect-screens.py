#!/usr/bin/env python3
"""Reject blank or misleading Localzet Connect GTK screenshots in disposable CI."""
from pathlib import Path
from PIL import Image

ROOT = Path("out/connect")
for name in ("disabled-window.png", "live-window.png"):
    path = ROOT / name
    with Image.open(path) as source:
        image = source.convert("RGB")
    if image.width < 900 or image.height < 600:
        raise SystemExit(f"Unexpected framebuffer size for {name}: {image.size}")
    if len(set(image.resize((80, 50)).get_flattened_data())) < 20:
        raise SystemExit(f"Blank/undrawn GTK window: {name}")

    # The disposable smoke image has no pinned installer manifest. An empty
    # suggested-action button is a UI bug; the disabled state must not show it.
    disabled_action_region = image.crop((20, 430, 200, 500))
    orange_pixels = sum(
        1 for red, green, blue in disabled_action_region.get_flattened_data()
        if red > 200 and 100 < green < 200 and blue < 180 and red > green * 1.25
    )
    if orange_pixels > 30:
        raise SystemExit(f"Unavailable package rendered an active/blank action button: {name}")
    print(f"GTK window captured: {name} {image.size}; unavailable action hidden")

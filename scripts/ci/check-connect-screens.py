#!/usr/bin/env python3
"""Reject blank or truncated Localzet Connect GTK screenshots in disposable CI."""
from pathlib import Path
from PIL import Image

ROOT = Path("out/connect")
for name in ("disabled-window.png", "live-window.png"):
    path = ROOT / name
    with Image.open(path) as source:
        image = source.convert("RGB")
    if image.width < 900 or image.height < 600:
        raise SystemExit(f"Unexpected framebuffer size for {name}: {image.size}")
    if len(set(image.resize((80, 50)).getdata())) < 20:
        raise SystemExit(f"Blank/undrawn GTK window: {name}")
    print(f"GTK window captured: {name} {image.size}")

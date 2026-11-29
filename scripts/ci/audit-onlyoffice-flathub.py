#!/usr/bin/env python3
"""Fail-closed review of the pinned upstream ONLYOFFICE Flathub manifest."""
from __future__ import annotations

import json
from pathlib import Path
import sys
import xml.etree.ElementTree as ET


def fail(message: str) -> None:
    raise SystemExit(f"ERROR: {message}")


def main() -> None:
    if len(sys.argv) != 4:
        fail("usage: audit-onlyoffice-flathub.py CONFIG MANIFEST METAINFO")
    config_path, manifest_path, metainfo_path = map(Path, sys.argv[1:])
    config = json.loads(config_path.read_text(encoding="utf-8"))
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    meta = ET.parse(metainfo_path).getroot()

    if config.get("schema") != 1 or config.get("app_id") != "org.onlyoffice.desktopeditors":
        fail("unexpected ONLYOFFICE Flathub config")
    pin = config.get("manifest", {})
    if (manifest.get("app-id") != config["app_id"]
            or manifest.get("command") != pin.get("command")
            or manifest.get("runtime") != pin.get("runtime")
            or manifest.get("runtime-version") != pin.get("runtime_version")
            or manifest.get("base") != pin.get("base")
            or manifest.get("base-version") != pin.get("base_version")):
        fail("upstream app identity or runtime differs from the reviewed pin")

    expected = config.get("upstream_permissions", {})
    args = manifest.get("finish-args")
    if not isinstance(args, list) or not all(isinstance(item, str) for item in args):
        fail("invalid Flatpak finish-args")
    known_prefixes = ("--share=", "--socket=", "--device=", "--filesystem=", "--talk-name=", "--env=")
    unknown = [item for item in args if not item.startswith(known_prefixes)]
    if unknown:
        fail(f"unreviewed Flatpak permission option(s): {unknown!r}")
    actual = {
        "shared": sorted(value.split("=", 1)[1] for value in args if value.startswith("--share=")),
        "sockets": sorted(value.split("=", 1)[1] for value in args if value.startswith("--socket=")),
        "devices": sorted(value.split("=", 1)[1] for value in args if value.startswith("--device=")),
        "filesystems": sorted(value.split("=", 1)[1] for value in args if value.startswith("--filesystem=")),
        "talk_names": sorted(value.split("=", 1)[1] for value in args if value.startswith("--talk-name=")),
        "environment": sorted(value.split("=", 1)[1] for value in args if value.startswith("--env=")),
    }
    normalized = {key: sorted(values) for key, values in expected.items()}
    if actual != normalized:
        fail(f"upstream permission set changed; reviewed={normalized!r}, actual={actual!r}")
    if not {"network", "ipc"}.issubset(actual["shared"]) or "host" not in actual["filesystems"]:
        fail("expected broad upstream network and host-filesystem permissions were not recorded")

    modules = manifest.get("modules")
    if not isinstance(modules, list) or len(modules) != 1 or modules[0].get("name") != "desktopeditors":
        fail("unexpected Flatpak module graph; review new modules and their sources")
    sources = modules[0].get("sources")
    if not isinstance(sources, list):
        fail("missing pinned upstream source archive")
    expected_payload = pin.get("upstream_payload", {})
    x64 = [
        item for item in sources
        if isinstance(item, dict)
        and item.get("type") == "archive"
        and item.get("only-arches") == ["x86_64"]
    ]
    if len(x64) != 1:
        fail("expected exactly one x86_64 upstream archive")
    payload = x64[0]
    if (payload.get("url") != expected_payload.get("url")
            or payload.get("sha256") != expected_payload.get("sha256")):
        fail("upstream x86_64 archive URL or SHA-256 changed")
    if not payload.get("url", "").startswith("https://download.onlyoffice.com/"):
        fail("ONLYOFFICE payload must remain on the official HTTPS host")
    if len(payload.get("sha256", "")) != 64:
        fail("invalid upstream payload SHA-256")

    # AppStream uses an unqualified component element; inspect direct children.
    app_id = meta.findtext("id")
    license_id = meta.findtext("project_license")
    if app_id != config["app_id"] or license_id != pin.get("app_license"):
        fail("AppStream identity or license differs from the reviewed record")

    print("PASS: pinned Flathub app identity, runtime, AppStream license and upstream archive")
    print("PASS: exact upstream permissions recorded (network + host filesystem are broad)")
    print("PASS: no Localzet permission override or bundled Flatpak payload is required")


if __name__ == "__main__":
    main()

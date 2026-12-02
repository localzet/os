#!/usr/bin/env python3
"""Build a Localzet-owned GNOME lock-screen theme derivative without overwriting Ubuntu files.

Ubuntu's pre-authentication GDM wallpaper is configured through the supported
com.ubuntu.login-screen dconf keys. This resource patch adds a branded CSS
fallback to the GDM greeter's #lockDialogGroup backdrop while preserving the
active signed vendor resource.
A dpkg path trigger rebuilds the derivative after GNOME Shell theme updates.
"""
from __future__ import annotations

import argparse
import hashlib
from pathlib import Path
import shutil
import stat
import subprocess
import tempfile
import xml.etree.ElementTree as ET


LINK = "/usr/share/gnome-shell/gdm-theme.gresource"
GROUP = "gdm-theme.gresource"
CUSTOM = "/usr/share/localzet/gdm/gnome-shell-theme.gresource"
WALLPAPER = "/usr/share/backgrounds/localzet/executive-dusk.jpg"
MARKER = "Localzet Aurora GDM greeter background v1"
CSS = f"""
/* {MARKER}; generated from the active Ubuntu GDM greeter theme resource. */
#lockDialogGroup {{
    background-color: #10091E;
    background-image: url("file://{WALLPAPER}");
    background-size: cover;
    background-repeat: no-repeat;
    background-position: center center;
}}
"""


def run(root: Path, *argv: str, capture: bool = True) -> subprocess.CompletedProcess[str]:
    command = [*argv] if root == Path("/") else ["chroot", str(root), *argv]
    return subprocess.run(
        command,
        check=True,
        text=True,
        stdout=subprocess.PIPE if capture else None,
        stderr=subprocess.PIPE if capture else None,
    )


def alternatives(root: Path) -> list[tuple[int, str]]:
    try:
        output = run(root, "/usr/bin/update-alternatives", "--query", GROUP).stdout
    except subprocess.CalledProcessError:
        return []
    found: list[tuple[int, str]] = []
    pending: str | None = None
    for line in output.splitlines():
        if line.startswith("Alternative: "):
            pending = line.split(": ", 1)[1].strip()
        elif line.startswith("Priority: ") and pending:
            try:
                priority = int(line.split(": ", 1)[1].strip())
            except ValueError:
                priority = 0
            found.append((priority, pending))
            pending = None
    return found


def select_source(root: Path, custom_dir: Path) -> str:
    original_file = custom_dir / "original-resource.path"
    active = ""
    try:
        active = run(root, "/usr/bin/readlink", "-f", LINK).stdout.strip()
    except subprocess.CalledProcessError:
        pass

    if active == CUSTOM and original_file.is_file():
        saved = original_file.read_text(encoding="utf-8").strip()
        if saved and (root / saved.lstrip("/")).is_file():
            return saved

    candidates: list[tuple[int, str]] = []
    if active and active != CUSTOM:
        candidates.append((10_000, active))
    candidates.extend(alternatives(root))
    candidates.extend(
        (priority, path)
        for priority, path in (
            (20, "/usr/share/gnome-shell/theme/Yaru/gnome-shell-theme.gresource"),
            (10, "/usr/share/gnome-shell/gnome-shell-theme.gresource"),
        )
    )
    theme_root = root / "usr/share/gnome-shell"
    if theme_root.is_dir():
        for candidate in theme_root.rglob("gnome-shell-theme.gresource"):
            if candidate.is_file():
                relative = "/" + candidate.relative_to(root).as_posix()
                candidates.append((5, relative))
    for _priority, path in sorted(candidates, reverse=True):
        if path != CUSTOM and path.startswith("/usr/share/gnome-shell/"):
            if (root / path.lstrip("/")).is_file():
                return path
    raise RuntimeError("No readable vendor GDM greeter theme resource was found")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("root", nargs="?", default="/", help="target rootfs; use / for installed-system updates")
    args = parser.parse_args()
    root = Path(args.root).resolve(strict=True)
    wallpaper = root / WALLPAPER.lstrip("/")
    if not wallpaper.is_file() or not (wallpaper.stat().st_mode & stat.S_IROTH):
        raise SystemExit(f"Required world-readable Aurora wallpaper is missing: {wallpaper}")

    custom_dir = root / CUSTOM.lstrip("/").rsplit("/", 1)[0]
    custom_dir.mkdir(parents=True, exist_ok=True)
    source_rel = select_source(root, custom_dir)
    source = root / source_rel.lstrip("/")
    if not source.is_file() or source.resolve() == (root / CUSTOM.lstrip("/")).resolve():
        raise SystemExit("Refusing to use the Localzet resource as its own upstream source")

    listing = run(root, "/usr/bin/gresource", "list", source_rel).stdout.splitlines()
    resources = sorted(set(item.strip() for item in listing if item.strip()))
    if not resources or any(not item.startswith("/") or ".." in Path(item).parts for item in resources):
        raise SystemExit("The upstream GDM resource list is empty or contains an unsafe path")

    work = Path(tempfile.mkdtemp(prefix="localzet-gdm-theme-", dir=root / "tmp"))
    work_rel = "/" + work.relative_to(root).as_posix()
    data_dir = work / "data"
    data_dir.mkdir()
    xml_root = ET.Element("gresources")
    resource_group = ET.SubElement(xml_root, "gresource", {"prefix": "/"})
    css_patched: list[str] = []
    try:
        for index, resource in enumerate(resources):
            relative = f"data/{index:04d}"
            target = work / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            extracted = subprocess.run(
                ["chroot", str(root), "/usr/bin/gresource", "extract", source_rel, resource]
                if root != Path("/")
                else ["/usr/bin/gresource", "extract", source_rel, resource],
                check=True,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
            ).stdout
            target.write_bytes(extracted)
            if resource.rsplit("/", 1)[-1] in {"gdm.css", "gdm3.css"} or resource.endswith(".css"):
                try:
                    css = target.read_text(encoding="utf-8")
                except UnicodeDecodeError:
                    css = ""
                if "#lockDialogGroup" in css:
                    target.write_text(css.rstrip() + "\n\n" + CSS.lstrip(), encoding="utf-8")
                    css_patched.append(resource)
            ET.SubElement(resource_group, "file", {"alias": resource.lstrip("/")}).text = relative

        if not css_patched:
            raise RuntimeError("No active GDM greeter stylesheet contains #lockDialogGroup; refusing a no-op theme")

        ET.indent(xml_root, space="  ")
        manifest = work / "gnome-shell-theme.gresource.xml"
        manifest.write_bytes(ET.tostring(xml_root, encoding="utf-8", xml_declaration=True) + b"\n")
        custom_path = root / CUSTOM.lstrip("/")
        custom_path.parent.mkdir(parents=True, exist_ok=True)
        run(
            root,
            "/usr/bin/glib-compile-resources",
            f"--sourcedir={work_rel}",
            f"--target={CUSTOM}",
            f"{work_rel}/gnome-shell-theme.gresource.xml",
            capture=False,
        )

        compiled = run(root, "/usr/bin/gresource", "list", CUSTOM).stdout.splitlines()
        if sorted(compiled) != resources:
            raise RuntimeError("Compiled GDM resource does not preserve the complete upstream resource inventory")
        for resource in css_patched:
            extracted = subprocess.run(
                ["chroot", str(root), "/usr/bin/gresource", "extract", CUSTOM, resource]
                if root != Path("/")
                else ["/usr/bin/gresource", "extract", CUSTOM, resource],
                check=True,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
            ).stdout.decode("utf-8")
            if MARKER not in extracted or WALLPAPER not in extracted or "background-size: cover" not in extracted:
                raise RuntimeError(f"Compiled GDM greeter stylesheet is missing the Aurora wallpaper override: {resource}")

        original_file = custom_dir / "original-resource.path"
        if not original_file.exists():
            original_file.write_text(source_rel + "\n", encoding="utf-8")
        source_sha = hashlib.sha256(source.read_bytes()).hexdigest()
        custom_sha = hashlib.sha256(custom_path.read_bytes()).hexdigest()
        (custom_dir / "source-resource.sha256").write_text(source_sha + "\n", encoding="ascii")
        (custom_dir / "custom-resource.sha256").write_text(custom_sha + "\n", encoding="ascii")

        owner_lines = run(root, "/usr/bin/dpkg-query", "-S", "--", source_rel).stdout.splitlines()
        owner_line = next((line for line in owner_lines if ": " in line), "")
        if not owner_line:
            raise RuntimeError(f"No dpkg owner found for upstream GDM resource: {source_rel}")
        owner_field = owner_line.split(": ", 1)[0]
        owner = owner_field.split(", ", 1)[0]
        package_name = owner.split(":", 1)[0]
        version = run(root, "/usr/bin/dpkg-query", "-W", f"-f=\u0024{{Version}}", owner).stdout.strip()
        copyright_path = f"/usr/share/doc/{package_name}/copyright"
        if not (root / copyright_path.lstrip("/")).is_file():
            raise RuntimeError(f"Upstream GDM theme copyright file is missing: {copyright_path}")
        notice = (
            "Localzet Aurora GDM theme derivative\n"
            f"Upstream package: {owner}\n"
            f"Upstream version: {version}\n"
            f"Source resource: {source_rel}\n"
            f"Upstream copyright: {copyright_path}\n"
            f"Source SHA-256: {source_sha}\n"
            f"Generated resource SHA-256: {custom_sha}\n"
            "Localzet modifies only the GDM greeter's #lockDialogGroup background to use the\n"
            "bundled Aurora wallpaper. All other upstream resource entries are\n"
            "preserved. The package-owned source resource is not overwritten.\n"
        )
        (custom_dir / "NOTICE").write_text(notice, encoding="utf-8")
        run(
            root,
            "/usr/bin/update-alternatives",
            "--install",
            LINK,
            GROUP,
            CUSTOM,
            "50",
            capture=False,
        )
        run(root, "/usr/bin/update-alternatives", "--set", GROUP, CUSTOM, capture=False)
        active_after = run(root, "/usr/bin/readlink", "-f", LINK).stdout.strip()
        if active_after != CUSTOM:
            raise RuntimeError(f"GDM alternative did not select the Localzet resource: {active_after!r}")
        print(
            "PASS: GDM resource has a Localzet-owned greeter background override; "
            f"upstream={source_rel}, patched={','.join(css_patched)}"
        )
    finally:
        shutil.rmtree(work, ignore_errors=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

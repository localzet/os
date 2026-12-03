#!/usr/bin/env python3
"""Check GTK's actual resolution of installed Localzet and upstream icons."""
from configparser import ConfigParser
import argparse
from pathlib import Path

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Gdk", "4.0")
from gi.repository import Gio, Gdk, Gtk


THEME_ROOT = Path("/usr/share/icons/Localzet")
LOCAL_BRAND_ICONS = {"localzet-brand", "localzet-symbol"}
APPLICATIONS = (
    Path("/usr/share/applications/org.gnome.Nautilus.desktop"),
    Path("/usr/share/applications/org.gnome.Epiphany.desktop"),
    Path("/usr/share/applications/org.gnome.Ptyxis.desktop"),
    Path("/usr/share/applications/org.gnome.Calculator.desktop"),
    Path("/usr/share/applications/org.gnome.TextEditor.desktop"),
    Path("/usr/share/applications/com.localzet.Settings.desktop"),
    Path("/usr/share/applications/com.localzet.Connect.desktop"),
    Path("/usr/share/applications/com.localzet.WindowsRuntime.desktop"),
)
UPSTREAM_PLACES = (
    "folder",
    "folder-documents",
    "folder-download",
    "folder-music",
    "folder-pictures",
    "folder-templates",
    "folder-videos",
    "user-home",
)
UPSTREAM_ROLE_ICONS = {
    "categories": ("applications-system", "applications-games"),
    "symbolic": (
        "preferences-system-symbolic",
        "view-app-grid-symbolic",
        "system-search-symbolic",
        "go-home-symbolic",
    ),
    "status": (
        "battery-symbolic",
        "network-wireless-symbolic",
        "audio-volume-high-symbolic",
    ),
    "media": ("audio-x-generic-symbolic",),
    "mimetypes": (
        "application-pdf",
        "application-x-msi",
        "application-x-ms-dos-executable",
        "x-office-document",
    ),
}
ICON_THEME_VARIANTS = {
    "Localzet": Path("/usr/share/icons/Yaru-blue"),
    "Localzet-Purple": Path("/usr/share/icons/Yaru-purple"),
    "Localzet-Black": Path("/usr/share/icons/Yaru-purple-dark"),
}
UPSTREAM_THEME_ROOTS = (
    Path("/usr/share/icons/Yaru-blue"),
    Path("/usr/share/icons/Yaru-purple"),
    Path("/usr/share/icons/Yaru-purple-dark"),
    Path("/usr/share/icons/Yaru-dark"),
    Path("/usr/share/icons/Yaru"),
    Path("/usr/share/icons/Adwaita"),
    Path("/usr/share/icons/hicolor"),
)


def emit(line: str) -> None:
    print(line, flush=True)


def lookup(theme, name: str) -> Path | None:
    paintable = theme.lookup_icon(
        name,
        None,
        32,
        1,
        Gtk.TextDirection.LTR,
        Gtk.IconLookupFlags.NONE,
    )
    if paintable is None:
        return None
    icon_file = paintable.get_file()
    return Path(icon_file.get_path()) if icon_file and icon_file.get_path() else None


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--page", type=int, default=1)
    parser.add_argument(
        "--staged-theme-root",
        type=Path,
        help="resolve a checkout theme without installing it or changing GSettings",
    )
    args = parser.parse_args()
    theme_root = (args.staged_theme_root.resolve()
                  if args.staged_theme_root else THEME_ROOT)
    if not theme_root.is_dir():
        parser.error(f"icon theme directory does not exist: {theme_root}")
    Gtk.init()
    display = Gdk.Display.get_default()
    if display is None:
        emit("LOCALZET_ICON_RESULT FAIL no-gtk-display")
        return 1

    if args.staged_theme_root:
        theme = Gtk.IconTheme.new()
        theme.set_search_path([str(theme_root.parent), "/usr/share/icons"])
        configured_theme = theme_root.name
        theme.set_theme_name(configured_theme)
        applications = tuple(path for path in APPLICATIONS if path.is_file())
        emit("Resolution mode: staged checkout; GNOME settings unchanged")
    else:
        theme = Gtk.IconTheme.get_for_display(display)
        configured_theme = Gio.Settings.new("org.gnome.desktop.interface").get_string(
            "icon-theme"
        )
        theme_root = Path("/usr/share/icons") / configured_theme
        applications = APPLICATIONS
    expected_upstream = ICON_THEME_VARIANTS.get(configured_theme)
    if expected_upstream is None or not theme_root.is_dir():
        emit(f"LOCALZET_ICON_RESULT FAIL unsupported-theme={configured_theme}")
        return 1
    icon_paths = sorted(theme_root.rglob("*.svg"))
    local_names = {path.stem for path in icon_paths}
    missing_local: list[str] = []
    resolutions: list[tuple[str, Path | None]] = []
    missing_local.extend(sorted(LOCAL_BRAND_ICONS - local_names))

    for path in icon_paths:
        icon_name = path.stem
        resolved = lookup(theme, icon_name)
        local = resolved is not None and resolved.is_relative_to(theme_root)
        resolutions.append((icon_name, resolved))
        if not local:
            missing_local.append(icon_name)

    upstream_errors: list[str] = []
    upstream_count = 0
    for icon_name in UPSTREAM_PLACES:
        resolved = lookup(theme, icon_name)
        from_expected_upstream = resolved is not None and resolved.is_relative_to(
            expected_upstream
        )
        emit(f"Upstream folder icon {icon_name}: {resolved or 'UNRESOLVED'}")
        if not from_expected_upstream:
            upstream_errors.append(
                f"folder icon did not resolve from {expected_upstream}: {icon_name}"
            )
        else:
            upstream_count += 1

    for context, icon_names in UPSTREAM_ROLE_ICONS.items():
        for icon_name in icon_names:
            resolved = lookup(theme, icon_name)
            from_upstream = resolved is not None and any(
                resolved.is_relative_to(root) for root in UPSTREAM_THEME_ROOTS
            )
            emit(f"Upstream {context} icon {icon_name}: {resolved or 'UNRESOLVED'}")
            if not from_upstream:
                upstream_errors.append(
                    f"{context} icon did not resolve from an upstream theme: {icon_name}"
                )
            else:
                upstream_count += 1

    for desktop_path in applications:
        if not desktop_path.is_file():
            upstream_errors.append(f"missing desktop entry {desktop_path.name}")
            continue
        entry = ConfigParser(interpolation=None)
        entry.read(desktop_path, encoding="utf-8")
        icon_name = entry["Desktop Entry"].get("Icon", "")
        resolved = lookup(theme, icon_name) if icon_name else None
        is_local = resolved is not None and resolved.is_relative_to(theme_root)
        emit(f"Upstream {desktop_path.name} ({icon_name}): {resolved or 'UNRESOLVED'}")
        if resolved is None or is_local:
            upstream_errors.append(f"upstream icon did not resolve: {desktop_path.name}")
        else:
            upstream_count += 1

    page_size = 30
    page_count = max(1, (len(resolutions) + page_size - 1) // page_size)
    if not 1 <= args.page <= page_count:
        parser.error(f"--page must be between 1 and {page_count}")
    start = (args.page - 1) * page_size
    visible = resolutions[start:start + page_size]
    emit(f"GTK icon theme: {configured_theme}")
    emit(f"Localzet icon resolution page {args.page}/{page_count}")
    for icon_name, resolved in visible:
        emit(f"{icon_name}: {resolved or 'UNRESOLVED'}")
    for desktop_path in applications:
        if not desktop_path.is_file():
            continue
        entry = ConfigParser(interpolation=None)
        entry.read(desktop_path, encoding="utf-8")
        icon_name = entry["Desktop Entry"].get("Icon", "")
        resolved = lookup(theme, icon_name) if icon_name else None
        emit(f"Upstream {desktop_path.stem}: {icon_name} -> {resolved or 'UNRESOLVED'}")

    status = "PASS" if not missing_local and not upstream_errors else "FAIL"
    expected_role_icons = sum(map(len, UPSTREAM_ROLE_ICONS.values()))
    expected_upstream = len(UPSTREAM_PLACES) + expected_role_icons + len(applications)
    emit(
        f"LOCALZET_ICON_RESULT {status} local={len(icon_paths) - len(missing_local)}/{len(icon_paths)} "
        f"upstream={upstream_count}/{expected_upstream} theme={configured_theme}"
    )
    for error in missing_local + upstream_errors:
        emit(f"LOCALZET_ICON_ERROR {error}")
    return 0 if status == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())

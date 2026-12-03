# Localzet OS visual release gate

**The published installer ISO must not look like a stock GNOME session with a new wallpaper.** This is a product requirement, not a promise that this PR already implements it.

## Consistency targets

- Brand system: Localzet Aurora Dark tokens, deliberate light-mode alternative, unified typography and icon system.
- Shell: top bar, launcher with application search, dock, workspace overview, quick settings, grouped notifications, lock screen.
- Native experiences: Nautilus integration, terminal profile, settings, software center, resource monitor, installer, welcome screen.
- Full functionality and keyboard/mouse support; not static mockups, not a fake desktop rendered over GNOME.
- Animations must degrade gracefully under software rendering and reduced motion settings.
- GNOME extension code should use supported shell APIs as far as possible, avoid patching private internals, and include clear disable/uninstall recovery.

## Visual quality test matrix

1. GNOME Shell 50 on Wayland in Ubuntu 26.04; 1920×1080 and 2560×1440.
2. Full screen capture of desktop, open launcher, search results, Nautilus, terminal, settings, quick settings, lock screen and installer.
3. Cyrillic and English input, high DPI (125%, 150%, 200%), multi-monitor, light and dark backgrounds.
4. No clipped labels, missing icons, broken hit targets, unreadable text, inaccessible actions or mismatched spacing.
5. Keyboard-only launch/search/navigation; mouse click and touchpad scrolling; screen-reader basics where supported.
6. Nightly QEMU boot test with real screenshot **from the freshly built ISO**, not a mockup; test on physical hardware before release.
7. No wallpaper-only alpha release. Installer must pass all data-safety checks from \`INSTALLER-SSD-SAFETY.md\`.

## Milestones

| Milestone | Gate |
| --- | --- |
| Design language | Tokens, icon set, reusable GTK4/libadwaita components |
| Shell launcher | Search, launch, keyboard focus, application categories, polished panel |
| Desktop | Configurable dock, workspace overview, hotkeys and notifications |
| Core apps | File manager integration, terminal, settings, monitor |
| Install | Calamares integration, bootloader confined to selected SSD, standalone boot |
| Release | Signed artifacts, checksum, BIOS/UEFI/Secure Boot handling and real hardware QA |

## Current native visual increment

Localzet Settings has an Appearance page for Aurora Blue, Purple and Black,
with a user-scoped restore snapshot. The package generates one Localzet icon
theme family from the approved brand marks and installed upstream artwork:
Blue inherits Yaru-blue, Purple inherits Yaru-purple, and Black inherits
Yaru-purple-dark. The Shell extension reads the same appearance setting for its
dock and launcher. App indicators and larger Dock glyphs are included.

The current evidence includes prior 32-frame QMP captures at 1536×1024,
1920×1080 and 2560×1440, plus a 32-frame test-only ISO run at 1920×1080. The
latest run rechecked matte Settings surfaces across Blue, Purple and Black and
restore. The approved originals are available locally in the user's Downloads
folder and were copied unmodified to `.les/aurora-media-20261202/references/`;
a preliminary comparison against historical frames is in
`approved-vs-historical-v22.png`. Those frames are tied to an older ISO without
a source commit ID, so they do not prove the current diff. Owner acceptance remains open. These runs used 100% scale and do not cover
the full matrix above: fractional/high-DPI scaling, multiple monitors,
accessibility, network hardware and physical devices still require separate
evidence. See [`DESIGN_ACCEPTANCE.ru.md`](DESIGN_ACCEPTANCE.ru.md).

The Dock and launcher use GNOME Shell's background blur effect with restrained
opacity, borders and shadows from the approved glass tokens. If the effect is
unavailable, they fall back to high-opacity surfaces without blur. Historical
QEMU frames show the older implementation in a Live session; they do not prove
the current checkout. Fresh target-runtime frames remain required, including
verification that the backdrop is blurred rather than merely visible through
the surface.

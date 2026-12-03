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

The latest fully verified runtime is source commit `351beb8465b5c6ce55decca2cc9b131d4bd2d2c8`,
GitHub Actions run `47081065281`. Its live ISO passed image build, BIOS smoke,
real GNOME 50 Wayland QMP capture, and UEFI smoke. The screenshot artifact has
44 manifest-hashed 1536×1024 frames across Aurora Blue, Purple and Black,
including Desktop/Dock, Nautilus, Launcher, Quick Settings, Appearance,
Settings, notifications and terminal. The test guest applied each theme via
the Settings accessible action and restored the seeded settings; all three
icon themes resolved their expected Yaru folder artwork. Details and images:
[`ci-351beb8`](../.les/aurora-media-20261202/current-visual/ci-351beb8/).

Visual comparison with the approved originals confirms the shared mountain,
dark-glass, centered-Dock and palette language. The originals are ecosystem
concept boards, not pixel layouts for native GNOME. The target run uses 100%
scale; high-DPI, multi-monitor, accessibility, network hardware and physical
devices remain unverified. Appearance currently shows the Restore heading at
the lower edge of the first screen; source has since compacted redundant layout
copy and previews so the restore action can fit. That change awaits a new remote
frame. Owner acceptance remains open. See
[`DESIGN_ACCEPTANCE.ru.md`](DESIGN_ACCEPTANCE.ru.md).

The Dock and launcher use GNOME Shell's background blur effect with restrained
opacity, borders and shadows from the approved glass tokens. If the effect is
unavailable, they fall back to high-opacity surfaces without blur. In the
`351beb8` run, Nautilus's measured 14px backdrop blur reduced wallpaper detail
by 67.3–72.1% while retaining 0.601 backdrop transmission; the actual sampled
surface matched the expected composite within 0–2 RGB levels. GTK Settings
uses the measured matte surfaces; visual approval remains with the owner.

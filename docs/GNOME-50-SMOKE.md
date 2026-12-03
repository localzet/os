# GNOME 50 live-session visual review

The visual gate boots a freshly assembled Ubuntu 26.04 Live ISO into a regular
GNOME 50 Wayland session in QEMU. `scripts/qemu-live-visual.py` controls the
isolated guest through its test-only virtio-serial helper and saves the real
virtual display framebuffer through QMP. It does not use GNOME Shell's
screenshot D-Bus API. Each manifest record contains the scene, theme, window
readiness, resolution and image SHA-256.

The recorded local evidence includes three earlier Live ISO QMP sessions:

- `dist/gnome-visual-6ba-local-session12/`: 32 frames at 1536×1024.
- `dist/gnome-visual-6ba-local-session13-1920x1080/`: 32 frames at 1920×1080.
- `dist/gnome-visual-6ba-local-session14-2560x1440/`: 32 frames at 2560×1440.
- Each run discovered the active graphical VT from guest state; all screenshots
  came from the Live ISO's GNOME 50 Wayland session through QMP.
- Blue, Purple and Black were applied through Localzet Settings; the test then
  restored a deliberately distinct user-scoped GNOME source state.
- The first-login Blue desktop and Nautilus were captured before changing the
  theme. The remaining matrix includes desktop, Nautilus, Launcher, Quick
  Settings, Appearance, Settings, Ptyxis and a notification for each theme.
- The Shell log report has zero JS errors. The installed `Localzet` icon theme
  resolves its two bundled Localzet marks; five checked upstream application
  icons resolve to their installed Yaru PNGs.

A later disposable test-only ISO run on 2026-12-02 captured 32 scenes at
1920×1080. It verified nearly opaque matte surfaces in Appearance for Blue,
Purple and Black, applied each theme through the UI, and restored a distinct
user-scoped GNOME state. The final manifest also records each captured Settings
surface color check. Its local artifacts are under
`/home/zorin/.localzet-scale-rebuild-20261202-2/aurora-matte-1/visual-v4-regression-1920x1080/`;
this is not the verified distribution ISO in `dist/`.

All three runs used the default 100% GNOME scale. High-DPI/fractional scaling,
multi-monitor behavior and accessibility are separate open checks.

To repeat the two additional framebuffer geometries:

```sh
python3 scripts/qemu-live-visual.py dist/localzet-live-verified.iso \
  --out dist/gnome-visual-review-1920x1080 --resolution 1920x1080
python3 scripts/qemu-live-visual.py dist/localzet-live-verified.iso \
  --out dist/gnome-visual-review-2560x1440 --resolution 2560x1440
```

Automatic acceleration requires accessible `/dev/kvm`. The harness refuses
to start CPU-heavy TCG implicitly; use `--accel tcg` only when the host can
handle software emulation. CI selects and passes its acceleration mode.

## Review the artifact

1. Read `manifest.json` and confirm `guest_image`, `capture_method`, resolution,
   active graphical VT, scene readiness and SHA-256 values.
2. Inspect `blue-desktop.png`, `purple-desktop.png` and `black-desktop.png`.
   Confirm the mountain wallpaper, complete Dock, compact top panel and the
   intended theme palette.
3. Inspect the corresponding `*-nautilus.png`, `*-launcher.png`,
   `*-quick-settings.png`, `*-appearance.png`, `*-settings.png`,
   `*-terminal.png` and `*-notifications.png` frames. Confirm that windows and
   popovers are visible and that Appearance marks the active choice.
4. Compare the scenes with the approved concept boards. For this worktree the
   originals were found in the user's Downloads folder and copied unmodified to
   `.les/aurora-media-20261202/references/`; their SHA-256 values and dimensions
   are recorded in `reference-comparison-manifest.json`. The contact sheet
   `approved-vs-historical-v22.png` compares those boards with a historical ISO
   capture. Concept boards are presentation layouts, not pixel-aligned native
   GNOME screenshots, and that historical ISO has no source commit ID, so the
   sheet is not current-diff acceptance. Record concrete mismatches in surface
   treatment, spacing, wallpaper crop, radius, icon size or icon geometry;
   hashes and changed-pixel percentages are not visual quality scores.
5. Inspect `restored-appearance.png` and `restored-desktop.png`; compare their
   GSettings values with `restored_state` in the manifest.
6. Review `icon-resolution.json` for first-login Blue, plus
   `icon-resolution-blue.json`, `icon-resolution-purple.json`, and
   `icon-resolution-black.json` for per-palette folder and upstream app icon
   resolution. Review `shell-log-report.json` for Shell errors.

The latest locally reviewed set is not owner acceptance. Keep the PR visual
gate open until the owner records a decision. The disposable VM has no network
interface, so network tiles, Wi-Fi behavior and connected hardware are outside
this evidence. Display scaling, accessibility, multiple displays, Secure Boot,
and physical installation also require separate checks.

Earlier DevKit/Xvfb captures are rejected as visual evidence. A successful QMP
run establishes that real frames were obtained; it does not by itself establish
design quality or release readiness. Never weaken GNOME screenshot or D-Bus
protections to obtain a frame.

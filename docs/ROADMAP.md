# Roadmap

## P0 — foundation (verified)
- [x] Ubuntu 26.04 LTS, GNOME 50 and project boundaries.
- [x] Aurora shell extension, persistent dock, launcher, wallpaper and tokens.
- [x] Read-only module catalogue/resolver and source checks.
- [x] Extension ZIP packaging and GTK Settings smoke.
- [ ] Capture the current-checkout first-login desktop and Blue/Purple/Black/restore scene matrix from a GNOME 50 Wayland Live session; compare against the approved concept boards. The audited v22 frames are historical and have no source-commit provenance.
- [ ] Owner visual acceptance of those scenes against the three approved Aurora concept boards.
- [x] Rootless desktop DEB packaging.

## P1 — first installable release (current)
- [x] Rootfs, Casper Live image and GRUB BIOS/UEFI assembly implementation.
- [ ] Rebuild the current checkout and verify its ISO SHA-256 plus GNOME Wayland live boot under BIOS and UEFI; earlier v22 smoke does not cover this worktree.
- [x] Read-only SSD inventory, stable identity and layout revalidation.
- [ ] Current-checkout BIOS and UEFI install smoke, unchanged second disk, and standalone boot. The latest disposable install run stopped during BIOS testing; UEFI install smoke remains unrun.
- [ ] Interactive candidate with exact-image install and authenticated desktop test.
- [ ] Real dedicated-SSD hardware validation, failure recovery and update testing.
- [ ] License/source inventory, signed artifacts and release documentation.
- [ ] Secure Boot, encryption and wider installation options.

## P2 — coherent desktop
- [x] Initial shell, dock, launcher and native settings.
- [ ] Complete Aurora styling, accessibility, reduced motion, notification UI.
- [ ] Unified app/module manager and safe package transactions.
- [ ] Update/recovery integration and consistent boot/greeter branding.
- [x] Read-only hardware summary reports CPU, detected GPU/kernel driver,
  battery, sound cards and camera devices; when NVIDIA is detected it checks
  NVML asynchronously with a two-second timeout. Driver support and GPU
  performance still require separate hardware validation.

## P3 — system integrations
- [x] 64-bit Wine fixture executes successfully; per-app profiles.
- [x] Localzet Connect entry points and pinned NectarLink DEB verification.
- [ ] Actual Android pairing and upstream package redistribution review.
- [ ] Windows GUI manager, 32-bit and Proton/Steam GPU testing.
- [ ] Containers, networking, NetBird, UserNet and gaming profiles.
- [x] Per-game launcher holds a device-supported power profile only for the
  process lifetime; GameMode remains opt-in and gaming module installation is
  still unverified.
- [ ] Verify a selected power-profile change against the actual daemon on
  supported hardware; unit tests cover advertised-mode validation and the D-Bus
  request, while the host smoke remains read-only.
- [ ] Russian and English product documentation, localization QA.

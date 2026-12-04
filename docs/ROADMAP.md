# Roadmap

## P0 — foundation (verified)
- [x] Ubuntu 26.04 LTS, GNOME 50 and project boundaries.
- [x] Aurora shell extension, persistent dock, launcher, wallpaper and tokens.
- [x] Read-only module catalogue/resolver and source checks.
- [x] Extension ZIP packaging and GTK Settings smoke.
- [x] Capture the current `9eeb57b` first-login desktop and Blue/Purple/Black/restore scene matrix from a GNOME 50 Wayland Live session; compare against the approved concept boards. GitHub Actions run `47167886519` produced 44 hash-verified QMP frames at 1536×1024, with state and restore readback.
- [ ] Owner visual acceptance of those scenes against the three approved Aurora concept boards.
- [x] Rootless desktop DEB packaging.

## P1 — first installable release (current)
- [x] Rootfs, Casper Live image and GRUB BIOS/UEFI assembly implementation.
- [x] Rebuild the `9eeb57b` checkout, verify the ISO checksum, and boot its GNOME Wayland Live session under BIOS and UEFI. GitHub Actions run `47167886519` passed.
- [x] Read-only SSD inventory, stable identity and layout revalidation.
- [x] Current-checkout BIOS and UEFI install smoke, unchanged second disk, and standalone boot. Run `47167886970` passed install/reboot for both firmware modes from dedicated virtual SSDs; the non-target sentinel hash remained unchanged.
- [ ] Interactive candidate with exact-image install and authenticated desktop test.
- [ ] Integrate Ubuntu Desktop Bootstrap/Subiquity with stable target identity
  checked before any partition or bootloader write; current staging files do
  not provide this.
- [ ] Physical dedicated-SSD validation, installer failure recovery and installed-system update testing.
- [ ] License/source inventory, signed artifacts and release documentation.
- [x] Local signed APT repository builder with local APT, tamper-rejection and
  previous-publication tests; deployment, key provisioning and installed-OS
  update remain open ([APT repository status](APT-REPOSITORY.md)).
- [ ] Secure Boot, encryption and wider installation options.

## P2 — coherent desktop
- [x] Initial shell, dock, launcher and native settings.
- [x] Aurora Blue/Purple/Black desktop scene matrix, Appearance Apply/Restore and system notification capture verified in GNOME 50 runtime. Owner visual acceptance is still open.
- [ ] Accessibility, reduced motion and expanded notification scenarios.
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

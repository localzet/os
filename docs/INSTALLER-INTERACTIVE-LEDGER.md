# Interactive installer acceptance ledger

Release stays disabled (`config/installer/staging.toml`); no physical-disk claim.
Scope: Ubuntu Desktop Bootstrap/Subiquity, not Calamares or a new installer.

## Verified baseline

- main `fe384b9c9b6c74d621da373018b219e2c0753f40`: [installation smoke #532](https://github.com/localzet/os/actions/runs/47608838829) and [P0 #3797](https://github.com/localzet/os/actions/runs/47608838919) passed.
- CI logs independently show the verified installer initramfs contains Intel VMD, two unchanged control-disk SHA-256 checks and two LOCALZET_INSTALLED_READY markers.
- [Baseline evidence artifact](https://github.com/localzet/os/actions/runs/47608838829/artifacts/15971520078); this is automated NoCloud installation, not interactive acceptance.

## Acceptance work

- [x] Inspect main, open PRs, recent commits and existing workflows.
- [x] Configure separate CI-only normal Live discovery using the existing QMP/Wayland infrastructure; only scratch files, no NoCloud, no automatic final confirmation, no ISO/disk upload.
- [ ] Inspect real GNOME and installer screenshots from the new branch; a recognized screen is only a discovery signal, not visual acceptance.
- [ ] Review disk selection, persistent serial/model/size, full storage/bootloader plan, warning, final confirmation and cancellation.
- [ ] Confirm interactive install writes only the selected disposable disk and boots standalone in BIOS/UEFI.
- [ ] Exercise actual installer refusals for mounted/live/read-only/LUKS/RAID/LVM targets, ambiguous selection and pre-existing partitions. Existing Python preflight tests are advisory only, not backend enforcement.
- [ ] Rerun BIOS/UEFI automated smoke and inspect evidence at the PR head.
- [ ] Verify actual installer backend enforces persistent target identity and revalidation at the write boundary.
- [ ] Owner review and physical hardware qualification (not accessible through GitHub).

Discovery navigates only recognized non-destructive onboarding screens; it
stops on the first storage screen, an unknown/ambiguous state, or a failure.
Both writable scratch disks must retain their whole-file SHA-256 before any
confirmation. The control image has an existing GPT and ext4 filesystem.
A green discovery run cannot satisfy the remaining acceptance gates.

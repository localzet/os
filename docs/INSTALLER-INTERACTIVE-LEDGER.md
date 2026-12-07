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
captures storage mode and its visible data-loss warning, then attempts to reach the separate guided disk chooser. It stops before selecting any disk, on an unknown/ambiguous state, or a failure.
Both writable scratch disks must retain their whole-file SHA-256 before any
confirmation. The control image has an existing GPT and ext4 filesystem.
A green discovery run cannot satisfy the remaining acceptance gates.

## Upstream source review (not snap runtime evidence)

Reviewed Ubuntu Desktop Provision commit [a953ec166c7a0d6fa76ef69467510fe9bee84126](https://github.com/canonical/ubuntu-desktop-provision/commit/a953ec166c7a0d6fa76ef69467510fe9bee84126).

- [StorageModel](https://github.com/canonical/ubuntu-desktop-provision/blob/a953ec166c7a0d6fa76ef69467510fe9bee84126/apps/ubuntu_bootstrap/lib/pages/storage/storage_model.dart) chooses an initial storage mode and assigns a first guided target in save().
- [GuidedReformatModel](https://github.com/canonical/ubuntu-desktop-provision/blob/a953ec166c7a0d6fa76ef69467510fe9bee84126/apps/ubuntu_bootstrap/lib/pages/storage/guided_reformat/guided_reformat_model.dart) initializes selectedIndex to 0 and skips the chooser if there is one candidate.
- [GuidedReformatPage](https://github.com/canonical/ubuntu-desktop-provision/blob/a953ec166c7a0d6fa76ef69467510fe9bee84126/apps/ubuntu_bootstrap/lib/pages/storage/guided_reformat/guided_reformat_page.dart) formats a candidate as sysname, size, model and vendor, not WWN/serial.
- [ConfirmPage](https://github.com/canonical/ubuntu-desktop-provision/blob/a953ec166c7a0d6fa76ef69467510fe9bee84126/apps/ubuntu_bootstrap/lib/pages/confirm/confirm_page.dart) renders the installation disk as model/vendor/sysname and starts installation from the final Install button.

These are concrete incompatibilities with the Localzet no-default/persistent-identity contract in the reviewed upstream source. They must be confirmed against the actual asserted snap revision used in CI, not assumed from upstream main. A launcher preflight alone does not close the gap. Do not patch or bypass the signed snap ad hoc; a maintained, reproducible upstream/downstream integration and write-boundary enforcement need separate verification. The QMP discovery deliberately stops before choosing a disk; no final confirmation/cancellation acceptance is claimed.

Initial draft commit 42c0b269: [P0 source checks](https://github.com/localzet/os/actions/runs/47847935104) passed 430 tests. [Installation and discovery run](https://github.com/localzet/os/actions/runs/47847975471) was still in progress at review. This is historical evidence for that commit, not the current head.

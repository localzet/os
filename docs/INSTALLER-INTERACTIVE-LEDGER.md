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

## First actual VM evidence (run 47847975471, initial PR commit)

- [Installation job](https://github.com/localzet/os/actions/runs/47847975471/job/146728758846) passed UEFI and BIOS, both unchanged non-target hashes and both installed-ready markers. [Install artifact](https://github.com/localzet/os/actions/runs/47847975471/artifacts/16074603237).
- [Interactive artifact](https://github.com/localzet/os/actions/runs/47847975471/artifacts/16073816941): manually inspected `interactive-bios/99-failure.png` (1536x1024, SHA-256 `2918d20bbf4ca2c6f8bbcffea5e8e0bc15b55d230f1966999fce21a4b684546d`). It is the Ubuntu GNOME Initial Setup language page, **not** Desktop Bootstrap or the Localzet desktop. Serial confirms active `gnome-initial-setup` greeter on VT 1, no Localzet shell session and a readiness timeout. Both writable scratch images remained byte-identical.
- The UEFI discovery never spawned QEMU: KVM device ACL became unavailable after the BIOS run. Restore the narrow runner ACL before each invocation, with no silent TCG fallback.
- Build log shows extraction of only `minimal.squashfs` and `minimal.ru.squashfs`; the resolver inferred the Live leaf from the default install catalog. The exact upstream boot leaf was not captured in that run, so omission of a different live layer is a hypothesis, not a proven root cause. Resolve the real static leaf from the original verified GRUB and require all its layer prefixes. Archive upstream GRUB, source catalog, Casper file list and resolved chain. No ad hoc GDM autologin override or change to installed-account audit.
- Added timeout diagnostics for Casper account existence, restricted GDM login keys and actual installed snap revision. Build logs showed download of revision 433, but its runtime installation was not verified.
- Remove the existing experimental Live workflow's ISO artifact upload while this gate remains blocked. Only diagnostic artifacts are uploaded.

Source checks, corrected normal Live boot, backend observations and fresh install smoke on the new head are still required. The initial GNOME Initial Setup screenshot is retained as negative evidence, not marked as UI acceptance.

## Real backend guided eligibility probe

A CI-only one-way virtio evidence channel captures actual guest `lsblk`,
mounted optical source, installed Desktop Bootstrap revision and **GET** responses
from the actual Subiquity `/storage/v2` and `/storage/v2/guided` Unix socket.
The helper is not installed by the normal rootfs builder, runs only in an
instrumented Casper QEMU guest, has no writable API methods, and excludes
configured choices from evidence. Source references:
[client endpoints](https://github.com/canonical/ubuntu-desktop-provision/blob/a953ec166c7a0d6fa76ef69467510fe9bee84126/packages/subiquity_client/lib/src/client.dart),
[actual live socket](https://github.com/canonical/ubuntu-desktop-provision/blob/a953ec166c7a0d6fa76ef69467510fe9bee84126/packages/subiquity_client/lib/src/server/paths.dart).

The two original 40 GiB disks are supplemented with equally sized disposable
read-only and real LUKS-signature images. The RO fixture is attached with
QEMU readonly=on, not a synthetic property; LUKS is formatted only in a fresh
scratch file with an ephemeral random key. All four raw images must retain
their whole-file SHA-256. The probe verifies the fixture signatures in the
guest and requires a positive eligible blank target; it fails discovery if
the protected devices or mounted Live optical medium are offered for a guided
operation. Candidate exclusion does not establish refusal of manual partitioning
or final writes; RAID, LVM, separately mounted data disk and final write-boundary
tests still need actual VM coverage. No final confirmation is automated.

## Follow-up to strict GRUB resolver

[Experimental Live run 47853581154](https://github.com/localzet/os/actions/runs/47853581154)
failed closed in the new resolver: the verified upstream top-level GRUB did not
contain any Linux line matching the assumed static `boot=casper` format.
This is a new confirmed build blocker, not evidence that the actual boot leaf
has been identified. Do not silently restore the old default-catalog guess.
A short independent CI diagnostic now extracts **text only** from the verified
source ISO: actual GRUB and loopback config, full Casper file list and catalog,
initramfs listing and relevant Casper config/scripts. Resolve the real default
layer from that evidence, then repeat both firmware paths. No ISO is uploaded.

## Verified boot metadata and separated source candidate

[Read-only metadata run 47855074778](https://github.com/localzet/os/actions/runs/47855074778) succeeded.
[Text-only artifact](https://github.com/localzet/os/actions/runs/47855074778/artifacts/16075393642)
shows the default install catalog names `minimal.squashfs`, while the verified
upstream initramfs `conf/conf.d/default-layer.conf` names
`LAYERFS_PATH=minimal.standard.live.squashfs`. The real upstream GRUB
Linux lines boot `/casper/vmlinuz` without an explicit layerfs-path or
boot=casper. This establishes that the earlier build omitted required
upstream Live layers; it does not by itself establish the cause of the greeter.

Commit [52e84f8](https://github.com/localzet/os/commit/52e84f82e78c305f89ea40d291de6f091af044e9)
resolves the verified static initramfs default (rejecting ambiguity/dynamic
values), builds separate install and Live profiles, requires the Casper
user-setup helper on the Live root, and assigns independent squashfs files:
`localzet.squashfs` for Subiquity, `localzet-live.squashfs` for Casper.
The hyphen avoids Casper's dotted parent-layer interpretation. Test agents
must not enter the installed source. Both roots are patched independently
and the existing installed-account audit is not relaxed. ISO assembly and
the two firmware paths must still be verified in CI. The normal Live job
continues to stop before selecting any disk. No release authorization.

The candidate's [P0](https://github.com/localzet/os/actions/runs/47856151605)
and [installation/discovery](https://github.com/localzet/os/actions/runs/47856170123)
runs were queued or in progress at the time of this entry. The preceding
[436-test source run](https://github.com/localzet/os/actions/runs/47854423760)
is historical, not evidence that the new candidate boots.

## Seed conflict after corrected Live-layer discovery

[Installation smoke #539](https://github.com/localzet/os/actions/runs/47856373362) and [Live ISO #659](https://github.com/localzet/os/actions/runs/47856373413) reached extraction of all four resolved upstream Live layers and failed before VM launch: `Snap 'ubuntu-desktop-bootstrap' is already present in the seed manifest`. This is a genuine existing upstream seed, not a reason to suppress duplicate checks. The new candidate preserves the original Live seed byte-for-byte, rejects malformed or unsafe installer entries, and calls native `snap debug validate-seed` to validate the assertion chain, digests and dependencies. Installed source must lack the installer seed entry; the bootstrap cloud-init patch is now applied only to the Live root. No snap download or replacement during the image build. The native seed validator and actual boot still require fresh CI evidence.

## Evidence binding hardening

While the upstream seed candidate runs, tighten discovery: every backend disk path must bind uniquely to an observed disposable fixture or the mounted optical medium. Unknown paths/aliases and diskless guided candidates other than MANUAL fail closed rather than being interpreted as protected-device exclusion. A recognized but unchanged desktop frame no longer counts as a successful installer launch. These are observation/test guard changes, not backend enforcement or proof of refusal.

## Live initramfs profile correction

[Installation smoke #540](https://github.com/localzet/os/actions/runs/48019849630) interactive job and [Live run](https://github.com/localzet/os/actions/runs/48019849650) passed native seed validation (`ubuntu-desktop-bootstrap_665.snap`) and reached the Localzet customizer. Both failed before ISO assembly with `No initramfs found`: the Live-only layer does not carry the installed-system initramfs. The corrected candidate requires a verified upstream Casper initrd and checks Intel VMD for the Live profile, skips the installed initramfs generation only for that profile, and keeps mandatory installed initramfs generation/validation on the install profile. Assembly checks the Live module tree against the installed kernel release, checks the installed kernel against the verified source ISO, and verifies VMD in the original Casper initrd. No live boot or installer safety acceptance yet.

## Actual Live session recovered; visual dependency missing

[Installation smoke](https://github.com/localzet/os/actions/runs/48021734062) and [Live run](https://github.com/localzet/os/actions/runs/48021733958) assembled both profiles with verified upstream Snap revision 665 and Intel VMD. [Interactive artifact](https://github.com/localzet/os/actions/runs/48021734062/artifacts/16152167217) proves BIOS and UEFI active localzet Wayland sessions on VT2 and ready agent protocol. Both failed `desktop_ready: No module named 'pyatspi'` before navigation; both QMP frames are boot-console frames, not installer evidence. All four raw disk SHA-256 values matched before/after in each firmware. No confirmation sent; no completed backend snapshot. Serial confirms the upstream Subiquity server service started and snapd.seeded finished. The next candidate adds/import-checks python3-pyatspi only in the instrumented Live profile, selects the guest-reported graphical VT before capturing, waits for actual snap-list evidence, and handles an already recognized upstream autostart page without relaunching. No change to signed installer or write permission. Actual graphical discovery and storage safety remain blocked.

## Detached installed-boot regression after split roots

[Full install logs](https://github.com/localzet/os/actions/runs/48021734062/artifacts/16153924683) confirm BIOS and UEFI actual Subiquity DONE, successful late commands, matching full control-image hashes, standalone boot, target-root ext4/EFI checks, and read-only account audit (`problems: []`). Both installed test services exited status 1 shortly after CHECK graphical desktop readiness, without the READY/FAILED marker. The UEFI step's apparent success was continue-on-error, not a pass. QMP output is not valid graphical evidence. Serial getty started concurrently and the old diagnostics timer also ran in the installed guest; a console descriptor race is plausible, not proven. The next candidate uses a dedicated guest-to-host virtio-serial evidence channel for installed checks, reports an explicit failure immediately, keeps the ext4/EFI/account/GDM/gnome-shell checks, and confines the autoinstall diagnostics timer to the Live autoinstall profile. No graphical or physical-disk acceptance.

## #545: autoinstall passes again, first real GUI frames

[Install artifact](https://github.com/localzet/os/actions/runs/48030526353/artifacts/16157260920) independently confirms both BIOS and UEFI real install, detached boot READY and matching control hashes. [Interactive artifact](https://github.com/localzet/os/actions/runs/48030526353/artifacts/16155913709) contains actual GNOME overview (BIOS) and an automatically launched Ubuntu Desktop Bootstrap preparation window (UEFI), both 1536x1024. The first OCR timed out after 40s; a separate guest evidence record shows `snap list` tried reading `/root/.snap/auth.json`, denied by ProtectHome. Four hashes remain unchanged per firmware, no storage response or navigation/confirmation. Next candidate retains ProtectHome and uses allowlisted local snapd GET /v2/snaps/ubuntu-desktop-bootstrap (active numeric revision only); OCR single-threaded, bounded 90s, timeout captures retained but ineligible for navigation. Waits for real upstream autostart page, treats preparation and window titles as insufficient, and never starts a duplicate instance. No disk selection or write boundary acceptance.

## #559: storage defaults and backend candidates are unsafe

[Run #559](https://github.com/localzet/os/actions/runs/48888473450) on
`c541e67` passed actual Subiquity install and independent boot in BIOS and
UEFI, with unchanged control images. Interactive discovery failed and correctly
sent no final confirmation. The BIOS backend snapshot offered DIRECT/LVM/ZFS
guided actions for the existing ext4 control disk, the QEMU read-only disk, and
the LUKS disk. The UEFI QMP storage frame visibly selected “Install Ubuntu
alongside other partitions”; the old check merely looked for the separate
erase warning and pressed Next. The next frame reached account creation without
showing a disk identity. This is an actual write-safety blocker in the stock
Bootstrap/Subiquity path, not an OCR timeout.

The discovery helper now has a read-only AT-SPI storage inspection that records
exactly one selected mode. It never advances from the storage or filesystem-
encryption page, because the next action can implicitly bind an unidentified
disk. The host captures the real storage frame and records the selected mode;
the actual backend eligibility check remains fail-closed. Local targeted tests
and Python compilation pass. Runtime roles for the storage cards need fresh
remote BIOS/UEFI confirmation. Do not enable physical installation while the
signed installer offers protected disks or lacks a stable-identity/write-boundary
guard.

The product path remains Ubuntu Desktop Bootstrap/Subiquity; Calamares remains
an unintegrated experimental candidate. A near-term safe UI requires proving a
supported runtime handoff from the live session to an autoinstall configuration
bound to a unique persistent disk identity. The existing CI-only generator and
successful disposable install prove `match.serial` in that test path, not a
supported end-user runtime handoff. No signed Snap is patched or bypassed.

## Live GTK handoff candidate (runtime pending)

The Live profile now includes a Localzet GTK chooser plus a root helper. The
chooser selects a unique serial-bound disk, checks its current hardware/layout
fingerprints again, requires an explicit data-loss acknowledgement, and stages
the pinned Bootstrap 26.04.1/revision 665 live autoinstall review without
adding the `autoinstall` kernel argument or executing a disk writer. The exact
internal `/autoinstall.yaml` + `/meta/restart` route is not a public API and is
version-pinned; other revisions fail closed. Only the exact helper `prepare`
command receives passwordless privilege in the Live profile.

The isolated CI agent now launches the GTK application through the matching
session D-Bus activation ID (so its `NoNewPrivileges` test service does not
spawn the privileged UI process directly), uses AT-SPI for the fixed test
target and account fields, and stops at the active Bootstrap final review. The
host requires `NEEDS_CONFIRMATION`, exact target serial-to-storage mapping, an
active confirmation screenshot captured by QMP, and identical whole-file
hashes for every scratch disk. It never clicks the final Install action. This
candidate has passed 517 repository tests, four installer UI contract tests,
8 manifest validations, Python compilation, `visudo` syntax validation, and
shell syntax checks locally. The fresh BIOS/UEFI runtime run at this commit is
still pending; do not mark the interactive installer accepted or enable
physical installation before inspecting those results and the actual frames.

## #567: Live chooser activation blocked before disk selection

[Run #567](https://github.com/localzet/os/actions/runs/49035019480) on
`8a669b1` passed the separate BIOS and UEFI autoinstall and detached boot
checks; both full control-image hashes matched before and after. The
[interactive evidence](https://github.com/localzet/os/actions/runs/49035019480/artifacts/16645576609)
shows a crash reporter on UEFI and an authentication prompt for crash
diagnostics on BIOS. Neither reached the target selector. In each guest
all four whole-image hashes matched, no final confirmation was sent, and
the completed backend snapshot was missing.

Source review found that GTK activation referenced a nonexistent
`_update_action_state` callback. The candidate binds the existing
`_refresh_action_state`, retains each actual disk row rather than its
transient Python ID, and clears stale plan/consent on a changed or rejected
selection. Headless regression tests exercise these paths; they do not
substitute for real QMP evidence. Fresh interactive, partition-plan,
cancellation, backend and hardware acceptance remain outstanding.

## #568: chooser opens in both modes; GTK4 test state mismatch

[Run #568](https://github.com/localzet/os/actions/runs/49549860903)
([interactive evidence](https://github.com/localzet/os/actions/runs/49549860903/artifacts/16886813073))
shows real BIOS and UEFI QMP frames with the Localzet chooser open, the fixed
`LZ_UI_TARGET` row visible but not selected, and the acknowledgement
disabled. Both interactive runs stopped with `fixed disposable target row is
not enabled`. The tolerated BIOS step is not a pass. All four disposable
disk SHA-256 values match before/after in both cases; neither run sent final
confirmation. Both automatic installation and detached boot checks passed,
with unchanged non-target controls.

GTK 4.22 maps its disabled state to AT-SPI `SENSITIVE`, not `ENABLED`. The
isolated test now uses GTK's exact parent selection interface, checks the
selected serial and current acknowledgement, and captures the unselected
chooser and the serial-bound wipe warning by QMP. A bounded Tab sequence
stays within the verified active chooser; Space may reach only the focused
unchecked warning for `LZ_UI_TARGET`. Final review still requires that exact
checked warning and the fixed disposable account; the final Ubuntu Install
button is never activated. The new runtime result is pending. This change
does not extend the installer disk policy or verify the physical write boundary.

## #569: explicit serial selection and warning observed

[Run #569](https://github.com/localzet/os/actions/runs/49564747886)
([interactive evidence](https://github.com/localzet/os/actions/runs/49564747886/artifacts/16894182983))
captured the chooser with no target selected and a later frame showing only
`LZ_UI_TARGET` highlighted, its exact persistent serial, and the unchecked
Russian wipe warning. Both BIOS and UEFI stopped before keyboard input with
`expected one visible 'Open final review' control; found 0`. All four whole
disk SHA-256 values match before/after in both guests. No final confirmation
or post-handoff backend storage snapshot was observed.

GTK 4 computes the accessible name of the review button from its own label
and those of the account inputs from their mnemonic labels, ahead of the
test's English overrides. The isolated test now matches the exact localized
button and input names, still requiring a unique button, the checked warning
for the exact selected disposable disk and an active Localzet window. The
new runtime result is pending. These screenshots do not prove the planned
partition or bootloader writes, cancellation, or physical readiness.

The experimental Live handoff now refuses disks with a detected partition
table, filesystem/partition identifier, existing partitions or incomplete
signature facts. It rechecks the uniquely serial-bound blank layout both
before hashing the password and immediately before staging the root-only
configuration. This limits the development flow to unused disks; it is not
a protection against changes after staging or a physical write-boundary
validation. Mounted, read-only and encrypted devices remain blocked.

## #577: configure the genuine Bootstrap source before opening the chooser

[Run #577](https://github.com/localzet/os/actions/runs/49651339980) reached
`WAITING` and interactive mode in BIOS and UEFI, but all three storage
queries remained `PROBING`. No Localzet handoff or final confirmation ran;
all four disposable disk hashes matched in each VM. Both separate automated
installs booted without the ISO with unchanged control disks.

Bootstrap 665's [source model](https://github.com/canonical/ubuntu-desktop-provision/blob/fc9a9699bc775fc1d4fbabc74322e1d5fc3b1ff8/apps/ubuntu_bootstrap/lib/pages/source/source_model.dart)
saves the install source on the preceding software page. The pinned
[Subiquity probe](https://github.com/canonical/subiquity/blob/e3ba1544aea0f861ab28e3dd3952737bf0bd151c/subiquity/server/controllers/filesystem.py#L462-L508)
cannot complete guided readiness first. The CI path now follows only genuine
Bootstrap onboarding up to the *first view* of its storage page. It never
selects a native storage mode, advances from that page, or simulates source
configuration. The unchanged preflight also requires read-only evidence of
the exact `localzet-desktop` source before opening the separate Localzet
chooser.

This adds no new product automation: for the experimental live handoff, first
complete native Bootstrap onboarding through the software page, then open
the Localzet chooser at the unmodified storage screen. Do not select or advance
native storage. The new route still requires fresh BIOS and UEFI CI. It is
not an acceptance of the final review, write boundary, cancellation, or
physical-disk installation.

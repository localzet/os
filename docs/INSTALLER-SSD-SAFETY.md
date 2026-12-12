# Localzet OS — dedicated SSD installer safety contract

**Status: the development Live image now includes a Localzet disk chooser that stages a serial-bound Ubuntu review. Its real BIOS/UEFI runtime handoff is not yet verified. Release staging remains disabled; physical installation is not accepted.**

The final Localzet OS must install to an explicitly chosen **separate physical SSD** from a signed, verified USB installation medium. The current development Live image exposes an experimental installer entry; do not publish it as a release installer until this contract has passed QEMU acceptance in UEFI and BIOS modes, including target isolation, reboot and failure recovery.

## Intended installer

Use the maintained Ubuntu Desktop Bootstrap interface with its Subiquity backend from the verified Ubuntu 26.04 Desktop ISO. Customize its supported white-label settings and the installed Localzet rootfs; preserve the upstream Casper install-source metadata and installer components. The old \`ubuntu-desktop-installer\` repository is archived; active development is in Ubuntu Desktop Provision.

The Calamares patch under \`packaging/calamares/\` is an experimental source-build candidate only. It is not the product installer and must not be included in the Live ISO. Its identity checks run before separate KPMCore write jobs, so hotplug TOCTOU and complete EFI/BIOS write-path coverage remain unproven.

Ubuntu Desktop Bootstrap and Subiquity still need Localzet-specific target-identity review and disposable-VM acceptance. A familiar upstream UI does not itself prove the Localzet disk safety contract below. Do not publish a release image until the chosen target, full plan, cancellation behavior, untouched control disk, and standalone boot have been observed in the required VM matrix.

## Current Live handoff candidate

The GTK chooser is installed only in the Live rootfs. It displays the selected disk's model, size, serial and partitions, requires explicit destructive acknowledgement, and collects the account details. Its privileged helper re-reads the disk inventory, revalidates the reviewed hardware and layout fingerprints, requires one unique literal serial, and writes a root-only `/autoinstall.yaml` matching that serial. It then asks the pinned Ubuntu Desktop Bootstrap to reload and show its own final review. The kernel command line does not include `autoinstall`; the helper has no block-device writer and does not press the final Install control.

This handoff uses the Bootstrap 26.04.1 revision 665 live `/autoinstall.yaml` + `/meta/restart` integration, which is an internal upstream flow rather than a documented third-party API. The helper refuses other versions/revisions. CI must still prove the D-Bus-activated GTK app can stage the handoff in the real Wayland session, the active Subiquity plan resolves to the selected serial, the expected final review is visible in a real QMP framebuffer, and every scratch-disk hash remains unchanged. A source-level test or a green BIOS/UEFI unattended install is not this runtime evidence.

Source review: [Bootstrap live flow](https://github.com/canonical/ubuntu-desktop-provision/blob/fc9a9699bc775fc1d4fbabc74322e1d5fc3b1ff8/apps/ubuntu_bootstrap/lib/app.dart) and [AutoinstallService staging/restart](https://github.com/canonical/ubuntu-desktop-provision/blob/fc9a9699bc775fc1d4fbabc74322e1d5fc3b1ff8/apps/ubuntu_bootstrap/lib/services/autoinstall_service.dart).

The Live root grants passwordless elevation only to the exact helper `prepare` command, which stages the review; the test-control service remains unprivileged and test-only. No passwordless rule is added to the installed system.

## Required sequence before any physical release

1. Boot the signed installation ISO in UEFI or BIOS and make a **separate backup**.
2. Show all physical disks by persistent ID (WWN/serial), size, model, topology and current partitions; highlight every mounted and system disk.
3. Default to **no selection**. Do not auto-target an "empty" drive or infer the SSD from device order (\`/dev/sdX\`, \`/dev/nvmeXnY\` can change).
4. Require explicit selection of the dedicated SSD. Re-read its WWN/serial, partitions and mount state immediately before any write.
5. If multiple physical disks exist, display clearly which will be **untouched**. For an EFI install, never silently write the bootloader or ESP to another disk.
6. Show a complete dry-run partition/format/bootloader plan, with irreversible data-loss warning. Ask for a final deliberate confirmation that identifies the selected disk.
7. Only after independent preflight, full Subiquity storage-plan review and final confirmation may any write occur. CI autoinstall bypasses this interactive contract and is restricted to freshly generated QEMU files.
8. GPT + EFI System Partition + ext4 (or selected Btrfs) root. Secure Boot, encryption, dual-boot and reuse of existing ESPs need **separate** validated flows.
9. Installed user must have a real password, no Live autologin, no passwordless sudo and no serial debug service.
10. Verify the resulting SSD boots standalone, **with the other virtual disks absent**. Confirm GNOME login, networking, updates, reboot and logout.
11. Only then allow a manually downloaded release ISO and carefully reviewed USB writing instructions.

## Test matrix before release

| Scenario | Required outcome |
| --- | --- |
| One empty target SSD and a second OS disk | Only selected target changes |
| Multiple NVMe with misleading device ordering | Selection by persistent identity, not device path |
| Target contains existing filesystems | User sees explicit irreversible warning |
| Root or EFI partition mounted on candidate | Candidate blocked |
| USB/live installation medium appears as disk | Cannot be selected as target |
| Existing LUKS/RAID/LVM or unknown topology | Fail closed or require independent expert path |
| Power loss midway / bootloader install failure | Preserve other disks, show recovery guidance |
| Installed system with the Live medium removed | Boots independently |
| Installed system login | No automatic login, real authentication required |
| UEFI and BIOS | Both independently tested |
| Installer network offline | Clear error or supported offline installation |
| SSD size below minimum or read-only | Blocked |

## Disposable Subiquity smoke

The installation workflow builds a private Ubuntu 26.04-based test image and
injects a NoCloud seed only into a temporary copy. Its autoinstall config names
the `localzet-desktop` source and matches the target disk by the fixed QEMU
serial `LZ_INSTALL_TARGET`. A second disk has a distinct serial and a retained
before/after SHA-256. The installation pass gets isolated QEMU user-mode NAT
for the same archive access Subiquity uses during a normal online install; the
installed-system boot is repeated with networking disabled. The workflow tests
UEFI and BIOS, then boots the installed target with the ISO and control disk
detached. The standalone boot gives the target an explicit QEMU device
`bootindex`, which is honored by both SeaBIOS and OVMF; it does not combine
that mechanism with the legacy `-boot order=` option. On a boot-ready timeout,
QMP stores a framebuffer image with the serial diagnostics so a firmware screen
cannot be mistaken for an installed-system failure. The seed and test-only
installed readiness service are absent from ordinary Live builds and from
uploaded artifacts. This verifies the actual Subiquity storage/install path in
a disposable VM; it does not replace visual review of the normal interactive
installer or authorize erasing a physical disk.

Ubuntu 26.04 Desktop ships the renamed `ubuntu-desktop-bootstrap` snap, while
the cloud-init autoinstall guard in the base Live layer still recognizes only
`subiquity` and `ubuntu-desktop-installer`. ISO assembly makes a narrow,
fail-closed update to the Localzet source root before it is packed, so the
official Desktop Bootstrap snap can hand the NoCloud configuration to its
Subiquity backend when that root is also Casper's Live layer. If the Ubuntu ISO
uses a separate Live leaf, assembly applies the same narrow update to that
unpacked leaf as well. This does not bypass cloud-init's snap-seeding wait or
the installer's own autoinstall validation. The allow-list change is present
in the installed Localzet cloud-init package too; it only adds the official
Desktop Bootstrap snap name.

## Read-only preflight

The inspector runs \`lsblk --json --bytes\` without root or writes. It does **not** select, partition, format or mount any device. A \`manual_review_only\` result is **not** permission to erase the disk:

\`\`\`bash
PYTHONPATH=src python3 -m localzet.installer.preflight
\`\`\`

Its output is diagnostic only. Final disk safeguards must live in the actual installer, not merely in a launcher or script invoked once before Subiquity starts.

## Modules

Docker, Gaming, NetBird, UserNet and other optional components are not pulled into the minimal installation. Package selection and system integration will be developed and validated separately, with a user-visible list of changed services, permissions and packages.

**Release gate:** No installable ISO until the installer is end-to-end tested against disposable QEMU target disks with cryptographically checked backup images, and manual review of actual partition layout and boot location.

## Interactive discovery and acceptance

See [the tracked acceptance ledger](INSTALLER-INTERACTIVE-LEDGER.md). The CI-only Live test uses a fixed disposable target, the real GTK/AT-SPI path and QMP framebuffer captures. It stops at the actual final review and compares all scratch-disk hashes. This proves neither the Subiquity write boundary nor a physical-device installation. No release or physical-installation claim is permitted until the remaining gates are independently verified.

# Localzet OS — dedicated SSD installer safety contract

**Status: Ubuntu Desktop Bootstrap/Subiquity is retained in the experimental layered ISO. Automated disposable BIOS/UEFI installation passed at fe384b9 (run #532); release acceptance remains blocked on the actual interactive disk-confirmation flow and independent backend safety enforcement.**

The final Localzet OS must install to an explicitly chosen **separate physical SSD** from a signed, verified USB installation medium. Do not expose an "Install" button in the Live ISO until this contract has been tested in QEMU with multiple virtual disks, UEFI and BIOS modes, reboot, updates and failure recovery.

## Intended installer

Use the maintained Ubuntu Desktop Bootstrap interface with its Subiquity backend from the verified Ubuntu 26.04 Desktop ISO. Customize its supported white-label settings and the installed Localzet rootfs; preserve the upstream Casper install-source metadata and installer components. The old \`ubuntu-desktop-installer\` repository is archived; active development is in Ubuntu Desktop Provision.

The Calamares patch under \`packaging/calamares/\` is an experimental source-build candidate only. It is not the product installer and must not be included in the Live ISO. Its identity checks run before separate KPMCore write jobs, so hotplug TOCTOU and complete EFI/BIOS write-path coverage remain unproven.

Ubuntu Desktop Bootstrap and Subiquity still need Localzet-specific target-identity review and disposable-VM acceptance. A familiar upstream UI does not itself prove the Localzet disk safety contract below. Do not expose an install entry in a release image until the chosen target, full plan, cancellation behavior, untouched control disk, and standalone boot have been observed in the required VM matrix.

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

See [the tracked acceptance ledger](INSTALLER-INTERACTIVE-LEDGER.md). The CI-only normal Live discovery is independent of autoinstall. Its QMP captures and disk hashes are evidence for inspection, not authorization to erase a disk. The read-only Python policy is not wired to the Subiquity write boundary. No release or physical-installation claim is permitted until those gates are independently verified.

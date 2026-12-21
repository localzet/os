# Partition-only installation: proposed acceptance contract

**Design only. This branch does not support installation alongside Ubuntu on an occupied SSD. Do not select the SSD in DIRECT or use this document as an installation procedure.** Release gate [#10](https://github.com/localzet/os/issues/10) remains unchanged.

## Why this needs a separate path

- The [Localzet Live handoff](../src/localzet/installer/live_handoff.py) rejects existing signatures and partitions. Its [applied-plan validator](../src/localzet/installer/applied_plan.py) expects a destructive whole-disk DIRECT plan. Keep those refusals.
- The [read-only inventory](../src/localzet/installer/preflight.py) reports existing partitions but does not authorize writes. The [Calamares experiment](../packaging/calamares/interactive/README.md) disables Manual and is not included in the live image. Neither provides the requested mode.

## Scope of the first prototype

UEFI/GPT only, offline, one explicitly prepared root partition supplied by the fixture. The installer cannot resize or create partitions, rewrite the GPT, probe for an alternate target on failure, or fall back to DIRECT. Refuse ambiguous identities, active target users (mount, swap, or holders), protected selections, unsupported topologies, and unknown storage actions.

Review binds the target to a unique parent WWN or serial, partition UUID, byte offset and byte length. Resolve and recheck all those fields at the write boundary, not just in the UI; a stale plan or an unverifiable binding must stop the writer. Device names are informational only. The review must identify existing partitions as protected even when they share the target's parent disk.

A root partition is not a boot plan. Treat any additional EFI write or firmware variable change as a separate, explicit decision. Reject boot plans that format an existing ESP, replace Ubuntu EFI files or its boot entry, or silently change boot order. If the available boot path requires another partition or a change the operator has not approved, do not claim that one root partition alone is sufficient.

## Scratch CI acceptance

Use a disposable disk image with a real, bootable Ubuntu install, a protected data partition with a known payload, an Ubuntu ESP, and the prepared root target. Preserve a backing snapshot outside the VM. Include a second protected disk to detect accidental cross-disk actions.

| Case | Required evidence |
| --- | --- |
| Review and cancel | No disk or firmware modification. Show the selected partition and reviewed boot actions. |
| Device renumbering | Stable IDs still pick the same unique partition; a device path alone is rejected. |
| Stale or malicious plan | Reject duplicate or changed IDs, moved/resized target, mounted target, protected ESP/Ubuntu/data target, unreviewed storage and boot actions. Verify refusal precedes any destructive action. |
| Successful isolated run | Compare raw GPT and protected partition contents/hashes before and after. Capture write/discard/flush evidence and treat unknown or out-of-scope operations as failures, not just the final checksum. Compare EFI files, boot variables and order to the reviewed contract. |
| Boot and recovery | Remove installation media, boot both systems independently, verify data, and demonstrate rollback from the snapshot with Ubuntu boot and data intact. |

A disk-wide cache-flush event is not evidence of a write to a particular partition or of modified data. It is also not a reason to waive the existing protected-disk policy. The partition-only prototype must attribute operations to the reviewed scope or fail closed.

A pass in scratch CI does not authorize native installation. A real device requires separate read-only inventory, a verified backup and recovery path, and review of its exact storage and EFI layout. This document does not modify the existing dedicated-SSD rule.

## Next fixture: two independent UEFI boots

The synthetic extent check is a prerequisite, not a boot fixture. [Source CI for `9ac0234`](https://github.com/localzet/os/actions/runs/50527520660) verified that ext4 payload placement leaves protected bytes unchanged. The existing [interactive smoke](https://github.com/localzet/os/actions/runs/50527520791) still refuses at target review. Do not retry the whole-disk path as a substitute.

1. In a separate disposable setup VM, install Ubuntu on the designated protected root/ESP and put a known file in the protected data filesystem. Shut it down, independently boot Ubuntu from the disk alone, verify the file, and shut it down again. Save the GPT disk and OVMF variables as private, immutable baselines. Do not publish the disk, variables, or passwords.
2. Run the partition-only test on private copies, with a second protected canary disk attached. Confirm identity, extents and initially bootable Ubuntu before testing the writer. Compare GPT, all non-target partition contents, EFI contents and firmware state against the baseline. Keep raw checks and observed operation scope as separate evidence.
3. For initial proof, keep the existing ESP and persisted firmware variables read-only. Boot the additional root independently using a **separate disposable boot medium** while developing the boot contract. This is diagnostic only: a boot that needs this medium is not acceptance of native dual boot.
4. For acceptance, detach the test media and boot each system from disk independently under the explicitly reviewed EFI plan. Verify Ubuntu remains selectable under its original entry and still reads its data; confirm rollback by restoring the verified disk and variable snapshots. If an EFI plan cannot preserve Ubuntu's entry, boot files and default order, stop and do not claim readiness.

These stages deliberately separate filesystem placement, an installer write, an independent boot and rollback. A successful earlier stage cannot make a later one green.

## Verified direct-kernel guest write (20 December 2026)

[The scratch job at `7090174`](https://github.com/localzet/os/actions/runs/50653126153) booted the protected synthetic root, wrote the prepared extent from a source disk attached read-only, then booted the target and protected roots independently from the same raw GPT image. The target matched the payload byte for byte; the hashes of both ranges outside it matched the baseline. This did not boot an installed Ubuntu, load either root directly through its own EFI entry, or demonstrate that no transient writes occurred. No existing installer gate is satisfied or bypassed by this job.

For the first fixture with real Ubuntu, verify its source and boot it on its own before capturing the immutable baseline. Provision a known protected data file. Allocate the target during fixture creation only, before taking the baseline; never resize a real partition in the install test. Confirm which EFI files and firmware variables the existing Ubuntu uses. Keep its tested boot entry unchanged and reject any unreviewed EFI write.

Take the byte-for-byte evidence immediately after the writer shuts down and **before** an ordinary writable Ubuntu boot, which can legitimately update logs and the filesystem. Then boot each OS independently with install/test media detached, on separate writable copies of the post-writer disk and firmware state. Compare EFI files, boot variables and order to the reviewed plan separately; confirm Ubuntu still reads its protected data. Demonstrate rollback by booting a fresh copy of the pre-writer baseline and checking the same file. These checks do not replace write-scope tracing or a separately approved hardware trial.

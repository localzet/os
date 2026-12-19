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

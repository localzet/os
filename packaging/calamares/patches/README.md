# Experimental Calamares 3.3.14 guard patch

`0001-localzet-guard-partition-writes.patch` is a downstream source patch for
Calamares 3.3.14. It is an **unbuilt, unintegrated candidate**. A dedicated CI
workflow applies it and builds package binaries; the result is not used by the
Localzet ISO or published as a system package.

## What the candidate changes

- Calamares' existing Summary screen now displays the one modified disk's
  device path, model, serial and WWID beside its before/after partition
  preview. The existing partition job descriptions show the planned actions.
  A new unchecked confirmation checkbox names that disk and blocks the Summary
  step's Next action until the user checks it. If there is not exactly one disk
  with a readable serial or WWID, that checkbox is disabled.
- The partition module captures a SHA-256 identity from the device node,
  major/minor, canonical `/sys/dev/block` path and serial/WWID when it scans the
  disk. It fails before partition jobs if more than one device is dirty or a
  stable identifier is missing. It rechecks before each target partition job.
- The partition module passes the same expected identity to the bootloader
  module. Before bootloader operations, that module revalidates the disk and
  confirms that the root partition and, for UEFI, the unique ESP are direct
  partitions on that disk. For BIOS it checks the GRUB install path against the
  selected disk. This direct-partition check intentionally fails closed for
  mapper/LVM layouts.
- The patch adds source-level bootloader tests for changed identity, an ESP on
  another disk, and a BIOS bootloader target on another disk.

## Unresolved safety limits

- **Hotplug TOCTOU remains.** A disk can still be removed or replaced in the
  interval between a guard job and the next upstream write. This patch does
  not hold a kernel block-device lease or add checks inside KPMCore's actual
  write operations. Revalidation before each queued job narrows but does not
  close that race.
- The Summary page displays the destructive plan and asks for acknowledgement;
  it does not require the user to type the disk identity. This is not yet a
  reviewed production confirmation UX.
- The patch validates the configured root and ESP when the bootloader module
  runs. It does not prove atomic containment of every file/firmware write if
  the disk changes during a bootloader function.
- BIOS/GPT partition layout, Secure Boot, failure recovery and end-to-end
  install behavior remain unverified. No physical disk or QEMU was used.
- C++ compilation and the upstream Python test runner could not be completed in
  this environment: Qt6, Calamares/libcalamares and KPMCore development/runtime
  bindings are unavailable. The new bootloader logic tests passed when run
  against the patched 3.3.14 source with a stub `libcalamares.GlobalStorage`;
  they did not run under the real Calamares CTest harness. `main.py` passes
  `py_compile` with an existing upstream invalid-escape `SyntaxWarning`.

Before considering ISO integration, build against the exact Ubuntu 26.04
Calamares package source, run upstream C++/Python tests, then run remote BIOS
and UEFI disposable-VM tests including changed/missing identity, multiple dirty
disks, wrong root/ESP, secondary bootloader target and unchanged control-disk
hash. Keep the candidate out of production until those gates and owner review
pass.

The patch has zero context lines so it does not carry trailing whitespace from
upstream source into this repository. Apply it only to the matching 3.3.14
source:

```sh
git apply --unidiff-zero --check packaging/calamares/patches/0001-localzet-guard-partition-writes.patch
```

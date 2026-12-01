# Interactive Localzet OS installation candidate

This is a QEMU-only engineering installation harness, not a production or
physical-hardware installer. The disposable candidate ISO includes it solely
for installed-image CI. The only accepted target is the QEMU NVMe device with
serial LZ_TEST_NVME; arbitrary QEMU-attached disks and physical passthrough
targets are rejected. The same launcher opens read-only storage diagnostics
on physical hardware: the destructive wizard is hidden, the privileged backend
rejects the request, and the final shell writer independently rechecks QEMU/KVM
and the exact virtual-disk identity.

The native Russian GTK/libadwaita wizard shows the target model, capacity,
device and stable identity. The target dropdown starts with **no selection**;
even a single eligible SSD must be selected manually. It requires a new local
account, matching password, backup acknowledgement and explicit typed target
confirmation. A refresh or any backend attempt clears the selection and all
destructive consent. The backend
revalidates the device and partition layout, refuses filesystem signatures,
uses a stable by-id path and invokes the same installation engine used in the
virtual two-disk test.

The QEMU-only test harness deliberately supports only:

- amd64, UEFI, Secure Boot disabled;
- one empty virtual NVMe/SATA disk of at least 32 GiB;
- no other target disks, except the direct ISO boot medium;
- GPT, an ESP on the same SSD, ext4, no encryption or dual boot;
- a directly written ISO9660 USB or optical medium, not a loop-based loader.

The engine copies the pristine SquashFS, creates an authenticated user, removes
Live-only code and passwordless access, purges Casper, installs a removable-path
EFI bootloader on the selected SSD without NVRAM changes, writes fstab and
audits the installed system. No auto-login or automatic physical-disk erasure.
Stable identifiers and repeated checks do not constitute an atomic hotplug lock:
never connect or disconnect drives during installation.

The candidate CI builds the exact image, boots it in QEMU with an emulated
NVMe SSD, opens the actual QEMU-only installer UI and exercises the real
privileged backend using a host-supplied request (the wizard's
button-to-backend interaction is not yet automated). On a physical host,
the launcher exposes only read-only storage/controller diagnostics; it never
offers a disk target or install action. After the QEMU test install, CI boots
the installed virtual SSD without the ISO or other drives, authenticates the test user
in GDM and requires an active Wayland session, Aurora extension, Settings, Windows Runtime and Localzet Connect.
Test input is provided by the QEMU host, not baked into the ISO.
The ISO is uploaded only if the candidate test succeeds. The independent
two-disk test must also pass before a release is considered.

Do not advertise a stable release or general hardware compatibility based on
these VM tests. Real-device testing, security review, localization polish,
package updates, recovery, Secure Boot, encryption and broader hardware support
remain separate tasks.

## Combined Aurora candidate

The candidate workflow includes Wine from the signed Ubuntu archive and the
native Windows Runtime and Connect setup applications. It compiles a harmless
64-bit PE fixture on the CI host, injects it only at test time and runs it as
the authenticated installed desktop user using Localzet Windows Runtime.
The upload requires exit code 42 from that fixture in addition to the installed
Wayland desktop checks. The upstream NectarLink binary is not bundled; phone
pairing and the on-demand transaction on installed hardware remain unverified.

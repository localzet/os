# UEFI installation test (VM only)

The test image is deliberately separate from the normal Live ISO. It adds
installation tools and an opt-in, test-only boot service. The service refuses
to run unless booted with Casper, UEFI, a virtual machine, the explicit test
kernel parameter and two expected virtio disk identities. The target must be
a blank 32 GiB virtual SSD. Never boot the test image on a real computer.

The QEMU harness creates both disk files itself. The first boot uses the ISO
and both disks. The installer creates GPT, FAT32 ESP and ext4 root, extracts
the pristine SquashFS, purges Casper, removes the Live readiness service,
creates an authenticated test user with a random password, generates fstab
and installs GRUB on the target ESP with no NVRAM writes. It runs the existing
post-install audit before unmounting and signals completion.

The harness compares the untouched disk's SHA-256 before and after, then boots
the target alone, with fresh UEFI variables and no CD or secondary disk. The
installed-system probe requires an ext4 root, target ESP, real user password
status, no Live user, successful audit, GDM and a GNOME Shell process.

The second probe verifies the greeter, not a successful authenticated desktop
login. The test ISO and generated disks are never published by CI. Only logs
are retained. A passing test is evidence of the specific virtual installation
path, not authorization to use a physical drive. Bootstrap/Subiquity
integration, interactive consent, stable real-device binding, authentication
testing, encryption, Secure Boot and hardware coverage remain separate release
gates.

## Separate draft-branch evidence (December 2026)

These runs do not change the VM-only scope above or satisfy the physical SSD
release gate.

- The disposable offline Ubuntu Bootstrap/Subiquity route installed in BIOS and
  UEFI, booted without the ISO, and verified TTY/PAM login with both the correct
  and an incorrect password. This was the isolated one-target route, not a
  successful interactive install or a GNOME desktop login.
- [Interactive discovery](https://github.com/localzet/os/actions/runs/50132310129)
  stopped at `review-target` in both firmware modes. It did not confirm an
  install. Keep the disk identity checks and fail-closed refusal in place.
- [Diskless Secure Boot preview](https://github.com/localzet/os/actions/runs/50132309806)
  reached guest evidence collection. The verifier rejected the `db` comparison;
  the kernel, PK, KEK and dbx comparisons did not report differences in that
  check. This is not a passing Secure Boot test. The next comparison must
  explain the firmware-to-guest `db` difference without accepting a guest-provided
  value as the trust reference or skipping any enrollment check.

### Diskless Secure Boot follow-up

[The follow-up preview](https://github.com/localzet/os/actions/runs/50262763442)
reported `db:post-stop-varstore-db-differs`. The decoded disposable variable
store also differs from the signed template for `db`; this is not merely a
mismatch in the guest report. The category alone does not establish whether an
entry was added or removed, rewritten or reordered, or which component changed
it. It does not establish loss of Secure Boot enforcement or authorize a new
trust reference.

For the remaining diagnostic, use separate disposable copies of the same
authenticated firmware and compare the EFI signature-list structure before and
after each diskless boot (firmware-only control and stock Ubuntu media before
comparing the Localzet preview). Report only structural categories and bounded
counts, not certificates or raw variable contents. Keep the existing mismatch
refusal regardless of the diagnostic result. Do not retry interactive disk
selection or finish an installation as part of this test.

[The independent installation run](https://github.com/localzet/os/actions/runs/50262763448)
again passed the isolated offline install and detached TTY/PAM login in BIOS and
UEFI; interactive discovery still refused at `review-target`.

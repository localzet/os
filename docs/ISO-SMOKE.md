# ISO boot smoke testing

The harness tests a supplied x86-64 ISO, not a source checkout. It uses KVM when accessible and refuses to silently fall back to CPU-heavy TCG. To opt into TCG, pass `--accel tcg` explicitly; avoid this on a loaded laptop. The guest has no network or host disk passthrough, and UEFI uses a temporary copy of NVRAM. The harness fails if the guest does not emit the exact expected serial line before the timeout.

## Guest contract

A future Live image must enable serial output on ttyS0 and emit a unique line such as LOCALZET_LIVE_READY only after its boot readiness checks pass. Do not emit this line from the bootloader or unconditionally at service startup. At minimum, check the expected OS identity, Live root filesystem and graphical session readiness. A staged producer and systemd unit are provided in `packaging/live/`. The experimental ISO builder installs the Python file at `/usr/lib/localzet/localzet-live-ready.py`, install the unit in `/usr/lib/systemd/system/`, and enable it only in the Live root. The probe requires `boot=casper`, an overlay root, `ID=localzet`, an active display manager and a local active Wayland GNOME session for `localzet`. It does not verify rendering or the shell extension. Remove the unit, enablement symlink and script from the installed root.

## Run

On a Linux host with qemu-system-x86 and ovmf installed, use the matching OVMF CODE and VARS pair from your distribution (paths below are examples). Automatic mode requires accessible `/dev/kvm`; pass `--accel tcg` to explicitly accept slower, CPU-intensive emulation.

```sh
python3 scripts/qemu-iso-smoke.py dist/localzet.iso \
  --firmware bios --marker LOCALZET_LIVE_READY --log dist/bios.log
python3 scripts/qemu-iso-smoke.py dist/localzet.iso \
  --firmware uefi --ovmf-code /usr/share/OVMF/OVMF_CODE_4M.fd \
  --ovmf-vars /usr/share/OVMF/OVMF_VARS_4M.fd \
  --marker LOCALZET_LIVE_READY --log dist/uefi.log
```

Use a disposable output directory. The log is overwritten on each run. An exit code of 0 means the marker was observed, not that installation, Secure Boot, networking, graphics performance or hardware compatibility were tested. A timeout or early QEMU exit without the marker fails the test. CI should publish both logs even on failure.

## Remaining release gates

- Validate the experimental ISO build and integrated guest marker producer.
- Run both firmware modes against that exact artifact.
- Separately exercise installation into disposable virtual disks, reboot from the installed disk, and run the post-install audit.
- Test graphics and physical hardware before claiming installation readiness.

## Desktop package stage

Run `make desktop-deb` to package the source tree into a rootless build of
`localzet-desktop_0.1.0~dev1_all.deb`. Inspect with `dpkg-deb --info` and
`dpkg-deb --contents`. Install only into a disposable Ubuntu 26.04 image.
It includes the extension, Settings, module manifests and wallpaper, but does
not enable the extension, configure GDM, build a Live root or install a bootloader.
Keep the Live readiness service separate from the persistent desktop package.

## Disposable ISO build paths

Run only in a disposable amd64 Ubuntu build VM. The Ubuntu Desktop path keeps
Canonical's Casper, Subiquity, bootstrap UI, boot metadata, and the original
Live boot path. It resolves the selected layered install source and composes its
SquashFS layers before adding Localzet. When the verified base ISO has a
dedicated Casper live leaf, that leaf is retained alongside the Localzet root;
when it does not, Casper boots the complete Localzet root as a single layer.
Subiquity receives one `fsimage` source in either case. The assembler removes
unused upstream root layers to avoid shipping duplicate root filesystems. It requires
the caller to verify the official ISO signature and checksum; the boolean
environment marker is not itself proof of that verification.

```sh
sudo apt-get update
sudo apt-get install xorriso squashfs-tools grub-common grub-pc-bin grub-efi-amd64-bin mtools python3-yaml
sudo env LOCALZET_DISPOSABLE_VM=1 LOCALZET_BASE_ISO_VERIFIED=1 \
  LOCALZET_BASE_ISO=/path/to/verified-ubuntu-26.04-desktop-amd64.iso \
  bash scripts/build-live-rootfs.sh /var/tmp/localzet-root
sudo bash scripts/assemble-live-iso.sh /var/tmp/localzet-root \
  /var/tmp/localzet-desktop.iso /path/to/verified-ubuntu-26.04-desktop-amd64.iso
```

`LOCALZET_BASE_ISO_VERIFIED=1` is an explicit caller assertion; use it only
after `gpgv` validation of Ubuntu's signed checksum file and a matching ISO
SHA-256. The remote workflow performs both checks. The two-argument builder
path uses `mmdebstrap` and remains useful for private smoke images, but is not
the Ubuntu Desktop installer distribution path. Neither assembly nor firmware
smoke alone confirms a usable install; keep the image experimental until BIOS,
UEFI, interactive installation, installed boot, and graphical checks pass.

## Boot troubleshooting

The diagnostic boot entries emit kernel logs on ttyS0. The Live readiness probe
reports the first unmet condition without relaxing the marker requirement.
QEMU attempts a framebuffer capture next to the serial log (`.ppm`) before
shutdown, including on timeout; CI uploads it when available. No screenshot is
proof of successful boot by itself.

Early boot debugging also mirrors GRUB output to serial and selects explicit
QEMU CPU models (host for KVM, max for TCG). The installed root gets a Dracut-
generated initramfs with runtime filesystems mounted in chroot; Live boot retains
the Ubuntu Desktop ISO's verified Casper initrd. BIOS and UEFI runtime tests
validate the assembled boot path.

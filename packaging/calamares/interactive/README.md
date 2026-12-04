# Experimental Calamares 3.3.14 candidate

Source-review candidate only. It is not referenced by the ISO or live rootfs
and is not approved for physical-disk installation. A dedicated CI workflow
checks the companion guard patch build; it does not package or publish this
configuration.

The target root image is `/cdrom/casper/filesystem.squashfs`. The upstream
partition module supports no initial selection, disabling Manual, GPT
restriction, and ext4 defaults. It has no configuration switch to hide
Alongside or Replace; those choices may still appear when applicable. GPT
autopartition behavior on BIOS, including a BIOS boot partition, is unverified
against the Ubuntu package.

Critical gap: Calamares constructs partition write jobs before its global
storage partition snapshot is populated. A later shell/module job cannot
provide a pre-write target identity guard. Do not integrate until a trusted
guard immediately before partition writes is designed and remotely tested,
including BIOS/UEFI and destructive negative cases.

Branding uses the existing first-party Localzet symbol SVG. No third-party
logos or custom destructive commands are included.

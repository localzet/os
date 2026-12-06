#!/usr/bin/env bash
set -Eeuo pipefail
exec > /dev/ttyS0 2>&1
stage=starting
on_exit() {
    status=$?
    if (( status != 0 )); then
        printf '\nLOCALZET_INSTALLED_FAILED stage=%s status=%s command=%s\n' \
            "$stage" "$status" "$BASH_COMMAND"
        systemctl --no-pager --full status localzet-installed-test.service display-manager.service || true
        journalctl -b --no-pager -u localzet-installed-test.service -u display-manager.service -n 40 || true
    fi
}
trap on_exit EXIT
printf '\nLOCALZET_INSTALLED_CHECKS_STARTED\n'
stage=installed-boot-mode
printf 'CHECK installed boot mode\n'
if grep -qw 'boot=casper' /proc/cmdline; then exit 2; fi
stage=installed-root-filesystem
printf 'CHECK installed root filesystem\n'
[[ "$(findmnt -n -o FSTYPE /)" == ext4 ]]
if [[ -d /sys/firmware/efi ]]; then
    [[ "$(findmnt -n -o FSTYPE /boot/efi)" == vfat ]]
else
    ! mountpoint -q /boot/efi
fi
stage=target-disk-isolation
printf 'CHECK target disk isolation\n'
disk="$(readlink -e /dev/disk/by-id/virtio-LZ_INSTALL_TARGET)"
[[ -b "$disk" ]]
mounts=(/)
if [[ -d /sys/firmware/efi ]]; then mounts+=(/boot/efi); fi
for mount in "${mounts[@]}"; do
    source="$(findmnt -n -o SOURCE "$mount")"
    [[ "$(lsblk -dn -o PKNAME "$source")" == "${disk##*/}" ]]
done
[[ ! -e /dev/disk/by-id/virtio-LZ_KEEP_DISK ]]
[[ ! -e /dev/disk/by-id/virtio-LZ_INSTALL_ISO ]]
stage=installed-account-and-audit
printf 'CHECK installed account and installer audit\n'
getent passwd localzet-test >/dev/null
[[ "$(passwd -S localzet-test | cut -d ' ' -f2)" == P ]]
if getent passwd localzet >/dev/null; then exit 2; fi
PYTHONPATH=/opt/localzet-os/src python3 -m localzet.installer.audit /
stage=graphical-desktop-readiness
printf 'CHECK graphical desktop readiness\n'
for attempt in $(seq 1 90); do
    if (( attempt % 15 == 0 )); then
        printf 'WAIT display-manager=%s gnome-shell=%s\n' \
            "$(systemctl is-active display-manager.service || true)" \
            "$(pgrep -ax gnome-shell || true)"
    fi
    if systemctl is-active --quiet display-manager.service && pgrep -x gnome-shell >/dev/null; then
        printf '\nLOCALZET_INSTALLED_READY\n'
        exit 0
    fi
    sleep 2
done
printf 'LOCALZET_INSTALLED_FAILED graphical desktop did not become ready\n'
exit 1

#!/usr/bin/env bash
set -Eeuo pipefail
# A separate, guest-to-host test channel avoids serial-getty resetting the
# console file descriptor while the installed graphical session starts.
# No fallback to a console marker is accepted by the host.
port=/dev/virtio-ports/org.localzet.installed-evidence
for attempt in $(seq 1 30); do
    [[ -c "$port" ]] && break
    sleep 1
done
[[ -c "$port" ]] || { echo "Missing installed VM evidence channel" >&2; exit 2; }
exec > "$port" 2>&1
stage=starting
on_exit() {
    local status="$1" failed_command="$2"
    if (( status != 0 )); then
        printf '\nLOCALZET_INSTALLED_FAILED stage=%s status=%s command=%s\n' \
            "$stage" "$status" "$failed_command"
        systemctl --no-pager --full status localzet-installed-test.service display-manager.service || true
        journalctl -b --no-pager -u localzet-installed-test.service -u display-manager.service -n 40 || true
    fi
}
trap 'on_exit "$?" "$BASH_COMMAND"' EXIT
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
    if (( attempt == 1 || attempt % 15 == 0 )); then
        printf 'WAIT display-manager=%s gnome-shell=%s\n' \
            "$(systemctl is-active display-manager.service || true)" \
            "$(pgrep -ax gnome-shell || true)"
        loginctl list-sessions --no-legend --no-pager || true
    fi
    if systemctl is-active --quiet display-manager.service && pgrep -x gnome-shell >/dev/null; then
        # The offline exercise alone attaches this mode switch on detached boot.
        if [[ -c /dev/virtio-ports/org.localzet.offline-boot-attestation ]]; then
            [[ ! -e /dev/disk/by-id/virtio-LZ_NOCLOUD_SEED ]]
            # Opt-in password probe: start the normal PAM-backed serial
            # login for this boot only. Never enable it or touch PAM, accounts,
            # or ordinary/staged images. The separate UART does not log input.
            if [[ -c /dev/virtio-ports/org.localzet.offline-tty-login ]]; then
                stage=detached-tty-login
                [[ -c /dev/ttyS1 ]]
                ! grep -Eq '(^|[[:space:]])console=ttyS1([,[:space:]]|$)' /proc/cmdline
                systemctl --no-block start serial-getty@ttyS1.service
            fi
            if [[ -d /sys/firmware/efi ]]; then
                firmware=uefi
                esp=vfat
            else
                firmware=bios
                esp=absent
            fi
            printf 'LOCALZET_INSTALLED_FIRMWARE=%s\n' "$firmware"
            printf 'LOCALZET_INSTALLED_ROOT_ON_TARGET=ext4\n'
            printf 'LOCALZET_INSTALLED_ESP_ON_TARGET=%s\n' "$esp"
        fi
        printf '\nLOCALZET_INSTALLED_READY\n'
        exit 0
    fi
    sleep 2
done
printf 'LOCALZET_INSTALLED_FAILED graphical desktop did not become ready\n'
exit 1

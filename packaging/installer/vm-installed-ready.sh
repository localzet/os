#!/usr/bin/env bash
set -Eeuo pipefail
# A separate, guest-to-host test channel avoids serial-getty resetting the
# console file descriptor while the installed graphical session starts.
# No fallback to a console marker is accepted by the host.
port=/dev/virtio-ports/org.localzet.installed-evidence
offline_switch=/dev/virtio-ports/org.localzet.offline-boot-attestation
tty_switch=/dev/virtio-ports/org.localzet.offline-tty-login

observe_tty_phase() {
    # Diagnostic only, in a transient service after READY closed its writer.
    # Do not open the UART, observe argv, or check records of actual logins.
    systemd-detect-virt --vm --quiet || return 2
    [[ -c "$port" && -c "$offline_switch" && -c "$tty_switch" && -c /dev/ttyS1 ]] || return 2
    ! grep -qw 'boot=casper' /proc/cmdline || return 2
    [[ ! -e /dev/disk/by-id/virtio-LZ_NOCLOUD_SEED ]] || return 2
    local attempt getty_state pid exe category fields line sample access_gate user_sessions previous=
    exec > "$port"
    for ((attempt=0; attempt<38; attempt++)); do
        fields="$(systemctl show serial-getty@ttyS1.service --property=ActiveState --property=MainPID)" || fields=
        getty_state=unknown
        pid=
        while IFS= read -r line; do
            case "$line" in
                ActiveState=active) getty_state=active ;;
                ActiveState=activating) getty_state=activating ;;
                ActiveState=deactivating) getty_state=deactivating ;;
                ActiveState=inactive) getty_state=inactive ;;
                ActiveState=failed) getty_state=failed ;;
            esac
            if [[ "$line" =~ ^MainPID=([1-9][0-9]{0,8})$ ]]; then
                pid="${BASH_REMATCH[1]}"
            fi
        done <<< "$fields"
        category=unseen
        if [[ -n "$pid" ]]; then
            exe="$(readlink "/proc/$pid/exe")" || exe=
            case "$exe" in
                /usr/sbin/agetty|/sbin/agetty) category=agetty ;;
                /usr/bin/login|/bin/login) category=login ;;
                '') ;;
                *) category=other ;;
            esac
        fi
        # The stock pam_nologin module looks at exactly these files. Only
        # report their presence; never open either or claim PAM's decision.
        access_gate=none
        if [[ -e /var/run/nologin && -e /etc/nologin ]]; then
            access_gate=both
        elif [[ -e /var/run/nologin ]]; then
            access_gate=runtime
        elif [[ -e /etc/nologin ]]; then
            access_gate=persistent
        fi
        user_sessions="$(systemctl show systemd-user-sessions.service --property=ActiveState --value)" || user_sessions=
        case "$user_sessions" in
            active|activating|deactivating|inactive|failed) ;;
            *) user_sessions=unknown ;;
        esac
        sample="LOCALZET_TTY_PHASE unit=$getty_state process=$category nologin=$access_gate user_sessions=$user_sessions"
        if [[ "$sample" != "$previous" ]]; then
            printf '\n%s\n' "$sample"
            previous="$sample"
        fi
        sleep 2
    done
}

if (( $# != 0 )); then
    [[ $# == 1 && "$1" == --observe-tty-phase ]] || exit 2
    observe_tty_phase
    exit
fi
for attempt in $(seq 1 30); do
    [[ -c "$port" ]] && break
    sleep 1
done
[[ -c "$port" ]] || { echo "Missing installed VM evidence channel" >&2; exit 2; }
exec > "$port" 2>&1
stage=starting
tty_login_requested=0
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
            if [[ -c "$tty_switch" ]]; then
                stage=detached-tty-login
                [[ -c /dev/ttyS1 ]]
                ! grep -Eq '(^|[[:space:]])console=ttyS1([,[:space:]]|$)' /proc/cmdline
                systemctl --no-block start serial-getty@ttyS1.service
                tty_login_requested=1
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
        if (( tty_login_requested == 1 )); then
            # The virtio port admits one opener. Release READY's writer
            # before asking for the nonblocking, bounded observation.
            exec > /dev/null 2>&1
            systemd-run --quiet --no-block --collect --unit=localzet-offline-tty-witness \
                --property=RuntimeMaxSec=82s \
                --property=StandardOutput=null --property=StandardError=null \
                /bin/bash /usr/lib/localzet/vm-installed-ready.sh --observe-tty-phase || true
        fi
        exit 0
    fi
    sleep 2
done
printf 'LOCALZET_INSTALLED_FAILED graphical desktop did not become ready\n'
exit 1

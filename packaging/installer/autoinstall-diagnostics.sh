#!/bin/bash
set -u

exec > /dev/ttyS0 2>&1
printf '\n=== LOCALZET AUTOINSTALL DIAGNOSTICS ===\n'
printf 'Kernel command line: '
cat /proc/cmdline
printf 'Virtualization: '
systemd-detect-virt 2>&1 || true
printf '\n--- Installer snap inventory ---\n'
cloud-init --version 2>&1 || true
snap list 2>&1 || true
snap debug seeding 2>&1 || true
if [[ -d /var/lib/snapd/seed/snaps ]]; then
    find /var/lib/snapd/seed/snaps -maxdepth 1 -type f -printf '%f\n' 2>&1 | sort | head -n 40
else
    printf 'Snap seed directory not present\n'
fi

path=/run/cloud-init/ds-identify.log
printf '\n--- %s ---\n' "$path"
if [[ -r "$path" ]]; then
    tail -n 100 "$path"
else
    printf 'not present\n'
fi

printf '\n--- Cloud-init status ---\n'
cloud-init status --long 2>&1 || true

printf '\n--- NoCloud devices ---\n'
blkid 2>&1 || true
ls -la /dev/disk/by-label 2>&1 || true

printf '\n--- Cloud-init service state ---\n'
systemctl show --no-pager --property=ActiveState,SubState,Result \
    cloud-init-local.service cloud-init.service 2>&1 || true
printf '\n--- Desktop bootstrap service state ---\n'
systemctl show --no-pager --property=LoadState,ActiveState,SubState,Result,ExecMainStatus \
    localzet-desktop-bootstrap.service 2>&1 || true
printf '\n--- Cloud-init bootstrap dependency ---\n'
systemctl show --no-pager --property=Requires,After cloud-init.service 2>&1 || true
ls -la /usr/lib/systemd/system/cloud-init.service.d /etc/systemd/system/cloud-init.service.d 2>&1 || true
journalctl -b -u localzet-desktop-bootstrap.service --no-pager -n 40 2>&1 || true
printf '\n=== END LOCALZET AUTOINSTALL DIAGNOSTICS ===\n'

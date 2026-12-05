#!/bin/bash
set -u

exec > /dev/ttyS0 2>&1
printf '\n=== LOCALZET AUTOINSTALL DIAGNOSTICS ===\n'
printf 'Kernel command line: '
cat /proc/cmdline
printf 'Virtualization: '
systemd-detect-virt 2>&1 || true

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
printf '\n=== END LOCALZET AUTOINSTALL DIAGNOSTICS ===\n'

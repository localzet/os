#!/bin/bash
set -u

exec > /dev/ttyS0 2>&1
printf '\n=== LOCALZET AUTOINSTALL DIAGNOSTICS ===\n'
printf 'Kernel command line: '
cat /proc/cmdline

for path in /run/cloud-init/ds-identify.log /var/log/cloud-init.log /var/log/cloud-init-output.log; do
    printf '\n--- %s ---\n' "$path"
    if [[ -r "$path" ]]; then
        tail -n 100 "$path"
    else
        printf 'not present\n'
    fi
done

printf '\n--- NoCloud devices ---\n'
blkid 2>&1 || true
ls -la /dev/disk/by-label 2>&1 || true

printf '\n--- Cloud-init service status ---\n'
systemctl --no-pager --full status cloud-init-local.service cloud-init.service 2>&1 || true
printf '\n=== END LOCALZET AUTOINSTALL DIAGNOSTICS ===\n'

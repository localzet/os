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
snap services ubuntu-desktop-bootstrap 2>&1 || true
if [[ -d /var/lib/snapd/seed/snaps ]]; then
    find /var/lib/snapd/seed/snaps -maxdepth 1 -type f -printf '%f\n' 2>&1 | sort | head -n 40
else
    printf 'Snap seed directory not present\n'
fi

printf '\n--- Active Ubuntu autoinstall handler ---\n'
for module in /usr/lib/python3/dist-packages/cloudinit/config/cc_ubuntu_autoinstall.py \
              /usr/lib/python*/site-packages/cloudinit/config/cc_ubuntu_autoinstall.py; do
    [[ -f "$module" ]] || continue
    printf '%s\n' "$module"
    sed -n '/^LIVE_INSTALLER_SNAPS =/p; /install-desktop-bootstrap/p' "$module"
done

printf '\n--- Cloud-init autoinstall module registration and execution ---\n'
python3 - <<'PY'
from pathlib import Path
import yaml

try:
    config = yaml.safe_load(Path('/etc/cloud/cloud.cfg').read_text()) or {}
except (OSError, yaml.YAMLError):
    config = {}
modules = []
for entry in config.get('cloud_config_modules', []):
    if isinstance(entry, str):
        modules.append(entry)
    elif isinstance(entry, list) and entry and isinstance(entry[0], str):
        modules.append(entry[0])
print('ubuntu_autoinstall registered:', 'ubuntu_autoinstall' in modules)
sem_dir = Path('/var/lib/cloud/instance/sem')
markers = sorted(path.name for path in sem_dir.glob('*ubuntu_autoinstall*')) if sem_dir.is_dir() else []
print('ubuntu_autoinstall execution markers:', ','.join(markers) if markers else 'none')

user_data = Path('/var/lib/cloud/instance/user-data.txt')
try:
    raw = user_data.read_text()
except OSError:
    print('cached user-data: unavailable')
else:
    if raw.startswith('#cloud-config'):
        raw = raw.split('\n', 1)[1] if '\n' in raw else ''
    try:
        document = yaml.safe_load(raw) or {}
    except yaml.YAMLError:
        print('cached user-data: present, not a single YAML document')
    else:
        autoinstall = document.get('autoinstall') if isinstance(document, dict) else None
        keys = sorted(autoinstall) if isinstance(autoinstall, dict) else []
        print('cached user-data: present')
        print('top-level keys:', ','.join(sorted(document)) if isinstance(document, dict) else 'none')
        print('autoinstall keys:', ','.join(keys) if keys else 'none')
PY

printf '\n--- Installer service journal ---\n'
journalctl --boot --no-pager --unit=cloud-config.service \
    --unit=snap.ubuntu-desktop-bootstrap.subiquity-server --lines=120 2>&1 || true

printf '\n--- Filtered cloud-init and Subiquity diagnostics ---\n'
python3 - <<'PY'
from pathlib import Path
import re

paths = [
    Path('/var/log/cloud-init.log'),
    Path('/var/log/cloud-init-output.log'),
    Path('/var/log/installer/subiquity-server-debug.log'),
    Path('/var/log/installer/subiquity-server-info.log'),
    Path('/var/log/installer/subiquity-client-debug.log'),
    Path('/var/log/installer/curtin-install.log'),
]
installer_dir = Path('/var/log/installer')
if installer_dir.is_dir():
    paths.extend(installer_dir.glob('*bootstrap*.log'))

interesting = re.compile(
    r'autoinstall|subiquity|cloud.?init|bootstrap|fatal|exception|error|traceback|validation',
    re.IGNORECASE,
)
sensitive = re.compile(r'password|token|secret|credential|private[_ -]?key', re.IGNORECASE)
for path in dict.fromkeys(paths):
    if not path.is_file():
        continue
    print(f'[{path}]')
    try:
        lines = path.read_text(errors='replace').splitlines()[-2000:]
    except OSError as exc:
        print(f'log unavailable: {type(exc).__name__}')
        continue
    matching = [line for line in lines if interesting.search(line)]
    if not matching:
        print('no matching diagnostic entries')
    for line in matching[-25:]:
        if sensitive.search(line):
            print('[redacted sensitive diagnostic line]')
        else:
            print(line[:500])
PY

path=/run/cloud-init/ds-identify.log
printf '\n--- %s ---\n' "$path"
if [[ -r "$path" ]]; then
    tail -n 100 "$path"
else
    printf 'not present\n'
fi

printf '\n--- Installed graphical system services ---\n'
systemctl --no-pager --full status localzet-installed-test.service display-manager.service gdm3.service 2>&1 || true
journalctl --boot --no-pager --unit=localzet-installed-test.service --unit=display-manager.service --unit=gdm3.service --lines=100 2>&1 || true

printf '\n--- Cloud-init status ---\n'
cloud-init status --long 2>&1 || true

printf '\n--- NoCloud devices ---\n'
blkid 2>&1 || true
ls -la /dev/disk/by-label 2>&1 || true

printf '\n--- Cloud-init service state ---\n'
systemctl show --no-pager --property=ActiveState,SubState,Result \
    cloud-init-local.service cloud-init.service 2>&1 || true
printf '\n--- Desktop bootstrap helper ---\n'
ls -l /usr/lib/localzet/install-desktop-bootstrap.sh 2>&1 || true
printf '\n=== END LOCALZET AUTOINSTALL DIAGNOSTICS ===\n'

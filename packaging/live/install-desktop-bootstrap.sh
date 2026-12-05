#!/usr/bin/env bash
set -euo pipefail

seed_dir="${1:-/var/lib/snapd/seed}"
snap_cmd="${2:-/usr/bin/snap}"
snap_dir="$seed_dir/snaps"
assertion_dir="$seed_dir/assertions"

"$snap_cmd" wait system seed.loaded
if "$snap_cmd" list ubuntu-desktop-bootstrap >/dev/null 2>&1; then
    exit 0
fi

shopt -s nullglob
snaps=("$snap_dir"/ubuntu-desktop-bootstrap_*.snap)
if [[ ${#snaps[@]} != 1 ]]; then
    echo "Expected one Ubuntu Desktop Bootstrap snap in $snap_dir" >&2
    exit 1
fi
snap_file="${snaps[0]}"
assertion_file="$assertion_dir/$(basename "${snap_file%.snap}").assert"
if [[ -L "$snap_file" || ! -f "$snap_file" || -L "$assertion_file" || ! -f "$assertion_file" ]]; then
    echo "Ubuntu Desktop Bootstrap seed files must be regular files" >&2
    exit 1
fi

"$snap_cmd" ack "$assertion_file"
"$snap_cmd" install --classic "$snap_file"
"$snap_cmd" list ubuntu-desktop-bootstrap >/dev/null

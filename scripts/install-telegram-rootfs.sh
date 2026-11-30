#!/usr/bin/env bash
# Engineering-only preloading into the target root, never the workstation.
set -Eeuo pipefail
trap 'printf "Telegram preload failed at line %s: %s\n" "$LINENO" "$BASH_COMMAND" >&2' ERR
[[ $EUID == 0 && "${LOCALZET_DISPOSABLE_VM:-}" == 1 && "${LOCALZET_EXPERIMENTAL_TELEGRAM:-}" == 1 && $# == 1 ]]
[[ "${LOCALZET_ARCHIVE_PROFILE:-}" == standard || "${LOCALZET_ARCHIVE_PROFILE:-}" == complete ]]
root="$(realpath -e -- "$1")"
[[ "$root" != / && -f "$root/var/lib/dpkg/status" && -x "$root/usr/bin/flatpak" ]]
# Ubuntu's package may initialize an empty system repository during its
# postinst. Accept that state, not an arbitrary preexisting installation.
app=org.telegram.desktop
flatpak() { chroot "$root" env LC_ALL=C /usr/bin/flatpak "$@"; }
echo "Telegram preload: inspecting target Flatpak installation"
test -z "$(flatpak list --system --columns=ref)" || { echo "Target already has deployed Flatpak refs" >&2; exit 2; }
remotes="$(flatpak remotes --system --columns=name)"
[[ -z "$remotes" || "$remotes" == flathub ]] || { echo "Unexpected target Flatpak remote" >&2; exit 2; }
flatpak remote-add --system --if-not-exists flathub https://dl.flathub.org/repo/flathub.flatpakrepo
echo "Telegram preload: verifying remote trust"
python3 - "$root/var/lib/flatpak/repo/config" <<'PY'
import configparser
import sys
config = configparser.ConfigParser(interpolation=None)
config.read(sys.argv[1])
remote = config['remote "flathub"']
assert remote.getboolean("gpg-verify"), "Unsigned Flathub remote"
assert remote["url"].rstrip("/") in {"https://dl.flathub.org/repo", "https://flathub.org/repo"}, "Unexpected Flathub URL"
PY
# Automated consent is scoped to an explicitly selected disposable build.
# No app runs as root. The runtime and extensions are deployed in the same transaction.
echo "Telegram preload: deploying signed app and runtime"
flatpak install --system --noninteractive --assumeyes --arch=x86_64 flathub "app/$app/x86_64/stable"
test "$(flatpak info --system --show-origin "$app")" = flathub
commit="$(flatpak info --system --show-commit "$app")"
[[ "$commit" =~ ^[a-f0-9]{64}$ ]]
runtime="$(flatpak info --system --show-runtime "$app")"
[[ "$runtime" =~ ^[a-zA-Z0-9._-]+/x86_64/[a-zA-Z0-9._-]+$ ]]
flatpak info --system "$runtime" >/dev/null
chroot "$root" test -f "/var/lib/flatpak/exports/share/applications/$app.desktop"
receipt="$root/usr/share/localzet/telegram-review"
install -d -m 0755 "$receipt/manifests"
printf 'ref\tcommit\torigin\n' > "$receipt/refs.tsv"
printf 'ref\tcommit\torigin\tversion\tlicense\tmanifest_sha256\tlicense_file_count\n' > "$receipt/provenance.tsv"
printf 'ref\tpath\tsha256\n' > "$receipt/licenses.tsv"
# Record every deployed app/runtime/extension, not just Telegram's top-level
# ref. Each pinned OSTree commit must retain its embedded rebuild manifest and
# the license texts installed by the Flathub build.
for kind in app runtime; do
    refs="$(flatpak list --system "--$kind" --columns=ref)"
    test -n "$refs"
    while IFS= read -r ref; do
        [[ -n "$ref" ]] || continue
        case "$ref" in "$kind/"*) ;; *) ref="$kind/$ref" ;; esac
        if [[ ! "$ref" =~ ^(app|runtime)/[a-zA-Z0-9._-]+/x86_64/[a-zA-Z0-9._-]+$ ]]; then
            printf 'Unexpected deployed %s ref: %q\n' "$kind" "$ref" >&2
            exit 2
        fi
        canonical="$(flatpak info --system --show-ref "$ref")"
        [[ "$canonical" == "$ref" ]]
        resolved="$(flatpak info --system --show-commit "$ref")"
        [[ "$resolved" =~ ^[a-f0-9]{64}$ ]]
        origin="$(flatpak info --system --show-origin "$ref")"
        [[ "$origin" == flathub ]]
        info="$(flatpak info --system "$ref")"
        version="$(awk -F: '$1 ~ /^[[:space:]]*Version[[:space:]]*$/ {sub(/^[[:space:]]*/, "", $2); print $2; exit}' <<< "$info")"
        license="$(awk -F: '$1 ~ /^[[:space:]]*License[[:space:]]*$/ {sub(/^[[:space:]]*/, "", $2); print $2; exit}' <<< "$info")"
        [[ -n "$version" ]] || version="${ref##*/}"
        [[ -n "$license" && "$license" != "unknown" && "$license" != "Unknown" ]]
        location="$(flatpak info --system --show-location "$ref")"
        [[ "$location" == /var/lib/flatpak/* && "$location" != *"/../"* && "$location" != *"/.." ]]
        files_root="$root$location/files"
        [[ -d "$files_root" ]]
        # The deployment's files/ directory is the payload root: it maps to
        # /app for application refs and /usr for runtime refs inside the sandbox.
        # On disk, manifest.json and share/licenses live directly beneath files/.
        payload_root="$files_root"
        manifest="$payload_root/manifest.json"
        license_root="$payload_root/share/licenses"
        if [[ ! -s "$manifest" || ! -d "$license_root" ]]; then
            printf 'Flatpak provenance payload incomplete: ref=%s commit=%s manifest_present=%s license_dir_present=%s\\n' \
                "$ref" "$resolved" "$([[ -s "$manifest" ]] && echo yes || echo no)" \
                "$([[ -d "$license_root" ]] && echo yes || echo no)" >&2
            if [[ ! -s "$manifest" ]]; then
                printf '%s\\n' '--- deployed Flatpak metadata ---' >&2
                sed -n '1,180p' "$root$location/metadata" >&2 || true
                printf '%s\\n' '--- Flatpak source subject ---' >&2
                printf '%s\\n' "$info" >&2
            fi
            exit 2
        fi
        if find "$license_root" -type l -print -quit | grep -q .; then
            echo "Symlinked Flatpak license entry is not accepted: $ref" >&2
            exit 2
        fi
        python3 - "$manifest" "$ref" <<'PY'
import json
import sys
from pathlib import Path
path = Path(sys.argv[1])
ref = sys.argv[2]
data = json.loads(path.read_text(encoding="utf-8"))
assert isinstance(data, dict), f"Invalid Flatpak manifest: {ref}"
modules = data.get("modules")
assert isinstance(modules, list) and modules, f"Missing source modules: {ref}"

def has_sources(value):
    if isinstance(value, dict):
        sources = value.get("sources")
        if isinstance(sources, list) and sources:
            return True
        return any(has_sources(item) for item in value.values())
    if isinstance(value, list):
        return any(has_sources(item) for item in value)
    return False

assert has_sources(data), f"Manifest has no rebuildable source entries: {ref}"
PY
        slug="$(printf '%s' "$ref" | tr '/.' '__')"
        cp -- "$manifest" "$receipt/manifests/$slug.json"
        manifest_sha="$(sha256sum "$manifest" | awk '{print $1}')"
        license_count=0
        while IFS= read -r -d '' license_file; do
            relative="${license_file#"$license_root"/}"
            [[ -n "$relative" && "$relative" != *$'\t'* && "$relative" != *$'\n'* &&
               "$relative" != /* && "$relative" != .. && "$relative" != ../* &&
               "$relative" != *"/../"* && "$relative" != */.. ]]
            digest="$(sha256sum "$license_file" | awk '{print $1}')"
            [[ "$digest" =~ ^[a-f0-9]{64}$ ]]
            printf '%s\t%s\t%s\n' "$ref" "$relative" "$digest" >> "$receipt/licenses.tsv"
            license_count=$((license_count + 1))
        done < <(find "$license_root" -type f -size +0c -print0 | sort -z)
        (( license_count > 0 ))
        printf '%s\t%s\t%s\n' "$ref" "$resolved" "$origin" >> "$receipt/refs.tsv"
        printf '%s\t%s\t%s\t%s\t%s\t%s\t%s\n' \
            "$ref" "$resolved" "$origin" "$version" "$license" "$manifest_sha" "$license_count" \
            >> "$receipt/provenance.tsv"
    done <<< "$refs"
done
grep -Fqx "$(printf 'app/%s/x86_64/stable\t%s\tflathub' "$app" "$commit")" "$receipt/refs.tsv"
grep -Fqx "$(printf 'runtime/%s' "$runtime")" <(cut -f1 "$receipt/refs.tsv")
flatpak info --system --show-permissions "$app" > "$receipt/permissions.txt"
flatpak info --system "$app" > "$receipt/app-info.txt"
printf '%s\n' "$commit" > "$receipt/app-commit"
cat "$receipt/refs.tsv"
echo "Recorded $(($(wc -l < "$receipt/provenance.tsv") - 1)) signed Flatpak refs with source manifests and license inventories"
du -sh "$root/var/lib/flatpak"
echo 'PASS: actual Telegram and all deployed runtimes preloaded with signed source/license receipts; redistribution remains subject to the gate'

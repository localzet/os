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
# The Freedesktop SDK's -extra branches include patent-restricted codecs.
# Keep the signed, ordinary Mesa GL fallback, but mask both optional -extra
# extension families before deployment; users can explicitly unmask later.
mask_gl='runtime/org.freedesktop.Platform.GL.default/x86_64/*-extra'
mask_codecs='runtime/org.freedesktop.Platform.codecs-extra/x86_64/*-extra'
flatpak mask --system "$mask_gl" "$mask_codecs"
mask_list="$(flatpak mask --system)"
grep -Fxq "$mask_gl" <<< "$mask_list"
grep -Fxq "$mask_codecs" <<< "$mask_list"
receipt="$root/usr/share/localzet/telegram-review"
[[ ! -e "$receipt" && ! -L "$receipt" ]]
install -d -m 0755 "$receipt/manifests" "$receipt/sources" "$receipt/infos" "$receipt/metadata"
printf '%s\n' "$mask_list" > "$receipt/masks.txt"
# Automated consent is scoped to an explicitly selected disposable build.
# No app runs as root. The runtime and permitted extensions are deployed.
echo "Telegram preload: deploying signed app and runtime"
flatpak install --system --noninteractive --assumeyes --arch=x86_64 flathub "app/$app/x86_64/stable"
test "$(flatpak info --system --show-origin "$app")" = flathub
commit="$(flatpak info --system --show-commit "$app")"
[[ "$commit" =~ ^[a-f0-9]{64}$ ]]
runtime="$(flatpak info --system --show-runtime "$app")"
[[ "$runtime" =~ ^[a-zA-Z0-9._-]+/x86_64/[a-zA-Z0-9._-]+$ ]]
flatpak info --system "$runtime" >/dev/null
extra_refs="$(flatpak list --system --runtime --columns=ref | grep -E '^(org\.freedesktop\.Platform\.GL\.default|org\.freedesktop\.Platform\.codecs-extra)/x86_64/.*-extra$' || true)"
[[ -z "$extra_refs" ]] || { printf 'Patent-restricted Flatpak extensions were installed despite masks:\n%s\n' "$extra_refs" >&2; exit 2; }
chroot "$root" test -f "/var/lib/flatpak/exports/share/applications/$app.desktop"
printf 'ref\tcommit\torigin\n' > "$receipt/refs.tsv"
printf 'ref\tcommit\torigin\tversion\tlicense\tmanifest_sha256\tlicense_file_count\n' > "$receipt/provenance.tsv"
printf 'ref\tpath\tsha256\n' > "$receipt/licenses.tsv"
# Record every deployed app/runtime/extension, not just Telegram's top-level
# ref. Flatpak apps and normal runtimes embed JSON manifests. The Freedesktop
# Mesa GL extension is a BuildStream output and publishes its source mapping
# through the signed OSTree subject plus the upstream Freedesktop SDK commit.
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
        license_root="$files_root/share/licenses"
        [[ -d "$license_root" ]]
        if find "$license_root" -type l -print -quit | grep -q .; then
            echo "Symlinked Flatpak license entry is not accepted: $ref" >&2
            exit 2
        fi
        slug="$(printf '%s' "$ref" | tr '/.' '__')"
        extension_id=""
        element_path=""
        case "$ref" in
            runtime/org.freedesktop.Platform.GL.default/x86_64/*)
                extension_id="org.freedesktop.Platform.GL.default"
                branch="${ref##*/}"
                case "$branch" in
                    *-extra) element_path="elements/flatpak-images/mesa-extra.bst" ;;
                    *) element_path="elements/flatpak-images/mesa.bst" ;;
                esac
                ;;
        esac
        manifest=""
        manifest_sha=""
        if [[ -n "$extension_id" ]]; then
            subject="$(awk -F: '$1 ~ /^[[:space:]]*Subject[[:space:]]*$/ {sub(/^[[:space:]]*/, "", $2); print $2; exit}' <<< "$info")"
            if [[ ! "$subject" =~ ([a-f0-9]{40})$ ]]; then
                printf 'BuildStream extension has no pinned Freedesktop SDK source commit: %s\n' "$ref" >&2
                exit 2
            fi
            source_commit="${BASH_REMATCH[1]}"
            api_base="https://gitlab.com/api/v4/projects/freedesktop-sdk%2Ffreedesktop-sdk"
            tmp_source="$(mktemp -d)"
            curl --fail --silent --show-error --location --proto '=https' --proto-redir '=https' \
                --max-time 45 "$api_base/repository/commits/$source_commit" \
                -o "$tmp_source/commit.json"
            python3 - "$tmp_source/commit.json" "$source_commit" <<'PY'
import json
import sys
from pathlib import Path
data = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
assert data.get("id") == sys.argv[2], "Freedesktop SDK commit identity mismatch"
PY
            encoded_element="${element_path//\//%2F}"
            manifest="$receipt/manifests/$slug.bst"
            curl --fail --silent --show-error --location --proto '=https' --proto-redir '=https' \
                --max-time 45 "$api_base/repository/files/$encoded_element/raw?ref=$source_commit" \
                -o "$manifest"
            grep -Fq 'kind: flatpak_image' "$manifest"
            grep -Fq "$extension_id" "$manifest"
            grep -Fq 'ExtensionOf' "$manifest"
            grep -Fq 'build-depends:' "$manifest"
            manifest_sha="$(sha256sum "$manifest" | awk '{print $1}')"
            metadata_file="$root$location/metadata"
            [[ -s "$metadata_file" ]]
            printf '%s\n' "$info" > "$receipt/infos/$slug.txt"
            cp -- "$metadata_file" "$receipt/metadata/$slug.ini"
            python3 - "$receipt/sources/$slug.json" "$ref" "$resolved" "$origin" \
                "$version" "$license" "$source_commit" "$element_path" "$manifest_sha" <<'PY'
import json
import sys
from pathlib import Path
out, ref, ostree_commit, origin, version, license_id, source_commit, element, element_sha = sys.argv[1:]
data = {
    "schema": "localzet.flatpak.buildstream.v1",
    "gitlab_commit_verified": True,
    "ref": ref,
    "ostree_commit": ostree_commit,
    "origin": origin,
    "version": version,
    "license": license_id,
    "source_repository": "https://gitlab.com/freedesktop-sdk/freedesktop-sdk",
    "source_commit": source_commit,
    "element": element,
    "element_sha256": element_sha,
}
Path(out).write_text(json.dumps(data, sort_keys=True, indent=2) + "\n", encoding="utf-8")
PY
            rm -rf -- "$tmp_source"
        else
            manifest="$files_root/manifest.json"
            if [[ ! -s "$manifest" ]]; then
                printf 'Flatpak source manifest missing: ref=%s commit=%s\n' "$ref" "$resolved" >&2
                sed -n '1,180p' "$root$location/metadata" >&2 || true
                printf '%s\n' "$info" >&2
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
            cp -- "$manifest" "$receipt/manifests/$slug.json"
            manifest_sha="$(sha256sum "$manifest" | awk '{print $1}')"
        fi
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
echo 'PASS: Telegram preloaded with signed source/license receipts; patent-restricted Flatpak codec extensions masked; redistribution remains subject to the gate'
 || true)"
[[ -z "$extra_refs" ]] || { printf 'Patent-restricted Flatpak extensions were installed despite masks:\\n%s\\n' "$extra_refs" >&2; exit 2; }
chroot "$root" test -f "/var/lib/flatpak/exports/share/applications/$app.desktop"
printf 'ref\tcommit\torigin\n' > "$receipt/refs.tsv"
printf 'ref\tcommit\torigin\tversion\tlicense\tmanifest_sha256\tlicense_file_count\n' > "$receipt/provenance.tsv"
printf 'ref\tpath\tsha256\n' > "$receipt/licenses.tsv"
# Record every deployed app/runtime/extension, not just Telegram's top-level
# ref. Flatpak apps and normal runtimes embed JSON manifests. The Freedesktop
# Mesa GL extension is a BuildStream output and publishes its source mapping
# through the signed OSTree subject plus the upstream Freedesktop SDK commit.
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
        license_root="$files_root/share/licenses"
        [[ -d "$license_root" ]]
        if find "$license_root" -type l -print -quit | grep -q .; then
            echo "Symlinked Flatpak license entry is not accepted: $ref" >&2
            exit 2
        fi
        slug="$(printf '%s' "$ref" | tr '/.' '__')"
        extension_id=""
        element_path=""
        case "$ref" in
            runtime/org.freedesktop.Platform.GL.default/x86_64/*)
                extension_id="org.freedesktop.Platform.GL.default"
                branch="${ref##*/}"
                case "$branch" in
                    *-extra) element_path="elements/flatpak-images/mesa-extra.bst" ;;
                    *) element_path="elements/flatpak-images/mesa.bst" ;;
                esac
                ;;
            runtime/org.freedesktop.Platform.codecs-extra/x86_64/*)
                extension_id="org.freedesktop.Platform.codecs-extra"
                element_path="elements/flatpak-images/platform-codecs-extra.bst"
                ;;
        esac
        manifest=""
        manifest_sha=""
        if [[ -n "$extension_id" ]]; then
            subject="$(awk -F: '$1 ~ /^[[:space:]]*Subject[[:space:]]*$/ {sub(/^[[:space:]]*/, "", $2); print $2; exit}' <<< "$info")"
            if [[ ! "$subject" =~ ([a-f0-9]{40})$ ]]; then
                printf 'BuildStream extension has no pinned Freedesktop SDK source commit: %s\n' "$ref" >&2
                exit 2
            fi
            source_commit="${BASH_REMATCH[1]}"
            api_base="https://gitlab.com/api/v4/projects/freedesktop-sdk%2Ffreedesktop-sdk"
            tmp_source="$(mktemp -d)"
            curl --fail --silent --show-error --location --proto '=https' --proto-redir '=https' \
                --max-time 45 "$api_base/repository/commits/$source_commit" \
                -o "$tmp_source/commit.json"
            python3 - "$tmp_source/commit.json" "$source_commit" <<'PY'
import json
import sys
from pathlib import Path
data = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
assert data.get("id") == sys.argv[2], "Freedesktop SDK commit identity mismatch"
PY
            encoded_element="${element_path//\//%2F}"
            manifest="$receipt/manifests/$slug.bst"
            curl --fail --silent --show-error --location --proto '=https' --proto-redir '=https' \
                --max-time 45 "$api_base/repository/files/$encoded_element/raw?ref=$source_commit" \
                -o "$manifest"
            grep -Fq 'kind: flatpak_image' "$manifest"
            grep -Fq "$extension_id" "$manifest"
            grep -Fq 'ExtensionOf' "$manifest"
            grep -Fq 'build-depends:' "$manifest"
            manifest_sha="$(sha256sum "$manifest" | awk '{print $1}')"
            metadata_file="$root$location/metadata"
            [[ -s "$metadata_file" ]]
            printf '%s\n' "$info" > "$receipt/infos/$slug.txt"
            cp -- "$metadata_file" "$receipt/metadata/$slug.ini"
            python3 - "$receipt/sources/$slug.json" "$ref" "$resolved" "$origin" \
                "$version" "$license" "$source_commit" "$element_path" "$manifest_sha" <<'PY'
import json
import sys
from pathlib import Path
out, ref, ostree_commit, origin, version, license_id, source_commit, element, element_sha = sys.argv[1:]
data = {
    "schema": "localzet.flatpak.buildstream.v1",
    "gitlab_commit_verified": True,
    "ref": ref,
    "ostree_commit": ostree_commit,
    "origin": origin,
    "version": version,
    "license": license_id,
    "source_repository": "https://gitlab.com/freedesktop-sdk/freedesktop-sdk",
    "source_commit": source_commit,
    "element": element,
    "element_sha256": element_sha,
}
Path(out).write_text(json.dumps(data, sort_keys=True, indent=2) + "\n", encoding="utf-8")
PY
            rm -rf -- "$tmp_source"
        else
            manifest="$files_root/manifest.json"
            if [[ ! -s "$manifest" ]]; then
                printf 'Flatpak source manifest missing: ref=%s commit=%s\n' "$ref" "$resolved" >&2
                sed -n '1,180p' "$root$location/metadata" >&2 || true
                printf '%s\n' "$info" >&2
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
            cp -- "$manifest" "$receipt/manifests/$slug.json"
            manifest_sha="$(sha256sum "$manifest" | awk '{print $1}')"
        fi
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

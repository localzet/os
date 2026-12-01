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
receipt="$root/usr/share/localzet/telegram-review"
[[ ! -e "$receipt" && ! -L "$receipt" ]]
install -d -m 0755 "$receipt/manifests" "$receipt/sources" "$receipt/infos" "$receipt/metadata"
printf '%s\n' "$mask_gl" "$mask_codecs" > "$receipt/masks.txt"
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

# A normal Mesa GL extension declares the Freedesktop runtime it extends.
# Flatpak may deploy that extension with GNOME Platform without separately
# deploying the declared base ref. Resolve the signed metadata and install
# that exact Flathub base runtime before recording every ref and its licenses.
gl_refs="$(flatpak list --system --runtime --columns=ref | grep -E '^org\.freedesktop\.Platform\.GL\.default/x86_64/[^[:space:]]+$' | grep -Ev -- '-extra$' || true)"
while IFS= read -r short_gl_ref; do
    [[ -n "$short_gl_ref" ]] || continue
    gl_ref="runtime/$short_gl_ref"
    gl_location="$(flatpak info --system --show-location "$gl_ref")"
    [[ "$gl_location" == /var/lib/flatpak/runtime/org.freedesktop.Platform.GL.default/x86_64/* ]]
    extension_metadata="$root$gl_location/metadata"
    [[ -s "$extension_metadata" ]]
    extension_info="$(python3 - "$extension_metadata" <<'PY'
import configparser
import sys
config = configparser.ConfigParser(interpolation=None)
if not config.read(sys.argv[1], encoding="utf-8"):
    raise SystemExit("Cannot read signed Mesa extension metadata")
name = config.get("Runtime", "name", fallback="")
base_ref = config.get("ExtensionOf", "ref", fallback="")
if name != "org.freedesktop.Platform.GL.default":
    raise SystemExit("Unexpected Mesa extension identity")
if not base_ref.startswith("runtime/org.freedesktop.Platform/x86_64/"):
    raise SystemExit("Unexpected Mesa extension base runtime")
print(name + "\t" + base_ref)
PY
)"
    IFS=$'\t' read -r extension_name base_ref <<< "$extension_info"
    [[ "$extension_name" == org.freedesktop.Platform.GL.default ]]
    [[ "$base_ref" =~ ^runtime/org\.freedesktop\.Platform/x86_64/[A-Za-z0-9._-]+$ ]]
    if ! flatpak info --system "$base_ref" >/dev/null 2>&1; then
        echo "Telegram preload: installing signed Mesa base runtime $base_ref"
        flatpak install --system --noninteractive --assumeyes --arch=x86_64 flathub "$base_ref"
    fi
    test "$(flatpak info --system --show-origin "$base_ref")" = flathub
    base_commit="$(flatpak info --system --show-commit "$base_ref")"
    [[ "$base_commit" =~ ^[a-f0-9]{64}$ ]]
    printf 'Telegram preload: verified signed base runtime %s at OSTree commit %s\n' "$base_ref" "$base_commit"
done <<< "$gl_refs"

extra_refs="$(flatpak list --system --runtime --columns=ref | grep -E '^(org\.freedesktop\.Platform\.GL\.default|org\.freedesktop\.Platform\.codecs-extra)/x86_64/.*-extra$' || true)"
[[ -z "$extra_refs" ]] || { printf 'Patent-restricted Flatpak extensions were installed despite masks:\n%s\n' "$extra_refs" >&2; exit 2; }
chroot "$root" test -f "/var/lib/flatpak/exports/share/applications/$app.desktop"
printf 'ref\tcommit\torigin\n' > "$receipt/refs.tsv"
printf 'ref\tcommit\torigin\tversion\tlicense\tmanifest_sha256\tlicense_file_count\n' > "$receipt/provenance.tsv"
printf 'ref\tpath\ttype\ttarget\tsha256\n' > "$receipt/licenses.tsv"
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
        license_count="$(python3 - "$files_root" "$license_root" "$ref" "$resolved" "$receipt/licenses.tsv" <<'PY'
import hashlib
import os
import stat
import sys
from pathlib import Path

files_root = Path(sys.argv[1])
license_root = Path(sys.argv[2])
ref = sys.argv[3]
commit = sys.argv[4]
receipt = Path(sys.argv[5])
ref_kind = ref.split("/", 1)[0]
mount_prefix = "/app" if ref_kind == "app" else "/usr" if ref_kind == "runtime" else None
if mount_prefix is None:
    raise SystemExit("Unknown Flatpak ref kind for license inventory")
if files_root.is_symlink() or not files_root.is_dir():
    raise SystemExit("Flatpak payload root is not a real directory")
root = files_root.resolve(strict=True)
cursor = files_root
for component in ("share", "licenses"):
    cursor = cursor / component
    if cursor.is_symlink():
        raise SystemExit("Symlinked license directory is not accepted")
if not license_root.is_dir():
    raise SystemExit("Flatpak license directory is missing")

entries = []
seen = set()

def onerror(error):
    raise error

# Flatpak files/ is mounted at /usr for runtimes and /app for apps; never resolve absolute links on the CI host.
def resolve_payload_file(path):
    try:
        pending = list(path.relative_to(files_root).parts)
        resolved_parts = []
        link_hops = 0
        while pending:
            part = pending.pop(0)
            if part in ("", "."):
                continue
            if part == "..":
                if not resolved_parts:
                    raise SystemExit("Flatpak license symlink escapes the ref root")
                resolved_parts.pop()
                continue
            candidate = root.joinpath(*resolved_parts, part)
            mode = candidate.lstat().st_mode
            if stat.S_ISLNK(mode):
                link_hops += 1
                if link_hops > 40:
                    raise SystemExit("Flatpak license symlink loop or excessive chain")
                link_target = os.readlink(candidate)
                if not link_target or "\t" in link_target or "\n" in link_target:
                    raise SystemExit("Malformed Flatpak license symlink")
                target_parts = list(Path(link_target).parts)
                if os.path.isabs(link_target):
                    if (link_target != mount_prefix
                            and not link_target.startswith(mount_prefix + "/")):
                        raise SystemExit("Absolute license target is outside this Flatpak ref mount")
                    target_relative = link_target[len(mount_prefix):].lstrip("/")
                    target_parts = list(Path(target_relative).parts)
                    resolved_parts = []
                pending = target_parts + pending
                continue
            if pending and not stat.S_ISDIR(mode):
                raise SystemExit("Flatpak license path traverses a non-directory")
            if not pending and not stat.S_ISREG(mode):
                raise SystemExit("Flatpak license target is not a regular file")
            resolved_parts.append(part)
        resolved = root.joinpath(*resolved_parts)
        if not resolved.is_file() or resolved.stat().st_size <= 0:
            relative = path.relative_to(files_root).as_posix()
            raise SystemExit(
                f"Flatpak license target is missing or empty: entry={relative!r} "
                f"resolved={resolved}"
            )
        return resolved
    except (OSError, RuntimeError, ValueError) as error:
        try:
            relative = path.relative_to(files_root).as_posix()
        except ValueError:
            relative = str(path)
        raise SystemExit(
            f"Cannot safely resolve Flatpak license entry {relative!r}: {error}"
        )


# Exact signed GNOME Platform 51 ref/commit only; all other empty notices fail closed.
EMPTY_BUILD_LICENSE_PLACEHOLDER = (
    "runtime/org.gnome.Platform/x86_64/51",
    "8aba85f0de529e165481ae5e7162643aae8b85ef3522e09680b7fb7fa277dcac",
    "share/licenses/freedesktop-sdk/zstd/build/LICENSE",
)
EMPTY_BUILD_LICENSE_PLACEHOLDERS = {
    EMPTY_BUILD_LICENSE_PLACEHOLDER,
    (
        "runtime/org.freedesktop.Platform/x86_64/26.08",
        "95c9b964fabab97a570f3f11660ff1590215c20a474b04bee37f15d7a394b631",
        "share/licenses/freedesktop-sdk/zstd/build/LICENSE",
    ),
}


def empty_build_license_placeholder(path):
    try:
        relative = path.relative_to(files_root).as_posix()
        if (ref, commit, relative) not in EMPTY_BUILD_LICENSE_PLACEHOLDERS:
            return False
        parts = path.relative_to(files_root).parts
        if (len(parts) != 6
                or parts[:3] != ("share", "licenses", "freedesktop-sdk")
                or parts[4:] != ("build", "LICENSE")
                or path.is_symlink()):
            return False
        if not stat.S_ISREG(path.lstat().st_mode) or path.stat().st_size != 0:
            return False
        cursor = files_root
        for component in parts[:4]:
            cursor = cursor / component
            if cursor.is_symlink() or not cursor.is_dir():
                return False
        component_root = files_root.joinpath(*parts[:4])
        for current, directories, filenames in os.walk(
            component_root, topdown=True, followlinks=False, onerror=onerror
        ):
            base = Path(current)
            for name in directories:
                directory = base / name
                if directory.is_symlink() or not directory.is_dir():
                    return False
            directories[:] = [name for name in directories if name != "build"]
            for name in filenames:
                candidate = base / name
                if candidate == path:
                    continue
                mode = candidate.lstat().st_mode
                if stat.S_ISLNK(mode):
                    candidate_resolved = resolve_payload_file(candidate)
                elif stat.S_ISREG(mode) and candidate.stat().st_size > 0:
                    candidate_resolved = candidate
                else:
                    continue
                if (candidate_resolved is not None and candidate_resolved.is_file()
                        and candidate_resolved.stat().st_size > 0):
                    return True
        return False
    except (OSError, RuntimeError, ValueError):
        return False

for current, directories, filenames in os.walk(
    license_root, topdown=True, followlinks=False, onerror=onerror
):
    base = Path(current)
    for name in directories:
        directory = base / name
        if directory.is_symlink() or not directory.is_dir():
            raise SystemExit(f"Unsafe license directory entry: {directory}")
    for name in filenames:
        path = base / name
        relative = path.relative_to(license_root).as_posix()
        if not relative or "\t" in relative or "\n" in relative:
            raise SystemExit("Invalid license path in Flatpak payload")
        if relative in seen:
            raise SystemExit("Duplicate Flatpak license path")
        seen.add(relative)
        mode = path.lstat().st_mode
        if stat.S_ISLNK(mode):
            target = os.readlink(path)
            if not target or "\t" in target or "\n" in target:
                raise SystemExit(f"Malformed Flatpak license symlink: {relative}")
            entry_type = "symlink"
            resolved = resolve_payload_file(path)
        elif stat.S_ISREG(mode):
            target = ""
            if path.stat().st_size == 0:
                if not empty_build_license_placeholder(path):
                    raise SystemExit(
                        f"Empty Flatpak license file is not an allowed pinned build placeholder: {relative}"
                    )
                entry_type = "empty-placeholder"
                resolved = path
            else:
                entry_type = "file"
                resolved = resolve_payload_file(path)
        else:
            raise SystemExit(f"Non-regular Flatpak license entry: {relative}")
        digest = hashlib.sha256(resolved.read_bytes()).hexdigest()
        entries.append((relative, entry_type, target, digest))

if not entries:
    raise SystemExit("Flatpak ref has no non-empty license inventory")
symlink_count = sum(1 for _, entry_type, _, _ in entries if entry_type == "symlink")
placeholder_count = sum(1 for _, entry_type, _, _ in entries if entry_type == "empty-placeholder")
print(
    f"Verified {len(entries)} license entries ({symlink_count} in-ref file symlinks, "
    f"{placeholder_count} pinned empty build placeholders)",
    file=sys.stderr,
)
with receipt.open("a", encoding="utf-8") as output:
    for relative, entry_type, target, digest in sorted(entries):
        output.write("\t".join((ref, relative, entry_type, target, digest)) + "\n")
print(len(entries))
PY
)"
        [[ "$license_count" =~ ^[0-9]+$ && "$license_count" -gt 0 ]]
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

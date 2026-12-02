#!/usr/bin/env bash
set -Eeuo pipefail

: "${USERNET_SOURCE_DIR:?USERNET_SOURCE_DIR must point to the checked-out UserNet source}"
: "${OUT_DIR:?OUT_DIR must point to the evidence output directory}"
: "${USERNET_SOURCE_COMMIT:?USERNET_SOURCE_COMMIT must be pinned}"

repo_root="$(realpath "$(dirname "$0")/../..")"
source_dir="$(realpath -e "$USERNET_SOURCE_DIR")"
out_dir="$(mkdir -p "$OUT_DIR" && realpath "$OUT_DIR")"
manifest="$repo_root/config/upstream/usernet.json"
compatibility="$repo_root/config/upstream/usernet-go-license-compatibility.json"

manifest_values_file="$out_dir/usernet-dependency-values.txt"
python3 - "$manifest" "$compatibility" "$USERNET_SOURCE_COMMIT" > "$manifest_values_file" <<'PY'
import json
import sys
from pathlib import Path
usernet = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
compat = json.loads(Path(sys.argv[2]).read_text(encoding="utf-8"))
tag_commit = usernet.get("source", {}).get("tag_commit")
build_commit = usernet.get("source_build", {}).get("commit")
if tag_commit != sys.argv[3] or build_commit != sys.argv[3]:
    raise SystemExit(
        "UserNet source commit does not match both source.tag_commit and source_build.commit "
        f"(tag={tag_commit!r}, build={build_commit!r}, requested={sys.argv[3]!r})"
    )
rows = usernet.get("source_build", {}).get("dependency_patches", [])
if len(rows) != 1:
    raise SystemExit("Expected exactly one pinned UserNet dependency patch")
row = rows[0]
replacement = compat.get("replacement", {})
patched = compat.get("patched_upstream", {})
if row.get("module") != patched.get("module") or row.get("version") != patched.get("version"):
    raise SystemExit("UserNet dependency patch and compatibility manifest disagree on Mihomo pin")
for key, expected in (
    ("source_commit", patched.get("source_commit")),
    ("patch_file", patched.get("patch_file")),
    ("patch_sha256", patched.get("patch_sha256")),
    ("replacement_module", replacement.get("module")),
    ("replacement_version", replacement.get("version")),
    ("replacement_commit", replacement.get("source_commit")),
    ("replacement_license", replacement.get("license")),
    ("replacement_license_sha256", replacement.get("license_sha256")),
):
    if row.get(key) != expected:
        raise SystemExit(f"UserNet dependency patch and compatibility manifest disagree on {key}")
values = [
    row["module"], row["version"], row["source_commit"], row["patch_file"], row["patch_sha256"],
    row["replacement_module"], row["replacement_version"], row["replacement_commit"],
    row["replacement_license"], row["replacement_license_sha256"],
]
print("\\n".join(values))
PY
mapfile -t fields < "$manifest_values_file"
[[ ${#fields[@]} -eq 10 ]] || {
  echo "Pinned UserNet dependency manifest produced an incomplete value set" >&2
  exit 1
}
module="${fields[0]}"
version="${fields[1]}"
source_commit="${fields[2]}"
patch_rel="${fields[3]}"
patch_sha="${fields[4]}"
replacement_module="${fields[5]}"
replacement_version="${fields[6]}"
replacement_commit="${fields[7]}"
replacement_license="${fields[8]}"
replacement_license_sha="${fields[9]}"
patch_file="$repo_root/$patch_rel"
actual_patch_sha="$(sha256sum "$patch_file" | awk '{print $1}')"
[[ "$actual_patch_sha" == "$patch_sha" ]] || {
  echo "Mihomo patch SHA-256 mismatch: expected $patch_sha, got $actual_patch_sha" >&2
  exit 1
}
[[ "$(git -C "$source_dir" rev-parse HEAD)" == "$USERNET_SOURCE_COMMIT" ]] || {
  echo "UserNet source commit changed before dependency patching" >&2
  exit 1
}

download_json="$out_dir/mihomo-module-download.json"
(cd "$source_dir/core" && go mod download -json "$module@$version") > "$download_json"
module_dir="$(python3 - "$download_json" "$module" "$version" "$source_commit" "https://github.com/MetaCubeX/mihomo.git" <<'PY'
import json
import subprocess
import sys
from pathlib import Path
data = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
module, version, expected_commit, repo_url = sys.argv[2:]
if data.get("Path") != module or data.get("Version") != version:
    raise SystemExit("Go module download returned an unexpected Mihomo module/version")
origin_hash = (data.get("Origin") or {}).get("Hash")
if origin_hash and origin_hash != expected_commit:
    raise SystemExit(f"Mihomo source commit mismatch: expected {expected_commit}, got {origin_hash}")
tag = f"refs/tags/{version}"
refs = subprocess.check_output(["git", "ls-remote", repo_url, tag, tag + "^{}"], text=True)
found = {line.split()[1]: line.split()[0] for line in refs.splitlines() if len(line.split()) == 2}
actual = found.get(tag + "^{}") or found.get(tag)
if actual != expected_commit:
    raise SystemExit(f"Mihomo Git tag commit mismatch: expected {expected_commit}, got {actual or 'missing'}")
if not data.get("Dir") or not Path(data["Dir"]).is_dir():
    raise SystemExit("Go module download did not produce a readable Mihomo source directory")
print(data["Dir"])
PY
)"
if [[ -z "$module_dir" || ! -s "$module_dir/go.mod" || ! -s "$module_dir/LICENSE" ]]; then
  echo "Pinned Mihomo source module is incomplete" >&2
  exit 1
fi

destination="$source_dir/core/third_party/mihomo"
case "$(realpath -m "$destination")/" in
  "$source_dir"/*) ;;
  *) echo "Refusing to write Mihomo source outside the pinned UserNet tree" >&2; exit 1 ;;
esac
rm -rf "$destination"
mkdir -p "$destination"
cp -a "$module_dir/." "$destination/"
chmod -R u+w "$destination"

grep -Fq "module github.com/metacubex/mihomo" "$destination/go.mod" || {
  echo "Pinned Mihomo module path mismatch" >&2; exit 1;
}
grep -Fq "github.com/rasky/go-lzo" "$destination/go.mod" || {
  echo "Expected original GPL-2.0-only go-lzo dependency is absent; re-review the upstream source" >&2
  exit 1
}
patch --dry-run -d "$destination" -p1 < "$patch_file"
patch -d "$destination" -p1 < "$patch_file"

# The replacement is a decoder-only BSD-3-Clause implementation. The exact
# module tag/commit and license text are independently checked below.
(
  cd "$destination"
  go mod edit -go=1.27.1 -toolchain=go1.27.4 \
    -droprequire=github.com/rasky/go-lzo \
    -require="$replacement_module@$replacement_version"
  go mod tidy
)
if grep -Fq "github.com/rasky/go-lzo" "$destination/go.mod" "$destination/go.sum"; then
  echo "GPL-2.0-only go-lzo remains in the patched Mihomo module manifests" >&2
  exit 1
fi
grep -Fq "$replacement_module $replacement_version" "$destination/go.mod" || {
  echo "Permissive LZO replacement is missing from patched Mihomo go.mod" >&2
  exit 1
}

replacement_download="$out_dir/lzo-module-download.json"
(cd "$destination" && go mod download -json "$replacement_module@$replacement_version") > "$replacement_download"
replacement_dir="$(python3 - "$replacement_download" "$replacement_module" "$replacement_version" "$replacement_commit" "https://github.com/go-compressions/lzo.git" <<'PY'
import json
import subprocess
import sys
from pathlib import Path
data = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
module, version, expected_commit, repo_url = sys.argv[2:]
if data.get("Path") != module or data.get("Version") != version:
    raise SystemExit("Go module download returned an unexpected LZO replacement module/version")
origin_hash = (data.get("Origin") or {}).get("Hash")
if origin_hash and origin_hash != expected_commit:
    raise SystemExit(f"LZO replacement source commit mismatch: expected {expected_commit}, got {origin_hash}")
tag = f"refs/tags/{version}"
refs = subprocess.check_output(["git", "ls-remote", repo_url, tag, tag + "^{}"], text=True)
found = {line.split()[1]: line.split()[0] for line in refs.splitlines() if len(line.split()) == 2}
actual = found.get(tag + "^{}") or found.get(tag)
if actual != expected_commit:
    raise SystemExit(f"LZO replacement Git tag commit mismatch: expected {expected_commit}, got {actual or 'missing'}")
if not data.get("Dir") or not Path(data["Dir"]).is_dir():
    raise SystemExit("Go module download did not produce a readable LZO replacement directory")
print(data["Dir"])
PY
)"
license_file="$replacement_dir/LICENSE"
actual_license_sha="$(sha256sum "$license_file" | awk '{print $1}')"
[[ "$actual_license_sha" == "$replacement_license_sha" ]] || {
  echo "Permissive LZO license SHA-256 mismatch: expected $replacement_license_sha, got $actual_license_sha" >&2
  exit 1
}
[[ "$replacement_license" == "BSD-3-Clause" ]] || {
  echo "Unexpected LZO replacement license: $replacement_license" >&2
  exit 1
}
# Exercise the exact pinned decoder on amd64 fast paths and its pure-Go fallback.
(
  cd "$replacement_dir"
  go mod verify
  go test ./...
  go test -tags purego ./...
)
cp "$destination/LICENSE" "$out_dir/mihomo-LICENSE"

# Use the exact patched Mihomo source as a local Go module replacement. This
# keeps the source patch visible in the source bundle and in Go build metadata.
(
  cd "$source_dir/core"
  go mod edit -go=1.27.1 -toolchain=go1.27.4 \
    -replace=github.com/metacubex/mihomo=./third_party/mihomo
  go mod tidy
  if go mod graph | grep -F "github.com/rasky/go-lzo"; then
    echo "GPL-2.0-only go-lzo remains in the resolved UserNet module graph" >&2
    exit 1
  fi
  grep -Fq "$replacement_module $replacement_version" go.mod || {
    echo "Permissive LZO replacement is missing from UserNet core/go.mod" >&2
    exit 1
  }
  if grep -Fq "github.com/rasky/go-lzo" go.mod; then
    echo "GPL-2.0-only go-lzo remains in UserNet core/go.mod" >&2
    exit 1
  fi
  go mod verify
)

python3 - "$out_dir/mihomo-source-manifest.json" "$destination" "$module" "$version" "$source_commit" "$patch_rel" "$patch_sha" "$replacement_module" "$replacement_version" "$replacement_commit" "$replacement_license" "$replacement_license_sha" <<'PY'
import hashlib
import json
import sys
from pathlib import Path
(target, source, module, version, source_commit, patch_file, patch_sha,
 replacement_module, replacement_version, replacement_commit, replacement_license,
 replacement_license_sha) = sys.argv[1:]
def sha(path):
    h = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()
source = Path(source)
data = {
    "module": module,
    "version": version,
    "source_commit": source_commit,
    "source_license": "GPL-3.0-only",
    "source_license_sha256": sha(source / "LICENSE"),
    "local_source_path": "core/third_party/mihomo",
    "patch_file": patch_file,
    "patch_sha256": patch_sha,
    "replacement_module": replacement_module,
    "replacement_version": replacement_version,
    "replacement_commit": replacement_commit,
    "replacement_license": replacement_license,
    "replacement_license_sha256": replacement_license_sha,
    "mihomo_go_mod_sha256": sha(source / "go.mod"),
    "mihomo_go_sum_sha256": sha(source / "go.sum"),
}
Path(target).write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
PY

cp "$destination/go.mod" "$out_dir/mihomo-go.mod"
cp "$destination/go.sum" "$out_dir/mihomo-go.sum"
cp "$source_dir/core/go.mod" "$out_dir/core-go.mod"
cp "$source_dir/core/go.sum" "$out_dir/core-go.sum"

echo "Prepared pinned Mihomo $version with BSD-3-Clause LZO decoder; GPL-2.0-only go-lzo removed."
\t' read -r module version source_commit patch_rel patch_sha replacement_module replacement_version replacement_commit replacement_license replacement_license_sha <<< "$manifest_values"

patch_file="$repo_root/$patch_rel"
actual_patch_sha="$(sha256sum "$patch_file" | awk '{print $1}')"
[[ "$actual_patch_sha" == "$patch_sha" ]] || {
  echo "Mihomo patch SHA-256 mismatch: expected $patch_sha, got $actual_patch_sha" >&2
  exit 1
}
[[ "$(git -C "$source_dir" rev-parse HEAD)" == "$USERNET_SOURCE_COMMIT" ]] || {
  echo "UserNet source commit changed before dependency patching" >&2
  exit 1
}

download_json="$out_dir/mihomo-module-download.json"
(cd "$source_dir/core" && go mod download -json "$module@$version") > "$download_json"
module_dir="$(python3 - "$download_json" "$module" "$version" "$source_commit" "https://github.com/MetaCubeX/mihomo.git" <<'PY'
import json
import subprocess
import sys
from pathlib import Path
data = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
module, version, expected_commit, repo_url = sys.argv[2:]
if data.get("Path") != module or data.get("Version") != version:
    raise SystemExit("Go module download returned an unexpected Mihomo module/version")
origin_hash = (data.get("Origin") or {}).get("Hash")
if origin_hash and origin_hash != expected_commit:
    raise SystemExit(f"Mihomo source commit mismatch: expected {expected_commit}, got {origin_hash}")
tag = f"refs/tags/{version}"
refs = subprocess.check_output(["git", "ls-remote", repo_url, tag, tag + "^{}"], text=True)
found = {line.split()[1]: line.split()[0] for line in refs.splitlines() if len(line.split()) == 2}
actual = found.get(tag + "^{}") or found.get(tag)
if actual != expected_commit:
    raise SystemExit(f"Mihomo Git tag commit mismatch: expected {expected_commit}, got {actual or 'missing'}")
if not data.get("Dir") or not Path(data["Dir"]).is_dir():
    raise SystemExit("Go module download did not produce a readable Mihomo source directory")
print(data["Dir"])
PY
)"
if [[ -z "$module_dir" || ! -s "$module_dir/go.mod" || ! -s "$module_dir/LICENSE" ]]; then
  echo "Pinned Mihomo source module is incomplete" >&2
  exit 1
fi

destination="$source_dir/core/third_party/mihomo"
case "$(realpath -m "$destination")/" in
  "$source_dir"/*) ;;
  *) echo "Refusing to write Mihomo source outside the pinned UserNet tree" >&2; exit 1 ;;
esac
rm -rf "$destination"
mkdir -p "$destination"
cp -a "$module_dir/." "$destination/"
chmod -R u+w "$destination"

grep -Fq "module github.com/metacubex/mihomo" "$destination/go.mod" || {
  echo "Pinned Mihomo module path mismatch" >&2; exit 1;
}
grep -Fq "github.com/rasky/go-lzo" "$destination/go.mod" || {
  echo "Expected original GPL-2.0-only go-lzo dependency is absent; re-review the upstream source" >&2
  exit 1
}
patch --dry-run -d "$destination" -p1 < "$patch_file"
patch -d "$destination" -p1 < "$patch_file"

# The replacement is a decoder-only BSD-3-Clause implementation. The exact
# module tag/commit and license text are independently checked below.
(
  cd "$destination"
  go mod edit -go=1.27.1 -toolchain=go1.27.4 \
    -droprequire=github.com/rasky/go-lzo \
    -require="$replacement_module@$replacement_version"
  go mod tidy
)
if grep -Fq "github.com/rasky/go-lzo" "$destination/go.mod" "$destination/go.sum"; then
  echo "GPL-2.0-only go-lzo remains in the patched Mihomo module manifests" >&2
  exit 1
fi
grep -Fq "$replacement_module $replacement_version" "$destination/go.mod" || {
  echo "Permissive LZO replacement is missing from patched Mihomo go.mod" >&2
  exit 1
}

replacement_download="$out_dir/lzo-module-download.json"
(cd "$destination" && go mod download -json "$replacement_module@$replacement_version") > "$replacement_download"
replacement_dir="$(python3 - "$replacement_download" "$replacement_module" "$replacement_version" "$replacement_commit" "https://github.com/go-compressions/lzo.git" <<'PY'
import json
import subprocess
import sys
from pathlib import Path
data = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
module, version, expected_commit, repo_url = sys.argv[2:]
if data.get("Path") != module or data.get("Version") != version:
    raise SystemExit("Go module download returned an unexpected LZO replacement module/version")
origin_hash = (data.get("Origin") or {}).get("Hash")
if origin_hash and origin_hash != expected_commit:
    raise SystemExit(f"LZO replacement source commit mismatch: expected {expected_commit}, got {origin_hash}")
tag = f"refs/tags/{version}"
refs = subprocess.check_output(["git", "ls-remote", repo_url, tag, tag + "^{}"], text=True)
found = {line.split()[1]: line.split()[0] for line in refs.splitlines() if len(line.split()) == 2}
actual = found.get(tag + "^{}") or found.get(tag)
if actual != expected_commit:
    raise SystemExit(f"LZO replacement Git tag commit mismatch: expected {expected_commit}, got {actual or 'missing'}")
if not data.get("Dir") or not Path(data["Dir"]).is_dir():
    raise SystemExit("Go module download did not produce a readable LZO replacement directory")
print(data["Dir"])
PY
)"
license_file="$replacement_dir/LICENSE"
actual_license_sha="$(sha256sum "$license_file" | awk '{print $1}')"
[[ "$actual_license_sha" == "$replacement_license_sha" ]] || {
  echo "Permissive LZO license SHA-256 mismatch: expected $replacement_license_sha, got $actual_license_sha" >&2
  exit 1
}
[[ "$replacement_license" == "BSD-3-Clause" ]] || {
  echo "Unexpected LZO replacement license: $replacement_license" >&2
  exit 1
}
# Exercise the exact pinned decoder on amd64 fast paths and its pure-Go fallback.
(
  cd "$replacement_dir"
  go mod verify
  go test ./...
  go test -tags purego ./...
)
cp "$destination/LICENSE" "$out_dir/mihomo-LICENSE"

# Use the exact patched Mihomo source as a local Go module replacement. This
# keeps the source patch visible in the source bundle and in Go build metadata.
(
  cd "$source_dir/core"
  go mod edit -go=1.27.1 -toolchain=go1.27.4 \
    -replace=github.com/metacubex/mihomo=./third_party/mihomo
  go mod tidy
  if go mod graph | grep -F "github.com/rasky/go-lzo"; then
    echo "GPL-2.0-only go-lzo remains in the resolved UserNet module graph" >&2
    exit 1
  fi
  grep -Fq "$replacement_module $replacement_version" go.mod || {
    echo "Permissive LZO replacement is missing from UserNet core/go.mod" >&2
    exit 1
  }
  if grep -Fq "github.com/rasky/go-lzo" go.mod; then
    echo "GPL-2.0-only go-lzo remains in UserNet core/go.mod" >&2
    exit 1
  fi
  go mod verify
)

python3 - "$out_dir/mihomo-source-manifest.json" "$destination" "$module" "$version" "$source_commit" "$patch_rel" "$patch_sha" "$replacement_module" "$replacement_version" "$replacement_commit" "$replacement_license" "$replacement_license_sha" <<'PY'
import hashlib
import json
import sys
from pathlib import Path
(target, source, module, version, source_commit, patch_file, patch_sha,
 replacement_module, replacement_version, replacement_commit, replacement_license,
 replacement_license_sha) = sys.argv[1:]
def sha(path):
    h = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()
source = Path(source)
data = {
    "module": module,
    "version": version,
    "source_commit": source_commit,
    "source_license": "GPL-3.0-only",
    "source_license_sha256": sha(source / "LICENSE"),
    "local_source_path": "core/third_party/mihomo",
    "patch_file": patch_file,
    "patch_sha256": patch_sha,
    "replacement_module": replacement_module,
    "replacement_version": replacement_version,
    "replacement_commit": replacement_commit,
    "replacement_license": replacement_license,
    "replacement_license_sha256": replacement_license_sha,
    "mihomo_go_mod_sha256": sha(source / "go.mod"),
    "mihomo_go_sum_sha256": sha(source / "go.sum"),
}
Path(target).write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
PY

cp "$destination/go.mod" "$out_dir/mihomo-go.mod"
cp "$destination/go.sum" "$out_dir/mihomo-go.sum"
cp "$source_dir/core/go.mod" "$out_dir/core-go.mod"
cp "$source_dir/core/go.sum" "$out_dir/core-go.sum"

echo "Prepared pinned Mihomo $version with BSD-3-Clause LZO decoder; GPL-2.0-only go-lzo removed."
\t' read -r module version source_commit patch_rel patch_sha replacement_module replacement_version replacement_commit replacement_license replacement_license_sha <<< "$manifest_values"

patch_file="$repo_root/$patch_rel"
actual_patch_sha="$(sha256sum "$patch_file" | awk '{print $1}')"
[[ "$actual_patch_sha" == "$patch_sha" ]] || {
  echo "Mihomo patch SHA-256 mismatch: expected $patch_sha, got $actual_patch_sha" >&2
  exit 1
}
[[ "$(git -C "$source_dir" rev-parse HEAD)" == "$USERNET_SOURCE_COMMIT" ]] || {
  echo "UserNet source commit changed before dependency patching" >&2
  exit 1
}

download_json="$out_dir/mihomo-module-download.json"
(cd "$source_dir/core" && go mod download -json "$module@$version") > "$download_json"
module_dir="$(python3 - "$download_json" "$module" "$version" "$source_commit" "https://github.com/MetaCubeX/mihomo.git" <<'PY'
import json
import subprocess
import sys
from pathlib import Path
data = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
module, version, expected_commit, repo_url = sys.argv[2:]
if data.get("Path") != module or data.get("Version") != version:
    raise SystemExit("Go module download returned an unexpected Mihomo module/version")
origin_hash = (data.get("Origin") or {}).get("Hash")
if origin_hash and origin_hash != expected_commit:
    raise SystemExit(f"Mihomo source commit mismatch: expected {expected_commit}, got {origin_hash}")
tag = f"refs/tags/{version}"
refs = subprocess.check_output(["git", "ls-remote", repo_url, tag, tag + "^{}"], text=True)
found = {line.split()[1]: line.split()[0] for line in refs.splitlines() if len(line.split()) == 2}
actual = found.get(tag + "^{}") or found.get(tag)
if actual != expected_commit:
    raise SystemExit(f"Mihomo Git tag commit mismatch: expected {expected_commit}, got {actual or 'missing'}")
if not data.get("Dir") or not Path(data["Dir"]).is_dir():
    raise SystemExit("Go module download did not produce a readable Mihomo source directory")
print(data["Dir"])
PY
)"
if [[ -z "$module_dir" || ! -s "$module_dir/go.mod" || ! -s "$module_dir/LICENSE" ]]; then
  echo "Pinned Mihomo source module is incomplete" >&2
  exit 1
fi

destination="$source_dir/core/third_party/mihomo"
case "$(realpath -m "$destination")/" in
  "$source_dir"/*) ;;
  *) echo "Refusing to write Mihomo source outside the pinned UserNet tree" >&2; exit 1 ;;
esac
rm -rf "$destination"
mkdir -p "$destination"
cp -a "$module_dir/." "$destination/"
chmod -R u+w "$destination"

grep -Fq "module github.com/metacubex/mihomo" "$destination/go.mod" || {
  echo "Pinned Mihomo module path mismatch" >&2; exit 1;
}
grep -Fq "github.com/rasky/go-lzo" "$destination/go.mod" || {
  echo "Expected original GPL-2.0-only go-lzo dependency is absent; re-review the upstream source" >&2
  exit 1
}
patch --dry-run -d "$destination" -p1 < "$patch_file"
patch -d "$destination" -p1 < "$patch_file"

# The replacement is a decoder-only BSD-3-Clause implementation. The exact
# module tag/commit and license text are independently checked below.
(
  cd "$destination"
  go mod edit -go=1.27.1 -toolchain=go1.27.4 \
    -droprequire=github.com/rasky/go-lzo \
    -require="$replacement_module@$replacement_version"
  go mod tidy
)
if grep -Fq "github.com/rasky/go-lzo" "$destination/go.mod" "$destination/go.sum"; then
  echo "GPL-2.0-only go-lzo remains in the patched Mihomo module manifests" >&2
  exit 1
fi
grep -Fq "$replacement_module $replacement_version" "$destination/go.mod" || {
  echo "Permissive LZO replacement is missing from patched Mihomo go.mod" >&2
  exit 1
}

replacement_download="$out_dir/lzo-module-download.json"
(cd "$destination" && go mod download -json "$replacement_module@$replacement_version") > "$replacement_download"
replacement_dir="$(python3 - "$replacement_download" "$replacement_module" "$replacement_version" "$replacement_commit" "https://github.com/go-compressions/lzo.git" <<'PY'
import json
import subprocess
import sys
from pathlib import Path
data = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
module, version, expected_commit, repo_url = sys.argv[2:]
if data.get("Path") != module or data.get("Version") != version:
    raise SystemExit("Go module download returned an unexpected LZO replacement module/version")
origin_hash = (data.get("Origin") or {}).get("Hash")
if origin_hash and origin_hash != expected_commit:
    raise SystemExit(f"LZO replacement source commit mismatch: expected {expected_commit}, got {origin_hash}")
tag = f"refs/tags/{version}"
refs = subprocess.check_output(["git", "ls-remote", repo_url, tag, tag + "^{}"], text=True)
found = {line.split()[1]: line.split()[0] for line in refs.splitlines() if len(line.split()) == 2}
actual = found.get(tag + "^{}") or found.get(tag)
if actual != expected_commit:
    raise SystemExit(f"LZO replacement Git tag commit mismatch: expected {expected_commit}, got {actual or 'missing'}")
if not data.get("Dir") or not Path(data["Dir"]).is_dir():
    raise SystemExit("Go module download did not produce a readable LZO replacement directory")
print(data["Dir"])
PY
)"
license_file="$replacement_dir/LICENSE"
actual_license_sha="$(sha256sum "$license_file" | awk '{print $1}')"
[[ "$actual_license_sha" == "$replacement_license_sha" ]] || {
  echo "Permissive LZO license SHA-256 mismatch: expected $replacement_license_sha, got $actual_license_sha" >&2
  exit 1
}
[[ "$replacement_license" == "BSD-3-Clause" ]] || {
  echo "Unexpected LZO replacement license: $replacement_license" >&2
  exit 1
}
# Exercise the exact pinned decoder on amd64 fast paths and its pure-Go fallback.
(
  cd "$replacement_dir"
  go mod verify
  go test ./...
  go test -tags purego ./...
)
cp "$destination/LICENSE" "$out_dir/mihomo-LICENSE"

# Use the exact patched Mihomo source as a local Go module replacement. This
# keeps the source patch visible in the source bundle and in Go build metadata.
(
  cd "$source_dir/core"
  go mod edit -go=1.27.1 -toolchain=go1.27.4 \
    -replace=github.com/metacubex/mihomo=./third_party/mihomo
  go mod tidy
  if go mod graph | grep -F "github.com/rasky/go-lzo"; then
    echo "GPL-2.0-only go-lzo remains in the resolved UserNet module graph" >&2
    exit 1
  fi
  grep -Fq "$replacement_module $replacement_version" go.mod || {
    echo "Permissive LZO replacement is missing from UserNet core/go.mod" >&2
    exit 1
  }
  if grep -Fq "github.com/rasky/go-lzo" go.mod; then
    echo "GPL-2.0-only go-lzo remains in UserNet core/go.mod" >&2
    exit 1
  fi
  go mod verify
)

python3 - "$out_dir/mihomo-source-manifest.json" "$destination" "$module" "$version" "$source_commit" "$patch_rel" "$patch_sha" "$replacement_module" "$replacement_version" "$replacement_commit" "$replacement_license" "$replacement_license_sha" <<'PY'
import hashlib
import json
import sys
from pathlib import Path
(target, source, module, version, source_commit, patch_file, patch_sha,
 replacement_module, replacement_version, replacement_commit, replacement_license,
 replacement_license_sha) = sys.argv[1:]
def sha(path):
    h = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()
source = Path(source)
data = {
    "module": module,
    "version": version,
    "source_commit": source_commit,
    "source_license": "GPL-3.0-only",
    "source_license_sha256": sha(source / "LICENSE"),
    "local_source_path": "core/third_party/mihomo",
    "patch_file": patch_file,
    "patch_sha256": patch_sha,
    "replacement_module": replacement_module,
    "replacement_version": replacement_version,
    "replacement_commit": replacement_commit,
    "replacement_license": replacement_license,
    "replacement_license_sha256": replacement_license_sha,
    "mihomo_go_mod_sha256": sha(source / "go.mod"),
    "mihomo_go_sum_sha256": sha(source / "go.sum"),
}
Path(target).write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
PY

cp "$destination/go.mod" "$out_dir/mihomo-go.mod"
cp "$destination/go.sum" "$out_dir/mihomo-go.sum"
cp "$source_dir/core/go.mod" "$out_dir/core-go.mod"
cp "$source_dir/core/go.sum" "$out_dir/core-go.sum"

echo "Prepared pinned Mihomo $version with BSD-3-Clause LZO decoder; GPL-2.0-only go-lzo removed."
\t' read -r module version source_commit patch_rel patch_sha replacement_module replacement_version replacement_commit replacement_license replacement_license_sha <<< "$manifest_values"

patch_file="$repo_root/$patch_rel"
actual_patch_sha="$(sha256sum "$patch_file" | awk '{print $1}')"
[[ "$actual_patch_sha" == "$patch_sha" ]] || {
  echo "Mihomo patch SHA-256 mismatch: expected $patch_sha, got $actual_patch_sha" >&2
  exit 1
}
[[ "$(git -C "$source_dir" rev-parse HEAD)" == "$USERNET_SOURCE_COMMIT" ]] || {
  echo "UserNet source commit changed before dependency patching" >&2
  exit 1
}

download_json="$out_dir/mihomo-module-download.json"
(cd "$source_dir/core" && go mod download -json "$module@$version") > "$download_json"
module_dir="$(python3 - "$download_json" "$module" "$version" "$source_commit" "https://github.com/MetaCubeX/mihomo.git" <<'PY'
import json
import subprocess
import sys
from pathlib import Path
data = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
module, version, expected_commit, repo_url = sys.argv[2:]
if data.get("Path") != module or data.get("Version") != version:
    raise SystemExit("Go module download returned an unexpected Mihomo module/version")
origin_hash = (data.get("Origin") or {}).get("Hash")
if origin_hash and origin_hash != expected_commit:
    raise SystemExit(f"Mihomo source commit mismatch: expected {expected_commit}, got {origin_hash}")
tag = f"refs/tags/{version}"
refs = subprocess.check_output(["git", "ls-remote", repo_url, tag, tag + "^{}"], text=True)
found = {line.split()[1]: line.split()[0] for line in refs.splitlines() if len(line.split()) == 2}
actual = found.get(tag + "^{}") or found.get(tag)
if actual != expected_commit:
    raise SystemExit(f"Mihomo Git tag commit mismatch: expected {expected_commit}, got {actual or 'missing'}")
if not data.get("Dir") or not Path(data["Dir"]).is_dir():
    raise SystemExit("Go module download did not produce a readable Mihomo source directory")
print(data["Dir"])
PY
)"
if [[ -z "$module_dir" || ! -s "$module_dir/go.mod" || ! -s "$module_dir/LICENSE" ]]; then
  echo "Pinned Mihomo source module is incomplete" >&2
  exit 1
fi

destination="$source_dir/core/third_party/mihomo"
case "$(realpath -m "$destination")/" in
  "$source_dir"/*) ;;
  *) echo "Refusing to write Mihomo source outside the pinned UserNet tree" >&2; exit 1 ;;
esac
rm -rf "$destination"
mkdir -p "$destination"
cp -a "$module_dir/." "$destination/"
chmod -R u+w "$destination"

grep -Fq "module github.com/metacubex/mihomo" "$destination/go.mod" || {
  echo "Pinned Mihomo module path mismatch" >&2; exit 1;
}
grep -Fq "github.com/rasky/go-lzo" "$destination/go.mod" || {
  echo "Expected original GPL-2.0-only go-lzo dependency is absent; re-review the upstream source" >&2
  exit 1
}
patch --dry-run -d "$destination" -p1 < "$patch_file"
patch -d "$destination" -p1 < "$patch_file"

# The replacement is a decoder-only BSD-3-Clause implementation. The exact
# module tag/commit and license text are independently checked below.
(
  cd "$destination"
  go mod edit -go=1.27.1 -toolchain=go1.27.4 \
    -droprequire=github.com/rasky/go-lzo \
    -require="$replacement_module@$replacement_version"
  go mod tidy
)
if grep -Fq "github.com/rasky/go-lzo" "$destination/go.mod" "$destination/go.sum"; then
  echo "GPL-2.0-only go-lzo remains in the patched Mihomo module manifests" >&2
  exit 1
fi
grep -Fq "$replacement_module $replacement_version" "$destination/go.mod" || {
  echo "Permissive LZO replacement is missing from patched Mihomo go.mod" >&2
  exit 1
}

replacement_download="$out_dir/lzo-module-download.json"
(cd "$destination" && go mod download -json "$replacement_module@$replacement_version") > "$replacement_download"
replacement_dir="$(python3 - "$replacement_download" "$replacement_module" "$replacement_version" "$replacement_commit" "https://github.com/go-compressions/lzo.git" <<'PY'
import json
import subprocess
import sys
from pathlib import Path
data = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
module, version, expected_commit, repo_url = sys.argv[2:]
if data.get("Path") != module or data.get("Version") != version:
    raise SystemExit("Go module download returned an unexpected LZO replacement module/version")
origin_hash = (data.get("Origin") or {}).get("Hash")
if origin_hash and origin_hash != expected_commit:
    raise SystemExit(f"LZO replacement source commit mismatch: expected {expected_commit}, got {origin_hash}")
tag = f"refs/tags/{version}"
refs = subprocess.check_output(["git", "ls-remote", repo_url, tag, tag + "^{}"], text=True)
found = {line.split()[1]: line.split()[0] for line in refs.splitlines() if len(line.split()) == 2}
actual = found.get(tag + "^{}") or found.get(tag)
if actual != expected_commit:
    raise SystemExit(f"LZO replacement Git tag commit mismatch: expected {expected_commit}, got {actual or 'missing'}")
if not data.get("Dir") or not Path(data["Dir"]).is_dir():
    raise SystemExit("Go module download did not produce a readable LZO replacement directory")
print(data["Dir"])
PY
)"
license_file="$replacement_dir/LICENSE"
actual_license_sha="$(sha256sum "$license_file" | awk '{print $1}')"
[[ "$actual_license_sha" == "$replacement_license_sha" ]] || {
  echo "Permissive LZO license SHA-256 mismatch: expected $replacement_license_sha, got $actual_license_sha" >&2
  exit 1
}
[[ "$replacement_license" == "BSD-3-Clause" ]] || {
  echo "Unexpected LZO replacement license: $replacement_license" >&2
  exit 1
}
# Exercise the exact pinned decoder on amd64 fast paths and its pure-Go fallback.
(
  cd "$replacement_dir"
  go mod verify
  go test ./...
  go test -tags purego ./...
)
cp "$destination/LICENSE" "$out_dir/mihomo-LICENSE"

# Use the exact patched Mihomo source as a local Go module replacement. This
# keeps the source patch visible in the source bundle and in Go build metadata.
(
  cd "$source_dir/core"
  go mod edit -go=1.27.1 -toolchain=go1.27.4 \
    -replace=github.com/metacubex/mihomo=./third_party/mihomo
  go mod tidy
  if go mod graph | grep -F "github.com/rasky/go-lzo"; then
    echo "GPL-2.0-only go-lzo remains in the resolved UserNet module graph" >&2
    exit 1
  fi
  grep -Fq "$replacement_module $replacement_version" go.mod || {
    echo "Permissive LZO replacement is missing from UserNet core/go.mod" >&2
    exit 1
  }
  if grep -Fq "github.com/rasky/go-lzo" go.mod; then
    echo "GPL-2.0-only go-lzo remains in UserNet core/go.mod" >&2
    exit 1
  fi
  go mod verify
)

python3 - "$out_dir/mihomo-source-manifest.json" "$destination" "$module" "$version" "$source_commit" "$patch_rel" "$patch_sha" "$replacement_module" "$replacement_version" "$replacement_commit" "$replacement_license" "$replacement_license_sha" <<'PY'
import hashlib
import json
import sys
from pathlib import Path
(target, source, module, version, source_commit, patch_file, patch_sha,
 replacement_module, replacement_version, replacement_commit, replacement_license,
 replacement_license_sha) = sys.argv[1:]
def sha(path):
    h = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()
source = Path(source)
data = {
    "module": module,
    "version": version,
    "source_commit": source_commit,
    "source_license": "GPL-3.0-only",
    "source_license_sha256": sha(source / "LICENSE"),
    "local_source_path": "core/third_party/mihomo",
    "patch_file": patch_file,
    "patch_sha256": patch_sha,
    "replacement_module": replacement_module,
    "replacement_version": replacement_version,
    "replacement_commit": replacement_commit,
    "replacement_license": replacement_license,
    "replacement_license_sha256": replacement_license_sha,
    "mihomo_go_mod_sha256": sha(source / "go.mod"),
    "mihomo_go_sum_sha256": sha(source / "go.sum"),
}
Path(target).write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
PY

cp "$destination/go.mod" "$out_dir/mihomo-go.mod"
cp "$destination/go.sum" "$out_dir/mihomo-go.sum"
cp "$source_dir/core/go.mod" "$out_dir/core-go.mod"
cp "$source_dir/core/go.sum" "$out_dir/core-go.sum"

echo "Prepared pinned Mihomo $version with BSD-3-Clause LZO decoder; GPL-2.0-only go-lzo removed."

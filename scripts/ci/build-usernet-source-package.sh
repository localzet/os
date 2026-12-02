#!/usr/bin/env bash
set -Eeuo pipefail

: "${USERNET_SOURCE_DIR:?USERNET_SOURCE_DIR must point to the checked-out UserNet source}"
: "${OUT_DIR:?OUT_DIR must point to the evidence output directory}"
: "${USERNET_SOURCE_COMMIT:?USERNET_SOURCE_COMMIT must be pinned}"
: "${USERNET_UPSTREAM_DEB_VERSION:?USERNET_UPSTREAM_DEB_VERSION must be pinned}"
: "${USERNET_DEB_VERSION:?USERNET_DEB_VERSION must be pinned}"

source_dir="$(realpath -e "$USERNET_SOURCE_DIR")"
out_dir="$(mkdir -p "$OUT_DIR" && realpath "$OUT_DIR")"
actual_commit="$(git -C "$source_dir" rev-parse HEAD)"
[[ "$actual_commit" == "$USERNET_SOURCE_COMMIT" ]] || {
  echo "UserNet source commit mismatch: expected $USERNET_SOURCE_COMMIT, got $actual_commit" >&2
  exit 1
}
status="$(git -C "$source_dir" status --porcelain --untracked-files=all)"
python3 - "$status" "$source_dir" <<'PY'
import sys
from pathlib import Path

lines = sys.argv[1].splitlines()
source_dir = Path(sys.argv[2])
tracked_expected = {
    " M core/go.mod",
    " M core/go.sum",
    " M lib/common/file.dart",
    " M test/common/file_test.dart",
    " M lib/providers/actions/clash_providers.dart",
}
optional_generated = {"?? services/helper/Cargo.lock"}
allowed = tracked_expected | optional_generated
unexpected = [
    line for line in lines
    if line not in allowed and not line.startswith("?? core/third_party/mihomo/")
]
missing = tracked_expected - set(lines)
if unexpected or missing:
    print("Unexpected UserNet source modifications; only the pinned Go manifests, reviewed Localzet patches, and exact Mihomo source copy are allowed:", file=sys.stderr)
    print("\\n".join(unexpected + sorted(missing)), file=sys.stderr)
    raise SystemExit(1)
mihomo = source_dir / "core/third_party/mihomo"
for relative in (
    "go.mod", "go.sum", "LICENSE",
    "transport/openvpn/lzo.go", "transport/openvpn/lzo_compat_test.go",
):
    path = mihomo / relative
    if not path.is_file() or path.stat().st_size == 0:
        raise SystemExit(f"Patched Mihomo source is missing required file: {path}")
lockfile = source_dir / "services/helper/Cargo.lock"
if not lockfile.is_file() or lockfile.stat().st_size == 0:
    raise SystemExit("Generated Rust Cargo.lock is missing or empty")
PY

repo_root="$(realpath "$(dirname "$0")/../..")"
localzet_patch_file="$repo_root/patches/usernet/0001-localzet-runtime-race-fixes.patch"
localzet_patch_manifest="$repo_root/config/upstream/usernet.json"
localzet_patch_sha="$(sha256sum "$localzet_patch_file" | awk '{print $1}')"
localzet_patch_expected_sha="$(python3 - "$localzet_patch_manifest" <<'PY'
import json, re, sys
from pathlib import Path
manifest = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
records = manifest.get("source_build", {}).get("localzet_patches", [])
matches = [row for row in records
           if isinstance(row, dict) and row.get("file") == "patches/usernet/0001-localzet-runtime-race-fixes.patch"]
if len(matches) != 1:
    raise SystemExit("Expected exactly one pinned Localzet UserNet patch in the source manifest")
digest = matches[0].get("sha256", "")
if not re.fullmatch(r"[a-f0-9]{64}", digest):
    raise SystemExit("Localzet UserNet patch manifest SHA-256 is invalid")
print(digest)
PY
)"
[[ "$localzet_patch_sha" == "$localzet_patch_expected_sha" ]] || {
  echo "Unexpected Localzet UserNet source patch hash: expected $localzet_patch_expected_sha, got $localzet_patch_sha" >&2
  exit 1
}
git -C "$source_dir" apply --reverse --check "$localzet_patch_file"
git -C "$source_dir" diff --check
cp "$localzet_patch_file" "$out_dir/0001-localzet-runtime-race-fixes.patch"

mihomo_dir="$source_dir/core/third_party/mihomo"
mihomo_source_manifest="$out_dir/mihomo-source-manifest.json"
mihomo_patch_file="$repo_root/patches/usernet/0002-mihomo-permissive-lzo-decoder.patch"
test -s "$mihomo_source_manifest" || { echo "Pinned Mihomo source manifest is missing" >&2; exit 1; }
test -s "$mihomo_patch_file" || { echo "Pinned Mihomo LZO patch is missing" >&2; exit 1; }
mihomo_patch_sha="$(sha256sum "$mihomo_patch_file" | awk '{print $1}')"
mihomo_patch_expected_sha="$(python3 - "$repo_root/config/upstream/usernet.json" <<'PY'
import json, re, sys
from pathlib import Path
manifest = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
records = manifest.get("source_build", {}).get("dependency_patches", [])
if len(records) != 1:
    raise SystemExit("Expected exactly one pinned Mihomo dependency patch")
digest = records[0].get("patch_sha256", "")
if not re.fullmatch(r"[a-f0-9]{64}", digest):
    raise SystemExit("Mihomo dependency patch SHA-256 is invalid")
print(digest)
PY
)"
[[ "$mihomo_patch_sha" == "$mihomo_patch_expected_sha" ]] || {
  echo "Mihomo LZO patch hash mismatch: expected $mihomo_patch_expected_sha, got $mihomo_patch_sha" >&2
  exit 1
}
python3 - "$mihomo_source_manifest" "$mihomo_dir" "$mihomo_patch_sha" <<'PY'
import json, sys
from pathlib import Path
manifest = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
source = Path(sys.argv[2])
if manifest.get("module") != "github.com/metacubex/mihomo" or manifest.get("version") != "v1.19.33":
    raise SystemExit("Unexpected patched Mihomo source module/version")
if manifest.get("source_commit") != "3f27ef39f8c96bbfbc8b0b9bb10f5c9ef60149d8":
    raise SystemExit("Unexpected pinned Mihomo source commit")
if manifest.get("patch_sha256") != sys.argv[3]:
    raise SystemExit("Patched Mihomo source manifest has a different patch SHA-256")
if manifest.get("replacement_module") != "github.com/go-compressions/lzo" or manifest.get("replacement_version") != "v0.4.1":
    raise SystemExit("Unexpected permissive LZO replacement module/version")
if "github.com/rasky/go-lzo" in (source / "go.mod").read_text(encoding="utf-8"):
    raise SystemExit("GPL-2.0-only go-lzo remains in the local Mihomo module")
PY
cp "$mihomo_source_manifest" "$out_dir/mihomo-source-manifest.json"
cp "$mihomo_dir/go.mod" "$out_dir/mihomo-go.mod"
cp "$mihomo_dir/go.sum" "$out_dir/mihomo-go.sum"

export TZ=UTC
export LC_ALL=C.UTF-8
export SOURCE_DATE_EPOCH="$(git -C "$source_dir" show -s --format=%ct HEAD)"
mkdir -p "$out_dir/licenses" "$out_dir/package-root" "$out_dir/control" "$out_dir/source"

cd "$source_dir"

test -s LICENSE
test -s pubspec.yaml
test -s pubspec.lock
test -s core/go.mod
test -s core/go.sum
test -s core/third_party/mihomo/go.mod
test -s core/third_party/mihomo/go.sum
test -s services/helper/Cargo.toml
[[ "$(awk '$1 == "go" { print $2 }' core/go.mod)" == "1.27.1" ]] || {
  echo "Expected Go 1.27.1 after the permissive decoder replacement" >&2; exit 1;
}
[[ "$(awk '$1 == "toolchain" { print $2 }' core/go.mod)" == "go1.27.4" ]] || {
  echo "Expected the patched Go 1.27.4 toolchain directive" >&2; exit 1;
}
awk '$1 == "github.com/gobwas/ws" && $2 == "v1.5.0" { ok=1 } END { exit !ok }' core/go.mod || {
  echo "Expected github.com/gobwas/ws v1.5.0 (GO-2026-6940)" >&2; exit 1;
}
awk '$1 == "replace" && $2 == "github.com/metacubex/mihomo" && $3 == "=>" && $4 == "./third_party/mihomo" { ok=1 } END { exit !ok }' core/go.mod || {
  echo "Expected the pinned local Mihomo source replacement" >&2; exit 1;
}
if grep -Fq 'github.com/rasky/go-lzo' core/go.mod core/go.sum core/third_party/mihomo/go.mod core/third_party/mihomo/go.sum; then
  echo "GPL-2.0-only go-lzo remains in the UserNet/Mihomo Go manifests" >&2; exit 1;
fi
grep -Fq 'github.com/go-compressions/lzo v0.4.1' core/go.mod
grep -Fq 'github.com/go-compressions/lzo v0.4.1' core/third_party/mihomo/go.mod
if awk '$1 == "github.com/gobwas/ws" && $2 == "v1.4.0" { found=1 } END { exit !found }' core/go.mod; then
  echo "Vulnerable github.com/gobwas/ws v1.4.0 remains in go.mod" >&2; exit 1;
fi
(cd core && go mod verify)
(cd core/third_party/mihomo && go test ./transport/openvpn)

go_mod_sha="$(sha256sum core/go.mod | awk '{print $1}')"
go_sum_sha="$(sha256sum core/go.sum | awk '{print $1}')"
mihomo_go_mod_sha="$(sha256sum core/third_party/mihomo/go.mod | awk '{print $1}')"
mihomo_go_sum_sha="$(sha256sum core/third_party/mihomo/go.sum | awk '{print $1}')"
git -C "$source_dir" diff -- core/go.mod core/go.sum lib/common/file.dart test/common/file_test.dart lib/providers/actions/clash_providers.dart > "$out_dir/source-patches.patch"
test -s "$out_dir/source-patches.patch"
source_patch_sha="$(sha256sum "$out_dir/source-patches.patch" | awk '{print $1}')"
cp core/go.mod "$out_dir/core-go.mod"
cp core/go.sum "$out_dir/core-go.sum"
cp core/third_party/mihomo/go.mod "$out_dir/mihomo-go.mod"
cp core/third_party/mihomo/go.sum "$out_dir/mihomo-go.sum"

# The pinned upstream tag has no Cargo.lock. Generate it once, use it for the
# build, and ship that exact lockfile with the corresponding source bundle.
if [[ ! -s services/helper/Cargo.lock ]]; then
  (cd services/helper && cargo generate-lockfile)
fi
cargo_lock_sha_before="$(sha256sum services/helper/Cargo.lock | awk '{print $1}')"
cp services/helper/Cargo.lock "$out_dir/Cargo.lock"

flutter pub get --enforce-lockfile
flutter pub deps --json > "$out_dir/flutter-deps.json"
flutter_root="$(cd "$(dirname "$(readlink -f "$(command -v flutter)")")/.." && pwd)"
python3 "$repo_root/scripts/ci/flutter-license-report.py" \
  --lockfile "$source_dir/pubspec.lock" \
  --package-config "$source_dir/.dart_tool/package_config.json" \
  --project-root "$source_dir" \
  --flutter-root "$flutter_root" \
  --output "$out_dir/flutter-licenses.txt" \
  --review-output "$out_dir/flutter-license-review.json"

go install github.com/google/go-licenses@v1.6.0
(
  cd core
  # The first-party module is covered by the pinned UserNet GPL-3.0-only LICENSE.
  # MetaCubeX/chacha v0.1.5 has supplemental post-tag MIT evidence in the manifest.
  # --ignore excludes only those packages; dependencies imported by them remain checked.
  go-licenses report --ignore=core --ignore=github.com/metacubex/chacha ./... > "$out_dir/go-licenses.csv"
  go-licenses save --ignore=core --ignore=github.com/metacubex/chacha --save_path "$out_dir/licenses/go" ./...
)

python3 "$repo_root/scripts/ci/audit-usernet-licenses.py" \
  "$out_dir/cargo-metadata.json" \
  "$out_dir/go-licenses.csv" \
  "$out_dir/flutter-licenses.txt" \
  "$source_dir/pubspec.lock" \
  "$source_dir/services/helper" \
  "$out_dir/licenses" \
  "$source_dir/LICENSE" \
  "$out_dir/flutter-license-review.json" \
  "$repo_root/config/upstream/usernet-go-license-overrides.json" \
  "$repo_root/config/upstream/usernet-go-license-compatibility.json"

# This invokes the pinned Go and Rust build hooks and the upstream Linux DEB packager.
dart setup.dart linux --env stable --targets deb --arch amd64

deb="$source_dir/dist/UserNet-linux-amd64.deb"
test -s "$deb" || {
  echo "Expected upstream source-built DEB not found: $deb" >&2
  find "$source_dir/dist" -maxdepth 2 -type f -print >&2 || true
  exit 1
}

package_name="$(dpkg-deb -f "$deb" Package)"
package_version="$(dpkg-deb -f "$deb" Version)"
package_arch="$(dpkg-deb -f "$deb" Architecture)"
[[ "$package_name" == "usernet" ]] || { echo "Unexpected package name: $package_name" >&2; exit 1; }
[[ "$package_version" == "$USERNET_UPSTREAM_DEB_VERSION" ]] || { echo "Unexpected upstream UserNet DEB version: $package_version" >&2; exit 1; }
dpkg --compare-versions "$USERNET_DEB_VERSION" gt "$USERNET_UPSTREAM_DEB_VERSION" || {
  echo "Localzet security build version must sort newer than the upstream package" >&2; exit 1;
}
[[ "$package_arch" == "amd64" ]] || { echo "Unexpected UserNet architecture: $package_arch" >&2; exit 1; }

pkg_root="$out_dir/package-root"
dpkg-deb -R "$deb" "$pkg_root"
python3 - "$pkg_root/DEBIAN/control" "$USERNET_DEB_VERSION" <<'PY'
from pathlib import Path
import re, sys
path, version = Path(sys.argv[1]), sys.argv[2]
text = path.read_text(encoding="utf-8")
matches = re.findall(r"(?m)^Version: .+$", text)
if len(matches) != 1:
    raise SystemExit("Expected exactly one Debian Version field")
text = re.sub(r"(?m)^Version: .+$", "Version: " + version, text)
path.write_text(text, encoding="utf-8")
PY
package_version="$USERNET_DEB_VERSION"
doc_dir="$pkg_root/usr/share/doc/usernet"
mkdir -p "$doc_dir/third-party"
core_binary="$pkg_root/opt/UserNet/FlClashCore"
test -x "$core_binary" || {
  echo "Source-built FlClashCore binary is missing" >&2
  exit 1
}
go version -m "$core_binary" > "$out_dir/FlClashCore-buildinfo.txt"
go_lzo_module="github.com/rasky/go-lzo"
go_lzo_replacement_module="github.com/go-compressions/lzo"
go_lzo_replacement_version="v0.4.1"
if grep -Fq "$go_lzo_module" "$out_dir/FlClashCore-buildinfo.txt"; then
  echo "GPL-2.0-only go-lzo remains linked into FlClashCore" >&2
  cat "$out_dir/FlClashCore-buildinfo.txt" >&2
  exit 1
fi
# `go version -m` emits tab-separated columns, not space-separated text.
# Require the exact permissive decoder module/version in the actual binary.
awk -v module="$go_lzo_replacement_module" -v version="$go_lzo_replacement_version" \
  '$1 == "dep" && $2 == module && $3 == version { found=1 } END { exit !found }' \
  "$out_dir/FlClashCore-buildinfo.txt" || {
  echo "The BSD-3-Clause LZO replacement is not present in FlClashCore build info" >&2
  cat "$out_dir/FlClashCore-buildinfo.txt" >&2
  exit 1
}
core_buildinfo_sha="$(sha256sum "$out_dir/FlClashCore-buildinfo.txt" | awk '{print $1}')"
cp "$out_dir/FlClashCore-buildinfo.txt" "$doc_dir/third-party/FlClashCore-buildinfo.txt"
cp "$source_dir/LICENSE" "$doc_dir/LICENSE"
cp "$out_dir/licenses/THIRD-PARTY-NOTICES.md" "$doc_dir/THIRD-PARTY-NOTICES.md"
cp "$out_dir/licenses/license-review.json" "$doc_dir/third-party/license-review.json"
cp "$out_dir/flutter-licenses.txt" "$doc_dir/third-party/flutter-licenses.txt"
cp "$out_dir/flutter-license-review.json" "$doc_dir/third-party/flutter-license-review.json"
cp "$out_dir/go-licenses.csv" "$doc_dir/third-party/go-licenses.csv"
cp "$out_dir/licenses/go-license-overrides.json" "$doc_dir/third-party/go-license-overrides.json"
cp "$out_dir/licenses/go-license-compatibility.json" "$doc_dir/third-party/go-license-compatibility.json"
cp "$out_dir/cargo-metadata.json" "$doc_dir/third-party/cargo-metadata.json"
cp "$out_dir/flutter-deps.json" "$doc_dir/third-party/flutter-deps.json"
cp "$out_dir/core-go.mod" "$doc_dir/third-party/core-go.mod"
cp "$out_dir/core-go.sum" "$doc_dir/third-party/core-go.sum"
cp "$out_dir/mihomo-go.mod" "$doc_dir/third-party/mihomo-go.mod"
cp "$out_dir/mihomo-go.sum" "$doc_dir/third-party/mihomo-go.sum"
cp "$out_dir/mihomo-source-manifest.json" "$doc_dir/third-party/mihomo-source-manifest.json"
cp "$out_dir/source-patches.patch" "$doc_dir/third-party/source-patches.patch"
cp "$localzet_patch_file" "$doc_dir/third-party/0001-localzet-runtime-race-fixes.patch"
cp "$mihomo_patch_file" "$doc_dir/third-party/0002-mihomo-permissive-lzo-decoder.patch"
cp -a "$out_dir/licenses/go/." "$doc_dir/third-party/go/"
cp -a "$out_dir/licenses/rust/." "$doc_dir/third-party/rust/"

# Correct the upstream package's descriptive SPDX claim: the checked-in
# UserNet LICENSE is GPL-3.0-only, not GPL-3.0-or-later.
python3 - "$pkg_root/DEBIAN/control" <<'PY'
from pathlib import Path
import sys
p = Path(sys.argv[1])
text = p.read_text(encoding="utf-8")
text = text.replace("Project license: GPL-3.0-or-later.", "Project license: GPL-3.0-only.")
p.write_text(text, encoding="utf-8")
PY

cat > "$doc_dir/copyright" <<EOF
Format: https://www.debian.org/doc/packaging-manuals/copyright-format/1.0/
Upstream-Name: UserNet
Source: https://github.com/localzet/UserNet/tree/$USERNET_SOURCE_COMMIT

Files: *
Copyright: 2026 UserNet contributors
License: GPL-3.0-only
 The UserNet source is distributed under the GNU General Public License
 version 3 only. The complete license text follows.


Files: opt/UserNet/*
Copyright: Various copyright holders
License: mixed
 The bundled Flutter, Go and Rust dependencies are individually licensed.
 Their inventory is in /usr/share/doc/usernet/THIRD-PARTY-NOTICES.md and
 full license evidence is included in /usr/share/doc/usernet/third-party/.
EOF
sed 's/^/ /' "$source_dir/LICENSE" >> "$doc_dir/copyright"

# DEP5 Files patterns are relative to the package root, never absolute.
if grep -nE '^Files: /' "$doc_dir/copyright"; then
  echo "Debian copyright contains an invalid absolute Files pattern" >&2
  exit 1
fi
grep -Fxq 'Files: opt/UserNet/*' "$doc_dir/copyright" || {
  echo "Debian copyright is missing the compiled application component mapping" >&2
  exit 1
}

cargo_lock_sha_after="$(sha256sum "$source_dir/services/helper/Cargo.lock" | awk '{print $1}')"
[[ "$cargo_lock_sha_before" == "$cargo_lock_sha_after" ]] || {
  echo "Cargo.lock changed during the build; the source mapping is not stable" >&2
  exit 1
}

flutter_license_review_sha="$(sha256sum "$out_dir/flutter-license-review.json" | awk '{print $1}')"
python3 - "$doc_dir/source-build.json" "$source_dir" "$USERNET_SOURCE_COMMIT" "$USERNET_DEB_VERSION" "$cargo_lock_sha_after" "$USERNET_UPSTREAM_DEB_VERSION" "$go_mod_sha" "$go_sum_sha" "$source_patch_sha" "$flutter_license_review_sha" "$localzet_patch_sha" "$mihomo_go_mod_sha" "$mihomo_go_sum_sha" "$mihomo_source_manifest" <<'PY'
import hashlib, json, subprocess, sys
from pathlib import Path
target, source, commit, version, cargo_sha, upstream_version, go_mod_sha, go_sum_sha, patch_sha, flutter_license_review_sha, localzet_patch_sha, mihomo_go_mod_sha, mihomo_go_sum_sha, mihomo_manifest_path = sys.argv[1:]
def sha(path):
    h=hashlib.sha256()
    with open(path,'rb') as f:
        for chunk in iter(lambda:f.read(1024*1024),b''):
            h.update(chunk)
    return h.hexdigest()
def run(*args):
    return subprocess.check_output(args, text=True).strip()
mihomo_manifest = json.loads(Path(mihomo_manifest_path).read_text(encoding="utf-8"))
data = {
  "repository": "https://github.com/localzet/UserNet",
  "source_commit": commit,
  "source_version": "0.5.12+2026110805",
  "upstream_debian_package_version": upstream_version,
  "debian_package_version": version,
  "build_command": "dart setup.dart linux --env stable --targets deb --arch amd64",
  "security_patches": [
    {"id": "GO-2026-6940", "module": "github.com/gobwas/ws", "from": "v1.4.0", "to": "v1.5.0"},
    {"id": "GO-2026-6859", "component": "Go standard library", "from": "go1.27.3", "to": "go1.27.4"}
  ],
  "localzet_patches": [
    {
      "file": "0001-localzet-runtime-race-fixes.patch",
      "sha256": localzet_patch_sha,
      "purpose": "Make cache deletion idempotent and discard a remote rule-set download when its source URL changes while the download is in flight; includes upstream regression coverage."
    }
  ],
  "dependency_patches": [mihomo_manifest],
  "patched_manifests": {
    "core/go.mod_sha256": go_mod_sha,
    "core/go.sum_sha256": go_sum_sha,
    "core/third_party/mihomo/go.mod_sha256": mihomo_go_mod_sha,
    "core/third_party/mihomo/go.sum_sha256": mihomo_go_sum_sha,
    "source-patches.patch_sha256": patch_sha
  },
  "flutter_license_review_sha256": flutter_license_review_sha,
  "toolchain": {
    "flutter": run("flutter","--version").splitlines()[0],
    "dart": run("dart","--version"),
    "go": run("go","version"),
    "rustc": run("rustc","--version"),
    "cargo": run("cargo","--version")
  },
  "lockfiles": {
    "pubspec.lock_sha256": sha(str(Path(source)/"pubspec.lock")),
    "core/go.mod_sha256": go_mod_sha,
    "core/go.sum_sha256": go_sum_sha,
    "core/third_party/mihomo/go.mod_sha256": mihomo_go_mod_sha,
    "core/third_party/mihomo/go.sum_sha256": mihomo_go_sum_sha,
    "services/helper/Cargo.lock_sha256": cargo_sha,
    "source-patches.patch_sha256": patch_sha,
    "localzet-patch.sha256": localzet_patch_sha
  },
  "go_licenses": "github.com/google/go-licenses@v1.6.0",
  "license_review": "pending-manual-license-review",
  "redistribution": "not-approved-manual-license-review",
  "linked_go_module_evidence": "FlClashCore-buildinfo.txt"
}
Path(target).write_text(json.dumps(data,indent=2)+"\n",encoding="utf-8")
PY

# Rebuild with the license and provenance documents included.
rebuilt="$out_dir/UserNet-linux-amd64.deb"
dpkg-deb --build --root-owner-group "$pkg_root" "$rebuilt"

# Inspect package metadata and control scripts without executing maintainer scripts.
dpkg-deb --info "$rebuilt" > "$out_dir/dpkg-info.txt"
dpkg-deb --contents "$rebuilt" > "$out_dir/dpkg-contents.txt"
dpkg-deb --control "$rebuilt" "$out_dir/control"
for script in preinst postinst prerm config triggers; do
  if [[ -e "$out_dir/control/$script" ]]; then
    echo "Unexpected maintainer script: $script" >&2
    exit 1
  fi
done
if [[ -f "$out_dir/control/postrm" ]] && grep -Eiq 'rm[[:space:]]+-rf[[:space:]]+.*(/home/|/root/|\.config/|\.local/share)' "$out_dir/control/postrm"; then
  echo "UserNet postrm contains a user-data deletion pattern; manual review required" >&2
  exit 1
fi

# Check all ELF objects for unresolved shared libraries and unsafe permissions.
while IFS= read -r -d '' file; do
  if file -b "$file" | grep -q '^ELF '; then
    ldd "$file" > "$out_dir/ldd-$(basename "$file").txt" 2>&1 || true 2>&1 || true
    if grep -q 'not found' "$out_dir/ldd-$(basename "$file").txt"; then
      cat "$out_dir/ldd-$(basename "$file").txt" >&2
      exit 1
    fi
  fi
done < <(find "$pkg_root" -type f -print0)
if find "$pkg_root" -type f \( -perm -4000 -o -perm -2000 -o -perm -0002 \) -print -quit | grep -q .; then
  echo "UserNet package contains setuid/setgid or world-writable files" >&2
  exit 1
fi

# Include the exact generated Cargo.lock and build recipe in the source offer.
stage="$out_dir/source/UserNet-$USERNET_SOURCE_COMMIT"
mkdir -p "$stage"
git -C "$source_dir" archive --format=tar HEAD | tar -xf - -C "$stage"
# git archive contains the pristine upstream Go manifests; replace them with
# the exact security-patched manifests used by the tested binary.
cp "$source_dir/core/go.mod" "$stage/core/go.mod"
cp "$source_dir/core/go.sum" "$stage/core/go.sum"
mkdir -p "$stage/core/third_party"
cp -a "$source_dir/core/third_party/mihomo" "$stage/core/third_party/mihomo"
mkdir -p "$stage/services/helper"
cp "$source_dir/services/helper/Cargo.lock" "$stage/services/helper/Cargo.lock"
mkdir -p "$stage/lib/common" "$stage/test/common"
cp "$source_dir/lib/common/file.dart" "$stage/lib/common/file.dart"
cp "$source_dir/test/common/file_test.dart" "$stage/test/common/file_test.dart"
mkdir -p "$stage/localzet-os-build"
cp "$repo_root/scripts/ci/build-usernet-source-package.sh" "$stage/localzet-os-build/"
cp "$repo_root/scripts/ci/audit-usernet-licenses.py" "$stage/localzet-os-build/"
cp "$repo_root/scripts/ci/prepare-usernet-mihomo-lzo.sh" "$stage/localzet-os-build/"
mkdir -p "$stage/localzet-os-build/patches/usernet"
cp "$localzet_patch_file" "$stage/localzet-os-build/patches/usernet/"
cp "$mihomo_patch_file" "$stage/localzet-os-build/patches/usernet/"
cp "$out_dir/mihomo-source-manifest.json" "$stage/localzet-os-build/"
cp "$out_dir/mihomo-go.mod" "$stage/localzet-os-build/"
cp "$out_dir/mihomo-go.sum" "$stage/localzet-os-build/"
cp "$out_dir/mihomo-LICENSE" "$stage/localzet-os-build/"
cp "$repo_root/scripts/ci/flutter-license-report.py" "$stage/localzet-os-build/"
cp "$out_dir/source-patches.patch" "$stage/localzet-os-build/"
cp "$doc_dir/source-build.json" "$stage/localzet-os-build/"
cp "$out_dir/licenses/THIRD-PARTY-NOTICES.md" "$stage/localzet-os-build/"
cp "$out_dir/licenses/license-review.json" "$stage/localzet-os-build/"
cp "$out_dir/FlClashCore-buildinfo.txt" "$stage/localzet-os-build/"
cp "$repo_root/config/upstream/usernet-go-license-compatibility.json" "$stage/localzet-os-build/"
cp "$out_dir/flutter-licenses.txt" "$stage/localzet-os-build/"
cp "$out_dir/flutter-license-review.json" "$stage/localzet-os-build/"
cp "$out_dir/go-licenses.csv" "$stage/localzet-os-build/"
cp "$out_dir/cargo-metadata.json" "$stage/localzet-os-build/"
cp "$out_dir/flutter-deps.json" "$stage/localzet-os-build/"
mkdir -p "$stage/localzet-os-build/licenses"
cp -a "$out_dir/licenses/." "$stage/localzet-os-build/licenses/"
cp "$repo_root/config/upstream/usernet.json" "$stage/localzet-os-build/usernet.json"
tar --sort=name --mtime="@$SOURCE_DATE_EPOCH" --owner=0 --group=0 --numeric-owner \
  -I 'zstd -19 -T0' -cf "$out_dir/UserNet-source-$USERNET_SOURCE_COMMIT.tar.zst" -C "$out_dir/source" "UserNet-$USERNET_SOURCE_COMMIT"

package_sha="$(sha256sum "$rebuilt" | awk '{print $1}')"
source_sha="$(sha256sum "$out_dir/UserNet-source-$USERNET_SOURCE_COMMIT.tar.zst" | awk '{print $1}')"
cat > "$out_dir/usernet-build-manifest.json" <<EOF
{
  "repository": "https://github.com/localzet/UserNet",
  "source_commit": "$USERNET_SOURCE_COMMIT",
  "package": "UserNet-linux-amd64.deb",
  "package_name": "$package_name",
  "upstream_package_version": "$USERNET_UPSTREAM_DEB_VERSION",
  "package_version": "$package_version",
  "architecture": "$package_arch",
  "package_sha256": "$package_sha",
  "go_toolchain": "go1.27.4",
  "gobwas_ws": "v1.5.0",
  "security_patches_sha256": "$source_patch_sha",
  "localzet_patch_sha256": "$localzet_patch_sha",
  "flclashcore_buildinfo_sha256": "$core_buildinfo_sha",
  "flutter_license_review_sha256": "$flutter_license_review_sha",
  "source_bundle": "UserNet-source-$USERNET_SOURCE_COMMIT.tar.zst",
  "source_bundle_sha256": "$source_sha",
  "cargo_lock_sha256": "$cargo_lock_sha_after",
  "redistribution_status": "not-approved-manual-license-review"
}
EOF
(
  cd "$out_dir"
  sha256sum UserNet-linux-amd64.deb "UserNet-source-$USERNET_SOURCE_COMMIT.tar.zst" usernet-build-manifest.json source-patches.patch 0001-localzet-runtime-race-fixes.patch 0002-mihomo-permissive-lzo-decoder.patch mihomo-source-manifest.json mihomo-go.mod mihomo-go.sum mihomo-LICENSE > SHA256SUMS
)
echo "UserNet source package built and audited: $out_dir/UserNet-linux-amd64.deb"

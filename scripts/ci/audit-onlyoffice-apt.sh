#!/usr/bin/env bash
# Verify the official ONLYOFFICE Desktop Editors APT channel without installing packages.
set -Eeuo pipefail
out="${1:?evidence output directory required}"
mkdir -p "$out"
work="$(mktemp -d)"
chmod 0755 "$work"
trap 'rm -rf -- "$work"' EXIT
key="$work/GPG-KEY-ONLYOFFICE"
curl --fail --silent --show-error --location --proto '=https' --proto-redir '=https' \
  --connect-timeout 20 --max-time 120 \
  https://download.onlyoffice.com/GPG-KEY-ONLYOFFICE -o "$key"
key_metadata="$(gpg --batch --with-colons --show-keys "$key")"
fingerprint="$(awk -F: '$1 == "fpr" && !seen { print toupper($10); seen=1 }' <<< "$key_metadata")"
expected="E09CA29F6E178040EF22B4098320CA65CB2DE8E5"
test "$fingerprint" = "$expected"
printf '%s\n' "$key_metadata" > "$out/key-metadata.colons"
printf '%s\n' "$fingerprint" > "$out/key-fingerprint.txt"
gpg --batch --dearmor --output "$work/onlyoffice.gpg" "$key"
apt_root="$work/apt"
mkdir -p "$apt_root/lists/partial" "$apt_root/cache/archives/partial"
chmod 0755 "$apt_root" "$apt_root/lists" "$apt_root/cache" "$apt_root/cache/archives"
if id _apt >/dev/null 2>&1; then
  chown _apt:root "$apt_root/lists/partial" "$apt_root/cache/archives/partial"
  chmod 0700 "$apt_root/lists/partial" "$apt_root/cache/archives/partial"
else
  chmod 1777 "$apt_root/lists/partial" "$apt_root/cache/archives/partial"
fi
source_list="$work/onlyoffice.list"
cat > "$source_list" <<EOF
deb [arch=amd64 signed-by=$work/onlyoffice.gpg] https://download.onlyoffice.com/repo/debian squeeze main
deb-src [arch=amd64 signed-by=$work/onlyoffice.gpg] https://download.onlyoffice.com/repo/debian squeeze main
EOF
chmod 0644 "$work/onlyoffice.gpg" "$source_list"
apt_options=(
  -o "Dir::Etc::sourcelist=$source_list"
  -o "Dir::Etc::sourceparts=-"
  -o "Dir::State::lists=$apt_root/lists"
  -o "Dir::Cache=$apt_root/cache"
  -o "APT::Get::List-Cleanup=0"
)
# APT reads only this temporary source list and keyring. It still validates
# the vendor InRelease signature; no global source, keyring or trust state is changed.
apt-get "${apt_options[@]}" -o Acquire::https::Verify-Peer=true \
  -o Acquire::AllowInsecureRepositories=false \
  -o APT::Get::AllowUnauthenticated=false update > "$out/apt-update.log" 2>&1
apt-cache "${apt_options[@]}" policy onlyoffice-desktopeditors > "$out/apt-policy.txt"
apt-cache "${apt_options[@]}" madison onlyoffice-desktopeditors > "$out/apt-madison.txt"
candidate="$(apt-cache "${apt_options[@]}" policy onlyoffice-desktopeditors | awk '/Candidate:/ && !seen { print $2; seen=1 }')"
test -n "$candidate" && test "$candidate" != "(none)"
grep -Fq 'download.onlyoffice.com' "$out/apt-policy.txt"
download_dir="$work/download"
mkdir -p "$download_dir"
if id _apt >/dev/null 2>&1; then
  chown _apt:root "$download_dir"
  chmod 0700 "$download_dir"
else
  chmod 1777 "$download_dir"
fi
(
  cd "$download_dir"
  apt-get "${apt_options[@]}" download onlyoffice-desktopeditors
) > "$out/apt-download.log" 2>&1
deb="$(find "$download_dir" -maxdepth 1 -type f -name 'onlyoffice-desktopeditors*.deb' -print -quit)"
test -n "$deb"
test "$(dpkg-deb -f "$deb" Package)" = onlyoffice-desktopeditors
test "$(dpkg-deb -f "$deb" Architecture)" = amd64
version="$(dpkg-deb -f "$deb" Version)"
size="$(stat -c '%s' "$deb")"
sha="$(sha256sum "$deb" | awk '{print $1}')"
printf 'version=%s\nsize=%s\nsha256=%s\n' "$version" "$size" "$sha" > "$out/repository-package.txt"
# Record the exact source-package availability, but do not require it to test
# the signed update channel. The binary/source mapping remains a separate gate.
mkdir -p "$work/source"
if id _apt >/dev/null 2>&1; then
  chown _apt:root "$work/source"
  chmod 0700 "$work/source"
else
  chmod 1777 "$work/source"
fi
if (cd "$work/source" && apt-get "${apt_options[@]}" source --download-only onlyoffice-desktopeditors) > "$out/apt-source.log" 2>&1; then
  find "$work/source" -maxdepth 1 -type f -printf '%f\n' | sort > "$out/source-package-files.txt"
  test -s "$out/source-package-files.txt"
else
  printf '%s\n' 'No source package was published by the configured APT channel.' > "$out/source-package-unavailable.txt"
fi
release_match=0
if [[ "$version" == "10.0.0-169" && "$size" == "279357060" && "$sha" == "2190edb4022a2ac2f6eee0f78815520f0e4ece1e8a1097c645a6f9b225c8b59c" ]]; then
  release_match=1
fi
printf 'key_fingerprint=%s\nrepository_candidate=%s\nrelease_asset_match=%s\n' \
  "$fingerprint" "$candidate" "$release_match" > "$out/summary.txt"
echo "PASS: ONLYOFFICE signing key and signed APT update channel verified"

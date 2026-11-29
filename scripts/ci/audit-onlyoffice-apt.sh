#!/usr/bin/env bash
# Verify the official ONLYOFFICE Desktop Editors APT channel without installing packages.
set -Eeuo pipefail
out="${1:?evidence output directory required}"
mkdir -p "$out"
work="$(mktemp -d)"
trap 'rm -rf -- "$work"; rm -f /usr/share/keyrings/onlyoffice.gpg /etc/apt/sources.list.d/onlyoffice-localzet-audit.list' EXIT
key="$work/GPG-KEY-ONLYOFFICE"
curl --fail --silent --show-error --location --proto '=https' --proto-redir '=https' \
  --connect-timeout 20 --max-time 120 \
  https://download.onlyoffice.com/GPG-KEY-ONLYOFFICE -o "$key"
key_metadata="$(gpg --batch --with-colons --show-keys "$key")"
fingerprint="$(awk -F: '$1 == "fpr" && !seen { print toupper($10); seen=1 }' <<< "$key_metadata")"
expected="E09CA29F6E178040EF22B4098320CA65CB2DE8E5"
test "$fingerprint" = "$expected"
printf '%s\\n' "$key_metadata" > "$out/key-metadata.colons"
printf '%s\n' "$fingerprint" > "$out/key-fingerprint.txt"
gpg --batch --dearmor --output "$work/onlyoffice.gpg" "$key"
install -D -m 0644 "$work/onlyoffice.gpg" /usr/share/keyrings/onlyoffice.gpg
cat > /etc/apt/sources.list.d/onlyoffice-localzet-audit.list <<'EOF'
deb [arch=amd64 signed-by=/usr/share/keyrings/onlyoffice.gpg] https://download.onlyoffice.com/repo/debian squeeze main
deb-src [arch=amd64 signed-by=/usr/share/keyrings/onlyoffice.gpg] https://download.onlyoffice.com/repo/debian squeeze main
EOF
# APT must validate the signed InRelease; no trusted=yes, insecure flags, or key bypass.
apt-get -o Acquire::https::Verify-Peer=true \
  -o Acquire::AllowInsecureRepositories=false \
  -o APT::Get::AllowUnauthenticated=false update > "$out/apt-update.log" 2>&1
apt-cache policy onlyoffice-desktopeditors > "$out/apt-policy.txt"
apt-cache madison onlyoffice-desktopeditors > "$out/apt-madison.txt"
candidate="$(apt-cache policy onlyoffice-desktopeditors | awk '/Candidate:/ && !seen { print $2; seen=1 }')"
test -n "$candidate" && test "$candidate" != "(none)"
grep -Fq 'download.onlyoffice.com' "$out/apt-policy.txt"
(
  cd "$work"
  apt-get download onlyoffice-desktopeditors
) > "$out/apt-download.log" 2>&1
deb="$(find "$work" -maxdepth 1 -type f -name 'onlyoffice-desktopeditors*.deb' -print -quit)"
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
if (cd "$work/source" && apt-get source --download-only onlyoffice-desktopeditors) > "$out/apt-source.log" 2>&1; then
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

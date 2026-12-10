#!/usr/bin/env bash
# Inspect public boot metadata of a verified upstream ISO in GitHub CI only.
# No boot image, installer ISO, disk image, or secrets are exported.
set -euo pipefail
[[ "${GITHUB_ACTIONS:-}" == true && "${LOCALZET_BASE_ISO_VERIFIED:-}" == 1 && $# == 2 ]] || {
    echo "Requires GitHub Actions and a verified source ISO" >&2; exit 2;
}
iso="$(realpath -e -- "$1")"
[[ -f "$iso" && ! -L "$1" && ! -e "$2" && ! -L "$2" ]] || exit 2
out="$(realpath -m -- "$2")"
mkdir -p "$out"
scratch="$(mktemp -d)"
trap 'rm -rf -- "$scratch"' EXIT
xorriso -osirrox on -indev "$iso" \
    -extract /boot/grub/grub.cfg "$out/grub.cfg" \
    -extract /casper/install-sources.yaml "$out/install-sources.yaml" \
    -extract /casper/initrd "$scratch/initrd" -end
xorriso -indev "$iso" -find /casper -type f > "$out/casper-files.txt"
xorriso -indev "$iso" -find /boot/grub -type f > "$out/grub-files.txt"
if grep -Fxq "'/boot/grub/loopback.cfg'" "$out/grub-files.txt"; then
    xorriso -osirrox on -indev "$iso" -extract /boot/grub/loopback.cfg "$out/loopback.cfg" -end
fi
printf '%s\n' "$(sha256sum "$scratch/initrd" | cut -d ' ' -f1)" > "$out/initrd.sha256"
lsinitramfs "$scratch/initrd" > "$out/initrd-files.txt"
mkdir -p "$scratch/unpacked" "$out/initramfs-text"
unmkinitramfs "$scratch/initrd" "$scratch/unpacked" > "$out/initrd-extraction.log" 2>&1
while IFS= read -r -d '' file; do
    relative="${file#"$scratch/unpacked/"}"
    [[ -f "$file" && ! -L "$file" && "$(stat -c %s "$file")" -le 1048576 ]] || continue
    install -D -m 0644 "$file" "$out/initramfs-text/$relative"
done < <(find "$scratch/unpacked" -type f \
    \( -path '*/conf/param.conf' -o -path '*/conf/conf.d/*' \
       -o -path '*/etc/casper.conf' -o -path '*/scripts/casper' \
       -o -path '*/scripts/casper-bottom/*' -o -path '*/scripts/casper-premount/*' \) \
    -print0)
{
    printf '%s\n' '=== Verified upstream GRUB ==='
    cat "$out/grub.cfg"
    printf '\n%s\n' '=== Casper squashfs paths ==='
    grep -E '\.squashfs' "$out/casper-files.txt" || true
    printf '\n%s\n' '=== Install source catalog ==='
    cat "$out/install-sources.yaml"
    printf '\n%s\n' '=== Casper layer and login configuration excerpts ==='
    grep -RniE 'layerfs-path|layerfs_path|LAYERFS|AUTOMATIC_LOGIN|autologin|gnome-initial-setup|USERNAME|adduser' \
        "$out/initramfs-text" || true
} | tee "$out/summary.txt"

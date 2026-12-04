#!/usr/bin/env bash
# Assemble Localzet rootfs into an ISO; optional base preserves Ubuntu media boot metadata.
set -euo pipefail

if [[ $# != 2 && $# != 3 ]]; then
    echo "Usage: $0 PREPARED_ROOTFS OUTPUT.iso [BASE_UBUNTU_ISO]" >&2
    exit 2
fi

repo="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
root="$(realpath -e -- "$1")"
out="$(realpath -m -- "$2")"
base=""
if [[ $# == 3 ]]; then
    [[ -f "$3" && ! -L "$3" ]] || { echo "Base ISO must be an existing regular, non-symlink file" >&2; exit 2; }
    base="$(realpath -e -- "$3")"
fi
[[ "$root" != / && -d "$root" && "$2" == *.iso && ! -e "$2" && ! -L "$2" \
    && "$out" != "$root" && "$out" == *.iso && "$out" != "$root/"* && ! -e "$out" ]] || {
    echo "Unsafe rootfs or output path; use a new ISO outside rootfs" >&2; exit 2;
}
[[ ! -e "$out.sha256" ]] || { echo "Checksum output already exists: $out.sha256" >&2; exit 2; }
if [[ -n "$base" ]]; then
    [[ -f "$base" && "$base" != "$out" && "$base" != "$root" && "$base" != "$root/"* ]] || {
        echo "Base ISO must be an existing regular file, distinct from output" >&2; exit 2;
    }
fi
for cmd in mksquashfs grub-mkrescue xorriso mformat dpkg-query findmnt; do
    command -v "$cmd" >/dev/null || { echo "Missing $cmd" >&2; exit 2; }
done
for platform in i386-pc x86_64-efi; do
    [[ -d "/usr/lib/grub/$platform" ]] || { echo "Missing GRUB $platform modules" >&2; exit 2; }
done

mount_targets="$(findmnt --noheadings --raw --output TARGET)"
while IFS= read -r target; do
    [[ "$target" != "$root" && "$target" != "$root/"* ]] || {
        echo "Rootfs contains a mounted filesystem: $target" >&2; exit 2;
    }
done <<< "$mount_targets"
for path in etc/passwd etc/shadow usr/lib/os-release usr/lib/localzet/localzet-live-ready.py; do
    [[ -f "$root/$path" && ! -L "$root/$path" ]] || { echo "Missing or symlinked $path" >&2; exit 2; }
done
grep -Eq '^ID=("localzet"|localzet)$' "$root/usr/lib/os-release" || {
    echo "Not a prepared Localzet rootfs" >&2; exit 2;
}
[[ -L "$root/etc/systemd/system/graphical.target.wants/localzet-live-ready.service" ]] || {
    echo "Live readiness service is not enabled" >&2; exit 2;
}
if grep -q '^localzet:' "$root/etc/passwd" || [[ -e "$root/home/localzet" || -L "$root/home/localzet" ]]; then
    echo "Refusing a rootfs with a pre-created Live account" >&2; exit 2
fi

shopt -s nullglob
kernels=("$root"/boot/vmlinuz-*)
[[ ${#kernels[@]} == 1 ]] || { echo "Expected exactly one kernel" >&2; exit 2; }
kernel="${kernels[0]}"
release="${kernel##*/vmlinuz-}"
initrd="$root/boot/initrd.img-$release"
[[ -f "$kernel" && ! -L "$kernel" && -f "$initrd" && ! -L "$initrd" ]] || {
    echo "Kernel/initramfs missing or symlinked" >&2; exit 2;
}

mkdir -p -- "$(dirname "$out")"
stage="$(mktemp -d -- "$(dirname "$out")/.localzet-iso.XXXXXX")"
trap 'rm -rf -- "$stage"' EXIT
mkdir -p "$stage/tree/casper" "$stage/tree/boot/grub" "$stage/tree/.disk"
install -m 0644 "$kernel" "$stage/tree/casper/vmlinuz"
install -m 0644 "$initrd" "$stage/tree/casper/initrd"
install -m 0644 "$repo/packaging/live/grub.cfg" "$stage/tree/boot/grub/grub.cfg"
if [[ "${LOCALZET_INSTALL_TEST:-0}" == 1 ]]; then
    [[ -f "$root/usr/lib/localzet/vm-install-test.sh" ]]
    sed -i 's/boot=casper /boot=casper localzet.install-test=1 /g' "$stage/tree/boot/grub/grub.cfg"
    printf 'Localzet OS VM installation test ONLY\n' > "$stage/tree/.disk/info"
else
    [[ ! -e "$root/usr/lib/localzet/vm-install-test.sh" ]]
    printf 'Localzet OS development Live amd64\n' > "$stage/tree/.disk/info"
fi
dpkg-query --admindir="$root/var/lib/dpkg" -W -f='${Package} ${Version}\n' > "$stage/tree/casper/filesystem.manifest"
mksquashfs "$root" "$stage/tree/casper/filesystem.squashfs" -noappend -comp zstd -one-file-system
du -sb "$root" | cut -f1 > "$stage/tree/casper/filesystem.size"

if [[ -n "$base" ]]; then
    # Verify required Ubuntu Desktop paths without extracting its large SquashFS.
    xorriso -indev "$base" -find / -type f > "$stage/base-files.txt" 2> "$stage/base-list.log" || {
        cat "$stage/base-list.log" >&2; echo "Cannot inspect base ISO" >&2; exit 2;
    }
    for path in /casper/filesystem.squashfs /casper/filesystem.manifest /casper/filesystem.size \
                /casper/install-sources.yaml /md5sum.txt /casper/vmlinuz /casper/initrd; do
        grep -Fqx "'$path'" "$stage/base-files.txt" || {
            echo "Base ISO is missing required Ubuntu Desktop path: $path" >&2; exit 2;
        }
    done
    xorriso -indev "$base" -report_el_torito plain > "$stage/base-boot-catalog.txt" 2>&1
    if ! grep -q 'BIOS' "$stage/base-boot-catalog.txt" || ! grep -q 'UEFI' "$stage/base-boot-catalog.txt"; then
        echo "Base ISO does not expose both BIOS and UEFI boot entries" >&2; exit 2;
    fi
    xorriso -osirrox on -indev "$base" -extract /casper/vmlinuz "$stage/base-vmlinuz" \
        > "$stage/kernel-check.log" 2>&1 || { cat "$stage/kernel-check.log" >&2; exit 2; }
    cmp -s "$kernel" "$stage/base-vmlinuz" || {
        echo "Rootfs kernel differs from Ubuntu ISO casper/vmlinuz" >&2; exit 2;
    }

    # Preserve the upstream checksum manifest except entries for replaced files.
    xorriso -osirrox on -indev "$base" -extract /md5sum.txt "$stage/base-md5sum.txt" \
        > "$stage/extract.log" 2>&1 || { cat "$stage/extract.log" >&2; exit 2; }
    awk '$2 !~ /^\.\/casper\/filesystem\.(squashfs|manifest|size)$/ && $2 !~ /^casper\/filesystem\.(squashfs|manifest|size)$/ { print }' \
        "$stage/base-md5sum.txt" > "$stage/tree/md5sum.txt"
    : > "$stage/updated-checksums.txt"
    for path in casper/filesystem.squashfs casper/filesystem.manifest casper/filesystem.size; do
        printf '%s  ./%s\n' "$(md5sum "$stage/tree/$path" | cut -d ' ' -f1)" "$path" >> "$stage/updated-checksums.txt"
    done
    cat "$stage/updated-checksums.txt" >> "$stage/tree/md5sum.txt"
    (cd "$stage/tree" && md5sum -c "$stage/updated-checksums.txt" --quiet)

    # Replay the original boot layout and replace only live rootfs metadata.
    xorriso -indev "$base" -outdev "$stage/image.iso" -boot_image any replay \
        -boot_image any partition_cyl_align=all -overwrite on \
        -map "$stage/tree/casper/filesystem.squashfs" /casper/filesystem.squashfs \
        -map "$stage/tree/casper/filesystem.manifest" /casper/filesystem.manifest \
        -map "$stage/tree/casper/filesystem.size" /casper/filesystem.size \
        -map "$stage/tree/md5sum.txt" /md5sum.txt -commit -end > "$stage/repack.log" 2>&1 || {
            cat "$stage/repack.log" >&2; echo "Failed to update Ubuntu ISO" >&2; exit 2;
        }
    xorriso -indev "$stage/image.iso" -report_el_torito plain > "$stage/boot-catalog.txt" 2>&1
    if ! grep -q 'BIOS' "$stage/boot-catalog.txt" || ! grep -q 'UEFI' "$stage/boot-catalog.txt"; then
        echo "Repacked ISO lost BIOS or UEFI boot entries" >&2; exit 2;
    fi
    for report in "$stage/base-boot-catalog.txt" "$stage/boot-catalog.txt"; do
        awk '/^El Torito (cat path|boot img|img path|img opts)/ { if ($3 == "boot" && $4 == "img") $NF = ""; print }' \
            "$report" > "$report.entries"
    done
    cmp -s "$stage/base-boot-catalog.txt.entries" "$stage/boot-catalog.txt.entries" || {
        echo "Repacked ISO changed BIOS/UEFI boot entries" >&2; exit 2;
    }
    # Confirm installer metadata remains byte-for-byte unchanged.
    xorriso -osirrox on -indev "$base" -extract /casper/install-sources.yaml \
        "$stage/base-install-sources.yaml" > "$stage/metadata-base.log" 2>&1 || {
        cat "$stage/metadata-base.log" >&2; echo "Cannot read base installer metadata" >&2; exit 2;
    }
    xorriso -indev "$stage/image.iso" -osirrox on -extract /casper/install-sources.yaml \
        "$stage/install-sources.yaml" > "$stage/metadata-check.log" 2>&1 || {
        cat "$stage/metadata-check.log" >&2; echo "Repacked ISO lost installer metadata" >&2; exit 2;
    }
    cmp -s "$stage/base-install-sources.yaml" "$stage/install-sources.yaml" || {
        echo "Repacked ISO changed installer metadata" >&2; exit 2;
    }
else
    # Legacy two-input path retained for isolated tests; production builds pass an Ubuntu ISO.
    (
        cd "$stage/tree"
        find . -type f ! -name md5sum.txt -print0 | sort -z > "$stage/files-to-hash.txt"
        xargs -0 md5sum < "$stage/files-to-hash.txt" > md5sum.txt
        md5sum -c md5sum.txt --quiet
    )
    grub-mkrescue -o "$stage/image.iso" "$stage/tree"
    xorriso -indev "$stage/image.iso" -report_el_torito plain > "$stage/boot-catalog.txt" 2>&1
    if ! grep -q 'BIOS' "$stage/boot-catalog.txt" || ! grep -q 'UEFI' "$stage/boot-catalog.txt"; then
        echo "Legacy ISO is missing BIOS or UEFI boot entries" >&2; exit 2;
    fi
fi

[[ -s "$stage/image.iso" ]] || { echo "ISO build produced no image" >&2; exit 2; }
sha256sum "$stage/image.iso" | awk -v name="$(basename "$out")" '{ print $1 "  " name }' > "$stage/image.iso.sha256"
mv -n -- "$stage/image.iso" "$out"
[[ ! -e "$stage/image.iso" ]] || { echo "Output appeared during build" >&2; exit 2; }
mv -n -- "$stage/image.iso.sha256" "$out.sha256"
[[ ! -e "$stage/image.iso.sha256" ]] || { echo "Checksum output appeared during build" >&2; exit 2; }
(cd "$(dirname "$out")" && sha256sum -c -- "$(basename "$out").sha256")
echo "Live ISO assembled: $out"

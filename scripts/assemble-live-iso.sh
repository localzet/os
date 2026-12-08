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
live_root="$root"
if [[ $# == 3 ]]; then
    [[ -f "$3" && ! -L "$3" ]] || { echo "Base ISO must be an existing regular, non-symlink file" >&2; exit 2; }
    base="$(realpath -e -- "$3")"
    [[ -n "${LOCALZET_LIVE_ROOTFS:-}" && -d "$LOCALZET_LIVE_ROOTFS" && ! -L "$LOCALZET_LIVE_ROOTFS" ]] || { echo "A separate prepared Live rootfs is required" >&2; exit 2; }
    live_root="$(realpath -e -- "$LOCALZET_LIVE_ROOTFS")"
    [[ "$live_root" != / && "$live_root" != "$root" && "$live_root" != "$root/"* && "$root" != "$live_root/"* && "$out" != "$live_root/"* && "$base" != "$live_root/"* ]] || { echo "Live and installed roots must be disjoint" >&2; exit 2; }
    for pair in "$root:install" "$live_root:live"; do
        image_root="${pair%:*}"; expected_profile="${pair##*:}"
        marker="$image_root/usr/lib/localzet/rootfs-profile"
        [[ -f "$marker" && ! -L "$marker" && "$(cat "$marker")" == "$expected_profile" ]] || { echo "Invalid rootfs profile: $image_root" >&2; exit 2; }
    done
    for path in usr/lib/localzet/localzet-visual-test-mode usr/lib/localzet/gnome-visual-test-agent.py usr/lib/localzet/interactive-evidence.py usr/lib/systemd/system/localzet-interactive-evidence.service; do
        [[ ! -e "$root/$path" && ! -L "$root/$path" ]] || { echo "Live test instrumentation in installed source: $path" >&2; exit 2; }
    done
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
    [[ "$target" != "$root" && "$target" != "$root/"* && "$target" != "$live_root" && "$target" != "$live_root/"* ]] || {
        echo "Rootfs contains a mounted filesystem: $target" >&2; exit 2;
    }
done <<< "$mount_targets"
for image_root in "$root" "$live_root"; do
    for path in etc/passwd etc/shadow usr/lib/os-release usr/lib/localzet/localzet-live-ready.py; do
        [[ -f "$image_root/$path" && ! -L "$image_root/$path" ]] || { echo "Missing or symlinked $path" >&2; exit 2; }
    done
    grep -Eq '^ID=("localzet"|localzet)$' "$image_root/usr/lib/os-release" || {
        echo "Not a prepared Localzet rootfs" >&2; exit 2;
    }
    [[ -L "$image_root/etc/systemd/system/graphical.target.wants/localzet-live-ready.service" ]] || {
        echo "Live readiness service is not enabled" >&2; exit 2;
    }
    if grep -q '^localzet:' "$image_root/etc/passwd" || [[ -e "$image_root/home/localzet" || -L "$image_root/home/localzet" ]]; then
        echo "Refusing a rootfs with a pre-created Live account" >&2; exit 2
    fi

done

shopt -s nullglob
kernels=("$root"/boot/vmlinuz-*)
[[ ${#kernels[@]} == 1 ]] || { echo "Expected exactly one kernel" >&2; exit 2; }
kernel="${kernels[0]}"
release="${kernel##*/vmlinuz-}"
initrd="$root/boot/initrd.img-$release"
[[ -f "$kernel" && ! -L "$kernel" ]] || {
    echo "Kernel missing or symlinked" >&2; exit 2;
}
if [[ ! -s "$initrd" || ! -f "$initrd" || -L "$initrd" ]]; then
    echo "Kernel/initramfs missing or symlinked" >&2; exit 2;
fi

mkdir -p -- "$(dirname "$out")"
stage="$(mktemp -d -- "$(dirname "$out")/.localzet-iso.XXXXXX")"
trap 'rm -rf -- "$stage"' EXIT
mkdir -p "$stage/tree/casper" "$stage/tree/boot/grub" "$stage/tree/.disk"
install -m 0644 "$kernel" "$stage/tree/casper/vmlinuz"
if [[ -z "$base" ]]; then
    install -m 0644 "$initrd" "$stage/tree/casper/initrd"
fi
install -m 0644 "$repo/packaging/live/grub.cfg" "$stage/tree/boot/grub/grub.cfg"
if [[ -f "$live_root/usr/lib/localzet/localzet-visual-test-mode" ]]; then
    python3 "$repo/scripts/ubuntu_iso_layers.py" append-kernel-parameter \
        "$stage/tree/boot/grub/grub.cfg" "$stage/tree/boot/grub/grub.cfg" \
        localzet.visual-test=1
fi
if [[ "${LOCALZET_INSTALL_TEST:-0}" == 1 ]]; then
    [[ -f "$root/usr/lib/localzet/vm-install-test.sh" ]]
    sed -i 's/boot=casper /boot=casper localzet.install-test=1 /g' "$stage/tree/boot/grub/grub.cfg"
    printf 'Localzet OS VM installation test ONLY\n' > "$stage/tree/.disk/info"
else
    [[ ! -e "$root/usr/lib/localzet/vm-install-test.sh" ]]
    printf 'Localzet OS development Live amd64\n' > "$stage/tree/.disk/info"
fi
if [[ -n "$base" ]]; then
    source_name=localzet
else
    source_name=filesystem
fi
if [[ -n "$base" ]]; then
    # Only the booted Live root runs the installer; leave installed cloud-init untouched.
    helper="$repo/scripts/ubuntu_iso_layers.py"
    shopt -s nullglob
    live_cloud_init_modules=("$live_root"/usr/lib/python*/site-packages/cloudinit/config/cc_ubuntu_autoinstall.py "$live_root"/usr/lib/python3/dist-packages/cloudinit/config/cc_ubuntu_autoinstall.py)
    shopt -u nullglob
    [[ ${#live_cloud_init_modules[@]} == 1 && -f "${live_cloud_init_modules[0]}" ]] || { echo "Expected one Live cloud-init handler" >&2; exit 2; }
    python3 "$helper" enable-desktop-bootstrap-autoinstall "${live_cloud_init_modules[0]}"
fi
dpkg-query --admindir="$root/var/lib/dpkg" -W -f='${Package} ${Version}\n' > "$stage/tree/casper/$source_name.manifest"
mksquashfs "$root" "$stage/tree/casper/$source_name.squashfs" -noappend -comp zstd -one-file-system
du -sb "$root" | cut -f1 > "$stage/tree/casper/$source_name.size"

if [[ -n "$base" ]]; then
    # Keep Ubuntu's installer and BIOS/UEFI boot layout; replace only source metadata.
    xorriso -indev "$base" -find / -type f > "$stage/base-files.txt" 2> "$stage/base-list.log" || {
        cat "$stage/base-list.log" >&2; echo "Cannot inspect base ISO" >&2; exit 2;
    }
    for path in /casper/install-sources.yaml /md5sum.txt /casper/vmlinuz /casper/initrd /boot/grub/grub.cfg; do
        grep -Fqx "'$path'" "$stage/base-files.txt" || {
            echo "Base ISO is missing required Ubuntu Desktop path: $path" >&2; exit 2;
        }
    done
    xorriso -osirrox on -indev "$base" \
        -extract /casper/install-sources.yaml "$stage/base-install-sources.yaml" \
        -extract /casper/vmlinuz "$stage/base-vmlinuz" \
        -extract /casper/initrd "$stage/base-initrd" -end \
        > "$stage/extract-metadata.log" 2>&1 || {
            cat "$stage/extract-metadata.log" >&2; echo "Cannot read Ubuntu ISO metadata" >&2; exit 2;
        }
    helper="$repo/scripts/ubuntu_iso_layers.py"
    # Full independent squashfs: hyphen avoids Casper's dotted parent-layer semantics.
    casper_layer=localzet-live.squashfs
    # The Live layer need not carry /boot: the original ISO supplies both
    # kernel and Casper initrd. Its module tree must match the installed
    # kernel release, and the installed kernel is checked against the ISO.
    [[ -d "$live_root/usr/lib/modules/$release" && -s "$live_root/usr/lib/modules/$release/modules.dep" ]] || {
        echo "Live kernel module tree does not match installed kernel release: $release" >&2; exit 2;
    }
    if [[ -e "$live_root/boot/vmlinuz-$release" || -L "$live_root/boot/vmlinuz-$release" ]]; then
        [[ -f "$live_root/boot/vmlinuz-$release" && ! -L "$live_root/boot/vmlinuz-$release" ]] \
            && cmp -s "$kernel" "$live_root/boot/vmlinuz-$release" || {
                echo "Live and installed kernels differ" >&2; exit 2;
            }
    fi
    mksquashfs "$live_root" "$stage/tree/casper/$casper_layer" -noappend -comp zstd -one-file-system
    image_size="$(cat "$stage/tree/casper/localzet.size")"
    python3 "$helper" rewrite "$stage/base-install-sources.yaml" \
        "$stage/tree/casper/install-sources.yaml" "$image_size"
    # Patch our Localzet boot entries; upstream installer GRUB has a different purpose.
    python3 "$helper" patch-grub "$stage/tree/boot/grub/grub.cfg" \
        "$stage/tree/boot/grub/grub.cfg" --layer "$casper_layer"
    if [[ -f "$live_root/usr/lib/localzet/localzet-visual-test-mode" ]]; then
        python3 "$helper" append-kernel-parameter \
            "$stage/tree/boot/grub/grub.cfg" "$stage/tree/boot/grub/grub.cfg" \
            localzet.visual-test=1
    fi
    xorriso -indev "$base" -report_el_torito plain > "$stage/base-boot-catalog.txt" 2>&1
    if ! grep -q 'BIOS' "$stage/base-boot-catalog.txt" || ! grep -q 'UEFI' "$stage/base-boot-catalog.txt"; then
        echo "Base ISO does not expose both BIOS and UEFI boot entries" >&2; exit 2;
    fi
    xorriso -osirrox on -indev "$base" -extract /casper/vmlinuz "$stage/base-vmlinuz" \
        > "$stage/kernel-check.log" 2>&1 || { cat "$stage/kernel-check.log" >&2; exit 2; }
    cmp -s "$kernel" "$stage/base-vmlinuz" || {
        echo "Rootfs kernel differs from Ubuntu ISO casper/vmlinuz" >&2; exit 2;
    }
    [[ -s "$stage/base-initrd" ]] || {
        echo "Ubuntu ISO Casper initrd is empty" >&2; exit 2;
    }
    casper_listing="$(lsinitramfs "$stage/base-initrd")"
    if ! grep -Eq '(^|/)vmd\.ko(\.(zst|xz|gz))?

    # Preserve upstream checksums and add the Localzet source and boot configuration.
    xorriso -osirrox on -indev "$base" -extract /md5sum.txt "$stage/base-md5sum.txt" \
        > "$stage/extract.log" 2>&1 || { cat "$stage/extract.log" >&2; exit 2; }
    awk '$2 !~ /^\.\/casper\/install-sources\.yaml$/ && $2 !~ /^casper\/install-sources\.yaml$/ && $2 !~ /^\.\/boot\/grub\/grub\.cfg$/ && $2 !~ /^boot\/grub\/grub\.cfg$/ && $2 !~ /^\.?\/?casper\/[^/]+\.squashfs$/ { print }' \
        "$stage/base-md5sum.txt" > "$stage/tree/md5sum.txt"
    : > "$stage/updated-checksums.txt"
    checksum_paths=(casper/localzet.squashfs casper/localzet.manifest casper/localzet.size \
                    casper/install-sources.yaml boot/grub/grub.cfg)
    [[ "$casper_layer" == localzet.squashfs ]] || checksum_paths+=("casper/$casper_layer")
    for path in "${checksum_paths[@]}"; do
        printf '%s  ./%s\n' "$(md5sum "$stage/tree/$path" | cut -d ' ' -f1)" "$path" >> "$stage/updated-checksums.txt"
    done
    cat "$stage/updated-checksums.txt" >> "$stage/tree/md5sum.txt"
    (cd "$stage/tree" && md5sum -c "$stage/updated-checksums.txt" --quiet)
    casper_map_args=(-map "$stage/tree/casper/$casper_layer" "/casper/$casper_layer")

    # Remove unused upstream root layers to avoid shipping duplicate root filesystems.
    remove_commands="$stage/remove-casper.xorriso"
    : > "$remove_commands"
    while IFS= read -r entry; do
        path="${entry#\'}"
        path="${path%\'}"
        if [[ "$path" == /casper/*.squashfs ]]; then
            [[ "$path" =~ ^/casper/[A-Za-z0-9._-]+\.squashfs$ ]] || {
                echo "Unsafe upstream Casper layer path: $path" >&2; exit 2;
            }
            printf -- "-rm '%s'\n" "$path" >> "$remove_commands"
        fi
    done < "$stage/base-files.txt"

    # Casper uses the Localzet live layer; Subiquity installs the Localzet root image.
    xorriso -indev "$base" -outdev "$stage/image.iso" -boot_image any replay \
        -boot_image any partition_cyl_align=all -overwrite on \
        -options_from_file "$remove_commands" \
        -map "$stage/tree/casper/localzet.squashfs" /casper/localzet.squashfs \
        -map "$stage/tree/casper/localzet.manifest" /casper/localzet.manifest \
        -map "$stage/tree/casper/localzet.size" /casper/localzet.size \
        -map "$stage/tree/casper/install-sources.yaml" /casper/install-sources.yaml \
        "${casper_map_args[@]}" \
        -map "$stage/tree/boot/grub/grub.cfg" /boot/grub/grub.cfg \
        -map "$stage/tree/md5sum.txt" /md5sum.txt -commit -end > "$stage/repack.log" 2>&1 || {
            cat "$stage/repack.log" >&2; echo "Failed to update Ubuntu ISO" >&2; exit 2;
        }
    xorriso -indev "$stage/image.iso" -report_el_torito plain > "$stage/boot-catalog.txt" 2>&1
    python3 "$helper" compare-boot-catalogs \
        "$stage/base-boot-catalog.txt" "$stage/boot-catalog.txt"
    xorriso -indev "$stage/image.iso" -find /casper -type f > "$stage/repacked-files.txt"
    grep -Fxq "'/casper/localzet.squashfs'" "$stage/repacked-files.txt"
    grep -Fxq "'/casper/localzet-live.squashfs'" "$stage/repacked-files.txt"
    # Confirm the installer source and Casper boot configuration survived repacking.
    xorriso -indev "$stage/image.iso" -osirrox on -extract /casper/install-sources.yaml \
        "$stage/install-sources.yaml" > "$stage/metadata-check.log" 2>&1 || {
        cat "$stage/metadata-check.log" >&2; echo "Repacked ISO lost installer metadata" >&2; exit 2;
    }
    cmp -s "$stage/tree/casper/install-sources.yaml" "$stage/install-sources.yaml" || {
        echo "Repacked ISO installer source differs from the prepared Localzet source" >&2; exit 2;
    }
    xorriso -osirrox on -indev "$stage/image.iso" -extract /boot/grub/grub.cfg \
        "$stage/grub-check.cfg" > "$stage/grub-check.log" 2>&1 || {
            cat "$stage/grub-check.log" >&2; echo "Repacked ISO lost GRUB configuration" >&2; exit 2;
        }
    grep -Fq "layerfs-path=$casper_layer" "$stage/grub-check.cfg" || {
        echo "Repacked GRUB configuration does not select the Localzet live layer" >&2; exit 2;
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
 <<< "$casper_listing"; then
        echo "Ubuntu ISO Casper initrd is missing Intel VMD" >&2; exit 2
    fi

    # Preserve upstream checksums and add the Localzet source and boot configuration.
    xorriso -osirrox on -indev "$base" -extract /md5sum.txt "$stage/base-md5sum.txt" \
        > "$stage/extract.log" 2>&1 || { cat "$stage/extract.log" >&2; exit 2; }
    awk '$2 !~ /^\.\/casper\/install-sources\.yaml$/ && $2 !~ /^casper\/install-sources\.yaml$/ && $2 !~ /^\.\/boot\/grub\/grub\.cfg$/ && $2 !~ /^boot\/grub\/grub\.cfg$/ && $2 !~ /^\.?\/?casper\/[^/]+\.squashfs$/ { print }' \
        "$stage/base-md5sum.txt" > "$stage/tree/md5sum.txt"
    : > "$stage/updated-checksums.txt"
    checksum_paths=(casper/localzet.squashfs casper/localzet.manifest casper/localzet.size \
                    casper/install-sources.yaml boot/grub/grub.cfg)
    [[ "$casper_layer" == localzet.squashfs ]] || checksum_paths+=("casper/$casper_layer")
    for path in "${checksum_paths[@]}"; do
        printf '%s  ./%s\n' "$(md5sum "$stage/tree/$path" | cut -d ' ' -f1)" "$path" >> "$stage/updated-checksums.txt"
    done
    cat "$stage/updated-checksums.txt" >> "$stage/tree/md5sum.txt"
    (cd "$stage/tree" && md5sum -c "$stage/updated-checksums.txt" --quiet)
    casper_map_args=(-map "$stage/tree/casper/$casper_layer" "/casper/$casper_layer")

    # Remove unused upstream root layers to avoid shipping duplicate root filesystems.
    remove_commands="$stage/remove-casper.xorriso"
    : > "$remove_commands"
    while IFS= read -r entry; do
        path="${entry#\'}"
        path="${path%\'}"
        if [[ "$path" == /casper/*.squashfs ]]; then
            [[ "$path" =~ ^/casper/[A-Za-z0-9._-]+\.squashfs$ ]] || {
                echo "Unsafe upstream Casper layer path: $path" >&2; exit 2;
            }
            printf -- "-rm '%s'\n" "$path" >> "$remove_commands"
        fi
    done < "$stage/base-files.txt"

    # Casper uses the Localzet live layer; Subiquity installs the Localzet root image.
    xorriso -indev "$base" -outdev "$stage/image.iso" -boot_image any replay \
        -boot_image any partition_cyl_align=all -overwrite on \
        -options_from_file "$remove_commands" \
        -map "$stage/tree/casper/localzet.squashfs" /casper/localzet.squashfs \
        -map "$stage/tree/casper/localzet.manifest" /casper/localzet.manifest \
        -map "$stage/tree/casper/localzet.size" /casper/localzet.size \
        -map "$stage/tree/casper/install-sources.yaml" /casper/install-sources.yaml \
        "${casper_map_args[@]}" \
        -map "$stage/tree/boot/grub/grub.cfg" /boot/grub/grub.cfg \
        -map "$stage/tree/md5sum.txt" /md5sum.txt -commit -end > "$stage/repack.log" 2>&1 || {
            cat "$stage/repack.log" >&2; echo "Failed to update Ubuntu ISO" >&2; exit 2;
        }
    xorriso -indev "$stage/image.iso" -report_el_torito plain > "$stage/boot-catalog.txt" 2>&1
    python3 "$helper" compare-boot-catalogs \
        "$stage/base-boot-catalog.txt" "$stage/boot-catalog.txt"
    xorriso -indev "$stage/image.iso" -find /casper -type f > "$stage/repacked-files.txt"
    grep -Fxq "'/casper/localzet.squashfs'" "$stage/repacked-files.txt"
    grep -Fxq "'/casper/localzet-live.squashfs'" "$stage/repacked-files.txt"
    # Confirm the installer source and Casper boot configuration survived repacking.
    xorriso -indev "$stage/image.iso" -osirrox on -extract /casper/install-sources.yaml \
        "$stage/install-sources.yaml" > "$stage/metadata-check.log" 2>&1 || {
        cat "$stage/metadata-check.log" >&2; echo "Repacked ISO lost installer metadata" >&2; exit 2;
    }
    cmp -s "$stage/tree/casper/install-sources.yaml" "$stage/install-sources.yaml" || {
        echo "Repacked ISO installer source differs from the prepared Localzet source" >&2; exit 2;
    }
    xorriso -osirrox on -indev "$stage/image.iso" -extract /boot/grub/grub.cfg \
        "$stage/grub-check.cfg" > "$stage/grub-check.log" 2>&1 || {
            cat "$stage/grub-check.log" >&2; echo "Repacked ISO lost GRUB configuration" >&2; exit 2;
        }
    grep -Fq "layerfs-path=$casper_layer" "$stage/grub-check.cfg" || {
        echo "Repacked GRUB configuration does not select the Localzet live layer" >&2; exit 2;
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

#!/usr/bin/env bash
# Run only inside a disposable Ubuntu amd64 build VM, never a workstation.
set -euo pipefail
export DEBIAN_FRONTEND=noninteractive
[[ ${EUID} == 0 && "${LOCALZET_DISPOSABLE_VM:-}" == 1 && $# == 1 ]] || {
    echo "Requires root in disposable VM: LOCALZET_DISPOSABLE_VM=1 $0 NEW_ROOTFS" >&2; exit 2;
}
[[ "$(dpkg --print-architecture)" == amd64 ]] || exit 2
repo="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
root="$(realpath -m -- "$1")"
[[ "$root" != / && ! -e "$root" && ! -L "$root" && "$root" != "$repo" && "$root" != "$repo/"* ]] || {
    echo "Choose a new rootfs outside the source checkout" >&2; exit 2;
}
base_iso="${LOCALZET_BASE_ISO:-}"
profile="${LOCALZET_ROOTFS_PROFILE:-install}"
[[ "$profile" == install || "$profile" == live ]] || { echo "Unknown rootfs profile" >&2; exit 2; }
installer_mode="${LOCALZET_LIVE_INSTALLER_MODE:-none}"
if [[ "$profile" == install ]]; then
    [[ "$installer_mode" == none ]] || {
        echo "Test installer mode belongs only to a bootable Live root" >&2; exit 2;
    }
else
    case "$installer_mode:${LOCALZET_AUTOINSTALL_TEST:-0}" in
        none:0|interactive-test:0|autoinstall-test:1) ;;
        *) echo "Invalid Live installer mode or autoinstall test fixture mismatch" >&2; exit 2 ;;
    esac
    if [[ "$installer_mode" == interactive-test && "${LOCALZET_LIVE_VISUAL_TEST:-0}" != 1 ]]; then
        echo "Interactive installer mode requires disposable visual instrumentation" >&2; exit 2
    fi
fi
if [[ -n "$base_iso" ]]; then
    [[ "${LOCALZET_INSTALL_TEST:-0}" == 0 ]] || {
        echo "The legacy VM disk writer requires the two-input synthetic image" >&2; exit 2;
    }
    [[ "${LOCALZET_BASE_ISO_VERIFIED:-}" == 1 ]] || {
        echo "LOCALZET_BASE_ISO must be checksum-verified by the caller" >&2; exit 2;
    }
    [[ -f "$base_iso" && ! -L "$base_iso" && -r "$base_iso" ]] || {
        echo "Base ISO must be a readable regular file" >&2; exit 2;
    }
    base_iso="$(realpath -e -- "$base_iso")"
    tools=(xorriso dpkg-deb chroot systemctl python3 mount umount mountpoint cp snap)
    if [[ "$profile" == live ]]; then tools+=(unmkinitramfs lsinitramfs); fi
    if [[ "$profile" == install && "${LOCALZET_LIVE_VISUAL_TEST:-0}" == 1 ]]; then
        echo "Visual test instrumentation is forbidden in the installed source" >&2; exit 2
    fi
else
    [[ "$profile" == install ]] || { echo "Live profile requires a verified base ISO" >&2; exit 2; }
    tools=(mmdebstrap dpkg-deb chroot systemctl mount umount)
    keyring=/usr/share/keyrings/ubuntu-archive-keyring.gpg
    [[ -r "$keyring" ]] || { echo "Missing Ubuntu archive keyring" >&2; exit 2; }
fi
for tool in "${tools[@]}"; do
    command -v "$tool" >/dev/null || { echo "Missing $tool" >&2; exit 2; }
done
build="$(mktemp -d)"
layer_mounts=()
overlay_mount=""
apt_sources_path=""
apt_lists_path=""
resolver_backup=""
resolver_original_exists=0
restore_root_resolver() {
    [[ -n "$resolver_backup" ]] || return 0
    rm -f -- "$root/etc/resolv.conf"
    if [[ $resolver_original_exists == 1 ]]; then
        cp -a -- "$resolver_backup" "$root/etc/resolv.conf"
    fi
    resolver_backup=""
    resolver_original_exists=0
}
cleanup_build() {
    set +e
    restore_root_resolver
    [[ -z "$apt_sources_path" ]] || rm -f -- "$apt_sources_path"
    [[ -z "$apt_lists_path" ]] || rm -rf -- "$apt_lists_path"
    if [[ -n "$overlay_mount" ]] && mountpoint -q "$overlay_mount"; then
        umount "$overlay_mount"
    fi
    for ((index=${#layer_mounts[@]}-1; index>=0; index--)); do
        mountpoint -q "${layer_mounts[$index]}" && umount "${layer_mounts[$index]}"
    done
    rm -rf -- "$build"
}
trap cleanup_build EXIT
export LOCALZET_REPO="$repo"
export LOCALZET_PACKAGE_VERSION=0.1.0~dev1
bash "$repo/scripts/build-desktop-deb.sh" "$build"
export LOCALZET_DESKTOP_DEB="$build/localzet-desktop_${LOCALZET_PACKAGE_VERSION}_all.deb"
mkdir -p "$(dirname "$root")"
if [[ -n "$base_iso" ]]; then
    install_sources="$build/install-sources.yaml"
    boot_config="$build/upstream-grub.cfg"
    xorriso -osirrox on -indev "$base_iso" \
        -extract /casper/install-sources.yaml "$install_sources" \
        -extract /boot/grub/grub.cfg "$boot_config" -end
    [[ -s "$install_sources" ]] || {
        echo "Ubuntu Desktop ISO is missing Casper install sources" >&2; exit 2;
    }
    xorriso -indev "$base_iso" -find / -type f > "$build/base-files.txt" 2> "$build/base-list.log" || {
        cat "$build/base-list.log" >&2; echo "Cannot inspect Ubuntu ISO files" >&2; exit 2;
    }
    helper="$repo/scripts/ubuntu_iso_layers.py"
    # The catalog and initramfs select different roots on Ubuntu Desktop.
    if [[ "$profile" == live ]]; then
        xorriso -osirrox on -indev "$base_iso" -extract /casper/initrd "$build/upstream-initrd" -end
        unmkinitramfs "$build/upstream-initrd" "$build/initramfs"
        mapfile -t defaults < <(find "$build/initramfs" -type f -path '*/conf/conf.d/default-layer.conf')
        [[ ${#defaults[@]} == 1 ]] || { echo "Expected exactly one Casper initramfs default-layer.conf" >&2; exit 2; }
        python3 "$helper" rootfs-layers "$install_sources" "$build/base-files.txt" --locale ru \
            --boot-config "$boot_config" --initrd-default "${defaults[0]}" > "$build/install-layers.txt"
    else
        python3 "$helper" layers "$install_sources" "$build/base-files.txt" --locale ru > "$build/install-layers.txt"
    fi
    printf "Verified upstream Casper layer chain:\n"
    cat "$build/install-layers.txt"
    mapfile -t install_layers < "$build/install-layers.txt"
    [[ ${#install_layers[@]} -gt 0 ]] || { echo "Ubuntu Desktop source has no root filesystem layers" >&2; exit 2; }
    extract_args=()
    for layer in "${install_layers[@]}"; do
        extract_args+=( -extract "/casper/$layer" "$build/$layer" )
    done
    xorriso -osirrox on -indev "$base_iso" "${extract_args[@]}" -end

    lower_dirs=()
    for index in "${!install_layers[@]}"; do
        layer_mount="$build/mount-$index"
        mkdir -p "$layer_mount"
        mount -t squashfs -o loop,ro "$build/${install_layers[$index]}" "$layer_mount"
        layer_mounts+=("$layer_mount")
        lower_dirs+=("$layer_mount")
    done
    for ((left=0, right=${#lower_dirs[@]}-1; left<right; left++, right--)); do
        swap="${lower_dirs[$left]}"
        lower_dirs[left]="${lower_dirs[right]}"
        lower_dirs[right]="$swap"
    done
    overlay_mount="$build/merged"
    mkdir -p "$root" "$overlay_mount" "$build/upper" "$build/work"
    lowerdir="$(IFS=:; printf '%s' "${lower_dirs[*]}")"
    mount -t overlay overlay -o "lowerdir=$lowerdir,upperdir=$build/upper,workdir=$build/work" "$overlay_mount"
    cp -a --reflink=auto "$overlay_mount/." "$root/"
    umount "$overlay_mount"
    overlay_mount=""
    for ((index=${#layer_mounts[@]}-1; index>=0; index--)); do
        umount "${layer_mounts[$index]}"
    done
    layer_mounts=()
    if [[ "$profile" == live && ! -x "$root/usr/lib/user-setup/user-setup-apply" ]]; then
        echo "Verified Live layer lacks Casper's user-setup helper" >&2; exit 2
    fi
    # The source ISO layers do not guarantee Subiquity's LVM probe or the
    # GNOME Web app pinned by Localzet. Keep both in the authenticated apt overlay.
    apt_sources=/tmp/localzet-live-packages.sources
    apt_lists=/tmp/localzet-live-apt-lists
    apt_sources_path="$root$apt_sources"
    apt_lists_path="$root$apt_lists"
    cat > "$apt_sources_path" <<'EOF'
Types: deb
URIs: http://archive.ubuntu.com/ubuntu
Suites: resolute resolute-updates resolute-backports
Components: main restricted universe multiverse
Signed-By: /usr/share/keyrings/ubuntu-archive-keyring.gpg

Types: deb
URIs: http://security.ubuntu.com/ubuntu
Suites: resolute-security
Components: main restricted universe multiverse
Signed-By: /usr/share/keyrings/ubuntu-archive-keyring.gpg
EOF
    mkdir -p "$apt_lists_path/partial"
    apt_options=(-o "Dir::Etc::sourcelist=$apt_sources" -o Dir::Etc::sourceparts=-
                 -o "Dir::State::lists=$apt_lists")
    resolver_backup="$build/resolv.conf.original"
    if [[ -e "$root/etc/resolv.conf" || -L "$root/etc/resolv.conf" ]]; then
        cp -a -- "$root/etc/resolv.conf" "$resolver_backup"
        resolver_original_exists=1
    fi
    cp -L /etc/resolv.conf "$build/resolv.conf.host"
    rm -f -- "$root/etc/resolv.conf"
    install -m 0644 "$build/resolv.conf.host" "$root/etc/resolv.conf"
    chroot "$root" apt-get "${apt_options[@]}" update
    chroot "$root" apt-get "${apt_options[@]}" install --yes --no-install-recommends --no-upgrade lvm2 epiphany-browser
    if ! chroot "$root" /bin/sh -eu -s <<'VERIFY_PINNED_WEB'
desktop=/usr/share/applications/org.gnome.Epiphany.desktop
test "$(dpkg-query -W -f='${db:Status-Status}' epiphany-browser)" = installed
test -s "$desktop"
grep -Fxq 'Icon=org.gnome.Epiphany' "$desktop"
executable="$(awk -F= '
    $0 == "[Desktop Entry]" { entry = 1; next }
    entry && /^\[/ { exit }
    entry && $1 == "Exec" { split($2, parts, "[[:space:]]+"); print parts[1]; exit }
' "$desktop")"
case "$executable" in
    epiphany|epiphany-browser|/usr/bin/epiphany|/usr/bin/epiphany-browser)
        test -x "$(command -v "$executable")" ;;
    *) exit 1 ;;
esac
dpkg-query -W -f='Pinned browser: ${Package} ${Version}\n' epiphany-browser
VERIFY_PINNED_WEB
    then
        echo "The authenticated Ubuntu rootfs lacks the pinned GNOME Web launcher, executable, or icon key" >&2
        exit 2
    fi
    if [[ "$profile" == live && "${LOCALZET_LIVE_VISUAL_TEST:-0}" == 1 ]]; then
        chroot "$root" apt-get "${apt_options[@]}" install --yes --no-install-recommends --no-upgrade python3-pyatspi
        chroot "$root" /usr/bin/python3 -c 'import pyatspi; import gi'
        echo "PASS: disposable Live accessibility agent dependencies import"
    fi
    restore_root_resolver
    rm -rf -- "$apt_sources_path" "$apt_lists_path"
    apt_sources_path=""
    apt_lists_path=""
    [[ -x "$root/usr/sbin/pvscan" || -x "$root/sbin/pvscan" ]] || {
        echo "Live installer is missing the LVM pvscan probe" >&2; exit 2;
    }
    # Only explicit disposable Live installer tests retain the signed seed.
    if [[ "$profile" == live && "$installer_mode" != none ]]; then
        python3 "$repo/scripts/snap_seed.py" "$root" --name ubuntu-desktop-bootstrap --verify-existing
    elif [[ "$profile" == install ]]; then
        python3 "$repo/scripts/snap_seed.py" "$root" --name ubuntu-desktop-bootstrap --verify-absent
    fi
    source_os_release="$root/usr/lib/os-release"
    [[ -f "$source_os_release" ]] || source_os_release="$root/etc/os-release"
    if [[ ! -r "$source_os_release" ]] || \
        ! grep -Eq '^ID=ubuntu$' "$source_os_release" || \
        ! grep -Eq '^VERSION_ID="?26\.04"?$' "$source_os_release" || \
        ! grep -Eq '^UBUNTU_CODENAME=resolute$' "$source_os_release"; then
            echo "Unsupported base image: expected Ubuntu 26.04 (resolute)" >&2; exit 2;
    fi
    LOCALZET_ROOTFS_PROFILE="$profile" LOCALZET_CASPER_INITRD="$build/upstream-initrd" \
        bash "$repo/packaging/live/customize-rootfs.sh" "$root"
    printf '%s\n' "$profile" > "$root/usr/lib/localzet/rootfs-profile"
else
# Use a minimal GNOME stack, not the Ubuntu-branded desktop metapackage.
packages="ubuntu-keyring,ubuntu-minimal,systemd-sysv,linux-generic,linux-firmware,casper,initramfs-tools,lvm2,dbus,dbus-user-session,gdm3,gnome-session,gnome-shell,gnome-control-center,gnome-settings-daemon,nautilus,gnome-software,epiphany-browser,ptyxis,gnome-calculator,gnome-text-editor,network-manager,pipewire-audio,wireplumber,xwayland,libgl1-mesa-dri,fonts-dejavu-core,fonts-noto-core,yaru-theme-gtk,yaru-theme-icon,dconf-cli,libglib2.0-bin,libnotify-bin,locales,language-pack-ru,language-pack-gnome-ru,python3,python3-gi,gir1.2-gtk-4.0,gir1.2-adw-1,power-profiles-daemon,gtk-update-icon-cache,shared-mime-info,desktop-file-utils,pkexec,procps"
if [[ "$profile" == live ]]; then
    packages+=",sudo"
fi
if [[ "${LOCALZET_INSTALL_TEST:-0}" == 1 ]]; then
    export LOCALZET_INSTALL_TEST
    packages+=",parted,dosfstools,e2fsprogs,squashfs-tools,grub-efi-amd64-bin,grub-pc-bin,grub2-common,sudo"
fi
if [[ "${LOCALZET_AUTOINSTALL_TEST:-0}" == 1 ]]; then
    export LOCALZET_AUTOINSTALL_TEST
fi
if [[ "${LOCALZET_WINDOWS:-0}" == 1 ]]; then
    packages+=",wine,wine64,fonts-wine"
fi
if [[ "${LOCALZET_LIVE_VISUAL_TEST:-0}" == 1 ]]; then
    export LOCALZET_LIVE_VISUAL_TEST
    packages+=",python3-pyatspi"
fi
# shellcheck disable=SC2016 # mmdebstrap expands this hook in its own shell.
mmdebstrap --mode=root --variant=apt --format=directory --architectures=amd64 \
    --keyring="$keyring" --include="$packages" \
    --customize-hook='bash "$LOCALZET_REPO/packaging/live/customize-rootfs.sh" "$1"' \
    resolute "$root" \
    "deb https://archive.ubuntu.com/ubuntu resolute main restricted universe multiverse" \
    "deb https://archive.ubuntu.com/ubuntu resolute-updates main restricted universe multiverse" \
    "deb https://security.ubuntu.com/ubuntu resolute-security main restricted universe multiverse"
fi
echo "Prepared Live rootfs: $root"

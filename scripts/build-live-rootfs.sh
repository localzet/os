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
if [[ -n "$base_iso" ]]; then
    [[ "${LOCALZET_BASE_ISO_VERIFIED:-}" == 1 ]] || {
        echo "LOCALZET_BASE_ISO must be checksum-verified by the caller" >&2; exit 2;
    }
    [[ -f "$base_iso" && ! -L "$base_iso" && -r "$base_iso" ]] || {
        echo "Base ISO must be a readable regular file" >&2; exit 2;
    }
    base_iso="$(realpath -e -- "$base_iso")"
    tools=(xorriso unsquashfs dpkg-deb chroot systemctl)
else
    tools=(mmdebstrap dpkg-deb chroot systemctl)
    keyring=/usr/share/keyrings/ubuntu-archive-keyring.gpg
    [[ -r "$keyring" ]] || { echo "Missing Ubuntu archive keyring" >&2; exit 2; }
fi
for tool in "${tools[@]}"; do
    command -v "$tool" >/dev/null || { echo "Missing $tool" >&2; exit 2; }
done
build="$(mktemp -d)"
trap 'rm -rf -- "$build"' EXIT
export LOCALZET_REPO="$repo"
export LOCALZET_PACKAGE_VERSION=0.1.0~dev1
bash "$repo/scripts/build-desktop-deb.sh" "$build"
export LOCALZET_DESKTOP_DEB="$build/localzet-desktop_${LOCALZET_PACKAGE_VERSION}_all.deb"
mkdir -p "$(dirname "$root")"
if [[ -n "$base_iso" ]]; then
    squashfs="$build/filesystem.squashfs"
    install_sources="$build/install-sources.yaml"
    xorriso -osirrox on -indev "$base_iso" \
        -extract /casper/filesystem.squashfs "$squashfs" \
        -extract /casper/install-sources.yaml "$install_sources" -end
    [[ -s "$squashfs" && -s "$install_sources" ]] || {
        echo "Ubuntu Desktop ISO is missing Casper filesystem or install sources" >&2; exit 2;
    }
    grep -q '[^[:space:]]' "$install_sources" || {
        echo "Casper install-sources.yaml is empty" >&2; exit 2;
    }
    unsquashfs -s "$squashfs" >/dev/null || {
        echo "Casper filesystem.squashfs is corrupt or unsupported" >&2; exit 2;
    }
    unsquashfs -no-progress -d "$root" "$squashfs"
    source_os_release="$root/usr/lib/os-release"
    [[ -f "$source_os_release" ]] || source_os_release="$root/etc/os-release"
    if [[ ! -r "$source_os_release" ]] || \
        ! grep -Eq '^ID=ubuntu$' "$source_os_release" || \
        ! grep -Eq '^VERSION_ID="?26\.04"?$' "$source_os_release" || \
        ! grep -Eq '^UBUNTU_CODENAME=resolute$' "$source_os_release"; then
            echo "Unsupported base image: expected Ubuntu 26.04 (resolute)" >&2; exit 2;
    fi
    bash "$repo/packaging/live/customize-rootfs.sh" "$root"
else
# Use a minimal GNOME stack, not the Ubuntu-branded desktop metapackage.
packages="ubuntu-keyring,ubuntu-minimal,systemd-sysv,linux-generic,linux-firmware,casper,initramfs-tools,dbus,dbus-user-session,gdm3,gnome-session,gnome-shell,gnome-control-center,gnome-settings-daemon,nautilus,gnome-software,epiphany-browser,ptyxis,gnome-calculator,gnome-text-editor,network-manager,pipewire-audio,wireplumber,xwayland,libgl1-mesa-dri,fonts-dejavu-core,fonts-noto-core,yaru-theme-gtk,yaru-theme-icon,dconf-cli,libglib2.0-bin,libnotify-bin,locales,language-pack-ru,language-pack-gnome-ru,python3,python3-gi,gir1.2-gtk-4.0,gir1.2-adw-1,power-profiles-daemon,gtk-update-icon-cache,shared-mime-info,desktop-file-utils,pkexec,procps"
if [[ "${LOCALZET_INSTALL_TEST:-0}" == 1 ]]; then
    export LOCALZET_INSTALL_TEST
    packages+=",parted,dosfstools,e2fsprogs,squashfs-tools,grub-efi-amd64-bin,grub-pc-bin,grub2-common,sudo"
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

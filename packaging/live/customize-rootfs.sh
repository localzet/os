#!/usr/bin/env bash
# mmdebstrap customize hook. Only called against a fresh disposable build root.
set -euo pipefail
root="$(realpath -e -- "$1")"
[[ "$root" != / && -n "${LOCALZET_REPO:-}" && -f "${LOCALZET_DESKTOP_DEB:-}" ]] || exit 2
profile="${LOCALZET_ROOTFS_PROFILE:-install}"
[[ "$profile" == install || "$profile" == live ]] || { echo "Unknown rootfs profile" >&2; exit 2; }
if [[ "$profile" == live ]]; then
    # The verified upstream Casper initrd boots the Live profile. Do not
    # fabricate an installed-system initrd in a Live-only filesystem.
    casper_initrd="${LOCALZET_CASPER_INITRD:-}"
    [[ "${LOCALZET_DISPOSABLE_VM:-}" == 1 && "${LOCALZET_BASE_ISO_VERIFIED:-}" == 1 \
        && -n "$casper_initrd" && -f "$casper_initrd" && ! -L "$casper_initrd" && -s "$casper_initrd" ]] || {
        echo "Live profile requires a verified upstream Casper initrd" >&2; exit 2;
    }
    casper_listing="$(lsinitramfs "$casper_initrd")"
    if ! grep -Eq '(^|/)vmd\.ko(\.(zst|xz|gz))?install -m 0644 "$LOCALZET_DESKTOP_DEB" "$root/tmp/localzet-desktop.deb"
chroot "$root" dpkg -i /tmp/localzet-desktop.deb
rm "$root/tmp/localzet-desktop.deb"
cat > "$root/usr/lib/os-release" <<'EOF'
NAME="Localzet OS"
PRETTY_NAME="Localzet OS (development)"
ID=localzet
ID_LIKE="ubuntu debian"
VERSION_ID="0.1"
VERSION_CODENAME=aurora
UBUNTU_CODENAME=resolute
HOME_URL="https://github.com/localzet/os"
EOF
ln -sfn ../usr/lib/os-release "$root/etc/os-release"
printf 'en_US.UTF-8 UTF-8\nru_RU.UTF-8 UTF-8\n' > "$root/etc/locale.gen"
chroot "$root" locale-gen
chroot "$root" update-locale LANG=ru_RU.UTF-8
mkdir -p "$root/etc/dconf/profile" "$root/etc/dconf/db/localzet.d"
printf 'user-db:user\nsystem-db:localzet\n' > "$root/etc/dconf/profile/user"
cat > "$root/etc/dconf/db/localzet.d/00-desktop" <<'EOF'
[org/gnome/shell]
enabled-extensions=['localzet-shell@localzet.com']
disable-user-extensions=false

[org/gnome/desktop/background]
picture-uri='file:///usr/share/backgrounds/localzet/aurora-blue.webp'
picture-uri-dark='file:///usr/share/backgrounds/localzet/aurora-blue.webp'

[org/gnome/desktop/interface]
color-scheme='prefer-dark'
accent-color='blue'
icon-theme='Localzet'
gtk-theme='Localzet-Aurora-Blue'

[org/gnome/desktop/input-sources]
sources=[('xkb', 'us'), ('xkb', 'ru')]
EOF
chroot "$root" dconf update
mkdir -p "$root/usr/share/desktop-provision"
cat > "$root/usr/share/desktop-provision/whitelabel.yaml" <<'EOF'
mode: standard
app-name: "Localzet OS"
theme:
  light:
    accent-color: "#5799f5"
    elevated-button-color: "#5799f5"
    elevated-button-text-color: "#091120"
  dark:
    accent-color: "#5799f5"
    elevated-button-color: "#5799f5"
    elevated-button-text-color: "#091120"
EOF
mkdir -p "$root/var/lib/AccountsService/users"
cat > "$root/var/lib/AccountsService/users/localzet" <<'EOF'
[User]
XSession=localzet
SystemAccount=false
EOF
chmod 0600 "$root/var/lib/AccountsService/users/localzet"
blue_theme_css="$root/usr/share/themes/Localzet-Aurora-Blue/gtk-4.0/gtk.css"
[[ -f "$blue_theme_css" ]] || {
    echo "Aurora Blue GTK4 stylesheet missing from the desktop package" >&2; exit 2;
}
gtk_skel_css="$root/etc/skel/.config/gtk-4.0/gtk.css"
mkdir -p "$(dirname "$gtk_skel_css")"
{
    printf '%s\n' '@import url("resource:///com/ubuntu/themes/Yaru-dark/4.0/gtk.css");'
    printf '%s\n' '/* Localzet Aurora override start */'
    sed '/^[[:space:]]*@import[[:space:]]/d' "$blue_theme_css"
    printf '%s\n' '/* Localzet Aurora override end */'
} > "$gtk_skel_css"
chmod 0644 "$gtk_skel_css"
install -D -m 0644 "$LOCALZET_REPO/packaging/live/localzet-live-ready.py" "$root/usr/lib/localzet/localzet-live-ready.py"
install -D -m 0644 "$LOCALZET_REPO/scripts/gnome-icon-resolution-smoke.py" "$root/usr/lib/localzet/gnome-icon-resolution-smoke.py"
install -D -m 0644 "$LOCALZET_REPO/scripts/gnome-shell-log-smoke.py" "$root/usr/lib/localzet/gnome-shell-log-smoke.py"
install -D -m 0644 "$LOCALZET_REPO/scripts/live-appearance-verify.py" "$root/usr/lib/localzet/live-appearance-verify.py"
install -D -m 0644 "$LOCALZET_REPO/packaging/live/localzet-live-ready.service" "$root/usr/lib/systemd/system/localzet-live-ready.service"
install -D -m 0755 "$LOCALZET_REPO/packaging/live/install-desktop-bootstrap.sh" \
    "$root/usr/lib/localzet/install-desktop-bootstrap.sh"
systemctl --root="$root" enable localzet-live-ready.service NetworkManager.service
systemctl --root="$root" set-default graphical.target
# GDM package names/aliases may differ; require a real unit.
for unit in gdm.service gdm3.service; do
    if [[ -f "$root/usr/lib/systemd/system/$unit" || -f "$root/lib/systemd/system/$unit" ]]; then
        systemctl --root="$root" enable "$unit"
        break
    fi
done
[[ -L "$root/etc/systemd/system/display-manager.service" ]] || {
    echo "GDM display-manager alias missing" >&2; exit 2;
}
if [[ "$profile" == install ]]; then
    # Generate the installed-system initramfs with the target's modules.
    initramfs_mounts=()
    cleanup_initramfs_mounts() {
        local index mount_name status=$? cleanup_status=0
        local -a failed_mounts=()
        trap - EXIT
        for ((index=${#initramfs_mounts[@]}-1; index>=0; index--)); do
            mount_name="${initramfs_mounts[$index]}"
            if umount "$root/$mount_name"; then
                continue
            else
                cleanup_status=$?
                failed_mounts+=("$root/$mount_name")
            fi
        done
        if [[ ${#failed_mounts[@]} -gt 0 ]]; then
            printf 'Failed to unmount rootfs runtime filesystems: %s\n' "${failed_mounts[*]}" >&2
        fi
        [[ $status == 0 ]] || return "$status"
        return "$cleanup_status"
    }
    trap cleanup_initramfs_mounts EXIT
    for mount_name in dev proc sys run; do
        mkdir -p "$root/$mount_name"
    done
    mount --bind /dev "$root/dev"
    initramfs_mounts+=(dev)
    mount -t proc proc "$root/proc"
    initramfs_mounts+=(proc)
    mount -t sysfs sysfs "$root/sys"
    initramfs_mounts+=(sys)
    mount -t tmpfs -o mode=755 tmpfs "$root/run"
    initramfs_mounts+=(run)
    initramfs_modules="$root/etc/initramfs-tools/modules"
    mkdir -p "$(dirname "$initramfs_modules")"
    if [[ -L "$initramfs_modules" || ( -e "$initramfs_modules" && ! -f "$initramfs_modules" ) ]]; then
        echo "Refusing an unsafe initramfs modules file" >&2
        exit 2
    fi
    if [[ ! -e "$initramfs_modules" ]]; then
        install -m 0644 /dev/null "$initramfs_modules"
    fi
    if ! grep -Fxq vmd "$initramfs_modules"; then
        printf 'vmd\n' >> "$initramfs_modules"
    fi
    chroot "$root" update-initramfs -u -k all
    cleanup_initramfs_mounts
    trap - EXIT

    # The Live ISO uses Ubuntu's verified Casper initrd, not this installed root initrd.
    shopt -s nullglob
    initrds=("$root"/boot/initrd.img-*)
    [[ ${#initrds[@]} -ge 1 ]] || { echo "No initramfs found" >&2; exit 2; }
    for initrd in "${initrds[@]}"; do
        [[ -s "$initrd" ]] || { echo "Empty initramfs: ${initrd##*/}" >&2; exit 2; }
        if ! chroot "$root" lsinitramfs "/boot/${initrd##*/}" \
            | grep -Eq '(^|/)vmd\.ko(\.(zst|xz|gz))?$'; then
            echo "Intel VMD driver is missing from ${initrd##*/}" >&2
            exit 2
        fi
    done
fi
# The Live user is generated by Casper at boot.
if grep -q '^localzet:' "$root/etc/passwd"; then
    echo "Build rootfs already contains the Live user" >&2
    exit 2
fi

mkdir -p "$root/etc/skel/.local/share/org.gnome.Ptyxis/palettes"
install -m 0644 "$LOCALZET_REPO/assets/terminal-palettes/"*.palette \
    "$root/etc/skel/.local/share/org.gnome.Ptyxis/palettes/"

if [[ "${LOCALZET_LIVE_VISUAL_TEST:-0}" == 1 ]]; then
    install -D -m 0644 /dev/null "$root/usr/lib/localzet/localzet-visual-test-mode"
    install -D -m 0644 "$LOCALZET_REPO/packaging/live/localzet-test-player.desktop" \
        "$root/usr/share/applications/localzet-test-player.desktop"
    install -D -m 0644 "$LOCALZET_REPO/scripts/gnome-visual-test-agent.py" \
        "$root/usr/lib/localzet/gnome-visual-test-agent.py"
    install -D -m 0644 "$LOCALZET_REPO/scripts/gnome-test-mpris.py" \
        "$root/usr/lib/localzet/gnome-test-mpris.py"
    install -D -m 0644 "$LOCALZET_REPO/packaging/live/localzet-visual-test-agent.service" \
        "$root/usr/lib/systemd/system/localzet-visual-test-agent.service"
    install -D -m 0644 "$LOCALZET_REPO/packaging/live/90-localzet-visual-test-uaccess.rules" \
        "$root/etc/udev/rules.d/90-localzet-visual-test-uaccess.rules"
    systemctl --root="$root" enable localzet-visual-test-agent.service
fi

if [[ "${LOCALZET_INSTALL_TEST:-0}" == 1 ]]; then
    for file in vm-install-test.sh vm-installed-ready.sh; do
        install -D -m 0644 "$LOCALZET_REPO/packaging/installer/$file" "$root/usr/lib/localzet/$file"
    done
    for unit in localzet-install-test.service localzet-installed-test.service; do
        install -D -m 0644 "$LOCALZET_REPO/packaging/installer/$unit" "$root/usr/lib/systemd/system/$unit"
    done
    systemctl --root="$root" enable localzet-install-test.service
fi

# Add only a post-install probe to disposable Subiquity test images.
if [[ "${LOCALZET_AUTOINSTALL_TEST:-0}" == 1 ]]; then
    install -D -m 0644 "$LOCALZET_REPO/packaging/installer/vm-installed-ready.sh" \
        "$root/usr/lib/localzet/vm-installed-ready.sh"
    install -D -m 0644 "$LOCALZET_REPO/packaging/installer/localzet-installed-test.service" \
        "$root/usr/lib/systemd/system/localzet-installed-test.service"
    install -D -m 0755 "$LOCALZET_REPO/packaging/installer/autoinstall-diagnostics.sh" \
        "$root/usr/lib/localzet/autoinstall-diagnostics.sh"
    install -D -m 0644 "$LOCALZET_REPO/packaging/installer/localzet-autoinstall-diagnostics.service" \
        "$root/usr/lib/systemd/system/localzet-autoinstall-diagnostics.service"
    install -D -m 0644 "$LOCALZET_REPO/packaging/installer/localzet-autoinstall-diagnostics.timer" \
        "$root/usr/lib/systemd/system/localzet-autoinstall-diagnostics.timer"
    systemctl --root="$root" enable localzet-autoinstall-diagnostics.timer
fi
 <<< "$casper_listing"; then
        echo "Intel VMD driver is missing from verified Casper initrd" >&2; exit 2
    fi
    echo "PASS: Live profile uses verified upstream Casper initrd with Intel VMD"
fi
install -m 0644 "$LOCALZET_DESKTOP_DEB" "$root/tmp/localzet-desktop.deb"
chroot "$root" dpkg -i /tmp/localzet-desktop.deb
rm "$root/tmp/localzet-desktop.deb"
cat > "$root/usr/lib/os-release" <<'EOF'
NAME="Localzet OS"
PRETTY_NAME="Localzet OS (development)"
ID=localzet
ID_LIKE="ubuntu debian"
VERSION_ID="0.1"
VERSION_CODENAME=aurora
UBUNTU_CODENAME=resolute
HOME_URL="https://github.com/localzet/os"
EOF
ln -sfn ../usr/lib/os-release "$root/etc/os-release"
printf 'en_US.UTF-8 UTF-8\nru_RU.UTF-8 UTF-8\n' > "$root/etc/locale.gen"
chroot "$root" locale-gen
chroot "$root" update-locale LANG=ru_RU.UTF-8
mkdir -p "$root/etc/dconf/profile" "$root/etc/dconf/db/localzet.d"
printf 'user-db:user\nsystem-db:localzet\n' > "$root/etc/dconf/profile/user"
cat > "$root/etc/dconf/db/localzet.d/00-desktop" <<'EOF'
[org/gnome/shell]
enabled-extensions=['localzet-shell@localzet.com']
disable-user-extensions=false

[org/gnome/desktop/background]
picture-uri='file:///usr/share/backgrounds/localzet/aurora-blue.webp'
picture-uri-dark='file:///usr/share/backgrounds/localzet/aurora-blue.webp'

[org/gnome/desktop/interface]
color-scheme='prefer-dark'
accent-color='blue'
icon-theme='Localzet'
gtk-theme='Localzet-Aurora-Blue'

[org/gnome/desktop/input-sources]
sources=[('xkb', 'us'), ('xkb', 'ru')]
EOF
chroot "$root" dconf update
mkdir -p "$root/usr/share/desktop-provision"
cat > "$root/usr/share/desktop-provision/whitelabel.yaml" <<'EOF'
mode: standard
app-name: "Localzet OS"
theme:
  light:
    accent-color: "#5799f5"
    elevated-button-color: "#5799f5"
    elevated-button-text-color: "#091120"
  dark:
    accent-color: "#5799f5"
    elevated-button-color: "#5799f5"
    elevated-button-text-color: "#091120"
EOF
mkdir -p "$root/var/lib/AccountsService/users"
cat > "$root/var/lib/AccountsService/users/localzet" <<'EOF'
[User]
XSession=localzet
SystemAccount=false
EOF
chmod 0600 "$root/var/lib/AccountsService/users/localzet"
blue_theme_css="$root/usr/share/themes/Localzet-Aurora-Blue/gtk-4.0/gtk.css"
[[ -f "$blue_theme_css" ]] || {
    echo "Aurora Blue GTK4 stylesheet missing from the desktop package" >&2; exit 2;
}
gtk_skel_css="$root/etc/skel/.config/gtk-4.0/gtk.css"
mkdir -p "$(dirname "$gtk_skel_css")"
{
    printf '%s\n' '@import url("resource:///com/ubuntu/themes/Yaru-dark/4.0/gtk.css");'
    printf '%s\n' '/* Localzet Aurora override start */'
    sed '/^[[:space:]]*@import[[:space:]]/d' "$blue_theme_css"
    printf '%s\n' '/* Localzet Aurora override end */'
} > "$gtk_skel_css"
chmod 0644 "$gtk_skel_css"
install -D -m 0644 "$LOCALZET_REPO/packaging/live/localzet-live-ready.py" "$root/usr/lib/localzet/localzet-live-ready.py"
install -D -m 0644 "$LOCALZET_REPO/scripts/gnome-icon-resolution-smoke.py" "$root/usr/lib/localzet/gnome-icon-resolution-smoke.py"
install -D -m 0644 "$LOCALZET_REPO/scripts/gnome-shell-log-smoke.py" "$root/usr/lib/localzet/gnome-shell-log-smoke.py"
install -D -m 0644 "$LOCALZET_REPO/scripts/live-appearance-verify.py" "$root/usr/lib/localzet/live-appearance-verify.py"
install -D -m 0644 "$LOCALZET_REPO/packaging/live/localzet-live-ready.service" "$root/usr/lib/systemd/system/localzet-live-ready.service"
install -D -m 0755 "$LOCALZET_REPO/packaging/live/install-desktop-bootstrap.sh" \
    "$root/usr/lib/localzet/install-desktop-bootstrap.sh"
systemctl --root="$root" enable localzet-live-ready.service NetworkManager.service
systemctl --root="$root" set-default graphical.target
# GDM package names/aliases may differ; require a real unit.
for unit in gdm.service gdm3.service; do
    if [[ -f "$root/usr/lib/systemd/system/$unit" || -f "$root/lib/systemd/system/$unit" ]]; then
        systemctl --root="$root" enable "$unit"
        break
    fi
done
[[ -L "$root/etc/systemd/system/display-manager.service" ]] || {
    echo "GDM display-manager alias missing" >&2; exit 2;
}
# Generate the installed-system initramfs with the target's Dracut modules.
initramfs_mounts=()
cleanup_initramfs_mounts() {
    local index mount_name status=$? cleanup_status=0
    local -a failed_mounts=()
    trap - EXIT
    for ((index=${#initramfs_mounts[@]}-1; index>=0; index--)); do
        mount_name="${initramfs_mounts[$index]}"
        if umount "$root/$mount_name"; then
            continue
        else
            cleanup_status=$?
            failed_mounts+=("$root/$mount_name")
        fi
    done
    if [[ ${#failed_mounts[@]} -gt 0 ]]; then
        printf 'Failed to unmount rootfs runtime filesystems: %s\n' "${failed_mounts[*]}" >&2
    fi
    [[ $status == 0 ]] || return "$status"
    return "$cleanup_status"
}
trap cleanup_initramfs_mounts EXIT
for mount_name in dev proc sys run; do
    mkdir -p "$root/$mount_name"
done
mount --bind /dev "$root/dev"
initramfs_mounts+=(dev)
mount -t proc proc "$root/proc"
initramfs_mounts+=(proc)
mount -t sysfs sysfs "$root/sys"
initramfs_mounts+=(sys)
mount -t tmpfs -o mode=755 tmpfs "$root/run"
initramfs_mounts+=(run)
initramfs_modules="$root/etc/initramfs-tools/modules"
mkdir -p "$(dirname "$initramfs_modules")"
if [[ -L "$initramfs_modules" || ( -e "$initramfs_modules" && ! -f "$initramfs_modules" ) ]]; then
    echo "Refusing an unsafe initramfs modules file" >&2
    exit 2
fi
if [[ ! -e "$initramfs_modules" ]]; then
    install -m 0644 /dev/null "$initramfs_modules"
fi
if ! grep -Fxq vmd "$initramfs_modules"; then
    printf 'vmd\n' >> "$initramfs_modules"
fi
chroot "$root" update-initramfs -u -k all
cleanup_initramfs_mounts
trap - EXIT

# The Live ISO uses Ubuntu's verified Casper initrd, not this installed root initrd.
shopt -s nullglob
initrds=("$root"/boot/initrd.img-*)
[[ ${#initrds[@]} -ge 1 ]] || { echo "No initramfs found" >&2; exit 2; }
for initrd in "${initrds[@]}"; do
    [[ -s "$initrd" ]] || { echo "Empty initramfs: ${initrd##*/}" >&2; exit 2; }
    if ! chroot "$root" lsinitramfs "/boot/${initrd##*/}" \
        | grep -Eq '(^|/)vmd\.ko(\.(zst|xz|gz))?$'; then
        echo "Intel VMD driver is missing from ${initrd##*/}" >&2
        exit 2
    fi
done
# The Live user is generated by Casper at boot.
if grep -q '^localzet:' "$root/etc/passwd"; then
    echo "Build rootfs already contains the Live user" >&2
    exit 2
fi

mkdir -p "$root/etc/skel/.local/share/org.gnome.Ptyxis/palettes"
install -m 0644 "$LOCALZET_REPO/assets/terminal-palettes/"*.palette \
    "$root/etc/skel/.local/share/org.gnome.Ptyxis/palettes/"

if [[ "${LOCALZET_LIVE_VISUAL_TEST:-0}" == 1 ]]; then
    install -D -m 0644 /dev/null "$root/usr/lib/localzet/localzet-visual-test-mode"
    install -D -m 0644 "$LOCALZET_REPO/packaging/live/localzet-test-player.desktop" \
        "$root/usr/share/applications/localzet-test-player.desktop"
    install -D -m 0644 "$LOCALZET_REPO/scripts/gnome-visual-test-agent.py" \
        "$root/usr/lib/localzet/gnome-visual-test-agent.py"
    install -D -m 0644 "$LOCALZET_REPO/scripts/gnome-test-mpris.py" \
        "$root/usr/lib/localzet/gnome-test-mpris.py"
    install -D -m 0644 "$LOCALZET_REPO/packaging/live/localzet-visual-test-agent.service" \
        "$root/usr/lib/systemd/system/localzet-visual-test-agent.service"
    install -D -m 0644 "$LOCALZET_REPO/packaging/live/90-localzet-visual-test-uaccess.rules" \
        "$root/etc/udev/rules.d/90-localzet-visual-test-uaccess.rules"
    systemctl --root="$root" enable localzet-visual-test-agent.service
fi

if [[ "${LOCALZET_INSTALL_TEST:-0}" == 1 ]]; then
    for file in vm-install-test.sh vm-installed-ready.sh; do
        install -D -m 0644 "$LOCALZET_REPO/packaging/installer/$file" "$root/usr/lib/localzet/$file"
    done
    for unit in localzet-install-test.service localzet-installed-test.service; do
        install -D -m 0644 "$LOCALZET_REPO/packaging/installer/$unit" "$root/usr/lib/systemd/system/$unit"
    done
    systemctl --root="$root" enable localzet-install-test.service
fi

# Add only a post-install probe to disposable Subiquity test images.
if [[ "${LOCALZET_AUTOINSTALL_TEST:-0}" == 1 ]]; then
    install -D -m 0644 "$LOCALZET_REPO/packaging/installer/vm-installed-ready.sh" \
        "$root/usr/lib/localzet/vm-installed-ready.sh"
    install -D -m 0644 "$LOCALZET_REPO/packaging/installer/localzet-installed-test.service" \
        "$root/usr/lib/systemd/system/localzet-installed-test.service"
    install -D -m 0755 "$LOCALZET_REPO/packaging/installer/autoinstall-diagnostics.sh" \
        "$root/usr/lib/localzet/autoinstall-diagnostics.sh"
    install -D -m 0644 "$LOCALZET_REPO/packaging/installer/localzet-autoinstall-diagnostics.service" \
        "$root/usr/lib/systemd/system/localzet-autoinstall-diagnostics.service"
    install -D -m 0644 "$LOCALZET_REPO/packaging/installer/localzet-autoinstall-diagnostics.timer" \
        "$root/usr/lib/systemd/system/localzet-autoinstall-diagnostics.timer"
    systemctl --root="$root" enable localzet-autoinstall-diagnostics.timer
fi

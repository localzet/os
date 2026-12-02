#!/usr/bin/env bash
# mmdebstrap customize hook. Only called against a fresh disposable build root.
set -euo pipefail
root="$(realpath -e -- "$1")"
[[ "$root" != / && -n "${LOCALZET_REPO:-}" && -f "${LOCALZET_DESKTOP_DEB:-}" ]] || exit 2
install -m 0644 "$LOCALZET_DESKTOP_DEB" "$root/tmp/localzet-desktop.deb"
chroot "$root" dpkg -i /tmp/localzet-desktop.deb
rm "$root/tmp/localzet-desktop.deb"
if [[ "${LOCALZET_EXPERIMENTAL_ONLYOFFICE:-0}" == 1 ]]; then
    bash "$LOCALZET_REPO/scripts/install-onlyoffice-rootfs.sh" "$root"
fi
if [[ "${LOCALZET_EXPERIMENTAL_CONTAINERS:-0}" == 1 ]]; then
    # Do not activate a privileged daemon or grant docker-group membership.
    for unit in docker.service docker.socket containerd.service; do
        systemctl --root="$root" disable "$unit"
        if systemctl --root="$root" is-enabled --quiet "$unit"; then
            echo "Unexpected enabled Docker unit: $unit" >&2; exit 2
        fi
    done
    test -x "$root/usr/bin/localzet-containers"
    test -f "$root/usr/share/applications/com.localzet.Containers.desktop"
    chroot "$root" /usr/bin/docker compose version
    chroot "$root" /usr/bin/python3 -c 'import gi; gi.require_version("Vte", "3.91"); from gi.repository import Vte'
    chroot "$root" dpkg-query -W -f='${Package}\t${Version}\n' docker.io docker-compose-v2 gir1.2-vte-3.91 \
        > "$root/usr/share/localzet/containers-candidate-packages.tsv"
fi
if [[ -n "${LOCALZET_NAUTILUS_BUNDLE:-}" ]]; then
    bash "$LOCALZET_REPO/scripts/install-branded-nautilus.sh" "$root" "$LOCALZET_NAUTILUS_BUNDLE" "$LOCALZET_REPO"
fi
if [[ -n "${LOCALZET_CONTROL_CENTER_BUNDLE:-}" ]]; then
    bash "$LOCALZET_REPO/scripts/install-branded-control-center.sh" "$root" "$LOCALZET_CONTROL_CENTER_BUNDLE" "$LOCALZET_REPO"
fi
if [[ "${LOCALZET_EXPERIMENTAL_NETWORK:-0}" == 1 ]]; then
    bash "$LOCALZET_REPO/scripts/install-network-rootfs.sh" "$root"
fi
if [[ "${LOCALZET_EXPERIMENTAL_TELEGRAM:-0}" == 1 ]]; then
    bash "$LOCALZET_REPO/scripts/install-telegram-rootfs.sh" "$root"
fi
if [[ -n "${LOCALZET_PROFILE_PLAN:-}" ]]; then
    install -D -m 0644 "$LOCALZET_PROFILE_PLAN" "$root/usr/share/localzet/archive-profile-plan.json"
    PYTHONPATH="$LOCALZET_REPO/src" python3 "$LOCALZET_REPO/scripts/check-profile-rootfs.py" "$root" "$LOCALZET_PROFILE_PLAN"
fi
cat > "$root/usr/lib/os-release" <<'EOF'
NAME="Localzet OS"
PRETTY_NAME="Localzet OS (development)"
ID=localzet
ID_LIKE="ubuntu debian"
VERSION_ID="0.1"
VERSION_CODENAME=aurora
LOGO=localzet-logo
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
enabled-extensions=['localzet-shell@localzet.com', 'localzet-lock@localzet.com', 'ubuntu-appindicators@ubuntu.com']
disable-user-extensions=false
favorite-apps=['org.gnome.Ptyxis.desktop', 'org.gnome.Epiphany.desktop', 'org.gnome.Nautilus.desktop', 'org.gnome.Loupe.desktop', 'org.gnome.Settings.desktop']

[org/gnome/desktop/background]
picture-uri='file:///usr/share/backgrounds/localzet/executive-dusk.jpg'
picture-uri-dark='file:///usr/share/backgrounds/localzet/executive-dusk.jpg'
picture-options='zoom'

# The authenticated lock screen has a separate picture URI.
[org/gnome/desktop/screensaver]
picture-uri='file:///usr/share/backgrounds/localzet/executive-dusk.jpg'
picture-options='zoom'

[org/gnome/desktop/interface]
color-scheme='prefer-dark'
accent-color='purple'
icon-theme='Aurora'

[org/gnome/nautilus/icon-view]
default-zoom-level='small-plus'

[org/gnome/Ptyxis]
default-profile-uuid='4e6f25d9af1244aa896f5b028bf7a020'
profile-uuids=['4e6f25d9af1244aa896f5b028bf7a020']
interface-style='system'

[org/gnome/Ptyxis/Profiles/4e6f25d9af1244aa896f5b028bf7a020]
label='Aurora'
palette='xterm'
opacity=1.0

[org/gnome/desktop/input-sources]
sources=[('xkb', 'us'), ('xkb', 'ru')]
EOF
install -D -m 0644 "$LOCALZET_REPO/assets/terminal/aurora.palette" "$root/etc/skel/.local/share/org.gnome.Ptyxis/palettes/aurora.palette"
# Preserve the distribution's GDM profile; add a separate branding DB.
# GNOME's supported login-screen.logo key does not replace auth UI.
# Use a compact raster of the transparent dark-background derivative;
# the canonical SVG is a 200 mm black square, unsuitable at natural size.
chroot "$root" rsvg-convert -w 128 -h 128 -o /usr/share/localzet/brand/localzet-greeter.png /usr/share/localzet/brand/localzet-about-dark.svg
test -s "$root/usr/share/localzet/brand/localzet-greeter.png"
gdm_profile="$root/etc/dconf/profile/gdm"
if [[ ! -f "$gdm_profile" ]]; then
    if [[ -f "$root/usr/share/dconf/profile/gdm" ]]; then
        cp -L "$root/usr/share/dconf/profile/gdm" "$gdm_profile"
    else
        test -f "$root/usr/share/gdm/greeter-dconf-defaults"
        printf 'user-db:user\nfile-db:/usr/share/gdm/greeter-dconf-defaults\n' > "$gdm_profile"
    fi
fi
grep -qxF 'user-db:user' "$gdm_profile"
if ! grep -qxF 'system-db:localzet-gdm' "$gdm_profile"; then
    sed -i '/^user-db:user$/a system-db:localzet-gdm' "$gdm_profile"
fi
mkdir -p "$root/etc/dconf/db/localzet-gdm.d"
cat > "$root/etc/dconf/db/localzet-gdm.d/00-brand" <<'EOF'
[org/gnome/login-screen]
logo='/usr/share/localzet/brand/localzet-greeter.png'

# Ubuntu 26.04's pre-authentication greeter uses this vendor schema.
# Its background-size enum is default/auto/cover/contain; GNOME's desktop
# picture-options value 'zoom' is not valid for this GDM key.
# org.gnome.desktop.background is not the GDM login-wallpaper control.
[com/ubuntu/login-screen]
background-picture-uri='file:///usr/share/backgrounds/localzet/executive-dusk.jpg'
background-size='cover'

# The authenticated lock-screen BackgroundManager reads the screensaver URI.
[org/gnome/desktop/screensaver]
picture-uri='file:///usr/share/backgrounds/localzet/executive-dusk.jpg'
picture-options='zoom'

# Keep the GDM profile aligned. The dconf keys above are authoritative;
# the resource derivative provides a branded CSS fallback for the greeter.
[org/gnome/desktop/background]
picture-uri='file:///usr/share/backgrounds/localzet/executive-dusk.jpg'
picture-uri-dark='file:///usr/share/backgrounds/localzet/executive-dusk.jpg'
picture-options='zoom'
EOF
# The GDM greeter has its own user database. Lock the brand-critical keys so
# a stale per-user empty value cannot shadow the system wallpaper.
mkdir -p "$root/etc/dconf/db/localzet-gdm.d/locks"
cat > "$root/etc/dconf/db/localzet-gdm.d/locks/00-brand" <<'EOF'
/org/gnome/login-screen/logo
/com/ubuntu/login-screen/background-picture-uri
/com/ubuntu/login-screen/background-size
EOF
test -s "$root/usr/share/backgrounds/budgie/mt_shuksan_by_ezspain.jpg"
test -s "$root/usr/share/backgrounds/budgie/mont_blanc_from_arpy_lake_by_puffettacicciottella.jpg"
test -s "$root/usr/share/backgrounds/localzet/executive-dusk.jpg"
chmod 0644 "$root/usr/share/backgrounds/localzet/executive-dusk.jpg"
python3 "$LOCALZET_REPO/scripts/build-gdm-theme.py" "$root"
test -s "$root/usr/share/localzet/gdm/NOTICE"
grep -q '^Upstream package:' "$root/usr/share/localzet/gdm/NOTICE"
grep -q '^Upstream copyright:' "$root/usr/share/localzet/gdm/NOTICE"
gdm_resource="$root/usr/share/localzet/gdm/gnome-shell-theme.gresource"
gdm_resource_sha_before="$(sha256sum "$gdm_resource" | awk '{print $1}')"
# This test runs outside a maintainer script, so identify the triggerer
# explicitly. Otherwise dpkg-trigger has no DPKG_MAINTSCRIPT_PACKAGE context
# and the path trigger can remain unprocessed in the disposable rootfs.
gdm_trigger_log="$(chroot "$root" dpkg-trigger --by-package=localzet-desktop --no-await /usr/share/gnome-shell && chroot "$root" dpkg --triggers-only --pending 2>&1)"
if ! grep -Fq "PASS: GDM resource has a Localzet-owned greeter background override" <<< "$gdm_trigger_log"; then
    printf 'FAIL: GDM path trigger did not rebuild the resource. Trigger output:\n%s\n' "$gdm_trigger_log" >&2
    exit 2
fi
gdm_resource_sha_after="$(sha256sum "$gdm_resource" | awk '{print $1}')"
gdm_resource_sha_recorded=""
if [[ -s "$root/usr/share/localzet/gdm/custom-resource.sha256" ]]; then
    gdm_resource_sha_recorded="$(tr -d '\r\n' < "$root/usr/share/localzet/gdm/custom-resource.sha256")"
fi
if [[ ! "$gdm_resource_sha_after" =~ ^[0-9a-f]{64}$ || "$gdm_resource_sha_after" != "$gdm_resource_sha_recorded" ]]; then
    printf 'FAIL: GDM resource digest mismatch: before=%s after=%s recorded=%s\n' \
        "$gdm_resource_sha_before" "$gdm_resource_sha_after" "$gdm_resource_sha_recorded" >&2
    exit 2
fi
printf 'PASS: GDM path trigger rebuilt the resource (before=%s after=%s)\n' "$gdm_resource_sha_before" "$gdm_resource_sha_after"
if [[ ! -f "$root/usr/share/doc/budgie-wallpapers-resolute/copyright" ]]; then
    echo "Missing upstream Budgie wallpaper copyright notice" >&2
    exit 2
fi
if ! chroot "$root" sh -c 'command -v dconf >/dev/null && command -v gsettings >/dev/null'; then
    echo "FAIL: dconf CLI or gsettings is missing from the installed rootfs" >&2
    exit 2
fi
if ! dconf_update_output="$(chroot "$root" dconf update 2>&1)"; then
    printf 'FAIL: dconf update failed for the GDM/user system databases:\n%s\n' "$dconf_update_output" >&2
    printf 'GDM profile:\n' >&2
    cat "$gdm_profile" >&2
    printf 'Localzet GDM defaults:\n' >&2
    cat "$root/etc/dconf/db/localzet-gdm.d/00-brand" >&2
    exit 2
fi
if [[ -n "$dconf_update_output" ]]; then
    printf '%s\n' "$dconf_update_output"
fi
if [[ ! -s "$root/etc/dconf/db/localzet-gdm" ]]; then
    echo "FAIL: dconf update did not compile /etc/dconf/db/localzet-gdm" >&2
    exit 2
fi
assert_gsettings() {
    local profile="$1" schema="$2" key="$3" expected="$4" actual
    if ! actual="$(chroot "$root" env DCONF_PROFILE="$profile" GSETTINGS_BACKEND=dconf gsettings get "$schema" "$key")"; then
        printf 'FAIL: unable to read GSettings value: profile=%s schema=%s key=%s\n' "$profile" "$schema" "$key" >&2
        exit 2
    fi
    printf 'GSettings %s %s [%s] = %s\n' "$schema" "$key" "$profile" "$actual"
    if [[ "$actual" != "$expected" ]]; then
        printf 'FAIL: GSettings mismatch: profile=%s schema=%s key=%s expected=%s actual=%s\n' \
            "$profile" "$schema" "$key" "$expected" "$actual" >&2
        exit 2
    fi
}
assert_gsettings gdm org.gnome.login-screen logo "'/usr/share/localzet/brand/localzet-greeter.png'"
assert_gsettings gdm com.ubuntu.login-screen background-picture-uri "'file:///usr/share/backgrounds/localzet/executive-dusk.jpg'"
assert_gsettings gdm com.ubuntu.login-screen background-size "'cover'"
assert_gsettings user org.gnome.desktop.screensaver picture-uri "'file:///usr/share/backgrounds/localzet/executive-dusk.jpg'"
assert_gsettings gdm org.gnome.desktop.background picture-uri "'file:///usr/share/backgrounds/localzet/executive-dusk.jpg'"
assert_gsettings gdm org.gnome.desktop.screensaver picture-uri "'file:///usr/share/backgrounds/localzet/executive-dusk.jpg'"
gdm_wallpaper="$(chroot "$root" /usr/sbin/runuser -u gdm -- /usr/bin/env DCONF_PROFILE=gdm /usr/bin/dconf read /com/ubuntu/login-screen/background-picture-uri)"
if [[ "$gdm_wallpaper" != "'file:///usr/share/backgrounds/localzet/executive-dusk.jpg'" ]]; then
    printf 'FAIL: effective GDM-user wallpaper was shadowed: %s\n' "$gdm_wallpaper" >&2
    exit 2
fi
if ! chroot "$root" /usr/sbin/runuser -u gdm -- /usr/bin/test -r /usr/share/backgrounds/localzet/executive-dusk.jpg; then
    echo "FAIL: GDM user cannot read the Aurora wallpaper" >&2
    exit 2
fi
test -f "$root/usr/share/icons/hicolor/scalable/apps/localzet-logo.svg"
install -D -m 0644 "$LOCALZET_REPO/packaging/live/localzet-live-ready.py" "$root/usr/lib/localzet/localzet-live-ready.py"
install -D -m 0644 "$LOCALZET_REPO/packaging/live/localzet-live-ready.service" "$root/usr/lib/systemd/system/localzet-live-ready.service"
# In slow Live sessions Plymouth can still own the initial VT when GDM's
# delayed splash quit fires. Complete the splash handoff before GDM starts.
install -D -m 0644 "$LOCALZET_REPO/packaging/live/localzet-live-plymouth-handoff.service" "$root/usr/lib/systemd/system/localzet-live-plymouth-handoff.service"
install -D -m 0755 "$LOCALZET_REPO/packaging/live/localzet-live-plymouth-handoff" "$root/usr/lib/localzet/live-plymouth-handoff"
install -D -m 0644 "$LOCALZET_REPO/packaging/live/gdm-live-handoff.conf" "$root/etc/systemd/system/gdm.service.d/90-localzet-live-handoff.conf"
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
# Include storage modules early, including Intel VMD-remapped NVMe.
# modinfo accepts built-in drivers as well as loadable modules.
kernels=("$root"/boot/vmlinuz-*)
[[ ${#kernels[@]} == 1 ]]
kernel="${kernels[0]##*/vmlinuz-}"
for driver in vmd nvme nvme_core ahci; do
    chroot "$root" modinfo -k "$kernel" "$driver" >/dev/null
    if ! grep -qxF "$driver" "$root/etc/initramfs-tools/modules"; then
        printf '%s\n' "$driver" >> "$root/etc/initramfs-tools/modules"
    fi
done
# Generate a separate boot menu theme from original, packaged artwork.
# GRUB requires raster PNG assets and PFF2 fonts, not desktop SVGs.
grub_theme=/boot/grub/themes/localzet-aurora
mkdir -p "$root$grub_theme"
install -m 0644 "$LOCALZET_REPO/packaging/grub/theme.txt" "$root$grub_theme/theme.txt"
install -m 0644 "$LOCALZET_REPO/assets/brand/grub-background.svg" "$root$grub_theme/background.svg"
chroot "$root" rsvg-convert -w 1024 -h 768 -o "$grub_theme/background.png" "$grub_theme/background.svg"
chroot "$root" rsvg-convert -w 96 -h 96 -o "$grub_theme/logo.png" /usr/share/localzet/brand/localzet-about-dark.svg
for size in 20 24; do
    chroot "$root" grub-mkfont -s "$size" -o "$grub_theme/dejavu-$size.pf2" /usr/share/fonts/truetype/dejavu/DejaVuSans.ttf
done
for file in theme.txt background.png logo.png dejavu-20.pf2 dejavu-24.pf2; do
    test -s "$root$grub_theme/$file"
done
# Keep the upstream two-step renderer and its password/message assets.
# Create our own theme rather than changing distribution-owned files.
test -f "$root/usr/share/plymouth/themes/spinner/spinner.plymouth"
theme=/usr/share/plymouth/themes/localzet-aurora
test ! -e "$root$theme"
chroot "$root" cp -aL /usr/share/plymouth/themes/spinner "$theme"
install -m 0644 "$LOCALZET_REPO/packaging/live/aurora.plymouth" "$root$theme/localzet-aurora.plymouth"
rm -f "$root$theme/spinner.plymouth" "$root$theme/watermark.png"
chroot "$root" rsvg-convert -w 160 -h 160 -o "$theme/watermark.png" /usr/share/localzet/brand/localzet-about-dark.svg
test -s "$root$theme/watermark.png"
chroot "$root" update-alternatives --install /usr/share/plymouth/themes/default.plymouth default.plymouth "$theme/localzet-aurora.plymouth" 150
chroot "$root" update-alternatives --set default.plymouth "$theme/localzet-aurora.plymouth"
# Select the theme explicitly as well; Ubuntu's default config can otherwise
# prefer BGRT even when the alternatives symlink has changed.
mkdir -p "$root/etc/plymouth"
printf '[Daemon]\nTheme=localzet-aurora\n' > "$root/etc/plymouth/plymouthd.conf"
test -f "$root/usr/share/gnome-shell/extensions/ubuntu-appindicators@ubuntu.com/metadata.json"
test -f "$root/usr/share/icons/Aurora/index.theme"
test -f "$root/usr/share/icons/Adwaita/index.theme"
# Ensure the initramfs contains the Casper hooks installed by apt.
chroot "$root" update-initramfs -u -k all
# Fail before ISO assembly if initramfs lacks the Live boot script.
shopt -s nullglob
initrds=("$root"/boot/initrd.img-*)
[[ ${#initrds[@]} == 1 ]] || { echo "Expected one initramfs" >&2; exit 2; }
initrd_list="$(chroot "$root" lsinitramfs "/boot/${initrds[0]##*/}")"
grep -Eq '(^|/)scripts/casper$' <<< "$initrd_list" || {
    echo "Initramfs has no Casper boot script" >&2; exit 2;
}
# Verify the selected custom theme and its real logo are shipped in the boot image.
grep -Fq 'plymouth/themes/localzet-aurora/localzet-aurora.plymouth' <<< "$initrd_list" || { echo "Missing Aurora theme in initramfs" >&2; exit 2; }
grep -Fq 'plymouth/themes/localzet-aurora/watermark.png' <<< "$initrd_list" || { echo "Missing Aurora logo in initramfs" >&2; exit 2; }
# Each modular storage driver must actually be present in the initramfs.
for driver in vmd nvme nvme_core ahci; do
    module="$(chroot "$root" modinfo -k "$kernel" -F filename "$driver")"
    if [[ "$module" != '(builtin)' ]]; then
        basename="${module##*/}"
        basename="${basename%%.ko*}.ko"
        grep -Fq "/$basename" <<< "$initrd_list" || {
            echo "Initramfs missing storage driver: $driver" >&2; exit 2;
        }
    fi
done
# The Live user is generated by Casper at boot.
if grep -q '^localzet:' "$root/etc/passwd"; then
    echo 'Unexpected pre-created Live user' >&2; exit 2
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

if [[ "${LOCALZET_INSTALL_TEST:-0}" == 1 || "${LOCALZET_INSTALLER:-0}" == 1 ]]; then
    install -D -m 0644 "$LOCALZET_REPO/packaging/installer/install-engine.sh" "$root/usr/lib/localzet/install-engine.sh"
fi
if [[ "${LOCALZET_INSTALLER:-0}" == 1 ]]; then
    install -D -m 0755 "$LOCALZET_REPO/packaging/installer/localzet-installer" "$root/usr/bin/localzet-installer"
    install -D -m 0755 "$LOCALZET_REPO/packaging/installer/installer-backend" "$root/usr/lib/localzet/installer-backend"
    install -D -m 0644 "$LOCALZET_REPO/packaging/installer/com.localzet.Installer.desktop" "$root/usr/share/applications/com.localzet.Installer.desktop"
    touch "$root/usr/lib/localzet/installer-enabled"
    if [[ "${LOCALZET_EXPERIMENTAL_HARDWARE_AUTO:-0}" == 1 ]]; then
        touch "$root/usr/lib/localzet/hardware-auto-enabled"
    fi
fi

# Normalize package sources only after every optional package hook has run.
# Some engineering-only vendor installers still need the build mirror here.
# The build VM may use the runner's Azure mirror, but the installed OS must
# keep canonical Ubuntu archive and security endpoints with the distro key.
install -d -m 0755 "$root/etc/apt/sources.list.d"
rm -f "$root/etc/apt/sources.list"
find "$root/etc/apt/sources.list.d" -maxdepth 1 -type f -name '*.list' -delete
find "$root/etc/apt/sources.list.d" -maxdepth 1 -type f -name '*.sources' -delete
cat > "$root/etc/apt/sources.list.d/ubuntu.sources" <<'APT_SOURCES'
Types: deb
URIs: https://archive.ubuntu.com/ubuntu
Suites: resolute resolute-updates resolute-backports
Components: main restricted universe multiverse
Signed-By: /usr/share/keyrings/ubuntu-archive-keyring.gpg

Types: deb
URIs: https://security.ubuntu.com/ubuntu
Suites: resolute-security
Components: main restricted universe multiverse
Signed-By: /usr/share/keyrings/ubuntu-archive-keyring.gpg
APT_SOURCES
test -s "$root/usr/share/keyrings/ubuntu-archive-keyring.gpg"
if grep -R -n -F 'azure.archive.ubuntu.com' "$root/etc/apt"; then
    echo "Build-only Azure mirror leaked into installed APT sources" >&2
    exit 2
fi

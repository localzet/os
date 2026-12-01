#!/usr/bin/env bash
# Build an architecture-independent desktop overlay without root privileges.
set -euo pipefail
repo="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
out="${1:-$repo/dist}"
version="${LOCALZET_PACKAGE_VERSION:-0.1.0~dev1}"
if ! dpkg --validate-version "$version"; then
    echo "Invalid Debian package version" >&2
    exit 2
fi
stage="$(mktemp -d)"
trap 'rm -rf -- "$stage"' EXIT
pkg="$stage/package"
mkdir -p "$pkg/DEBIAN" "$pkg/opt/localzet-os/src" "$pkg/opt/localzet-os/config" \
    "$pkg/usr/bin" "$pkg/usr/share/applications" "$pkg/usr/share/localzet/styles" \
    "$pkg/usr/share/backgrounds/localzet" "$pkg/usr/share/gnome-shell/extensions" \
    "$pkg/usr/share/doc/localzet-desktop" "$pkg/opt/localzet-os/scripts" \
    "$pkg/opt/localzet-os/packaging/nectarlink" "$pkg/usr/lib/localzet" "$pkg/usr/share/polkit-1/actions"
containers_dep=""
if [[ "${LOCALZET_EXPERIMENTAL_CONTAINERS:-0}" == 1 ]]; then
    containers_dep=", gir1.2-vte-3.91"
fi
cat > "$pkg/DEBIAN/control" <<EOF
Package: localzet-desktop
Version: $version
Architecture: all
Maintainer: Localzet OS <https://github.com/localzet/os>
Section: x11
Priority: optional
Depends: python3 (>= 3.11), python3-gi, gir1.2-gtk-4.0, gir1.2-adw-1, gnome-shell (>= 50), gnome-shell (<< 51), libglib2.0-bin, libglib2.0-dev-bin, pkexec, curl, gnupg, budgie-wallpapers-resolute, python3-pil${containers_dep}
Description: Localzet Aurora desktop components
 GNOME Shell extension, system settings, module catalog and Aurora wallpaper.
EOF
cp -a "$repo/src/localzet" "$pkg/opt/localzet-os/src/"
find "$pkg/opt/localzet-os/src" -type d -name __pycache__ -prune -exec rm -rf -- {} +
cp -a "$repo/config/modules" "$pkg/opt/localzet-os/config/"
install -m 0644 "$repo/config/profiles.json" "$pkg/opt/localzet-os/config/profiles.json"
cp -a "$repo/extensions/localzet-shell@localzet.com" "$pkg/usr/share/gnome-shell/extensions/"
cp -a "$repo/extensions/localzet-lock@localzet.com" "$pkg/usr/share/gnome-shell/extensions/"
install -m 0755 "$repo/apps/localzet-settings/localzet-settings" "$pkg/usr/bin/localzet-settings"
install -m 0755 "$repo/apps/localzet-recovery/localzet-recovery" "$pkg/usr/bin/localzet-recovery"
install -m 0755 "$repo/apps/localzet-network/localzet-network" "$pkg/usr/bin/localzet-network"
install -m 0755 "$repo/apps/localzet-ai/localzet-ai" "$pkg/usr/bin/localzet-ai"
install -m 0755 "$repo/apps/localzet-ai/localzet-mcp" "$pkg/usr/bin/localzet-mcp"
install -m 0755 "$repo/apps/localzet-ai/localzet-ai-workspace" "$pkg/usr/bin/localzet-ai-workspace"
install -m 0755 "$repo/apps/localzet-ai/localzet-ai-install" "$pkg/usr/bin/localzet-ai-install"
install -m 0644 "$repo/packaging/com.localzet.AIWorkspace.desktop" "$pkg/usr/share/applications/"
install -m 0644 "$repo/packaging/com.localzet.Network.desktop" "$pkg/usr/share/applications/"
install -D -m 0644 "$repo/config/upstream/netbird.json" "$pkg/opt/localzet-os/config/upstream/netbird.json"
install -D -m 0644 "$repo/config/upstream/usernet.json" "$pkg/opt/localzet-os/config/upstream/usernet.json"
install -m 0644 "$repo/scripts/fetch-netbird.py" "$repo/scripts/fetch-usernet.py" "$pkg/opt/localzet-os/scripts/"
install -m 0755 "$repo/packaging/network/install-netbird" "$repo/packaging/network/install-usernet" "$pkg/usr/lib/localzet/"
install -m 0644 "$repo/packaging/network/org.localzet.install-network.policy" "$pkg/usr/share/polkit-1/actions/"
install -m 0644 "$repo/packaging/network/install-network-client.py" "$pkg/usr/lib/localzet/"
install -m 0755 "$repo/apps/localzet-hardware/localzet-hardware" "$pkg/usr/bin/localzet-hardware"
install -m 0755 "$repo/apps/localzet-hardware/localzet-hardware-manager" "$pkg/usr/bin/localzet-hardware-manager"
install -m 0644 "$repo/packaging/com.localzet.Hardware.desktop" "$pkg/usr/share/applications/"
install -D -m 0755 "$repo/apps/localzet-hardware/localzet-install-drivers" "$pkg/usr/sbin/localzet-install-drivers"
install -m 0755 "$repo/packaging/hardware/hardware-firstboot" "$pkg/usr/lib/localzet/hardware-firstboot"
install -D -m 0644 "$repo/packaging/hardware/localzet-hardware-firstboot.service" "$pkg/usr/lib/systemd/system/localzet-hardware-firstboot.service"
install -D -m 0644 "$repo/packaging/hardware/localzet-hardware-firstboot.timer" "$pkg/usr/lib/systemd/system/localzet-hardware-firstboot.timer"
install -m 0644 "$repo/packaging/com.localzet.Settings.desktop" "$pkg/usr/share/applications/"
install -m 0755 "$repo/apps/localzet-windows/localzet-windows" "$pkg/usr/bin/localzet-windows"
install -m 0644 "$repo/packaging/com.localzet.WindowsRuntime.desktop" "$pkg/usr/share/applications/"
install -m 0644 "$repo/packaging/com.localzet.Microsoft365Web.desktop" "$pkg/usr/share/applications/"
install -m 0755 "$repo/apps/localzet-apps/localzet-apps" "$pkg/usr/bin/localzet-apps"
install -m 0644 "$repo/packaging/com.localzet.Apps.desktop" "$pkg/usr/share/applications/"
# Experimental Containers UI is packaged only on explicit request.
if [[ "${LOCALZET_EXPERIMENTAL_CONTAINERS:-0}" == 1 ]]; then
    install -m 0755 "$repo/apps/localzet-containers/localzet-containers" "$pkg/usr/bin/localzet-containers"
    install -D -m 0644 "$repo/packaging/containers/localzet-rootless-docker.service" "$pkg/usr/lib/systemd/user/localzet-rootless-docker.service"
    install -D -m 0644 "$repo/packaging/containers/docker-rootless.json" "$pkg/usr/share/localzet/docker-rootless.json"
    install -m 0644 "$repo/packaging/com.localzet.Containers.desktop" "$pkg/usr/share/applications/"
fi
install -m 0644 "$repo/apps/localzet-settings/settings.css" "$pkg/usr/share/localzet/styles/"
install -m 0644 "$repo/assets/wallpapers/aurora.svg" "$pkg/usr/share/backgrounds/localzet/"
install -D -m 0644 "$repo/assets/wallpapers/localzet-wallpapers.xml" "$pkg/usr/share/gnome-background-properties/localzet-wallpapers.xml"
install -m 0644 "$repo/assets/wallpapers/ATTRIBUTION.txt" "$pkg/usr/share/doc/localzet-desktop/wallpaper-attribution.txt"
install -m 0644 "$repo/scripts/build-executive-wallpaper.py" "$pkg/opt/localzet-os/scripts/"
python3 "$repo/scripts/build-aurora-icons.py" "$pkg/usr/share/icons"
install -D -m 0644 "$repo/assets/brand/localzet.svg" "$pkg/usr/share/localzet/brand/localzet.svg"
python3 "$repo/scripts/derive-about-logo.py" "$repo/assets/brand/localzet.svg" "$pkg/usr/share/localzet/brand/localzet-about.svg"
python3 "$repo/scripts/derive-about-logo.py" --dark "$repo/assets/brand/localzet.svg" "$pkg/usr/share/localzet/brand/localzet-about-dark.svg"
chmod 0644 "$pkg/usr/share/localzet/brand/localzet-about.svg" "$pkg/usr/share/localzet/brand/localzet-about-dark.svg"
install -D -m 0644 "$repo/assets/brand/localzet.svg" "$pkg/usr/share/icons/hicolor/scalable/apps/localzet-logo.svg"
install -m 0644 "$repo/LICENSE" "$pkg/usr/share/doc/localzet-desktop/copyright"
cat >> "$pkg/usr/share/doc/localzet-desktop/copyright" <<'NOTICE'

The GDM theme resource is generated at install time from the active signed
Ubuntu GNOME Shell theme resource. Its exact source package, version, SHA-256
and upstream copyright path are recorded in /usr/share/localzet/gdm/NOTICE.
The original package-owned resource remains installed and unchanged.
NOTICE
install -m 0755 "$repo/apps/localzet-connect/localzet-connect" "$pkg/usr/bin/localzet-connect"
install -m 0644 "$repo/packaging/com.localzet.Connect.desktop" "$pkg/usr/share/applications/"
install -m 0755 "$repo/packaging/nectarlink/install-nectarlink" "$pkg/usr/lib/localzet/"
install -m 0755 "$repo/scripts/build-gdm-theme.py" "$pkg/usr/lib/localzet/build-gdm-theme.py"
install -m 0644 "$repo/packaging/nectarlink/org.localzet.install-nectarlink.policy" "$pkg/usr/share/polkit-1/actions/"
install -m 0644 "$repo/packaging/nectarlink/release.toml" "$pkg/opt/localzet-os/packaging/nectarlink/"
install -m 0644 "$repo/scripts/fetch-nectarlink-deb.py" "$repo/scripts/check-nectarlink-control.py" "$pkg/opt/localzet-os/scripts/"
# Generate the derived asset only after its signed archive dependency is
# configured. No network and no changes to any user's settings.
cat > "$pkg/DEBIAN/postinst" <<'POSTINST'
#!/bin/sh
set -eu
case "$1" in
    configure)
        /usr/bin/python3 /opt/localzet-os/scripts/build-executive-wallpaper.py \
            /usr/share/backgrounds/budgie/mont_blanc_from_arpy_lake_by_puffettacicciottella.jpg \
            /usr/share/backgrounds/localzet/executive-dusk.jpg
        chmod 0644 /usr/share/backgrounds/localzet/executive-dusk.jpg
        ;;
    triggered)
        if ! /usr/bin/python3 /usr/lib/localzet/build-gdm-theme.py /; then
            /usr/bin/update-alternatives --remove gdm-theme.gresource /usr/share/localzet/gdm/gnome-shell-theme.gresource || true
            /usr/bin/logger -t localzet-gdm-theme "refresh failed after GNOME theme update; upstream GDM theme restored"
        fi
        ;;
esac
POSTINST
cat > "$pkg/DEBIAN/triggers" <<'TRIGGERS'
interest-noawait /usr/share/gnome-shell
TRIGGERS
cat > "$pkg/DEBIAN/postrm" <<'POSTRM'
#!/bin/sh
set -eu
case "$1" in
    remove|purge)
        /usr/bin/update-alternatives --remove gdm-theme.gresource /usr/share/localzet/gdm/gnome-shell-theme.gresource || true
        rm -rf /usr/share/localzet/gdm
        rm -f /usr/share/backgrounds/localzet/executive-dusk.jpg /usr/share/backgrounds/localzet/executive-dusk-glass.jpg
        ;;
esac
POSTRM
chmod 0755 "$pkg/DEBIAN/postinst" "$pkg/DEBIAN/postrm"
mkdir -p "$out"
artifact="$out/localzet-desktop_${version}_all.deb"
dpkg-deb --root-owner-group --build "$pkg" "$artifact"
dpkg-deb --info "$artifact"

# Native Aurora branding

The revised vector wallpaper is an original restrained violet/ember draft
for the approved Professional direction, not a claim of final art approval.
It ships at 3840 × 2160 with scalable curves; it replaces the old geometric
mountains and is still subject to review in an actual ISO session.

GDM uses the documented `org.gnome.login-screen.logo` key in a dedicated
dconf database ahead of distribution defaults. The build checks the effective
key. It does not alter authentication or disable password requirements.

The pre-authentication Ubuntu 26.04 GDM greeter uses the Ubuntu-owned
`com.ubuntu.login-screen` schema, not `org.gnome.desktop.background`.
The Localzet GDM dconf database sets `background-picture-uri` to the
packaged Aurora photograph and `background-size` to `cover`; the build
reads both values back through the active `gdm` profile. The three brand-critical
keys are locked in the system database so a stale GDM per-user dconf value cannot
shadow the image. The build also reads the effective URI as the `gdm` account and
checks that this account can read the file. The installed-image QEMU gate captures
the actual unauthenticated greeter and measures photographic texture in four
unobstructed background regions. A flat color or gradient fallback cannot pass
by merely varying the top bar or login controls.

The separate `gdm-theme.gresource` derivative patches only the GDM greeter's
GNOME `#lockDialogGroup` backdrop as a CSS fallback. The supported dconf
`background-picture-uri` remains authoritative for the photograph. The derivative
is built from the active signed Ubuntu resource, compiled under
`/usr/share/localzet/gdm`, and selected
through the existing update-alternatives group without overwriting Yaru or
GNOME package-owned files. A dpkg path trigger rebuilds the Localzet derivative
after GNOME Shell theme updates; if refresh fails, the Localzet alternative is
removed and the upstream resource is restored. The generated
`/usr/share/localzet/gdm/NOTICE` records the source package/version, source
resource path, both SHA-256 values and the upstream copyright-file path; the
desktop package copyright notice points to it. The small Ubuntu-signed
`libglib2.0-dev-bin` utility is retained for that update-safe rebuild.

GNOME's authenticated lock-screen background is a separate
`org.gnome.desktop.screensaver picture-uri`. The installed rootfs sets it in
both the user and dedicated `gdm` dconf profiles, pointing to the same
packaged Aurora photograph, and verifies the effective values after
`dconf update`. The CSS extension styles the native clock, notifications and lock-screen
backdrop without changing the GDM greeter. The installed-image smoke keeps the
greeter and lock-screen screenshots distinct; both remain acceptance evidence.

The OS exposes `LOGO=localzet-logo` and packages the original logo in hicolor.
GNOME Control Center 50 upstream reads LOGO **only if** distributor-logo
build options are absent. Ubuntu may compile absolute logo paths; the
os-release change alone does not establish that About shows Localzet.
For the supported unified settings build, rebuild Ubuntu's source package
with meson `distributor_logo` and `dark_mode_distributor_logo` pointing to
`/usr/share/localzet/brand/localzet.svg`, or remove those flags and use
the upstream LOGO lookup. Preserve all other Ubuntu patches/dependencies,
track exact upstream security versions and build provenance. No overwrite
of files owned by Ubuntu packages, no binary patching, no dpkg-divert hack.
Verify the actual About screen and subsequent settings panels.

Sources:
- https://help.gnome.org/system-admin-guide/login-logo.html
- https://github.com/GNOME/gnome-control-center/blob/50.0/panels/system/about/cc-about-page.c
- https://github.com/GNOME/gnome-control-center/blob/50.0/meson.build

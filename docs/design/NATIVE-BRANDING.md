# Native Aurora branding

The revised vector wallpaper is an original restrained violet/ember draft
for the approved Professional direction, not a claim of final art approval.
It ships at 3840 × 2160 with scalable curves; it replaces the old geometric
mountains and is still subject to review in an actual ISO session.

GDM uses the documented `org.gnome.login-screen.logo` key in a dedicated
dconf database ahead of distribution defaults. The build checks the effective
key. It does not alter authentication or disable password requirements.

The greeter wallpaper is not reliably controlled by
`org.gnome.desktop.background`. Ubuntu 26.04 selects the active greeter
stylesheet through the `gdm-theme.gresource` update-alternatives group. The
build extracts that exact signed Ubuntu resource, patches only the
`#lockDialogGroup` background rule, compiles a separate resource under
`/usr/share/localzet/gdm`, and selects it through the same alternatives
group. It never overwrites Yaru or GNOME package-owned theme files. A dpkg
path trigger rebuilds the Localzet resource from the current vendor resource
after GNOME Shell theme updates; if refresh fails, the Localzet alternative is
removed and the upstream theme is restored. The generated
`/usr/share/localzet/gdm/NOTICE` records the source package/version, source
resource path, both SHA-256 values and the upstream copyright-file path; the
desktop package copyright notice points to it. The small Ubuntu-signed
`libglib2.0-dev-bin` utility is retained for that update-safe rebuild.

GNOME's authenticated unlock-dialog background is a separate
`org.gnome.desktop.screensaver picture-uri`. The installed rootfs sets it in
both the user and dedicated `gdm` dconf profiles, pointing to the same
packaged Aurora wallpaper. It verifies the effective values after
`dconf update`. The CSS extension only styles the native clock and
notifications. It is not used to theme the pre-authentication greeter.
The installed-image smoke captures GDM before authentication and rejects a
flat-color fallback; the real screenshot remains acceptance evidence.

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

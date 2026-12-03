# Localzet Windows Runtime

Fresh Localzet OS installs register the Windows Runtime as the system default
for `.exe` and `.msi` files. A Localzet MIME type matches only `*.exe`, while
DLL, driver and EFI files keep their shared system MIME types. This is a vendor
default: a user's existing `~/.config/mimeapps.list` choice remains higher
priority. The runtime accepts only structurally valid `.exe` and `.msi` files.
The native GTK front end accepts local Windows EXE or MSI files through the
Ubuntu Wine package as the current user. If Wine is missing, the window first
shows an administrator-authenticated package preview with exact versions and
Ubuntu origins. The user must confirm the displayed plan separately. Before
installing, the helper refreshes APT and repeats the simulation; a changed plan
returns to the preview step. It rejects non-Ubuntu candidates, disables insecure
APT repositories for the transaction, and records state in
`/var/log/localzet/windows-runtime/`. On failure, rollback removes only packages
newly added by the reviewed plan, and only if APT confirms no other package will
be removed. Existing packages and Wine prefixes are preserved. If APT reports a
previously interrupted package configuration or rollback would affect anything
outside the plan, installation stops and reports that recovery is required.
Each named profile gets a separate Wine prefix under
`$XDG_DATA_HOME/localzet/windows/prefixes` (or
`~/.local/share/localzet/windows/prefixes`).

Double-clicking a valid EXE or MSI opens the runtime for that file. If Wine is
missing, the runtime prepares a package preview; after the user approves that
Ubuntu package plan and administrator authentication succeeds, one explicit
launch confirmation runs the file. No profile setup is required: the default
profile is used automatically. Opening never executes the file silently. Files
chosen manually inside the runtime still require the trust checkbox and **Run**
button. Each named profile gets a separate Wine prefix. The CLI's default
operation only prints a launch plan and does not create a prefix or execute the
program.

```sh
PYTHONPATH=src python3 -m localzet.windows_runtime ./example.exe --profile example
PYTHONPATH=src python3 -m localzet.windows_runtime ./example.exe --profile example --run
```

Wine prefixes separate configuration and installed Windows libraries; they
are **not a security sandbox**. Windows programs can access user files and the
network. File header inspection is not a malware scan. Never run untrusted
executables or run the runtime as root.

The prototype targets 64-bit Wine from the signed Ubuntu archive. CI compiles
a small native PE fixture and verifies its exit code under Wine. It does not
establish compatibility with specific commercial software, 32-bit applications,
Windows drivers, anti-cheat, DRM, DirectX or Proton games.

## Remaining work

- Installed application shortcuts and a compatibility catalog.
- Wine version management, 32-bit dependency policy and per-app compatibility catalog.
- Existing user MIME choices remain higher priority than the system default.
- Proton/Steam and DXVK/VKD3D GPU testing, separate from desktop Wine.
- Actual sandboxing or explicit documented security boundaries.
- Full installed-image validation after the Wine runtime smoke passes.

## Native desktop entry

Localzet Windows Runtime is now packaged as a GTK application and registered
as an available EXE/MSI handler. Opening a file shows its path, a named Wine
profile and an explicit trust checkbox; no automatic execution or default
execution occurs. The default EXE/MSI association is shipped as a system vendor
default, and the user's existing MIME preference takes priority. The optional
build flag `LOCALZET_WINDOWS=1` bundles Ubuntu Wine packages in the image.
Without that flag, the desktop handler and authenticated installer are present
while Wine remains opt-in to keep the image smaller.

# Localzet Windows Runtime

The prototype launches explicitly selected local Windows EXE or MSI files through
the Ubuntu Wine package as the current user. Each named profile gets a separate
Wine prefix under `$XDG_DATA_HOME/localzet/windows/prefixes` (or
`~/.local/share/localzet/windows/prefixes`).

The default operation only prints a launch plan. It does not create a prefix or
execute the program. To run a trusted file, explicitly add `--run`.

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

- Backup encryption/signatures, retention policy and explicit uninstall/purge behavior.
- Wine version management, 32-bit dependency policy and per-app compatibility catalog.
- File association integration without silent default changes.
- Proton/Steam and DXVK/VKD3D GPU testing, separate from desktop Wine.
- Actual sandboxing; current Wine is not a sandbox and the GUI warns about host-file and network access.
- Integration into the desktop DEB and installed image after runtime checks.

## Native desktop entry

Localzet Windows Runtime is now packaged as a GTK application and registered
as an available EXE/MSI handler. Opening a file shows its path, a named Wine
profile and an explicit trust checkbox; no automatic execution or default
MIME association changes occur. The optional build flag
`LOCALZET_WINDOWS=1` adds the Ubuntu Wine packages to the image. The default
image remains unchanged until the combined image is verified.


## Wine prefix backup and restore

The GTK Runtime can create a local `.tar.gz` backup of an existing named
prefix and restore it into a **new** profile. The archive stores a manifest
with per-file SHA-256 checksums, preserves the normal Wine `C:` mapping and
the standard `Z:` host-root symlink without following it, and is extracted
manually into a private temporary directory. Path traversal, special files,
symlink escapes, duplicate members, unexpected archive entries, oversized
payloads and checksum mismatches are rejected. Atomic no-replace rename is
required; the operation fails closed if the kernel does not provide it.

Wine's host-specific `dosdevices/comN -> /dev/ttySN` links are recorded as omitted and are not recreated on restore; configure serial ports separately on the destination computer. Other external symlinks remain rejected.

Restore never overwrites an existing profile and never launches an application.
Close Windows applications before backup so the prefix is quiescent. Archives
are **not encrypted or signed** and may contain passwords, tokens, cookies and
application data. The checksums detect accidental corruption only; keep the
archive local or encrypt it separately before moving it to removable/off-site
storage. Wine remains a compatibility layer, not a sandbox.

The disposable CI fixture exercises archive round-trip on both a synthetic
prefix and a real Wine MSI-installed prefix, registry/data preservation,
standard Wine symlinks, explicit omission of host-specific COM mappings,
no-overwrite behavior, missing data-home creation, path traversal, symlink
escape and checksum rejection. It does not
prove compatibility or recovery for every commercial application or game.

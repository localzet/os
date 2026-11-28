# Installation profiles and applications

Owner-approved direction, 2026-11-14. Profiles are machine-readable target manifests, not a promise that every
external application is preinstalled. All are selectively configurable. No
implicit external accounts or downloads; show source, size and consent.
Core OS and recovery work offline. Standard and Complete must be usable
without manually hunting for software.

| Capability | Minimal | Standard | Complete |
| --- | --- | --- | --- |
| Aurora, settings, browser, files, terminal, archive/PDF, recovery | yes | yes | yes |
| ONLYOFFICE Desktop Editors (office default; not LibreOffice) | optional | install offer | install offer |
| Telegram | optional | yes | yes |
| VLC, image viewer/editor, qBittorrent, print/scan | optional | yes | yes |
| Yandex Music official Linux app | optional | optional | yes |
| Chrome or Edge (user choice, one default browser) | optional | choice | choice |
| Discord | optional | optional | optional |
| NectarLink by thtbee | optional | yes | yes |
| Windows Runtime | optional | optional | yes |
| Steam/Proton, GOG/local games | optional | optional | yes |
| NetBird, UserNet and routing policies | optional | optional | yes |
| Docker Engine/Compose, Localzet Containers | optional | optional | yes |
| Git, VS Code, SSH, build tools, QEMU/KVM, OBS | optional | optional | yes |

GParted, disks, PCI/NVMe/SMART tools are mandatory on Live/recovery even if
the installed profile is Minimal. Keep dependencies, package sources, licenses,
checksums/signing, installed bytes, update path and rollback in a reviewed
manifest. Do not bundle proprietary binaries or copyrighted game assets until
redistribution terms are verified; use explicit official-source provisioning
where required. No silent remote shell installers. App selection is not a
guarantee of compatibility or successful integration.

## Office decision

ONLYOFFICE Desktop Editors replaces LibreOffice as the selected office
application. Standard and Complete include a required, user-confirmed App
Center offer for Flathub app ID `org.onlyoffice.desktopeditors`. The Flatpak
is fetched from the signed Flathub remote after the user confirms installation;
it is not bundled in the ISO. First installation needs internet, while
document editing is local and can work offline after installation.

The current upstream Flathub manifest requests host filesystem and network
access. The App Center must disclose this permission scope; do not describe the
app as isolated from host files. Verify DOCX/XLSX/PPTX open/edit/save/reopen,
PDF, printing, Cyrillic, file associations and theme. No need for a server or
cloud account. Official references:
https://www.onlyoffice.com/download-desktop
https://helpcenter.onlyoffice.com/desktop/installation/linux-version/desktop-install-ubuntu
https://github.com/ONLYOFFICE/DesktopEditors
https://github.com/flathub/org.onlyoffice.desktopeditors

Never add an unverified APT key or a global trusted repository. The native
`onlyoffice-desktopeditors` DEB is a separate engineering-only path until its
exact corresponding-source/build mapping, license notices and update policy
are independently reviewed. Never silently accept a font EULA or remove user
data during an upgrade or purge.

## Current ONLYOFFICE distribution status

ONLYOFFICE remains the required Standard/Complete office target; do not
silently replace it with LibreOffice. The supported user-facing path is a
one-click App Center offer from the signed Flathub remote after explicit
consent. The Flatpak payload is not redistributed by Localzet OS. CI must
record its installed app identity, actual window and upstream permission set;
the full-filesystem/network permissions remain a visible caveat.

The pinned native DEB 10.0.0-169 remains engineering-only because its exact
corresponding source/build mapping and supported update channel are unverified.
It may be installed and tested in disposable CI, but must not be included in a
redistributable ISO until the release gate in
[the third-party review](../third-party/ONLYOFFICE.md) is satisfied. The CI may
publish checksums and test evidence without publishing that DEB.

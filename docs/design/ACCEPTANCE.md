# Implementation and release acceptance

No production release until the approved visual direction and actual
functionality are demonstrated. QEMU-only evidence is not physical product
readiness. See [physical-test rework](../PHYSICAL-TEST-REWORK.md).

| Area | Acceptance evidence |
| --- | --- |
| Storage | VMD/RST/NVMe and AHCI detection on real hardware; distinguish controller absence from safety-policy rejection; no unsafe RST toggles. |
| Installer | Review Calamares/Ubuntu installer backend. Explicit stable disk ID, separate SSD or explicitly selected unallocated space, before/after plan; preserve existing partition contents and EFI/GRUB/Windows Boot Manager. Existing ESP never formatted; unique EFI loader path, no overwrite of shared fallback or foreign GRUB. Boot both OSes, hash non-target data, fail safely on interruption/encryption/RAID/ambiguity. The current engineering ISO is read-only on physical hosts: the UI exposes diagnostics only, the privileged backend and final shell writer reject non-QEMU execution, and the QEMU harness accepts only the disposable NVMe target with serial LZ_TEST_NVME. No physical-disk passthrough is permitted. |
| Desktop | Actual fresh ISO screenshots matching the approved Professional reference, multiple DPI/screens, keyboard, mouse, no clipped icons/labels, no duplicated UI, normal/fullscreen dock behavior, contrast and performance. |
| Boot branding | Capture the real GRUB menu and Aurora Plymouth splash from the same BIOS and UEFI ISO; the Plymouth probe delays handoff only in QEMU and never changes a normal boot. Capture GDM before authentication separately from the installed desktop. The installed greeter must show the packaged Aurora photograph and original Localzet logo; Ubuntu's GDM `background-size` uses the supported `cover` value (desktop `zoom` is a different enum); the QEMU smoke rejects a flat-color GDM fallback. The image build must fire the registered dpkg path trigger and verify the Localzet resource is rebuilt; a real signed GNOME package upgrade remains a separate stable-release update test. |
| Lock screen | Fresh installed-ISO `native-lock` screenshot shows the actual bundled wallpaper and native clock/notifications; the stylesheet targets GNOME's real `#lockDialogGroup` parent actor, unloads on unlock, and leaves GDM login and high-contrast styling unchanged. |
| Glass | Installed QEMU run [46631566976](https://github.com/localzet/os/actions/runs/46631566976) on SHA `09c649f5d577ee69d26dcee7200e0001e8ed40c9` passed the current optical gate: high-frequency ratio 0.073, low-frequency retention 0.247, broad-field retention 0.234; high-contrast fallback measured 0.154 / 0.034 / 0.000 and restored glass returned to 0.073 / 0.247 / 0.234. The integrated candidate must repeat this exact installed-image test. Physical GPU/CPU rendering, real backgrounds, HiDPI/multi-monitor, reduced-motion/performance and owner visual review remain required. |
| Settings | One Control Center entry, all upstream panels intact, working Localzet integrations and About branding; capture the actual installed About and Appearance pages and verify OS identity, version and dark-style controls. |
| Office/apps | Standard/Complete App Center offers ONLYOFFICE Desktop Editors from the signed Flathub remote after an explicit pre-launch consent dialog and Flatpak's own source/permission/size confirmation; no LibreOffice fallback. The dialog names the app ID, AGPL-3.0-only license, per-user installation and Flathub update channel, and discloses the observed upstream permissions: host filesystem, network, X11/Wayland, PulseAudio, DRI/GPU and IPC. Cancel must not start Ptyxis or Flatpak. Capture the actual editor window and verify DOCX/XLSX/PPTX open/edit/save/reopen, PDF, printing, Cyrillic, file associations and offline use. Record the upstream permission set. Telegram is mandatory in Standard/Complete; test launch and proxy-failure behavior. |
| Third-party redistribution | Every bundled third-party binary or Flatpak must have pinned identity, license, corresponding-source/build evidence and redistribution review. The Complete candidate workflow exports a deterministic notice/source review packet with APT source files and signed InRelease evidence; the generated GDM theme derivative also records its owning Ubuntu package, version, hashes and upstream copyright path in `/usr/share/localzet/gdm/NOTICE`. This remains provenance evidence, not redistribution approval; the workflow deliberately does not claim package-to-index/.deb hash verification. The ONLYOFFICE Flathub payload is external and is not bundled by Localzet OS; its broad filesystem/network permissions must be disclosed. Native ONLYOFFICE DEB and UserNet Linux DEB remain engineering-only until their source/build, license and update gates pass. |
| Containers | Rootful/rootless backend lifecycle, Compose and volume archives pass disposable CI. On every exact candidate push, `containers-rootless.yml` must pass the real unprivileged engine and Compose Studio validate/save/open/up/inspect/stop/start/restart/down lifecycle; `containers-gtk.yml` must capture and pixel-check the Aurora dark palette, native light fallback and system high-contrast fallback. Remote rootless contexts, physical hosts, remaining resource administration, accessibility and parity review remain open. |
| Windows | Installed candidate QEMU smoke verifies EXE/MSI, 32/64-bit, private per-user profile directories, explicit launch consent, menu integration, and Wine-prefix backup/restore into a new profile with per-file SHA-256 checks and no-overwrite behavior. Host serial, parallel-port and optical-drive mappings are omitted from portable archives. Backup archives are not encrypted/signed. Uninstall/purge, DXVK/VKD3D, Steam/Proton/GOG and legal Witcher 3 hardware testing remain open. |
| Gaming | Legally acquired Witcher 3: installation, launch, in-game operation, save/load, GPU performance, relaunch; Steam/Proton/GOG sources and constraints. |
| Network | NetBird + UserNet route/DNS coexistence; Telegram/Discord proxy-only no direct bypass including IPv6/UDP/DNS and reconnect; fail closed when proxy is unavailable; no credentials in logs. |
| NectarLink | Actual upstream tray menu, Android pairing, revoke/reconnect, real status and permission-aware actions. |
| Release | Signed update/build provenance, redistribution review, boot/recovery/physical QA, owner review of fresh installed screenshots and feature matrix. |

## Candidate pipeline policy

The unified `aurora-complete-rc.yml` workflow is the only automatic ISO
builder. Its installed-image job runs on a push or explicit dispatch of
`integration/aurora-professional-candidate`; pull requests run source, GTK and
package checks without launching duplicate ISO/QEMU builds. The rootless Compose
Studio and Containers palette workflows also run on each exact candidate push;
other specialized Live, UEFI, Office, Telegram, profile and network image
diagnostics remain manual and restricted to that same candidate branch. The final candidate run
therefore builds and boots one exact integrated SHA rather than a succession
of partial PR images.

## Private engineering candidate delivery

When the exact installed-image QEMU workflow succeeds but the redistribution
gate remains blocked, the candidate workflow may create an **unpublished
GitHub draft release** for owner-only engineering evaluation. The ISO is split
into parts below the per-asset size limit; the draft carries the part hashes,
reassembly instructions, exact whole-ISO SHA-256, installed screenshots and
test evidence. The public Actions evidence artifact contains no ISO parts.

This is not a workaround for redistribution approval: the draft must remain
unpublished and must not be mirrored, shared publicly or used as a stable
release. Its notice records the exact candidate commit, unreviewed package
count, missing visual-reference limitation and all uncompleted physical and
feature gates. The workflow fails closed if the package inventory claims to be
reviewed or approved, if the tag points at another commit, or if GitHub does
not confirm that the release remains a draft.

## ONLYOFFICE Flathub runtime verification — 2026-11-30

The disposable Ubuntu 26.04 run [46334088871](https://github.com/localzet/os/actions/runs/46334088871)
installed org.onlyoffice.desktopeditors from the official signed Flathub
remote, checked the pinned manifest and exact installed/remote OSTree commit,
recorded upstream permissions, and ran the editor in a network namespace
without networking. Actual GUI captures and OOXML payload checks verified
DOCX, XLSX and PPTX edit/save/reopen. The PDF opened with visible content and
the print view exposed printer selection, page range and close controls.
The CI image had no printer, so no physical print job is claimed. The
exported desktop entries advertise DOCX/XLSX/PPTX MIME handlers; user default
associations were not changed. Evidence artifact SHA-256:
89ac7e4a80b129fac863e2a12e4e6c82c6a5be844e69bafe192d236027845c5f.

This closes the offline document-editing smoke gate for the external
user-confirmed Flathub path. It does not prove physical printing, PDF export,
installed-ISO file associations, physical GPU behavior or final installed
candidate acceptance. The upstream app requests broad host-filesystem and
network permissions; the App Center must disclose both before consent.
The Flatpak payload remains outside the Localzet ISO.

## Current distribution boundary

- The native ONLYOFFICE DEB \`10.0.0-169\` remains engineering-only until
  its exact corresponding-source/build mapping, license/copyright notices and
  supported update channel are independently reviewed.
- The UserNet Linux DEB remains engineering-only. Its pinned source build and
  disposable installed-client smoke are verified, but the built \`FlClashCore\`
  links \`github.com/rasky/go-lzo\` under GPL-2.0-only while UserNet is
  GPL-3.0-only. Do not redistribute the combined binary without an explicit
  upstream exception or a GPL-3.0-compatible replacement. The remaining
  Flutter/Dart notices also require manual review; see
  [the UserNet source/license audit](https://github.com/localzet/os/pull/171).
- ONLYOFFICE is offered separately through the signed Flathub remote after
  explicit user consent. The ISO contains the catalog entry, not the Flatpak
  payload. The current upstream manifest grants host-filesystem and network
  access; this must remain visible to the user. After installation, editing is
  local and can work offline.
- The default Complete ISO does not bundle the native ONLYOFFICE DEB,
  UserNet DEB or NetBird DEB cache. ONLYOFFICE is installed from signed
  Flathub after explicit consent; NetBird and UserNet are on-demand upstream
  downloads requiring administrator authentication. Their binaries and
  updates remain subject to the source, license and update reviews above.
  UserNet's current GPL-2.0-only dependency conflict is unresolved; its client
  and proxy integration are experimental, and Proxy Only is not enforced.
- The profile planner remains read-only. A required application offer does not
  imply that its binary is preinstalled or that the profile is install-ready.
- The original approved PNG reference is still absent from the repository and
  available file library. Preserve its recorded SHA-256
  \`0352fc93154997b1bb7e3510a797f2fc74a257477957b9a023ab6fe1261622af\`; do not
  substitute a mockup or claim a development screenshot matches it.
- Do not publish a stable release or public ISO while any required software,
  visual, redistribution or physical-acceptance gate remains open. A private
  engineering artifact may be shared only with its exact checksum and explicit
  limitations.

Keep each milestone truthful and separately testable. Do not ship an alpha with
placeholder features enabled by default.


Containers evidence update (2026-11-30): installed Complete candidate
`f70be6781816496d226ff434d392f69ff7f17264` passed QEMU rootless-service,
real inventory, offline container and native Wayland GTK acceptance in run
`46418730231`. Rootful and rootless integration, rootless Compose lifecycle,
rootless volume backup/restore with no-overwrite, logs/metrics and GTK pointer
confirmation passed in run `46453777402`. The rootful job also exercises
authorized SSH/TLS remote endpoints. This is not Docker Desktop/Portainer
parity or physical-hardware certification; rootless remote contexts,
installed-image Compose/volume administration, host variation and final
accessibility review remain open. The system daemon stays disabled and
Containers remains opt-in.



## Telegram Flatpak empty build-placeholder exception

The signed Flathub GNOME Platform 51 ref currently contains one zero-byte
BuildStream placeholder at
\`share/licenses/freedesktop-sdk/zstd/build/LICENSE\`. It is not treated as
license text. The preloader records it as \`empty-placeholder\` only for the
pinned ref \`runtime/org.gnome.Platform/x86_64/51\` at commit
\`8aba85f0de529e165481ae5e7162643aae8b85ef3522e09680b7fb7fa277dcac\`, when the entry is a regular zero-byte file and the same
component contains a non-empty license file outside its \`build\` directory.
The installed-image gate rechecks the exact path, ref, commit, file type, size,
empty-file digest and sibling license text. Every other empty license entry,
changed runtime commit, symlink substitution or missing component license
remains a hard failure. A runtime update therefore requires a fresh review;
this exception does not omit or replace the actual Zstandard license.

The Complete Telegram preload also resolves the signed Mesa GL extension's
base runtime `runtime/org.freedesktop.Platform/x86_64/26.08`. Run
`46553128549` recorded its exact Flathub OSTree commit
`95c9b964fabab97a570f3f11660ff1590215c20a474b04bee37f15d7a394b631` and failed closed on the same zero-byte Zstandard BuildStream
placeholder before the new allowlist entry existed. The follow-up allowlist
is bound to that exact ref, commit and path. It still requires a non-empty
Zstandard license beside the `build` directory; the empty file is never
counted as license text. The installed-image gate repeats the same checks.
Any runtime update, path change, symlink substitution or missing sibling
license remains a hard failure. The failed run produced no ISO artifact.



## Distribution-gate correction — 2026-12-01

The package inventory is a review inventory, not a licensing verdict. A present
Debian copyright file is marked \`present-unreviewed\`; it does not imply
redistribution approval. The release gate now requires all three conditions:
\`status=reviewed\`, \`redistribution_approved=true\`, and an empty
\`license_review_required\` list, in addition to no missing copyright notices
and the existing application-specific checks. A successful QEMU installation
is not distribution approval.

**Withdrawn:** run \`46507697779\` uploaded artifact \`15424091651\` as
\`aurora-complete-rc-distributable-image\` even though its own
\`package-inventory.json\` reported \`status=review-required\` and
\`redistribution_approved=false\` for 1,654 installed packages. Do not download,
install or redistribute that artifact. The available repository integration
cannot revoke that historical Actions artifact; it remains subject to GitHub's
normal artifact retention. The corrected gate prevents future distributable
uploads until the package review is complete.

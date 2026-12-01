# Telegram Desktop upstream review

## Pinned upstream candidate

- Project: https://github.com/telegramdesktop/tdesktop
- Release: **v7.4.7**, published 26 November 2026
- Linux x64 asset: td-setup-linux-x64-7.4.7.tar.xz, 93,426,244 bytes
- SHA-256: c05120bc445ae35c5f401c38f37462681f6985172a73067890048ccbdee551eb
- Corresponding source asset: tdesktop-7.4.7-full.tar.gz, 145,038,548 bytes
- Source SHA-256: b4dd1550e6ee2be4c0e42fa31371752aae9683c3248749cd5006b22e256aa7ea
- Release commit: 85d55638476185e9af32aac888371ef9da06cfb9

The SHA-256 values are the asset digests exposed by GitHub's release API and
pinned in config/upstream/telegram.json. They protect against a changed or
truncated download, but are **not publisher-signed checksums**. The upstream
tag is lightweight and the release commit is unsigned; this limitation is
recorded explicitly rather than implying a stronger provenance chain.

## License and updater review

The upstream LEGAL file declares GPL-3.0-or-later with an OpenSSL linking
exception. The corresponding source archive is pinned alongside the binary.
The source contains Telegram Desktop's v2 update-envelope verifier: an
Ed25519 root-signed manifest and channel authorization. CI checks the source
files and launches the binary with -noupdate, so the smoke does not rely on
the runtime updater or contact an account.

## Current gate

The engineering review workflow downloads both exact upstream assets,
checks sizes and SHA-256, rejects unsafe archive paths/links, confirms the
source/license/updater files, checks the x86-64 binary's shared libraries and
opens the first-run window as an unprivileged user under Xvfb.

**Not yet approved for ISO installation.** Still required: verify the actual
per-user installation and update path, preserve user data across package
updates, complete redistribution/source-notice review, and test the installed
Standard/Complete images. No third-party repack, Snap, or Flatpak is substituted.

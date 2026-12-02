# UserNet Linux package provenance

**Status: engineering-only; not approved for redistribution in an Aurora ISO.**

- Upstream project: [localzet/UserNet](https://github.com/localzet/UserNet)
- Source tag: `v0.5.12`
- Tag commit: `7f3e199846bffdfac58434640d009493fcc4c566`
- Source version: `0.5.12+2026110805`
- Debian package version: `0.5.12.2026110805`
- Declared license: GPL-3.0; the tagged source contains `LICENSE`.

The version and source tag are pinned, but the upstream release workflow downloads the Linux DEB from `updates.userlay.com/linux/stable.json`; it does not build that DEB from the tagged source in the same workflow. Therefore the exact upstream binary-to-source build mapping is not established. The source-build candidate applies the documented Go security updates and one hash-pinned Localzet patch, `patches/usernet/0001-localzet-runtime-race-fixes.patch`. The patch makes `FileSystemEntity.safeDelete` idempotent when asynchronous cache cleanups race, and rejects a completed remote rule-set download if the saved source URL changed while it was in flight. The latter prevents stale content from replacing the cache for a new URL; the pinned upstream test `a set changed while it downloads drops the download of the url it no longer has` covers the regression. The exact patch and patched source files are included in the source offer. The candidate DEB adds `/usr/share/doc/usernet/copyright` and generated Flutter/Go/Rust notices, but complete license compatibility and redistribution review remain pending.

The Flutter/Dart inventory contains two nested package license files that are placeholders rather than grants: `plugins/proxy/LICENSE` and `plugins/rust_api/LICENSE` each contain only `TODO: Add your license here.` They are explicitly reported as unresolved and are not silently treated as valid package licenses. The repository-level GPL-3.0 license does not substitute for confirmation of the nested packages' licensing intent. The Go `sing-tun` dependency has a GPL-3.0 license text in the source bundle, but `go-licenses` emits an `Unknown` URL; the report preserves the local text without presenting `Unknown` as a source link.

The Go license inventory uses the documented `package,url,license` CSV order. The `github.com/metacubex/chacha@v0.1.5` tag has no root license file; its direct child commit `7b981d42c3baca5a004e7b0ecfb9b67ee20e583a` adds only an MIT `LICENSE` file (the commit is unsigned). That exact text is pinned in `docs/third-party/licenses/metacubex-chacha-MIT.txt`, with SHA-256 `3fac516804d269e044c071507def0677d614793776ac506e630337c63f1dcb77`. It is supplemental evidence, not an automatic license approval.

The package may be installed and tested in disposable engineering images. It must not be included in a published ISO until the build mapping, complete notices, license review and redistribution approval are verified. The unified RC workflow checks these conditions and fails closed.


## Source-build result — 2026-11-29

- Pinned source commit: `7f3e199846bffdfac58434640d009493fcc4c566`.
- The source-build workflow produced `usernet 0.5.12.2026110805+localzet1` from that checkout and installed/launched the exact DEB in a disposable runner without account enrollment or TUN activation.
- Build evidence: [source package run 46256000259](https://github.com/localzet/os/actions/runs/46256000259); [installed client smoke 46256000256](https://github.com/localzet/os/actions/runs/46256000256).
- This verifies a source-build path for the tested artifact; it does not grant redistribution rights.

## Blocking license-compatibility finding — 2026-11-29

The generated Go inventory and the actual `FlClashCore` Go build metadata show that the binary includes `github.com/rasky/go-lzo v0.0.0-20200203143853-96a758eda86e`. Its pinned upstream README (SHA-256 `9029295e7aa6d7c546bcf2f28ee8b4a23ccda9b4e1ac273e853934df82c370bf`) explicitly says the project shares the original **GPLv2** license; it does not state “or any later version”. The included `LICENSE.gpl` text is SHA-256 `8177f97513213526df2cf6184d8ff986c675afb514d4e68a404010521b880643`. The source-built binary's `go version -m` evidence is retained as `FlClashCore-buildinfo.txt`.

UserNet itself is **GPL-3.0-only**. GPL-2.0-only is not compatible with GPL-3.0-only for this combined binary absent an explicit permission/exception or a compatible replacement. Do not relabel the dependency as “or later”, remove it from the report, or include this DEB in a redistributable ISO until the issue is resolved and independently reviewed.

The two Flutter/Dart placeholder license files (`plugins/proxy/LICENSE` and `plugins/rust_api/LICENSE`) and the unsigned supplemental MetaCubeX/chacha MIT license commit remain additional manual-review items. The package remains engineering-only.

## Latest source audit attempt — 2026-11-29

The pinned source commit and Localzet patch were checked, but the latest source-package workflow [46286068514](https://github.com/localzet/os/actions/runs/46286068514) stopped during `go test ./...` before packaging. The upstream test `core.TestHandleProbeSendsTheRequestWithTheHandshake` failed because the observed route chain was empty (`chains = []`) where the test expected `[DIRECT]`. No DEB was produced by that attempt. The test is not skipped or weakened; the source-package audit remains manually runnable on its dedicated RC branch while UserNet is excluded from the ISO. The earlier successful build/smoke remains historical evidence only and does not override this newer failure or the independent GPL compatibility blocker.


## Permissive LZO replacement candidate — 2026-12-02

A new engineering-only source patch proposes replacing the old
`github.com/rasky/go-lzo` decoder with the decoder-only
`github.com/go-compressions/lzo v0.4.1`, pinned to commit
`7078fdbdeade92b3e620d793e9f4a999ac9bbccf`. Its recorded license is
BSD-3-Clause, with the exact upstream `LICENSE` SHA-256
`155a62c882c44507904a01d256dc937c2bd21c12604abc4ad01e92f3a55f3936`.
The patch copies no GPL encoder. It preserves OpenVPN's `0x66` compressed
and `0xFA` uncompressed packet markers, caps compressed output at 1 MiB,
and adds literal, back-reference, corrupt-stream and expansion-limit tests.

This is a **candidate replacement**, not a completed license clearance. The
previous source-built binary and its recorded `go version -m` evidence still
contain the GPL-2.0-only decoder; that historical artifact remains blocked.
The new source build must verify the exact Mihomo and replacement commits,
license bytes, native and pure-Go decoder tests, OpenVPN protocol tests, full
UserNet tests, vulnerability checks, DEB build and actual unprivileged GUI
launch before it can replace that historical evidence. Even a successful
build does not resolve the two Flutter plugin `TODO` license placeholders,
the unsigned supplemental MetaCubeX/chacha MIT evidence, or the manual
redistribution review. UserNet remains excluded from the ISO and is not
approved for redistribution.

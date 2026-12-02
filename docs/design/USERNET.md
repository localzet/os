# UserNet integration

Use the original localzet/UserNet application, pinned Linux DEB v0.5.12, rather than a second Mihomo frontend. The package review verifies SHA-256, size, package identity, actual desktop entry, dependency plan and extracts all maintainer scripts without executing them. The upstream GPL-3.0 and third-party notices must remain intact. No bundled subscription or account credentials.

Localzet Network presents the GNOME proxy mode and counts of configured loopback and external endpoints, without revealing addresses or inferring which application owns a proxy. It opens com.localzet.usernet.desktop and uses the Aurora icon. NetBird connected plus manual/auto proxy is an advisory, not proof of conflict or connectivity. No changes to routes, DNS, proxy settings or TUN are performed by this panel.

UserNet upstream installs its privileged TUN helper on demand, with invoking-user authorization. Do not install or enable that helper in Live rootfs. Next gate: reviewed native package installation and launch, explicit administrator provisioning on installed OS, isolated tests for proxy lifecycle and TUN, NetBird coexistence with split routes and DNS. No actual VPN account or subscription is used in CI. No claim of complete integration yet.

Experimental installed-system provisioning: a separate fixed polkit action installs the pinned UserNet DEB after size, hash and identity checks. It does not activate the privileged helper or TUN. CI exercises package installation without an account and checks the helper remains inactive and default routes unchanged. Proxy lifecycle and account-based routing still require acceptance.

Complete engineering preload optionally installs the exact original UserNet package and reviewed Ubuntu EGL/runtime dependencies into a disposable target root. The image must not enable the privileged TUN helper; no account, configuration, autoconnection or shared identity is provisioned. Offline installed-image validation launches the original process as the authenticated desktop user and verifies unchanged default routes. Graphical acceptance and actual proxy/VPN configuration still require testing.


## Permissive LZO decoder candidate

The pinned UserNet source-build branch now carries a candidate patch against the exact MetaCubeX/mihomo v1.19.33 source. It replaces the sole identified GPL-2.0-only OpenVPN LZO decoder with the pinned `github.com/go-compressions/lzo` v0.4.1 BSD-3-Clause decoder. The replacement tag resolves to commit `7078fdbdeade92b3e620d793e9f4a999ac9bbccf`; the patch keeps the OpenVPN 0x66/0xFA framing, bounds compressed output to 1 MiB, and adds literal, back-reference, malformed-input and expansion-limit tests. The build recipe runs the replacement's native and pure-Go test suites, OpenVPN protocol tests, the complete Mihomo/UserNet Go tests and vulnerability checks.

This is a candidate source-build change, not a legal approval. The source package remains blocked from redistribution until the Flutter `proxy` and `rust_api` license placeholders and the supplemental MetaCubeX/chacha license evidence receive manual review. The current Aurora Complete ISO does not preload UserNet or NetBird; both remain explicit on-demand integrations, and no account, subscription, route, DNS or TUN configuration is provisioned automatically.


The source-build audit is automatically run for dedicated pull requests that change the pinned UserNet source recipe, compatibility manifest, patch or tests and target the Aurora candidate branch. It is not run on ordinary ISO-only changes; manual dispatch and the isolated source-package RC branch remain available.

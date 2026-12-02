import importlib.util
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("candidate", ROOT / "scripts/qemu-interactive-install-smoke.py")
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)


class CandidateScriptTests(unittest.TestCase):
    def test_shell_geometry_receipts_accept_csv_and_legacy_whitespace(self):
        marker = b"LOCALZET_CANDIDATE_GLASS_BUTTON"
        self.assertEqual(
            module.parse_serial_geometry(marker + b" 486,746,38,40", marker),
            (486, 746, 38, 40),
        )
        self.assertEqual(
            module.parse_serial_geometry(marker + b" 486 746 38 40", marker),
            (486, 746, 38, 40),
        )
        for malformed in (
            marker + b" 486,746,38",
            marker + b" 486,746,38,forty",
            b"OTHER_MARKER 486,746,38,40",
        ):
            with self.subTest(receipt=malformed), self.assertRaises(ValueError):
                module.parse_serial_geometry(malformed, marker)

    def test_installed_glass_optical_region_samples_blank_launcher_strip(self):
        self.assertEqual(
            module.installed_glass_optical_region(340, 240, 600, 496),
            (635, 665, 695, 725),
        )
        with self.assertRaises(RuntimeError):
            module.installed_glass_optical_region(0, 0, 400, 300)

    def test_live_rootfs_retries_transient_archive_transport_failures_without_relaxing_auth(self):
        source = (ROOT / "scripts/build-live-rootfs.sh").read_text()
        self.assertIn("--aptopt=Acquire::Retries=8", source)
        self.assertIn("--aptopt=Acquire::http::Pipeline-Depth=0", source)
        self.assertIn('--keyring="$keyring"', source)
        self.assertIn('ubuntu_mirror="${LOCALZET_UBUNTU_MIRROR:-https://archive.ubuntu.com/ubuntu}"', source)
        self.assertNotIn("--allow-unauthenticated", source)

    def test_build_mirror_never_leaks_into_installed_sources(self):
        rootfs = (ROOT / "scripts/build-live-rootfs.sh").read_text()
        customize = (ROOT / "packaging/live/customize-rootfs.sh").read_text()
        self.assertIn("https://archive.ubuntu.com/ubuntu", rootfs)
        self.assertIn("https://azure.archive.ubuntu.com/ubuntu", rootfs)
        self.assertNotIn("http://archive.ubuntu.com/ubuntu", rootfs)
        self.assertNotIn("http://azure.archive.ubuntu.com/ubuntu", rootfs)
        self.assertIn("Acquire::http::Pipeline-Depth=0", rootfs)
        self.assertIn("URIs: https://archive.ubuntu.com/ubuntu", customize)
        self.assertIn("URIs: https://security.ubuntu.com/ubuntu", customize)
        self.assertIn("Signed-By: /usr/share/keyrings/ubuntu-archive-keyring.gpg", customize)
        self.assertIn("azure.archive.ubuntu.com", customize)
        policy = customize.index("# The build VM may use the runner's Azure mirror")
        self.assertGreater(policy, customize.index("install-onlyoffice-rootfs.sh"))
        self.assertGreater(policy, customize.index("install-network-rootfs.sh"))
        self.assertGreater(policy, customize.index("install-telegram-rootfs.sh"))
        self.assertNotIn("--allow-unauthenticated", rootfs + customize)

    def test_log_fixture_ocr_normalizes_only_separators(self):
        self.assertEqual(
            module.compact_ocr_alnum("localzet log fixture"),
            "localzetlogfixture",
        )
        self.assertEqual(
            module.compact_ocr_alnum("LOCALZET_LOG_FIXTURE"),
            "localzetlogfixture",
        )
    def test_full_candidate_assertions_are_present(self):
        script = module.installed_script("complete", True, True, True, True)
        for marker in ("installed Executive Files window was active over a populated user fixture", "LOCALZET_CANDIDATE_FILES_CAPTURE_READY",
                       "LOCALZET_CANDIDATE_STILL_LOCKED", "LOCALZET_CANDIDATE_OFFICE_PNG",
                       "installed native ONLYOFFICE launched", "Localzet-offline-review.docx", "Fixture heading ink"):
            self.assertIn(marker, script)
        subprocess.run(["bash", "-n"], input=script, text=True, check=True)

    def test_installed_glass_probe_backs_up_wallpaper_before_overwrite(self):
        script = module.installed_script("complete", True, True, True, True)
        backup = 'wallpaper_backup=/run/localzet-candidate-check/executive-dusk.original'
        copy = 'cp -- "$wallpaper" "$wallpaper_backup"'
        verify = 'test -s "$wallpaper_backup"'
        self.assertIn(backup + "\n" + copy + "\n" + verify, script)
        self.assertNotIn(backup + "cp --", script)
        self.assertLess(script.index(copy), script.index("trap restore_glass_wallpaper EXIT"))
        self.assertIn('glass_started="$(date --iso-8601=seconds)"', script)
        self.assertIn('journal_after_probe="$(journalctl -b "_UID=$uid" --since "$glass_started"', script)
        self.assertIn('process_name="${process_name##*/}"', script)
        self.assertLess(script.index("LOCALZET_GLASS_DIAG_STEP wallpaper-preflight"), script.index("launch_app ptyxis"))
        self.assertLess(script.index("LOCALZET_CANDIDATE_PANEL_RESTORED"), script.index("launch_app ptyxis"))
        self.assertLess(script.index("launch_app ptyxis"), script.index("loginctl lock-session"))
        self.assertNotIn("candidate_app_regex", script)
        self.assertNotIn('pkill -u "$uid"', script)
        self.assertNotIn('pkill -u "$uid" -x "$app"', script)
        subprocess.run(["bash", "-n"], input=script, text=True, check=True)

    def test_installed_gdm_greeter_is_captured_before_authentication(self):
        source = (ROOT / "scripts/qemu-interactive-install-smoke.py").read_text()
        installed = source.split('installed = Guest(args, directory, disk, script, "candidate-installed", False)', 1)[1]
        capture = 'installed.visual_capture("gdm-greeter", wake=True)'
        self.assertIn(capture, installed)
        self.assertLess(installed.index(capture), installed.index('installed.key("ret")'))
        self.assertIn("gdm_screen.read_bytes() == desktop_screen.read_bytes()", installed)
        self.assertLess(installed.index('installed.key("esc")'), installed.index('installed.capture("desktop-before-console")'))

    def test_installed_control_center_about_and_appearance_are_captured(self):
        script = module.installed_script("complete", True, True, True, True, branded_control_center=True)
        self.assertNotIn("gnome-control-center info", script)
        self.assertNotIn("gnome-control-center appearance", script)
        for marker in (
            "gnome-control-center system about",
            "gnome-control-center background",
            "LOCALZET_CANDIDATE_ABOUT_CAPTURE_READY",
            "LOCALZET_CANDIDATE_APPEARANCE_CAPTURE_READY",
        ):
            self.assertIn(marker, script)
        source = (ROOT / "scripts/qemu-interactive-install-smoke.py").read_text()
        self.assertIn('self.capture("about")', source)
        self.assertIn('self.capture("appearance")', source)
        self.assertIn("actual installed Control Center About page identifies Localzet OS", source)
        self.assertIn("actual installed Appearance settings page shows dark-style controls", source)
        # Linux comm names are limited to 15 bytes; pgrep -x misses this binary.
        # Probe the exact executable owned by the authenticated test session.
        self.assertIn("for executable in /proc/[0-9]*/exe; do", script)
        self.assertIn("stat -c '%u'", script)
        self.assertIn('readlink "$executable"', script)
        self.assertIn("control_center_running", script)
        self.assertIn("stop_control_center", script)
        self.assertNotIn("pgrep -u localzet-test -x gnome-control-center", script)
        self.assertNotIn("pkill -x gnome-control-center", script)
        subprocess.run(["bash", "-n"], input=script, text=True, check=True)

    def test_installed_files_has_a_separate_real_screen_capture(self):
        script = module.installed_script("complete", native_files=True)
        self.assertIn("launch_app_x11 localzet-candidate-nautilus nautilus", script)
        self.assertIn("/usr/bin/nautilus --new-window", script)
        self.assertIn('gnome_shell_env="$(tr \'\\0\' \'\\n\' < "/proc/$gnome_shell_pid/environ")', script)
        self.assertIn('DISPLAY=$x11_display', script)
        self.assertIn('--setenv=XDG_CURRENT_DESKTOP=GNOME', script)
        self.assertIn('x11_env+=(--setenv="XAUTHORITY=$x11_authority")', script)
        self.assertIn("systemd-run --user --unit=localzet-candidate-files-window --wait --pipe --collect", script)
        self.assertIn('"${x11_env[@]}" /bin/bash /run/localzet-candidate-check/files-window.sh', script)
        self.assertIn('busctl --user list --no-pager', script)
        self.assertIn("org.gnome.Nautilus", script)
        self.assertIn("getwindowname", script)
        self.assertIn("Localzet Visual Fixture", script)
        self.assertIn("grep -Fq", script)
        self.assertIn("LOCALZET_CANDIDATE_FILES_CAPTURE_READY", script)
        source = (ROOT / "scripts/qemu-interactive-install-smoke.py").read_text()
        self.assertIn("--setenv=GSK_RENDERER=cairo", source)
        self.assertIn("--setenv=GTK_A11Y=none", source)
        self.assertIn("LOCALZET_CANDIDATE_FILES_PNG", source)
        self.assertIn('path = self.screen.with_name(f"{self.screen.stem}-files.png")', source)
        self.assertIn('files_screen = installed.screen.with_name(f"{installed.screen.stem}-files.png")', source)
        self.assertIn("Installed Files window evidence", source)
        self.assertIn('timeout 2 xdotool click --clearmodifiers 1 || continue', source)

    def test_minimal_candidate_is_unchanged(self):
        script = module.installed_script()
        self.assertNotIn("installed Executive Files window was active", script)
        self.assertNotIn("LOCALZET_CANDIDATE_OFFICE_GEOMETRY", script)
        subprocess.run(["bash", "-n"], input=script, text=True, check=True)

    def test_interactive_installer_image_has_x11_window_inspection_tools(self):
        source = (ROOT / "scripts/build-live-rootfs.sh").read_text()
        installer_block = source.split('if [[ "${LOCALZET_INSTALL_TEST:-0}" == 1 || "${LOCALZET_INSTALLER:-0}" == 1 ]]; then', 1)[1].split("\nfi", 1)[0]
        self.assertNotIn("x11-utils", installer_block)
        self.assertIn('if [[ "${LOCALZET_CI_GUI_TEST:-0}" == 1 ]]; then', source)
        self.assertIn('packages+=",x11-utils,xdotool,imagemagick"', source)
        workflow = (ROOT / ".github/workflows/aurora-complete-rc.yml").read_text()
        build_line = next(line for line in workflow.splitlines() if "bash scripts/build-live-rootfs.sh" in line)
        self.assertIn("LOCALZET_CI_GUI_TEST=1", build_line)
        interactive = (ROOT / ".github/workflows/interactive-install-candidate.yml").read_text()
        interactive_build = next(line for line in interactive.splitlines() if "bash scripts/build-live-rootfs.sh" in line)
        self.assertIn("LOCALZET_CI_GUI_TEST=1", interactive_build)
        # The installed Files acceptance script uses xprop and xwininfo to
        # verify a real Nautilus drawable, so its disposable guest must provide them.
        script = module.installed_script("complete", native_files=True)
        self.assertIn("xprop", script)
        self.assertIn("xwininfo", script)

    def test_office_diagnostics_are_explicit(self):
        normal = module.installed_script("complete", True, True, True, True)
        software = module.installed_script("complete", True, True, True, True, "software-disable-gpu")
        self.assertIn("Office diagnostic mode: default", normal)
        self.assertIn("Office diagnostic mode: software-disable-gpu", software)
        # The default command stays unmodified; only the wrapper adds
        # --disable-gpu after detecting a virtio display adapter at runtime.
        self.assertIn('/usr/bin/localzet-office  "$office_dir/Localzet-offline-review.docx"', normal)
        self.assertNotIn('/usr/bin/localzet-office --disable-gpu', normal)
        self.assertIn('if [[ "$virtio_gpu" == 1 ]]; then', normal)
        self.assertIn("grep -Fq -- '--disable-gpu'", normal)
        self.assertNotIn("--setenv=LIBGL_ALWAYS_SOFTWARE=1", normal)
        self.assertIn("--disable-gpu", software)
        self.assertNotIn("--setenv=LIBGL_ALWAYS_SOFTWARE=1", software)
        self.assertNotIn("--setenv=QT_OPENGL=software", software)
        for script in (normal, software):
            self.assertIn("test -w", script)
            self.assertIn("LOCALZET_CANDIDATE_OFFICE_FAILED_PNG", script)
            self.assertNotIn("--no-sandbox", script)
            subprocess.run(["bash", "-n"], input=script, text=True, check=True)
        with self.assertRaises(ValueError):
            module.installed_script(office_render_mode="software")

    def test_isolated_office_is_a_separate_x11_diagnostic(self):
        normal = module.installed_script("complete", True, True, True)
        isolated = module.installed_script("complete", True, True, True, office_render_mode="isolated-x11")
        self.assertIn("Office diagnostic mode: isolated-x11", isolated)
        self.assertIn("/usr/bin/xvfb-run", isolated)
        self.assertIn("XDG_CONFIG_HOME", isolated)
        self.assertIn("Fixture heading ink", isolated)
        self.assertNotIn("office-isolated.sh", normal)
        self.assertNotIn("--no-sandbox", isolated)
        subprocess.run(["bash", "-n"], input=isolated, text=True, check=True)

    def test_combined_branded_packages_are_required(self):
        script = module.installed_script("complete", True, True, True, True, branded_control_center=True)
        for marker in ("installed branded Control Center About and Appearance pages launched", "+localzet3",
                       "localzet-about-dark.svg", "control-center.BUILD-COMMIT",
                       "nautilus.BUILD-COMMIT", "launch_app_args about /usr/bin/gnome-control-center system about",
                       "launch_app_args appearance /usr/bin/gnome-control-center background",
                       "LOCALZET_CANDIDATE_ABOUT_CAPTURE_READY",
                       "LOCALZET_CANDIDATE_APPEARANCE_CAPTURE_READY"):
            self.assertIn(marker, script)
        self.assertIn("cmp /usr/share/doc/localzet-desktop/control-center.BUILD-COMMIT /usr/share/doc/localzet-desktop/nautilus.BUILD-COMMIT", script)
        self.assertNotIn("installed branded Control Center package launched", module.installed_script())
        subprocess.run(["bash", "-n"], input=script, text=True, check=True)

    def test_windows_matrix_requires_real_msi_and_x86_in_installed_image(self):
        script = module.installed_script("complete", True, True, True, True, branded_control_center=True, windows_matrix=True)
        for marker in ("opt/localzet/fixture32/raw", "opt/localzet/msi/raw", "smoke32.exe --profile ci-smoke --run",
                       "fixture.msi --profile ci-msi --run", "Installed Wine x86 fixture exit code",
                       "LocalzetFixture/payload.txt", "cmp -", "distinct prefixes", "/usr/bin/timeout 840"):
            self.assertIn(marker, script)
        self.assertNotIn("smoke32.exe", module.installed_script())
        subprocess.run(["bash", "-n"], input=script, text=True, check=True)

    def test_foreign_disk_refusal_exercises_real_backend_and_blank_target(self):
        script = module.foreign_refusal_script("test-password-123", "usb")
        for marker in ("read_only_target_plan", "/usr/lib/localzet/installer-backend", "result.returncode == 2",
                       "Для первой версии отключите все остальные диски", "wipefs", "LOCALZET_CANDIDATE_FOREIGN_REFUSED"):
            self.assertIn(marker, script)
        self.assertNotIn("LOCALZET_CANDIDATE_INSTALLED", script)
        subprocess.run(["bash", "-n"], input=script, text=True, check=True)

    def test_installed_rootless_and_windows_shortcut_gates(self):
        script = module.installed_script("complete", True)
        self.assertIn("installed managed rootless Docker responded", script)
        self.assertIn('change("stop")', script)
        self.assertIn("Rootless test changed system Docker", script)
        self.assertIn("installed Windows menu shortcut roundtrip", script)
        self.assertIn("store.remove(key)", script)
        self.assertNotIn("installed managed rootless Docker responded", module.installed_script())
        subprocess.run(["bash", "-n"], input=script, text=True, check=True)

    def test_office_fresh_profile_preserves_real_session(self):
        script = module.installed_script("complete", False, True, True, office_render_mode="fresh-profile")
        self.assertIn("Office diagnostic mode: fresh-profile", script)
        self.assertIn('--setenv=HOME="$office_dir/profile/home"', script)
        self.assertIn('--setenv=QT_QPA_PLATFORM=xcb --setenv=GDK_BACKEND=x11', script)
        self.assertNotIn("office-isolated.sh", script)
        self.assertNotIn("installed managed rootless Docker responded", script)
        self.assertNotIn("--no-sandbox", script)
        subprocess.run(["bash", "-n"], input=script, text=True, check=True)

    def test_installed_rootless_failure_records_guest_journal(self):
        script = module.installed_script("complete", True)
        self.assertIn("Installed rootless Docker failure diagnostics", script)
        self.assertIn("journalctl --user -u localzet-rootless-docker.service", script)
        self.assertIn("kernel.apparmor_restrict_unprivileged_userns", script)
        self.assertNotIn("sysctl -w", script)
        subprocess.run(["bash", "-n"], input=script, text=True, check=True)

    def test_installed_rootless_container_and_persistence_required(self):
        script = module.installed_script("complete", True)
        for marker in ("installed unprivileged container executed offline",
                       "localzet-installed-rootless-fixture:ci", "/usr/bin/busybox",
                       "ROOTLESS_OK", "PERSISTENCE_OK"):
            self.assertIn(marker, script)
        # Verify the actual restart/persistence sequence, not a log string.
        stopped = script.index('change("stop")')
        restarted = script.index('assert change("start") == "rootless подтверждён"', stopped)
        inspected = script.index('run("image", "inspect", tag)', restarted)
        persisted = script.index(
            'run("run", "--rm", "--network", "none", tag, "/bin/busybox", "echo", "PERSISTENCE_OK")',
            inspected,
        )
        self.assertLess(stopped, restarted)
        self.assertLess(restarted, inspected)
        self.assertLess(inspected, persisted)
        self.assertNotIn('run("image", "rm", tag)', script)
        self.assertIn('mktemp -d "$HOME/.localzet-wine-ci.XXXXXXXX"', script)
        subprocess.run(["bash", "-n"], input=script, text=True, check=True)

    def test_installed_office_uses_product_launcher(self):
        script = module.installed_script("complete", False, True, True)
        self.assertIn('/usr/bin/localzet-office RENDER_FLAGS'.replace(" RENDER_FLAGS", " "), script)
        self.assertIn("test -x /usr/bin/localzet-office", script)
        self.assertIn("/usr/local/share/applications/", script)
        # ONLYOFFICE is single-instance: opening a blank window first would
        # make the later fixture invocation forward to a renderer started
        # without the candidate's per-process GPU policy.
        self.assertNotIn("launch_app localzet-office", script)
        self.assertEqual(script.count('/usr/bin/localzet-office  "$office_dir/Localzet-offline-review.docx"'), 1)
        subprocess.run(["bash", "-n"], input=script, text=True, check=True)

    def test_preloaded_telegram_requires_system_commit_and_real_sandbox(self):
        script = module.installed_script("complete", telegram=True)
        for marker in ("flatpak info --system --show-commit", "flatpak run --system org.telegram.desktop",
                       "flatpak ps --columns=application", "preloaded system Telegram app",
                       "telegram-review/refs.tsv"):
            self.assertIn(marker, script)
        self.assertNotIn("preloaded system Telegram app", module.installed_script())
        with self.assertRaises(ValueError):
            module.installed_script(telegram=True)
        subprocess.run(["bash", "-n"], input=script, text=True, check=True)

    def test_telegram_preload_installs_signed_gl_extension_base_runtime(self):
        preload = (ROOT / "scripts/install-telegram-rootfs.sh").read_text(encoding="utf-8")
        for marker in (
            'gl_refs="$(flatpak list --system --runtime --columns=ref',
            'flatpak info --system --show-location "$gl_ref"',
            'config.get("ExtensionOf", "ref"',
            'flatpak install --system --noninteractive --assumeyes --arch=x86_64 flathub "$base_ref"',
            'flatpak info --system --show-origin "$base_ref"',
            'EMPTY_BUILD_LICENSE_PLACEHOLDERS',
            'runtime/org.freedesktop.Platform/x86_64/26.08',
            '95c9b964fabab97a570f3f11660ff1590215c20a474b04bee37f15d7a394b631',
        ):
            self.assertIn(marker, preload)
        install_base = preload.index(
            'flatpak install --system --noninteractive --assumeyes --arch=x86_64 flathub "$base_ref"'
        )
        record_refs = preload.index("printf 'ref", install_base)
        self.assertLess(install_base, record_refs)
        subprocess.run(["bash", "-n"], input=preload, text=True, check=True)

    def test_network_preload_requires_offline_installer_and_route_checks(self):
        script = module.installed_script("complete", network_preload=True)
        for marker in ("PKEXEC_UID=", "cached NetBird installed offline", "preinstalled UserNet launched",
                       "network-before.json", "network-after.json", "usernet-helper.service",
                       "netbird_0.83.1_linux_amd64.deb"):
            self.assertIn(marker, script)
        self.assertNotIn("cached NetBird installed offline", module.installed_script())
        with self.assertRaises(ValueError):
            module.installed_script("standard", network_preload=True)
        subprocess.run(["bash", "-n"], input=script, text=True, check=True)

    def test_network_preload_denies_enabled_helper_and_unexpected_tunnel(self):
        script = module.installed_script("complete", network_preload=True)
        self.assertIn("Unexpected UserNet helper or NetBird tunnel", script)
        self.assertNotIn("! systemctl is-enabled --quiet usernet-helper.service", script)
        subprocess.run(["bash", "-n"], input=script, text=True, check=True)

    def test_rootless_engine_releases_only_prior_test_units(self):
        script = module.installed_script("complete", True)
        self.assertIn('unit="localzet-candidate-$app.service"', script)
        self.assertIn('systemctl --user stop "$unit"', script)
        self.assertIn('pgrep -u localzet-test -f /usr/bin/localzet-containers', script)
        self.assertIn("installed unprivileged container executed offline", script)
        self.assertIn('run("image", "inspect", tag)', script)
        self.assertIn('"PERSISTENCE_OK"', script)
        self.assertNotIn('run("image", "rm", tag)', script)
        self.assertNotIn("pkill", script)
        subprocess.run(["bash", "-n"], input=script, text=True, check=True)


    def test_ci_kvm_acl_is_refreshed_after_live_guest_without_host_side_effects(self):
        with tempfile.TemporaryDirectory() as directory:
            device = Path(directory) / "kvm"
            device.touch()
            with mock.patch.dict(module.os.environ, {"GITHUB_ACTIONS": "true"}):
                with mock.patch.object(module.os, "access", side_effect=[False, True]):
                    with mock.patch.object(module.subprocess, "run") as run:
                        self.assertTrue(module.ensure_ci_kvm_access(device))
            run.assert_called_once_with(
                ["sudo", "setfacl", "-m", f"u:{module.os.getuid()}:rw", str(device)],
                check=True,
                stdout=module.subprocess.PIPE,
                stderr=module.subprocess.PIPE,
                text=True,
                timeout=10,
            )

    def test_ci_kvm_acl_refresh_never_escalates_outside_github_actions(self):
        with tempfile.TemporaryDirectory() as directory:
            device = Path(directory) / "kvm"
            device.touch()
            with mock.patch.dict(module.os.environ, {"GITHUB_ACTIONS": "false"}):
                with mock.patch.object(module.os, "access", return_value=False):
                    with mock.patch.object(module.subprocess, "run") as run:
                        self.assertFalse(module.ensure_ci_kvm_access(device))
            run.assert_not_called()

    def test_interactive_files_capture_has_ocr_dependency(self):
        workflow = (ROOT / ".github/workflows/interactive-install-candidate.yml").read_text()
        self.assertIn("python3-pil tesseract-ocr", workflow)
        control_center = (ROOT / ".github/workflows/control-center-package.yml").read_text()
        self.assertIn("gcc-mingw-w64-x86-64 python3-pil", control_center)
        qemu = (ROOT / "scripts/qemu-interactive-install-smoke.py").read_text()
        self.assertIn('["tesseract", str(path), "stdout", "-l", "eng"]', qemu)

    def test_installed_files_capture_preserves_active_window_identity(self):
        source = (ROOT / "scripts/qemu-interactive-install-smoke.py").read_text()
        self.assertIn("LOCALZET_CANDIDATE_FILES_PNG", source)
        self.assertNotIn('self.capture("files")', source)
        self.assertIn("xdotool windowraise", source)
        self.assertIn("xdotool mousemove --sync", source)
        self.assertIn("xdotool windowfocus --sync", source)
        self.assertIn("pkill -x ptyxis", source)
        self.assertIn("localzet-candidate-files-window", source)
        self.assertIn('["tesseract", str(path), "stdout", "-l", "eng"]', source)
        self.assertIn('"localzet visual fixture"', source)
        self.assertIn('"metrics.csv"', source)
        self.assertIn('"readme.md"', source)
        self.assertIn("Installed Files drawable is not the populated Nautilus window", source)

    def test_installed_containers_has_a_distinct_live_window_capture(self):
        script = module.installed_script("complete", True)
        for marker in (
            "localzet-candidate-visual-fixture",
            "LOCALZET_CANDIDATE_CONTAINERS_CAPTURE_READY",
            "LOCALZET_CANDIDATE_CONTAINERS_GEOMETRY",
            "busctl --user call org.freedesktop.DBus",
            "GetConnectionUnixProcessID",
            "org.freedesktop.Application.Activate",
            "installed native Wayland Containers window OCR-verified",
            "installed rootless fixture is visible",
        ):
            self.assertIn(marker, script)
        self.assertNotIn("xdotool search --onlyvisible --name 'Containers'", script)
        self.assertNotIn("launch_app_x11 localzet-candidate-localzet-containers", script)
        subprocess.run(["bash", "-n"], input=script, text=True, check=True)
        source = (ROOT / "scripts/qemu-interactive-install-smoke.py").read_text()
        self.assertIn('self.capture("containers-installed")', source)
        self.assertIn("Installed Containers full-screen evidence", source)
        self.assertIn('["tesseract", str(path), "stdout", "-l", "eng"]', source)
        self.assertIn('title_path = path.with_name', source)
        self.assertIn('sidebar_path = path.with_name', source)
        self.assertIn('Image.Resampling.LANCZOS', source)
        self.assertIn('"localzet os"', source)
        self.assertIn('"compose" not in sidebar_ocr', source)
        self.assertIn('"localzet-installed-rootless-fixture:ci"', source)
        self.assertIn("containers_screen.read_bytes() == office_screen.read_bytes()", source)
        self.assertNotIn('installed.capture("containers-installed")', source)
        # Stop any earlier test instance, then require a fresh window only
        # after the rootless engine and populated fixture are ready.
        self.assertIn("localzet-network localzet-containers; do", script)
        stale_check = script.index("Unexpected stale Localzet Containers process before rootless fixture")
        rootless_test = script.index("installed rootless fixture is visible")
        app_start = script.index("launch_app localzet-containers /usr/bin/localzet-containers")
        self.assertLess(stale_check, rootless_test)
        self.assertLess(rootless_test, app_start)
        self.assertIn('if pgrep -u localzet-test -f "$pattern" >/dev/null; then return 0; fi', script[:app_start])
        self.assertIn("org.freedesktop.Application.Activate", script[app_start:])
        self.assertIn("localzet-candidate-localzet-hardware-manager.service", script)
        self.assertIn("localzet-candidate-localzet-connect.service", script)
        self.assertIn("localzet-candidate-onlyoffice-desktopeditors.service", script)
        self.assertIn("modprobe qemu_fw_cfg", source)
        self.assertLess(source.index("modprobe qemu_fw_cfg"), source.index("glass_probe="))



    def test_rootless_gtk_pointer_uses_the_mapped_fixture_cell_without_search_debounce(self):
        gtk = (ROOT / "scripts/ci/containers-rootless-gtk.py").read_text()
        for marker in (
            'fixture_name = os.environ.get("LOCALZET_ROOTLESS_CI_CONTAINER", "localzet-rootless-ci")',
            "isinstance(widget, Gtk.Label)",
            "label == fixture_name",
            "app.table.queue_allocate()",
            "GTK fixture-cell pointer click=",
            "xdotool",
            'assert app.search.get_text() == ""',
            "app.store.get_n_items() == 1",
        ):
            self.assertIn(marker, gtk)
        phase_one = gtk.split("elif phase == 1:", 1)[1].split("elif phase == 2:", 1)[0]
        self.assertNotIn('app.search.set_text("localzet-rootless-ci")', phase_one)

    def test_candidate_image_build_is_serialized_on_integration_branch(self):
        workflow = (ROOT / ".github/workflows/aurora-complete-rc.yml").read_text()
        self.assertEqual(workflow.count("github.head_ref == 'fix/aurora-complete-visual-evidence'"), 2)
        self.assertIn("github.base_ref == 'integration/aurora-professional-candidate'", workflow)
        self.assertIn("github.head_ref == 'design/aurora-glass-installed-acceptance'", workflow)
        self.assertEqual(workflow.count("github.head_ref == 'fix/telegram-gl-extension-base-runtime'"), 2)
        self.assertEqual(workflow.count("github.head_ref == 'fix/lock-screen-gdm-profile-wallpaper'"), 2)
        installed_image = workflow.split("  installed-image:", 1)[1].split("    runs-on:", 1)[0]
        self.assertIn("github.ref == 'refs/heads/integration/aurora-professional-candidate'", installed_image)
        self.assertIn("github.event_name == 'workflow_dispatch'", installed_image)
        self.assertNotIn("github.head_ref", installed_image)
        self.assertIn("workflow_dispatch:", workflow.split("  push:", 1)[0])
    def test_installed_glass_runs_before_app_windows_and_lock_remains_after_wine(self):
        script = module.installed_script("complete", True, True, True, True)
        glass = script.index("LOCALZET_GLASS_DIAG_STEP wallpaper-preflight")
        first_app = script.index("launch_app ptyxis")
        panel_restored = script.index("LOCALZET_CANDIDATE_PANEL_RESTORED")
        wine_ready = script.index("LOCALZET_CANDIDATE_WINE_READY")
        lock = script.index('loginctl lock-session "$session"')
        self.assertLess(glass, first_app)
        self.assertLess(panel_restored, first_app)
        self.assertLess(first_app, wine_ready)
        self.assertLess(wine_ready, lock)
        self.assertNotIn("candidate_app_regex", script)
        self.assertNotIn("xdotool key --clearmodifiers alt+F4", script)
        subprocess.run(["bash", "-n"], input=script, text=True, check=True)



    def test_installed_glass_transition_polls_tolerate_missing_events(self):
        script = module.installed_script("complete", True, True, True, True)
        expected = (
            "dock_state=\"$(grep -E 'Localzet Dock: (material=compositor|opaque fallback)' <<< \"$journal_after_probe\" | tail -n 1 || true)\"",
            "panel_state=\"$(grep -E 'Localzet Glass: panel (background effect active|opaque fallback)' <<< \"$journal_after_probe\" | tail -n 1 || true)\"",
            "dock_opaque_state=\"$(grep -F 'Localzet Dock: opaque fallback reason=visible-windows:' <<< \"$journal\" | tail -n 1 || true)\"",
            "panel_opaque_state=\"$(grep -F 'Localzet Glass: panel opaque fallback reason=visible-windows:' <<< \"$journal\" | tail -n 1 || true)\"",
            "dock_restored_state=\"$(grep -F 'Localzet Dock: material=compositor' <<< \"$journal\" | tail -n 1 || true)\"",
            "panel_restored_state=\"$(grep -F 'Localzet Glass: panel background effect restored' <<< \"$journal\" | tail -n 1 || true)\"",
        )
        for assignment in expected:
            with self.subTest(assignment=assignment):
                self.assertIn(assignment, script)
        # Missing transition events must still fail after the bounded retry,
        # not immediately on grep's expected no-match exit status.
        self.assertIn('if [[ -z "$dock_opaque_state" || -z "$panel_opaque_state" ]]; then', script)
        self.assertIn('if [[ -z "$dock_restored_state" || -z "$panel_restored_state" ]]; then', script)
        self.assertIn('if ! grep -Fq "Localzet Glass: opaque fallback launcher reason=high-contrast"', script)
        subprocess.run(["bash", "-n"], input=script, text=True, check=True)

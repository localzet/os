"""Package and trust-boundary checks for EXE/MSI double-click handling."""
from pathlib import Path
import importlib.util
from importlib.machinery import SourceFileLoader
from contextlib import redirect_stdout
from io import StringIO
import json
import os
import stat
import subprocess
import shutil
import tempfile
import unittest
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[1]
HELPER_PATH = ROOT / "packaging/windows-runtime/install-wine-runtime"
HELPER_SPEC = importlib.util.spec_from_loader(
    "wine_install_helper", SourceFileLoader("wine_install_helper", str(HELPER_PATH)),
)
HELPER = importlib.util.module_from_spec(HELPER_SPEC)
HELPER_SPEC.loader.exec_module(HELPER)


class FakeUbuntuApt:
    def __init__(self, outputs):
        self.outputs = iter(outputs)
        self.commands = []

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return None

    def run(self, arguments, **_kwargs):
        self.commands.append(arguments)
        output = next(self.outputs)
        if isinstance(output, Exception):
            raise output
        return output


class WindowsRuntimeIntegrationTests(unittest.TestCase):
    def test_desktop_entry_registers_local_exe_and_msi_handler(self):
        desktop = (ROOT / "packaging/com.localzet.WindowsRuntime.desktop").read_text()
        self.assertIn("Exec=localzet-windows %f", desktop)
        self.assertIn("application/x-localzet-windows-executable", desktop)
        self.assertIn("application/x-msi", desktop)
        self.assertNotIn("application/x-msdownload", desktop)
        self.assertNotIn("application/vnd.microsoft.portable-executable", desktop)

    def test_fresh_install_defaults_only_runnable_windows_file_types(self):
        defaults = (ROOT / "packaging/mimeapps.list").read_text().splitlines()
        self.assertIn(
            "application/x-localzet-windows-executable=com.localzet.WindowsRuntime.desktop;",
            defaults,
        )
        self.assertIn(
            "application/x-msi=com.localzet.WindowsRuntime.desktop;",
            defaults,
        )
        self.assertNotIn("application/x-msdownload=com.localzet.WindowsRuntime.desktop;", defaults)
        self.assertNotIn("application/x-dosexec=com.localzet.WindowsRuntime.desktop;", defaults)
        self.assertNotIn(
            "application/vnd.microsoft.portable-executable=com.localzet.WindowsRuntime.desktop;",
            defaults,
        )
        documentation = (ROOT / "docs/WINDOWS-RUNTIME.md").read_text()
        self.assertIn("system vendor", documentation)
        self.assertIn("user's existing MIME preference takes priority", documentation)
        self.assertNotIn("no automatic execution or default MIME association changes occur", documentation)

        builder = (ROOT / "scripts/build-desktop-deb.sh").read_text()
        self.assertIn('"$pkg/etc/xdg/mimeapps.list"', builder)
        self.assertIn('"$pkg/usr/share/mime/packages/localzet-windows-runtime.xml"', builder)
        self.assertIn("desktop-file-utils", builder)
        self.assertIn("shared-mime-info", builder)
        self.assertIn("update-mime-database /usr/share/mime", builder)
        self.assertIn("update-desktop-database -q /usr/share/applications", builder)

    def test_isolated_mime_database_matches_only_exe_and_msi(self):
        update_mime = shutil.which("update-mime-database")
        gio = shutil.which("gio")
        if not update_mime or not gio:
            self.skipTest("shared-mime-info and gio are required for MIME resolution")

        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            mime_root = root / "share/mime"
            (mime_root / "packages").mkdir(parents=True)
            data_home = root / "home"
            data_home.mkdir()
            (mime_root / "packages/localzet-windows-runtime.xml").write_bytes(
                (ROOT / "packaging/localzet-windows-runtime.xml").read_bytes()
            )
            subprocess.run([update_mime, str(mime_root)], check=True, capture_output=True)

            environment = os.environ.copy()
            environment["XDG_DATA_HOME"] = str(data_home)
            environment["XDG_DATA_DIRS"] = f"{root / 'share'}:/usr/share"
            actual = {}
            for suffix in ("exe", "dll", "sys", "efi", "msi"):
                sample = root / f"sample.{suffix}"
                sample.write_bytes(b"Localzet MIME resolution fixture\n")
                result = subprocess.run(
                    [gio, "info", "-a", "standard::content-type", str(sample)],
                    check=True,
                    capture_output=True,
                    text=True,
                    env=environment,
                )
                actual[suffix] = next(
                    line.partition(": ")[2]
                    for line in result.stdout.splitlines()
                    if "standard::content-type:" in line
                )

        self.assertEqual(actual["exe"], "application/x-localzet-windows-executable")
        self.assertEqual(actual["dll"], "application/x-msdownload")
        self.assertEqual(actual["sys"], "application/vnd.microsoft.portable-executable")
        self.assertEqual(actual["efi"], "application/vnd.microsoft.portable-executable")
        self.assertEqual(actual["msi"], "application/x-msi")

    def test_wine_installer_uses_a_fixed_authenticated_ubuntu_transaction(self):
        helper = HELPER_PATH.read_text()
        policy = (ROOT / "packaging/windows-runtime/org.localzet.install-wine-runtime.policy").read_text()
        self.assertIn('argv == ["preview"]', helper)
        self.assertIn('argv[0] == "install"', helper)
        self.assertIn("Acquire::AllowInsecureRepositories=false", helper)
        self.assertIn("APT::Get::AllowUnauthenticated=false", helper)
        self.assertIn("Dir::Etc::sourceparts=-", helper)
        self.assertIn("Dir::Etc::main=/dev/null", helper)
        self.assertIn('"--no-remove"', helper)
        self.assertIn('"--no-upgrade"', helper)
        self.assertIn('"--no-install-recommends"', helper)
        self.assertIn('"--no-auto-remove"', helper)
        self.assertIn("LOG_DIRECTORY", helper)
        self.assertIn('"PKEXEC_UID"', helper)
        self.assertIn('"boot=casper"', helper)
        self.assertIn('PLAN_PATTERN = re.compile(r"[a-f0-9]{64}")', helper)
        self.assertIn("_append_log(transaction)", helper)
        self.assertIn("<allow_active>auth_admin</allow_active>", policy)
        self.assertIn("/usr/lib/localzet/install-wine-runtime", policy)

    def test_isolated_ubuntu_sources_are_bound_to_the_archive_keyring(self):
        source = HELPER._ubuntu_sources("resolute")
        self.assertEqual(source.count("deb ["), 3)
        self.assertIn("https://archive.ubuntu.com/ubuntu resolute", source)
        self.assertIn("https://security.ubuntu.com/ubuntu resolute-security", source)
        self.assertIn("signed-by=/usr/share/keyrings/ubuntu-archive-keyring.gpg", source)
        self.assertNotIn("ppa.launchpad.net", source)
        with self.assertRaises(HELPER.InstallError):
            HELPER._ubuntu_sources("resolute", "arm64")

    def test_package_plan_pins_exact_ubuntu_versions(self):
        plan = HELPER._plan(
            "Inst fonts-wine (10.0~repack-12ubuntu1 Ubuntu:26.04/resolute [all])\n"
            "Conf fonts-wine (10.0~repack-12ubuntu1 Ubuntu:26.04/resolute [all])\n"
        )
        self.assertEqual(plan["status"], "ready")
        self.assertEqual(plan["packages"][0]["specification"], "fonts-wine=10.0~repack-12ubuntu1")
        self.assertEqual(plan["packages"][0]["origin"], "Ubuntu:26.04/resolute")
        self.assertEqual(plan["packages"][0]["action"], "install")
        self.assertEqual(len(plan["plan_hash"]), 64)

    def test_package_plan_includes_interrupted_package_configuration(self):
        plan = HELPER._plan(
            "Conf wine64 (10.0~repack-12ubuntu1 Ubuntu:26.04/resolute [amd64])\n"
        )
        self.assertEqual(plan["status"], "recovery_required")
        self.assertEqual(plan["packages"][0]["action"], "configure")
        self.assertEqual(plan["packages"][0]["specification"], "wine64=10.0~repack-12ubuntu1")

    def test_package_plan_rejects_non_ubuntu_sources_and_removals(self):
        with self.assertRaisesRegex(HELPER.InstallError, "unsupported package plan"):
            HELPER._plan("Inst wine (10.0-1 LP-PPA-example [amd64])\n")
        with self.assertRaisesRegex(HELPER.InstallError, "remove an existing package"):
            HELPER._plan("Remv desktop-shell [1.0]\n")

    def test_changed_plan_is_shown_again_without_installing(self):
        simulation = "Inst fonts-wine (10.0~repack-12ubuntu1 Ubuntu:26.04/resolute [all])\n"
        output = StringIO()
        apt = FakeUbuntuApt(["", simulation])
        with patch.object(HELPER, "UbuntuApt", return_value=apt), \
                patch.object(HELPER, "_append_log") as append_log, \
                redirect_stdout(output):
            result = HELPER._install("0" * 64, 1000)
        self.assertEqual(result, 3)
        self.assertEqual(json.loads(output.getvalue())["status"], "plan_changed")
        self.assertEqual(len(apt.commands), 2)
        append_log.assert_not_called()

    def test_confirmed_plan_installs_exact_reviewed_package_versions(self):
        simulation = "Inst fonts-wine (10.0~repack-12ubuntu1 Ubuntu:26.04/resolute [all])\n"
        plan = HELPER._plan(simulation)
        output = StringIO()
        apt = FakeUbuntuApt(["", simulation, "installed"])
        with patch.object(HELPER, "UbuntuApt", return_value=apt), \
                patch.object(HELPER, "_append_log") as append_log, \
                redirect_stdout(output):
            result = HELPER._install(plan["plan_hash"], 1000)
        self.assertEqual(result, 0)
        self.assertEqual(json.loads(output.getvalue())["status"], "complete")
        self.assertEqual(len(apt.commands), 3)
        self.assertEqual(apt.commands[2][-1], "fonts-wine=10.0~repack-12ubuntu1")
        self.assertEqual(append_log.call_count, 2)

    def test_failed_install_rolls_back_only_packages_added_by_its_plan(self):
        simulation = "Inst fonts-wine (10.0~repack-12ubuntu1 Ubuntu:26.04/resolute [all])\n"
        plan = HELPER._plan(simulation)
        apt = FakeUbuntuApt([
            "",
            simulation,
            HELPER.InstallError("APT could not complete the requested operation."),
            "Remv fonts-wine [10.0~repack-12ubuntu1]\n",
            "removed",
        ])
        output = StringIO()
        with patch.object(HELPER, "UbuntuApt", return_value=apt), \
                patch.object(HELPER, "_append_log") as append_log, \
                redirect_stdout(output):
            result = HELPER._install(plan["plan_hash"], 1000)
        self.assertEqual(result, 1)
        self.assertEqual(json.loads(output.getvalue())["status"], "rolled_back")
        self.assertEqual(apt.commands[3][-2:], ["--", "fonts-wine"])
        self.assertEqual(apt.commands[4][-2:], ["--", "fonts-wine"])
        self.assertEqual(append_log.call_count, 3)

    def test_log_write_failure_does_not_skip_rollback_after_apt_failure(self):
        simulation = "Inst fonts-wine (10.0~repack-12ubuntu1 Ubuntu:26.04/resolute [all])\n"
        plan = HELPER._plan(simulation)
        apt = FakeUbuntuApt([
            "",
            simulation,
            HELPER.InstallError("APT could not complete the requested operation."),
            "Remv fonts-wine [10.0~repack-12ubuntu1]\n",
            "removed",
        ])
        output = StringIO()
        with patch.object(HELPER, "UbuntuApt", return_value=apt), \
                patch.object(HELPER, "_append_log", side_effect=[None, OSError("disk full"), None]), \
                redirect_stdout(output):
            result = HELPER._install(plan["plan_hash"], 1000)
        payload = json.loads(output.getvalue())
        self.assertEqual(result, 1)
        self.assertEqual(payload["status"], "rolled_back")
        self.assertTrue(payload["transaction_log_recorded"])
        self.assertEqual(apt.commands[4][-2:], ["--", "fonts-wine"])

    def test_blocked_rollback_surfaces_recovery_even_if_final_log_write_fails(self):
        simulation = "Inst fonts-wine (10.0~repack-12ubuntu1 Ubuntu:26.04/resolute [all])\n"
        plan = HELPER._plan(simulation)
        apt = FakeUbuntuApt([
            "",
            simulation,
            HELPER.InstallError("APT could not complete the requested operation."),
            "Remv fonts-wine [10.0~repack-12ubuntu1]\nRemv desktop-shell [1.0]\n",
        ])
        output = StringIO()
        with patch.object(HELPER, "UbuntuApt", return_value=apt), \
                patch.object(HELPER, "_append_log", side_effect=[None, OSError("disk full"), OSError("disk full")]), \
                redirect_stdout(output):
            result = HELPER._install(plan["plan_hash"], 1000)
        payload = json.loads(output.getvalue())
        self.assertEqual(result, 1)
        self.assertEqual(payload["status"], "recovery_required")
        self.assertFalse(payload["transaction_log_recorded"])
        log_path = Path(payload["transaction_log"])
        self.assertEqual(log_path.parent, HELPER.LOG_DIRECTORY)
        self.assertTrue(log_path.name.endswith(".jsonl"))
        self.assertEqual(len(apt.commands), 4)

    def test_initial_log_failure_aborts_before_package_install(self):
        simulation = "Inst fonts-wine (10.0~repack-12ubuntu1 Ubuntu:26.04/resolute [all])\n"
        plan = HELPER._plan(simulation)
        apt = FakeUbuntuApt(["", simulation])
        with patch.object(HELPER, "UbuntuApt", return_value=apt), \
                patch.object(HELPER, "_append_log", side_effect=OSError("disk full")):
            with self.assertRaises(OSError):
                HELPER._install(plan["plan_hash"], 1000)
        self.assertEqual(len(apt.commands), 2)

    def test_failed_rollback_stops_if_apt_would_remove_an_unreviewed_package(self):
        plan = HELPER._plan(
            "Inst fonts-wine (10.0~repack-12ubuntu1 Ubuntu:26.04/resolute [all])\n"
        )
        apt = FakeUbuntuApt([
            "Remv fonts-wine [10.0~repack-12ubuntu1]\n"
            "Remv desktop-shell [1.0]\n"
        ])
        with self.assertRaisesRegex(HELPER.InstallError, "outside this transaction"):
            HELPER._rollback_new_packages(apt, plan)
        self.assertEqual(len(apt.commands), 1)

    def test_wine_plan_refuses_to_change_an_existing_package_configuration(self):
        output = StringIO()
        apt = FakeUbuntuApt([
            "",
            "Conf wine64 (10.0~repack-12ubuntu1 Ubuntu:26.04/resolute [amd64])\n",
        ])
        with patch.object(HELPER, "UbuntuApt", return_value=apt), \
                patch.object(HELPER, "_append_log") as append_log, \
                redirect_stdout(output):
            result = HELPER._install("0" * 64, 1000)
        self.assertEqual(result, 4)
        self.assertEqual(json.loads(output.getvalue())["status"], "recovery_required")
        self.assertEqual(len(apt.commands), 2)
        append_log.assert_not_called()

    def test_transaction_log_is_root_only_and_records_no_package_output(self):
        with tempfile.TemporaryDirectory() as directory:
            previous = HELPER.LOG_DIRECTORY
            HELPER.LOG_DIRECTORY = Path(directory) / "transactions"
            try:
                HELPER._append_log(
                    {"id": "test-transaction", "status": "started", "uid": 1000},
                    owner_uid=os.geteuid(),
                )
                log = HELPER.LOG_DIRECTORY / "test-transaction.jsonl"
                self.assertEqual(stat.S_IMODE(log.stat().st_mode), 0o600)
                self.assertEqual(json.loads(log.read_text())["status"], "started")
            finally:
                HELPER.LOG_DIRECTORY = previous

    def test_desktop_deb_installs_runtime_helper_and_policy(self):
        builder = (ROOT / "scripts/build-desktop-deb.sh").read_text()
        self.assertIn('"$repo/packaging/windows-runtime/install-wine-runtime"', builder)
        self.assertIn('"$repo/packaging/windows-runtime/org.localzet.install-wine-runtime.policy"', builder)

    def test_desktop_deb_normalizes_permissions_from_source_filesystem(self):
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "source"
            output = Path(directory) / "out"
            extracted = Path(directory) / "extracted"
            ignored = {".git", ".les", "dist", "__pycache__"}

            def ignore(_path, names):
                return ignored.intersection(names)

            shutil.copytree(ROOT, source, ignore=ignore, symlinks=True)
            for path in (source, *source.rglob("*")):
                if not path.is_symlink():
                    path.chmod(0o777)
            subprocess.run(
                ["bash", str(source / "scripts/build-desktop-deb.sh"), str(output)],
                check=True,
                capture_output=True,
                text=True,
            )
            package = next(output.glob("*.deb"))
            subprocess.run(
                ["dpkg-deb", "-x", str(package), str(extracted)],
                check=True,
                capture_output=True,
                text=True,
            )

            writable = [
                str(path.relative_to(extracted))
                for path in extracted.rglob("*")
                if not path.is_symlink() and path.stat().st_mode & 0o022
            ]
            self.assertEqual(writable, [])
            for relative in (
                "usr/share/icons/Localzet/index.theme",
                "usr/share/icons/Localzet-Purple/index.theme",
                "usr/share/icons/Localzet-Black/index.theme",
                "usr/share/icons/Localzet-Purple/scalable/apps/localzet-symbol.svg",
                "usr/share/icons/Localzet-Black/scalable/apps/localzet-symbol.svg",
                "usr/share/gnome-shell/extensions/localzet-shell@localzet.com/extension.js",
                "opt/localzet-os/src/localzet/settings/appearance.py",
            ):
                with self.subTest(path=relative):
                    self.assertEqual(
                        stat.S_IMODE((extracted / relative).stat().st_mode),
                        0o644,
                    )
            for relative in (
                "usr/bin/localzet-settings",
                "usr/bin/localzet-windows",
                "usr/bin/localzet-connect",
                "usr/bin/localzet-game-run",
                "usr/lib/localzet/install-wine-runtime",
                "usr/lib/localzet/install-nectarlink",
            ):
                with self.subTest(path=relative):
                    self.assertEqual(
                        stat.S_IMODE((extracted / relative).stat().st_mode),
                        0o755,
                    )

    def test_gui_requires_explicit_trust_and_separate_run_action(self):
        app = (ROOT / "src/localzet/windows_app.py").read_text()
        self.assertIn("self.trusted.set_active(False)", app)
        self.assertIn("if not self.trusted.get_active():", app)
        self.assertIn('Gtk.Button(label="Запустить")', app)
        self.assertIn('PKEXEC = Path("/usr/bin/pkexec")', app)
        self.assertIn('self._run_wine_helper(["preview"])', app)
        self.assertIn('self._run_wine_helper(["install", self._wine_plan_hash])', app)
        self.assertIn("Проверьте источник и список пакетов", app)
        self.assertIn('payload.get("transaction_log_recorded")', app)

    def test_gui_validates_selected_windows_file_before_offering_wine_install(self):
        app = (ROOT / "src/localzet/windows_app.py").read_text()
        validation = app.index("plan = self.plan()")
        wine_check = app.index("if not windows_runtime.WINE.is_file()")
        self.assertLess(validation, wine_check)

    def test_double_click_previews_wine_and_requires_one_run_confirmation(self):
        app = (ROOT / "src/localzet/windows_app.py").read_text()
        self.assertIn("self.set_file(initial, auto_launch=True)", app)
        self.assertIn("if self._auto_launch and self._file_valid", app)
        self.assertIn("self.install_wine_package()", app)
        self.assertIn('Adw.MessageDialog.new(', app)
        self.assertIn('"Запустить Windows-приложение?"', app)
        self.assertIn('self.trusted.set_active(True)', app)
        self.assertIn("self._auto_launch = False", app)

    def test_windows_runtime_ci_covers_installer_gui_and_integration_contracts(self):
        workflow = (ROOT / ".github/workflows/windows-runtime.yml").read_text()
        for path in (
            "src/localzet/windows_app.py",
            "packaging/windows-runtime/**",
            "tests/test_windows_runtime_integration.py",
        ):
            with self.subTest(path=path):
                self.assertIn(path, workflow)


if __name__ == "__main__":
    unittest.main()

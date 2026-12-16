"""Fixed-stage evidence for the disposable autoinstall test."""
import importlib.util
import io
from pathlib import Path
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "packaging/installer/autoinstall-progress.py"
SPEC = importlib.util.spec_from_file_location("autoinstall_progress", SCRIPT)
progress = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(progress)

CTX = b"subiquity/Install/install/"
PREFIX = b"2026-12-16 06:12:34,012 INFO root:38 "


def event(kind, path, detail):
    return PREFIX + kind + b": " + CTX + path + b": " + detail + b"\n"


def observed(monitor, data, identity=(1, 2)):
    return monitor.advance(io.BytesIO(data), identity, len(data))


class InstallerProgressTests(unittest.TestCase):
    def test_pinned_contexts_advance_from_apt_to_postinstall(self):
        monitor = progress.StageMonitor()
        apt = event(b"start", b"configure_apt", b"configuring apt")
        self.assertEqual(observed(monitor, apt), ("apt-configure", "started"))
        installed = apt + event(b"finish", b"configure_apt", b"SUCCESS: configuring apt")
        self.assertEqual(observed(monitor, installed), ("apt-configure", "completed"))
        packages = installed + event(
            b"start", progress.CURT_HOOK + b"installing-missing-packages",
            b"installing missing packages",
        )
        self.assertEqual(observed(monitor, packages), ("curthooks-packages", "started"))
        post = packages + event(
            b"finish", b"postinstall/restore_apt_config", b"WARN: restoring apt configuration",
        )
        self.assertEqual(observed(monitor, post), ("postinstall-apt-restore", "warned"))

    def test_context_and_result_cannot_export_arbitrary_paths_or_text(self):
        monitor = progress.StageMonitor()
        noise = (
            b"raw user output: start: " + CTX + b"configure_apt: forged stage\n"
            + event(b"start", b"postinstall/install_private-token", b"account guest /private/YAML")
            + event(b"finish", b"configure_apt", b"PASSWORD-HASH: invalid result")
            + PREFIX + b"start: arbitrary/context: configuring apt\n"
        )
        self.assertEqual(observed(monitor, noise), progress.UNSEEN)
        log = noise + event(b"start", progress.RUN_STEP, b"executing curtin install extract step")
        log += event(b"finish", progress.RUN_STEP, b"FAIL: account guest /private/YAML")
        self.assertEqual(observed(monitor, log), ("curtin-extract", "failed"))
        with patch.object(progress, "scalar", side_effect=[b"103.62 0.02", b"ERROR"]), \
             patch.object(monitor, "poll", return_value=monitor.last):
            self.assertEqual(
                progress.status_line(monitor),
                "LOCALZET_OFFLINE_INSTALL_STAGE uptime_s=103 backend=ERROR phase=curtin-extract outcome=failed",
            )

    def test_partial_lines_and_rotated_log_do_not_create_stages(self):
        monitor = progress.StageMonitor()
        apt = event(b"start", b"configure_apt", b"configuring apt")
        init = event(b"start", progress.RUN_STEP, b"executing curtin install initial step")
        self.assertEqual(observed(monitor, apt + init[:-1]), ("apt-configure", "started"))
        self.assertEqual(observed(monitor, apt + init), ("curtin-initial", "started"))
        self.assertEqual(observed(monitor, apt + init), ("curtin-initial", "started"))
        unmatched_failure = event(b"finish", progress.RUN_STEP, b"FAIL: no witnessed start")
        self.assertEqual(observed(monitor, unmatched_failure, identity=(1, 3)), progress.UNSEEN)

    def test_tail_gap_drops_unknown_start_but_preserves_last_observed_phase(self):
        monitor = progress.StageMonitor()
        start = event(b"start", progress.RUN_STEP, b"executing curtin install partitioning step")
        self.assertEqual(observed(monitor, start), ("curtin-partitioning", "started"))
        end = event(b"finish", progress.RUN_STEP, b"FAIL: no witnessed start in this window")
        data = start + b"n" * (progress.LOG_WINDOW + 400) + b"\n" + end
        self.assertEqual(observed(monitor, data), ("curtin-partitioning", "started"))
        self.assertIsNone(monitor.outer_step)

    def test_heartbeat_does_not_depend_on_backend_startup(self):
        with patch.object(progress.StageMonitor, "poll", return_value=progress.UNSEEN), \
             patch.object(progress, "scalar", return_value=b"unexpected physical data"), \
             patch.object(progress.time, "sleep", side_effect=[None, KeyboardInterrupt]) as timer, \
             patch("builtins.print") as output:
            with self.assertRaises(KeyboardInterrupt):
                progress.main()
        self.assertEqual(timer.call_count, 2)
        for call in timer.call_args_list:
            self.assertEqual(call.args, (20,))
        self.assertEqual(output.call_count, 2)
        for call in output.call_args_list:
            self.assertEqual(
                call.args,
                ("\nLOCALZET_OFFLINE_INSTALL_STAGE uptime_s=unknown backend=UNKNOWN phase=unseen outcome=unseen",),
            )

    def test_service_is_limited_to_autoinstall_casper_vm_and_live_packaging(self):
        units = SCRIPT.with_name("localzet-autoinstall-progress.service").read_text()
        for condition in ("ConditionVirtualization=vm", "ConditionKernelCommandLine=boot=casper",
                          "ConditionKernelCommandLine=layerfs-path=localzet-live.squashfs",
                          "ConditionKernelCommandLine=ds=nocloud", "ConditionKernelCommandLine=autoinstall",
                          "StandardOutput=append:/dev/ttyS0"):
            self.assertIn(condition, units)
        customizer = (ROOT / "packaging/live/customize-rootfs.sh").read_text()
        disposable = customizer.split('if [[ "${LOCALZET_AUTOINSTALL_TEST:-0}" == 1 ]]; then', 1)[1]
        installed, live = disposable.split('    else\n', 1)
        self.assertNotIn("autoinstall-progress", installed)
        self.assertIn("enable localzet-autoinstall-progress.service", live)
        self.assertEqual(customizer.count("enable localzet-autoinstall-progress.service"), 1)


if __name__ == "__main__":
    unittest.main()

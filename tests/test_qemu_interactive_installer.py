"""Regression tests for the CI-only interactive discovery boundary."""
import importlib.util
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch, Mock

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS))
spec = importlib.util.spec_from_file_location("interactive", SCRIPTS / "qemu-interactive-installer.py")
interactive = importlib.util.module_from_spec(spec)
spec.loader.exec_module(interactive)


class InteractiveDiscoveryTests(unittest.TestCase):
    def test_does_not_confuse_firmware_or_terminal_with_installer(self):
        for text in ("GNU GRUB install Ubuntu", "tty1 login: erase disk",
                     "Run a command install Ubuntu", "", "display output is not active"):
            self.assertIsNone(interactive.classify_screen(text))

    def test_storage_and_confirmation_take_priority_over_navigation(self):
        self.assertEqual(interactive.classify_screen("Disk setup Next"), "storage")
        self.assertEqual(interactive.classify_screen("Ready to install Erase disk"), "confirmation")
        self.assertEqual(interactive.classify_screen("Разметка диска Далее"), "storage")
        self.assertEqual(interactive.classify_screen("Настройка диска Далее"), "storage")
        self.assertEqual(
            interactive.classify_screen("Файловая система и шифрование Без шифрования"),
            "filesystem-encryption",
        )
        self.assertEqual(
            interactive.classify_screen("Доступно обновление для программы установки Пропустить"),
            "installer-update",
        )
        self.assertEqual(interactive.classify_screen("Тип установки Интерактивная установка"), "installation-mode")
        self.assertEqual(
            interactive.classify_screen("Приложения Какие приложения хотели бы установить для начала?"),
            "applications",
        )
        self.assertEqual(interactive.classify_screen("Choose where to install Ubuntu Erase disk and install Ubuntu"), "guided-storage")
        self.assertEqual(interactive.classify_screen("Просмотрите свой выбор Стереть диск"), "confirmation")
        self.assertIsNone(interactive.classify_screen("Applications"))
        self.assertIsNone(interactive.classify_screen("Добро пожаловать! Русский English"))
        self.assertNotIn("install", interactive.ACCESSIBLE_ACTION_BUTTONS["next"])
        self.assertIn("try-install", interactive.ACCESSIBLE_ACTION_PAGES["next"])
        self.assertIn("installation-mode", interactive.ACCESSIBLE_ACTION_PAGES["next"])
        self.assertIn("storage", interactive.ACCESSIBLE_ACTION_PAGES["next"])
        self.assertIn("filesystem-encryption", interactive.ACCESSIBLE_ACTION_PAGES["next"])
        self.assertNotIn("erase-mode", interactive.ACCESSIBLE_ACTION_BUTTONS)
        self.assertNotIn("try-install", interactive.ACCESSIBLE_ACTION_BUTTONS)
        self.assertNotIn("interactive-install", interactive.ACCESSIBLE_ACTION_BUTTONS)
        self.assertEqual(interactive.classify_screen("Добро пожаловать в Ubuntu Подготовка Ubuntu..."), "loading")
        self.assertIsNone(interactive.classify_screen("Welcome to Ubuntu"))

    def test_no_destructive_navigation_actions(self):
        for value in ("install", "erase disk", "confirm", "установить", "стереть диск"):
            self.assertNotIn(value, interactive.NEXT)
        self.assertIn("skip", interactive.NEXT)
        self.assertIn("пропустить", interactive.NEXT)

    def test_installer_actions_require_structured_guest_confirmation(self):
        class Control:
            selections = {"storage": "alongside", "filesystem-encryption": "encrypted"}

            def call(self, operation, arguments):
                self.request = (operation, arguments)
                markers = {"language": "choose your language",
                           "storage": "настройка диска",
                           "filesystem-encryption": "файловая система и шифрование"}
                if operation == "installer_inspect":
                    page = arguments["page"]
                    return {"page": page, "page_marker": markers[page],
                            "window": "Ubuntu Desktop Bootstrap",
                            "selected_option": self.selections[page]}
                if operation == "installer_select":
                    page = arguments["page"]
                    self.selections[page] = arguments["option"]
                    return {"page": page, "page_marker": markers[page],
                            "window": "Ubuntu Desktop Bootstrap",
                            "selected_option": self.selections[page]}
                return {"action": arguments["action"], "page": arguments["page"],
                        "page_marker": markers[arguments["page"]],
                        "window": "Ubuntu Desktop Bootstrap", "button": "Next",
                        "selected_option": self.selections.get(arguments["page"])}

        control = Control()
        result = interactive.activate_installer_action(control, "next", "language")
        self.assertEqual(control.request, ("installer_action", {"action": "next", "page": "language"}))
        self.assertEqual(result["button"], "Next")
        result = interactive.inspect_storage_mode(control)
        self.assertEqual(control.request, ("installer_inspect", {"page": "storage"}))
        self.assertEqual(result["selected_option"], "alongside")
        with self.assertRaisesRegex(RuntimeError, "erase mode is selected"):
            interactive.activate_installer_action(control, "next", "storage")
        with self.assertRaisesRegex(RuntimeError, "filesystem encryption is disabled"):
            interactive.activate_installer_action(control, "next", "filesystem-encryption")
        result = interactive.select_installer_option(control, "storage", "erase")
        self.assertEqual(result["selected_option"], "erase")
        result = interactive.activate_installer_action(control, "next", "storage")
        self.assertEqual(result["selected_option"], "erase")
        result = interactive.select_installer_option(control, "filesystem-encryption", "none")
        self.assertEqual(result["selected_option"], "none")
        result = interactive.activate_installer_action(control, "next", "filesystem-encryption")
        self.assertEqual(result["selected_option"], "none")
        with self.assertRaises(ValueError):
            interactive.select_installer_option(control, "storage", "manual")
        for action in ("confirm", "select-target", "install"):
            with self.subTest(action=action):
                with self.assertRaises(ValueError):
                    interactive.activate_installer_action(control, action, "language")
        for action, page in (("next", "confirmation"), ("next", "guided-storage"),
                             ("erase-mode", "language"), ("try-install", "try-install"),
                             ("interactive-install", "installation-mode")):
            with self.subTest(action=action, page=page):
                with self.assertRaises(ValueError):
                    interactive.activate_installer_action(control, action, page)

    def test_installer_action_refuses_wrong_window_or_result(self):
        class Control:
            result = {"action": "next", "page": "language",
                      "page_marker": "choose your language",
                      "window": "Ubuntu Desktop Bootstrap", "button": "Next"}

            def call(self, _operation, _arguments):
                return self.result

        control = Control()
        for field, value in (("window", "Files"), ("page", "storage"),
                             ("button", "Erase disk and install Ubuntu"),
                             ("page_marker", "")):
            with self.subTest(field=field):
                original = control.result.copy()
                control.result[field] = value
                with self.assertRaisesRegex(RuntimeError, "did not confirm"):
                    interactive.activate_installer_action(control, "next", "language")
                control.result = original

    def test_installer_navigation_requires_a_new_real_frame(self):
        self.assertEqual(
            interactive.require_screen_transition(
                "language", {"active_frame": True, "screen": "keyboard"}
            )["screen"],
            "keyboard",
        )
        self.assertEqual(
            interactive.require_screen_transition(
                "language", {"active_frame": True, "screen": "loading"}
            )["screen"],
            "loading",
        )
        for frame in ({"active_frame": False, "screen": "keyboard"},
                      {"active_frame": True, "screen": "language"},
                      {"active_frame": True, "screen": None}):
            with self.subTest(frame=frame):
                with self.assertRaises(RuntimeError):
                    interactive.require_screen_transition("language", frame)

    def test_interactive_storage_boundary_requires_visible_target_and_control_identity(self):
        report = {"status": "guided-disk-screen-captured-review-required",
                  "target_serial_visible": True, "control_serial_visible": True}
        self.assertIsNone(interactive.require_target_identity_evidence(report))
        for key, value in (("status", "storage-mode-captured-review-required"),
                           ("target_serial_visible", False),
                           ("control_serial_visible", False)):
            invalid = report | {key: value}
            with self.subTest(key=key, value=value):
                with self.assertRaises(RuntimeError):
                    interactive.require_target_identity_evidence(invalid)

    def test_backend_assessment_distinguishes_actual_guided_candidates_from_policy(self):
        def disk(serial, path, **kwargs):
            return {"type": "disk", "serial": serial, "path": path, **kwargs}
        record = {"type": "storage", "live_source": "/dev/sr0",
                  "inventory": {"blockdevices": [
                      disk(interactive.TARGET_SERIAL, "/dev/vda"),
                      disk(interactive.CONTROL_SERIAL, "/dev/vdb", pttype="gpt",
                           children=[{"fstype": "ext4"}]),
                      disk(interactive.READONLY_SERIAL, "/dev/vdc", ro=True),
                      disk(interactive.LUKS_SERIAL, "/dev/vdd", fstype="crypto_LUKS"),
                      {"type": "rom", "path": "/dev/sr0", "ro": True},
                  ]},
                  "storage": {"status": "DONE", "disks": [
                      {"id": "target", "path": "/dev/vda"},
                      {"id": "control", "path": "/dev/vdb"},
                      {"id": "encrypted", "path": "/dev/vdd"},
                  ]},
                  "guided": {"status": "DONE", "targets": [
                      {"disk_id": "target", "allowed": ["DIRECT"]},
                      {"disk_id": "control", "allowed": ["DIRECT"]},
                      {"disk_id": "encrypted", "allowed": ["DIRECT"]},
                      {"allowed": ["MANUAL"]},
                  ]}}
        result = interactive.assess_backend(record)
        self.assertEqual(
            result["protected_guided_offered"],
            [interactive.CONTROL_SERIAL, interactive.LUKS_SERIAL],
        )
        self.assertTrue(result["manual_path_unverified"])
        self.assertFalse(result["write_boundary_verified"])
        record["guided"]["targets"][1]["allowed"] = []
        self.assertEqual(
            interactive.assess_backend(record)["protected_guided_offered"],
            [interactive.LUKS_SERIAL],
        )
        record["guided"]["targets"][2]["allowed"] = []
        self.assertEqual(interactive.assess_backend(record)["protected_guided_offered"], [])
        record["guided"]["targets"][0]["allowed"] = []
        with self.assertRaisesRegex(ValueError, "positive control"):
            interactive.assess_backend(record)
        record["guided"]["targets"][0]["allowed"] = ["DIRECT"]
        # An unmapped device cannot be treated as an excluded protected disk.
        for path in (None, "/dev/disk/by-id/unknown", "/dev/vdz", ""):
            with self.subTest(path=path):
                record["storage"]["disks"][2]["path"] = path
                with self.assertRaisesRegex(ValueError, "unbound backend disk path"):
                    interactive.assess_backend(record)
        record["storage"]["disks"][2]["path"] = "/dev/vdd"
        record["guided"]["targets"].append({"allowed": ["DIRECT"]})
        with self.assertRaisesRegex(ValueError, "unbound guided candidate"):
            interactive.assess_backend(record)
        record["guided"]["targets"].pop()
        record["guided"]["targets"].append({"disk_id": "unseen", "allowed": ["DIRECT"]})
        with self.assertRaisesRegex(ValueError, "unknown backend disk"):
            interactive.assess_backend(record)

    def test_readonly_fixture_is_enforced_by_qemu_not_only_metadata(self):
        with tempfile.TemporaryDirectory() as temp:
            scratch = Path(temp)
            target, control, readonly, luks = [scratch / name for name in
                                              ("target.raw", "control.raw", "readonly.raw", "luks.raw")]
            for path in (target, control, readonly, luks):
                path.touch()
            args = interactive.disk_arguments(scratch, target, control, (readonly, luks))
            self.assertIn(f"if=none,id=readonly,file={readonly},format=raw,readonly=on", args)
            self.assertIn("virtio-blk-pci,drive=luks,serial=LZ_UI_LUKS", args)
            with self.assertRaises(ValueError):
                interactive.disk_arguments(scratch, target, control, (target, luks))

    def test_graphical_frame_selects_only_reported_vt_and_rejects_console(self):
        qmp = Mock()
        active = {"active_frame": True}
        with patch.object(interactive.visual, "press") as press, \
                patch.object(interactive.time, "sleep"), \
                patch.object(interactive, "frame", side_effect=[{"active_frame": False}, active]):
            self.assertIs(interactive.wait_for_graphical_frame(qmp, Path("."), [], 2), active)
            press.assert_called_once_with(qmp, "ctrl", "alt", "f2")
            with self.assertRaises(ValueError):
                interactive.wait_for_graphical_frame(qmp, Path("."), [], 0)
        with patch.object(interactive.visual, "press"), patch.object(interactive.time, "sleep"), \
                patch.object(interactive, "frame", return_value={"active_frame": False}):
            with self.assertRaisesRegex(RuntimeError, "no active graphical"):
                interactive.wait_for_graphical_frame(qmp, Path("."), [], 2)

    def test_snap_readiness_requires_real_guest_record(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "evidence.jsonl"
            path.write_text('{"type":"boot"}\n{"type":"snap-ready","snap":{"name":"ubuntu-desktop-bootstrap","status":"active","revision":"665"}}\n')
            process = Mock()
            self.assertEqual(interactive.wait_for_snap_ready(path, process)["type"], "snap-ready")
            path.write_text('{"type":"boot"}\n')
            process.poll.return_value = 1
            with self.assertRaisesRegex(RuntimeError, "guest exited"):
                interactive.wait_for_snap_ready(path, process)

    def test_loading_page_is_not_navigated_and_autostart_is_not_relaunched(self):
        qmp = Mock()
        loading = {"active_frame": True, "ocr": "Подготовка Ubuntu...", "screen": "loading"}
        language = {"active_frame": True, "ocr": "Выберите язык", "screen": "language"}
        with patch.object(interactive, "frame", side_effect=[loading, language]), \
                patch.object(interactive.time, "sleep"), patch.object(interactive.visual, "press") as press:
            self.assertIs(interactive.wait_for_installer(qmp, Path("."), []), language)
            press.assert_not_called()

    def test_ocr_uses_bounded_thread_count(self):
        with patch.object(interactive.subprocess, "run") as run:
            interactive.recognize(Path("frame.png"))
            self.assertEqual(run.call_args.kwargs["env"]["OMP_THREAD_LIMIT"], "1")
            self.assertEqual(run.call_args.kwargs["timeout"], interactive.OCR_TIMEOUT)

    def test_guest_probe_rejects_non_get_allowlist_and_is_not_in_regular_builder(self):
        root = SCRIPTS.parent
        probe = root / "packaging/installer/interactive-evidence.py"
        spec = importlib.util.spec_from_file_location("evidence", probe)
        evidence = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(evidence)
        with self.assertRaisesRegex(ValueError, "unapproved"):
            evidence.get_json("/storage/v2/reset")
        with self.assertRaisesRegex(ValueError, "unapproved"):
            evidence.get_json(evidence.SNAP_ENDPOINT)
        with self.assertRaisesRegex(ValueError, "unapproved"):
            evidence.get_json("/storage/v2?wait=false", path=evidence.SNAP_SOCKET)
        result = {"name": "ubuntu-desktop-bootstrap", "status": "active", "revision": "665", "version": "26.04.1", "private": "do not export"}
        with patch.object(evidence, "get_json", return_value={"type": "sync", "status-code": 200, "result": result}) as get:
            self.assertEqual(evidence.installer_snap()["revision"], "665")
            self.assertNotIn("private", evidence.installer_snap())
            get.assert_called_with(evidence.SNAP_ENDPOINT, path=evidence.SNAP_SOCKET)
            result["status"] = "installed"
            with self.assertRaisesRegex(RuntimeError, "not an active"):
                evidence.installer_snap()
        unit = (root / "packaging/installer/localzet-interactive-evidence.service").read_text()
        self.assertIn("ConditionKernelCommandLine=boot=casper", unit)
        self.assertIn("ConditionKernelCommandLine=localzet.visual-test=1", unit)
        self.assertIn("ConditionVirtualization=vm", unit)
        self.assertIn("snapd.seeded.service", unit)
        self.assertNotIn("interactive-evidence.py", (root / "packaging/live/customize-rootfs.sh").read_text())
        self.assertNotIn("interactive-evidence.py", (root / "scripts/build-live-rootfs.sh").read_text())

    def test_only_distinct_regular_scratch_disks(self):
        with tempfile.TemporaryDirectory() as temp:
            scratch = Path(temp)
            target, control = scratch / "target.raw", scratch / "control.raw"
            target.touch()
            control.touch()
            args = interactive.disk_arguments(scratch, target, control)
            self.assertIn("virtio-blk-pci,drive=target,serial=LZ_UI_TARGET", args)
            self.assertIn("virtio-blk-pci,drive=control,serial=LZ_UI_KEEP", args)
            with self.assertRaises(ValueError):
                interactive.disk_arguments(scratch, target, target)
            control.unlink()
            control.symlink_to(target)
            with self.assertRaises(ValueError):
                interactive.disk_arguments(scratch, target, control)


if __name__ == "__main__":
    unittest.main()

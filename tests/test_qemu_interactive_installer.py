"""Regression tests for the CI-only interactive discovery boundary."""
import importlib.util
from pathlib import Path
import sys
import tempfile
import unittest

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
        self.assertEqual(interactive.classify_screen("Тип установки Интерактивная установка"), "installation-mode")
        self.assertEqual(interactive.classify_screen("Choose where to install Ubuntu Erase disk and install Ubuntu"), "guided-storage")
        self.assertEqual(interactive.classify_screen("Просмотрите свой выбор Стереть диск"), "confirmation")
        self.assertIsNone(interactive.classify_screen("Applications"))
        self.assertIsNone(interactive.classify_screen("Добро пожаловать! Русский English"))
        self.assertNotIn("install", interactive.INSTALL_OPTIONS)

    def test_no_destructive_navigation_actions(self):
        for value in ("install", "erase disk", "confirm", "установить", "стереть диск"):
            self.assertNotIn(value, interactive.NEXT)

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

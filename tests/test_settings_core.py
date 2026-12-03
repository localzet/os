"""GTK-free source tests for Localzet Settings."""
from pathlib import Path
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from localzet.settings.core import (
    battery_devices,
    graphics_devices,
    load_modules,
    memory_total,
    nvidia_runtime_status,
    named_devices,
    processor_model,
    readable_bytes,
    status_label,
    system_info,
)


class SettingsCoreTests(unittest.TestCase):
    def test_format(self):
        self.assertEqual(readable_bytes(0), "0 B")
        self.assertEqual(readable_bytes(1024**3), "1.0 GiB")
        self.assertEqual(readable_bytes(1536 * 1024**2), "1.5 GiB")

    def test_negative_bytes_rejected(self):
        with self.assertRaises(ValueError):
            readable_bytes(-1)

    def test_meminfo(self):
        self.assertEqual(memory_total("MemFree: 100 kB\nMemTotal: 1024 kB\n"), 1048576)
        self.assertIsNone(memory_total("MemTotal: invalid kB"))
        self.assertIsNone(memory_total("MemTotal: 64 GB"))

    def test_catalog_read_only(self):
        modules = load_modules(ROOT / "config/modules")
        self.assertEqual(len(modules), 8)
        self.assertIn('phone', {module.id for module in modules})
        self.assertTrue(all(m.status in ("planned", "prototype", "supported") for m in modules))

    def test_status_labels(self):
        self.assertEqual(status_label("planned"), "В планах")
        self.assertEqual(status_label("other"), "Неизвестно")

    def test_processor_model_uses_first_model_line(self):
        self.assertEqual(
            processor_model("processor: 0\nmodel name: Example CPU\n"),
            "Example CPU",
        )
        self.assertEqual(processor_model("processor: 0\n"), "Неизвестно")

    def test_hardware_summary_reads_gpu_battery_audio_and_camera_from_sysfs(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            sys_root = root / "sys"
            proc_root = root / "proc"
            drivers = sys_root / "bus/pci/drivers"
            (drivers / "i915").mkdir(parents=True)
            (drivers / "nvidia").mkdir()
            (drivers / "i915/module").mkdir()
            (drivers / "nvidia/module").mkdir()
            (drivers / "i915/module/version").write_text("1.2")
            (drivers / "nvidia/module/version").write_text("595.112")
            for index, (vendor, device, driver) in enumerate((
                ("0x8086", "0x9a49", "i915"),
                ("0x10de", "0x2520", "nvidia"),
            )):
                gpu = sys_root / f"class/drm/card{index}/device"
                gpu.mkdir(parents=True)
                (gpu / "vendor").write_text(vendor)
                (gpu / "device").write_text(device)
                (gpu / "product_name").write_text(f"GPU {index}")
                (gpu / "driver").symlink_to(drivers / driver)
            battery = sys_root / "class/power_supply/BAT0"
            battery.mkdir(parents=True)
            (battery / "type").write_text("Battery")
            (battery / "capacity").write_text("87")
            (battery / "status").write_text("Discharging")
            (battery / "model_name").write_text("Example Battery")
            sound = sys_root / "class/sound/card0"
            sound.mkdir(parents=True)
            (sound / "id").write_text("HDA")
            camera = sys_root / "class/video4linux/video0"
            camera.mkdir(parents=True)
            (camera / "name").write_text("Example Camera")
            proc_root.mkdir()
            (proc_root / "cpuinfo").write_text("model name: Example CPU\n")
            (proc_root / "meminfo").write_text("MemTotal: 1048576 kB\n")

            info = system_info(sys_root, proc_root, root)
            self.assertEqual(info.processor_model, "Example CPU")
            self.assertIn("Intel GPU 0 · i915 1.2", info.graphics)
            self.assertIn("NVIDIA GPU 1 · nvidia 595.112", info.graphics)
            self.assertEqual(info.battery, "Example Battery · 87% · работает от батареи")
            self.assertEqual(info.audio, "HDA")
            self.assertEqual(info.cameras, "Example Camera")
            self.assertTrue(info.nvidia_present)

    def test_hardware_summary_handles_missing_and_invalid_device_data(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            sys_root = root / "sys"
            battery = sys_root / "class/power_supply/BAT0"
            battery.mkdir(parents=True)
            (battery / "type").write_text("Battery")
            (battery / "capacity").write_text("200")
            (battery / "status").write_text("Unknown")
            self.assertEqual(graphics_devices(sys_root), ())
            self.assertEqual(battery_devices(sys_root), ("BAT0",))
            self.assertEqual(named_devices(sys_root / "class/sound", "card[0-9]*", "id"), ())
            info = system_info(sys_root, root, root)
            self.assertFalse(info.nvidia_present)

    def test_nvidia_runtime_status_reports_mismatch_and_success(self):
        status = nvidia_runtime_status(
            False, "", "Failed to initialize NVML: Driver/library version mismatch",
        )
        self.assertIn("Несовпадение", status)

        status = nvidia_runtime_status(True, "595.112\n", "")
        self.assertEqual(status, "NVML доступна · драйвер 595.112")

        status = nvidia_runtime_status(False, "", "unexpected NVML error")
        self.assertEqual(status, "NVML не ответила; проверьте состояние драйвера")


if __name__ == "__main__":
    unittest.main()

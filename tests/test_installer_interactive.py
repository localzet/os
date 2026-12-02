import unittest
import tempfile
from pathlib import Path
from unittest.mock import patch

from localzet.installer.interactive import (
    eligible_plan, confirmation_for, validate_request, secure_boot_disabled,
    qemu_installer_enabled, stable_device, EFI_GUID,
)


def disk(path="/dev/nvme0n1", serial="LZ_TEST_NVME", **kwargs):
    result = {
        "name": path.rsplit("/", 1)[-1], "path": path,
        "type": "disk", "size": 64 * 1024**3,
        "ro": False, "rm": False, "rota": False,
        "model": "Test SSD", "serial": serial, "wwn": "",
        "tran": "nvme", "children": [],
    }
    result.update(kwargs)
    return result


class InteractiveInstallerTests(unittest.TestCase):
    def setUp(self):
        self.target = disk()
        self.usb = disk("/dev/sdb", "LIVE", tran="usb", rm=True)
        self.payload = {"blockdevices": [self.target, self.usb]}

    def plan(self):
        return eligible_plan(self.payload, "serial:LZ_TEST_NVME", "/dev/sdb")

    def request(self):
        plan = self.plan()
        return {"plan": plan, "confirmation": confirmation_for(plan),
                "backup_acknowledged": True, "username": "tester",
                "password": "test-password-123"}

    def test_blank_internal_ssd_with_usb_source(self):
        plan = self.plan()
        self.assertFalse(plan["write_operations_available"])
        validate_request(self.request())

    def test_only_disposable_qemu_nvme_serial_is_eligible(self):
        self.target["serial"] = "PHYSICAL-SSD-001"
        with self.assertRaisesRegex(ValueError, "LZ_TEST_NVME"):
            eligible_plan(self.payload, "serial:PHYSICAL-SSD-001", "/dev/sdb")

    def test_second_internal_disk_blocks(self):
        self.payload["blockdevices"].append(disk("/dev/nvme1n1", "OTHER"))
        with self.assertRaises(ValueError):
            self.plan()

    def test_partition_table_or_signature_blocks(self):
        for key, value in (("pttype", "gpt"), ("fstype", "ext4"),
                           ("children", [{"type": "part", "name": "p1"}])):
            with self.subTest(key=key):
                self.target[key] = value
                with self.assertRaises(ValueError):
                    self.plan()
                self.target.pop(key)

    def test_boot_disk_cannot_be_target(self):
        with self.assertRaises(ValueError):
            eligible_plan({"blockdevices": [self.target]}, "serial:LZ_TEST_NVME", "/dev/nvme0n1")

    def test_confirmation_and_backup_are_required(self):
        request = self.request()
        request["confirmation"] = "INSTALL serial:OTHER"
        with self.assertRaises(ValueError):
            validate_request(request)
        request = self.request()
        request["backup_acknowledged"] = False
        with self.assertRaises(ValueError):
            validate_request(request)

    def test_hardware_authorization_requires_boolean(self):
        for value in (False, True):
            request = self.request()
            request["automatic_hardware"] = value
            validate_request(request)
        for value in ("true", 1, None, []):
            request = self.request()
            request["automatic_hardware"] = value
            with self.assertRaises(ValueError):
                validate_request(request)

    def test_reserved_user_and_invalid_password(self):
        for field, value in (("username", "root"), ("username", "localzet"),
                             ("username", "../test"), ("password", "short"),
                             ("password", "long:password"), ("password", "long\npassword")):
            with self.subTest(field=field, value=value):
                request = self.request()
                request[field] = value
                with self.assertRaises(ValueError):
                    validate_request(request)

    def test_stable_device_waits_for_udev_and_accepts_same_target_aliases(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            target = root / "nvme0n1"
            target.touch()
            by_id = root / "by-id"
            by_id.mkdir()
            first = by_id / "nvme-QEMU_NVMe_Ctrl_LZ_TEST_NVME"
            second = by_id / "nvme-eui.LZ_TEST_NVME"
            first.symlink_to(target)
            second.symlink_to(target)
            with patch("localzet.installer.interactive.subprocess.run") as settle:
                selected = stable_device(str(target), by_id_dir=by_id)
            self.assertEqual(selected, first)
            settle.assert_called_once()

    def test_stable_device_fails_closed_without_a_persistent_alias(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            target = root / "nvme0n1"
            target.touch()
            by_id = root / "by-id"
            by_id.mkdir()
            with patch("localzet.installer.interactive.subprocess.run"):
                with self.assertRaisesRegex(ValueError, "by-id"):
                    stable_device(str(target), by_id_dir=by_id)

    def test_stable_device_fails_closed_when_udev_does_not_settle(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            target = root / "nvme0n1"
            target.touch()
            by_id = root / "by-id"
            by_id.mkdir()
            with patch("localzet.installer.interactive.subprocess.run", side_effect=FileNotFoundError):
                with self.assertRaisesRegex(ValueError, "udev"):
                    stable_device(str(target), by_id_dir=by_id)


class QemuOnlyInstallerTests(unittest.TestCase):
    def test_requires_enabled_marker_dmi_and_qemu_virtualization(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            dmi = root / "dmi"
            dmi.mkdir()
            marker = root / "installer-enabled"
            marker.touch()
            (dmi / "sys_vendor").write_text("QEMU")
            (dmi / "product_name").write_text("Standard PC (Q35)")
            with patch("localzet.installer.interactive.subprocess.check_output",
                       return_value="kvm\n") as detect:
                self.assertTrue(qemu_installer_enabled(enabled_marker=marker, dmi_root=dmi))
                detect.assert_called_once()

    def test_physical_hardware_is_rejected_even_with_installer_marker(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            dmi = root / "dmi"
            dmi.mkdir()
            marker = root / "installer-enabled"
            marker.touch()
            (dmi / "sys_vendor").write_text("Dell Inc.")
            (dmi / "product_name").write_text("Precision Workstation")
            with patch("localzet.installer.interactive.subprocess.check_output",
                       return_value="none\n"):
                self.assertFalse(qemu_installer_enabled(enabled_marker=marker, dmi_root=dmi))

    def test_qemu_dmi_without_virtualization_confirmation_fails_closed(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            dmi = root / "dmi"
            dmi.mkdir()
            marker = root / "installer-enabled"
            marker.touch()
            (dmi / "sys_vendor").write_text("QEMU")
            (dmi / "product_name").write_text("Standard PC")
            with patch("localzet.installer.interactive.subprocess.check_output",
                       return_value="none\n"):
                self.assertFalse(qemu_installer_enabled(enabled_marker=marker, dmi_root=dmi))

    def test_missing_installer_marker_fails_closed(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            dmi = root / "dmi"
            dmi.mkdir()
            (dmi / "sys_vendor").write_text("QEMU")
            (dmi / "product_name").write_text("Standard PC")
            with patch("localzet.installer.interactive.subprocess.check_output",
                       return_value="kvm\n"):
                self.assertFalse(qemu_installer_enabled(
                    enabled_marker=root / "missing", dmi_root=dmi))

    def test_shell_writer_rechecks_qemu_before_interactive_disk_operations(self):
        engine = (Path(__file__).resolve().parents[1] /
                  "packaging/installer/install-engine.sh").read_text()
        interactive = engine.split("    interactive)", 1)[1].split(";;", 1)[0]
        self.assertIn("qemu_guest", interactive)
        self.assertIn("installer-enabled", interactive)
        self.assertIn("/dev/disk/by-id/nvme-*LZ_TEST_NVME*", interactive)
        self.assertIn("LZ_TEST_NVME", interactive)
        self.assertIn("systemd-detect-virt --vm", engine)

    def test_vm_writer_rechecks_qemu_and_target_identity(self):
        root = Path(__file__).resolve().parents[1]
        engine = (root / "packaging/installer/install-engine.sh").read_text()
        vm = engine.split("    vm)", 1)[1].split(";;", 1)[0]
        self.assertIn("qemu_guest", vm)
        self.assertIn('lsblk -dn -o SERIAL "$byid"', vm)
        self.assertIn("LZ_INSTALL_TARGET", vm)
        launcher = (root / "packaging/installer/vm-install-test.sh").read_text()
        self.assertIn("systemd-detect-virt --vm", launcher)
        self.assertIn('[[ "$virtualization" == qemu || "$virtualization" == kvm ]]', launcher)

    def test_physical_ui_hides_destructive_controls(self):
        app = (Path(__file__).resolve().parents[1] /
               "src/localzet/installer/app.py").read_text()
        self.assertIn("if not self.qemu_engineering:", app)
        self.assertIn("self.install.set_visible(self.qemu_engineering)", app)
        self.assertIn("self.disk_select.set_visible(self.qemu_engineering)", app)


class SecureBootTests(unittest.TestCase):
    def test_firmware_flags(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            sb = root / f"SecureBoot-{EFI_GUID}"
            setup = root / f"SetupMode-{EFI_GUID}"
            self.assertFalse(secure_boot_disabled(root))
            setup.write_bytes(b"\x06\0\0\0\x01")
            self.assertTrue(secure_boot_disabled(root))
            sb.write_bytes(b"\x06\0\0\0\x01")
            self.assertFalse(secure_boot_disabled(root))
            sb.write_bytes(b"\x06\0\0\0\x00")
            self.assertTrue(secure_boot_disabled(root))
            sb.write_bytes(b"\x06\0\0\0" + (0).to_bytes(4, "little"))
            self.assertTrue(secure_boot_disabled(root))
            sb.write_bytes(b"\x06\0\0\0\x02")
            with self.assertRaises(ValueError):
                secure_boot_disabled(root)

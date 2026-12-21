"""Exact, read-only binding of lsblk and Subiquity disk identities."""

import unittest
from unittest.mock import Mock, patch

from localzet.installer import udev_serial as identity


TARGET = "LZ_UI_TARGET"
CANONICAL = "0QEMU_QEMU_HARDDISK_LZ_UI_TARGET"


def disk(path, number, serial):
    return {"type": "disk", "path": path, "maj:min": number, "serial": serial}


def props(path, number, canonical, **kwargs):
    major, minor = number.split(":")
    return {"DEVNAME": path, "DEVTYPE": "disk", "MAJOR": major, "MINOR": minor,
            "ID_SERIAL": canonical, **kwargs}


class CanonicalDiskIdentityTests(unittest.TestCase):
    def bind(self, disks, properties, observed=TARGET):
        return identity.bind_serial(identity.disk_serials(
            {"blockdevices": disks}, lambda path, _timeout: properties[path],
        ), observed)

    def test_scsi_unit_serial_is_bound_to_its_prefixed_canonical_id(self):
        disks = [disk("/dev/sda", "8:0", TARGET), disk("/dev/sdb", "8:16", "LZ_UI_KEEP")]
        properties = {
            "/dev/sda": props("/dev/sda", "8:0", CANONICAL,
                              ID_SCSI_SERIAL=TARGET, ID_SERIAL_SHORT="different-VPD-identifier"),
            "/dev/sdb": props("/dev/sdb", "8:16", "unrelated", ID_SCSI_SERIAL="LZ_UI_KEEP"),
        }
        binding = self.bind(disks, properties)
        self.assertEqual(binding.observed, TARGET)
        self.assertEqual(binding.canonical, CANONICAL)
        self.assertEqual(binding.device_number, "8:0")

    def test_virtio_is_valid_when_the_canonical_id_is_the_observed_value(self):
        binding = self.bind([disk("/dev/vda", "252:0", TARGET)],
                            {"/dev/vda": props("/dev/vda", "252:0", TARGET)})
        self.assertEqual(binding.observed, binding.canonical)

    def test_same_observed_serial_cannot_be_chosen_by_different_canonical_ids(self):
        disks = [disk("/dev/sda", "8:0", TARGET), disk("/dev/sdb", "8:16", TARGET)]
        properties = {
            "/dev/sda": props("/dev/sda", "8:0", CANONICAL, ID_SERIAL_SHORT=TARGET),
            "/dev/sdb": props("/dev/sdb", "8:16", "totally-different", ID_SERIAL_SHORT=TARGET),
        }
        with self.assertRaisesRegex(identity.SerialBindingError, "Observed.*ambiguous"):
            self.bind(disks, properties)

    def test_missing_duplicate_pattern_and_unbound_canonical_values_fail_closed(self):
        disks = [disk("/dev/sda", "8:0", TARGET), disk("/dev/sdb", "8:16", "LZ_UI_KEEP")]
        for canonical, short, second in (
            ("", TARGET, "unrelated"),
            (CANONICAL, TARGET, CANONICAL),
            (CANONICAL + "*", TARGET, "unrelated"),
            (CANONICAL + "[0]", TARGET, "unrelated"),
            (CANONICAL, "", "unrelated"),
            (CANONICAL, TARGET[1:], "unrelated"),
        ):
            with self.subTest(canonical=canonical, short=short, second=second), \
                 self.assertRaises(identity.SerialBindingError):
                self.bind(disks, {
                    "/dev/sda": props("/dev/sda", "8:0", canonical, ID_SERIAL_SHORT=short),
                    "/dev/sdb": props("/dev/sdb", "8:16", second, ID_SERIAL_SHORT="LZ_UI_KEEP"),
                })

    def test_udev_must_identify_the_same_node_and_device_number(self):
        disks = [disk("/dev/sda", "8:0", TARGET)]
        for report in (
            props("/dev/sdb", "8:0", CANONICAL, ID_SCSI_SERIAL=TARGET),
            props("/dev/sda", "8:16", CANONICAL, ID_SCSI_SERIAL=TARGET),
            props("/dev/sda", "8:0", CANONICAL, ID_SCSI_SERIAL=TARGET) | {"DEVTYPE": "partition"},
        ):
            with self.subTest(report=report), self.assertRaises(identity.SerialBindingError):
                self.bind(disks, {"/dev/sda": report})

    def test_reader_allows_only_a_device_node_and_rejects_duplicate_properties(self):
        with patch.object(identity.subprocess, "run",
                          return_value=Mock(stdout="ID_SERIAL=one\nID_SERIAL=two\n")) as run:
            with self.assertRaisesRegex(identity.SerialBindingError, "Duplicate"):
                identity.read_device_properties("/dev/sda", 1.0)
            run.assert_called_once_with(["udevadm", "info", "--query=property", "--name", "/dev/sda"],
                                        check=True, capture_output=True, text=True, timeout=1.0)
            run.reset_mock()
            with self.assertRaises(identity.SerialBindingError):
                identity.read_device_properties("/dev/../arbitrary", 1.0)
            run.assert_not_called()


if __name__ == "__main__":
    unittest.main()

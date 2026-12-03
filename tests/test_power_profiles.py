import re
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from localzet.settings.power import (
    POWER_PROFILES_INTERFACE,
    active_profile_index,
    profile_choices,
    profile_status,
    set_active_profile,
)


class Variant:
    def __init__(self, signature, value):
        self.signature = signature
        self.value = value

    def unpack(self):
        return self.value


class FakeConnection:
    def __init__(self):
        self.call = None

    def call_sync(self, *args):
        self.call = args


class FakeProxy:
    def __init__(self, profiles, owner=":1.42"):
        self.properties = {"Profiles": Variant("aa{sv}", profiles)}
        self.owner = owner
        self.connection = FakeConnection()

    def get_cached_property(self, name):
        return self.properties.get(name)

    def get_name_owner(self):
        return self.owner

    def get_object_path(self):
        return "/org/freedesktop/UPower/PowerProfiles"

    def get_connection(self):
        return self.connection


class FakeGio:
    class DBusCallFlags:
        NONE = object()


class FakeGLib:
    Variant = Variant

    class VariantType:
        def __init__(self, signature):
            self.signature = signature

        @classmethod
        def new(cls, signature):
            return cls(signature)


class PowerProfileTests(unittest.TestCase):
    def test_choices_are_read_from_device_and_known_profiles_are_localized(self):
        choices = profile_choices([
            {"Profile": "balanced"},
            {"Profile": "performance"},
        ])
        self.assertEqual(choices, (
            ("balanced", "Сбалансированный"),
            ("performance", "Максимальная производительность"),
        ))

    def test_choices_ignore_malformed_and_duplicate_rows(self):
        self.assertEqual(profile_choices([
            None,
            {"Profile": ""},
            {"Profile": 2},
            {"Profile": "balanced"},
            {"Profile": "balanced"},
        ]), (("balanced", "Сбалансированный"),))

    def test_unknown_device_profile_remains_selectable(self):
        self.assertEqual(profile_choices([{"Profile": "vendor-quiet"}]),
                         (("vendor-quiet", "vendor-quiet"),))

    def test_selected_index_tracks_active_profile_and_empty_profiles(self):
        choices = profile_choices([{"Profile": "power-saver"}, {"Profile": "balanced"}])
        self.assertEqual(active_profile_index(choices, "balanced"), 1)
        self.assertEqual(active_profile_index(choices, "performance"), -1)
        self.assertEqual(active_profile_index((), "balanced"), -1)

    def test_status_surfaces_hardware_limits(self):
        status = profile_status("performance", "platform profile is unavailable", "thermal")
        self.assertIn("Максимальная производительность", status)
        self.assertIn("platform profile is unavailable", status)
        self.assertIn("thermal", status)

    def test_live_rootfs_includes_all_desktop_package_dependencies(self):
        builder = (ROOT / "scripts/build-desktop-deb.sh").read_text()
        depends = re.search(r"^Depends: (.+)$", builder, re.MULTILINE)
        self.assertIsNotNone(depends)
        required = {
            re.match(r"\s*([^ (]+)", dependency).group(1)
            for dependency in depends.group(1).split(",")
        }

        live_builder = (ROOT / "scripts/build-live-rootfs.sh").read_text()
        include = re.search(r'^packages="([^"]+)"', live_builder, re.MULTILINE)
        self.assertIsNotNone(include)
        configured = set(include.group(1).split(","))
        self.assertEqual(required - configured, set())
        self.assertIn("power-profiles-daemon", required)

    def test_explicit_selection_writes_only_an_advertised_profile(self):
        proxy = FakeProxy([{"Profile": "balanced"}, {"Profile": "performance"}])
        set_active_profile(proxy, "performance", FakeGio, FakeGLib)
        call = proxy.connection.call
        self.assertEqual(call[0], ":1.42")
        self.assertEqual(call[2:4], ("org.freedesktop.DBus.Properties", "Set"))
        self.assertEqual(call[4].signature, "(ssv)")
        self.assertEqual(call[4].value[0:2], (POWER_PROFILES_INTERFACE, "ActiveProfile"))
        self.assertEqual(call[4].value[2].unpack(), "performance")
        self.assertEqual(call[5].signature, "()")

    def test_profile_selection_rejects_modes_not_advertised_by_device(self):
        proxy = FakeProxy([{"Profile": "balanced"}])
        with self.assertRaisesRegex(ValueError, "not advertised"):
            set_active_profile(proxy, "performance", FakeGio, FakeGLib)
        self.assertIsNone(proxy.connection.call)

    def test_profile_selection_rejects_daemon_without_dbus_owner(self):
        proxy = FakeProxy([{"Profile": "balanced"}], owner=None)
        with self.assertRaisesRegex(RuntimeError, "no D-Bus owner"):
            set_active_profile(proxy, "balanced", FakeGio, FakeGLib)
        self.assertIsNone(proxy.connection.call)


if __name__ == "__main__":
    unittest.main()

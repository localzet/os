#!/usr/bin/python3
"""Test-only MPRIS player used by the disposable GNOME visual guest."""
import argparse

import gi

gi.require_version("Gio", "2.0")
from gi.repository import Gio, GLib


BUS_NAME = "org.mpris.MediaPlayer2.localzet_test"
OBJECT_PATH = "/org/mpris/MediaPlayer2"
PLAYER = "org.mpris.MediaPlayer2.Player"
PROPERTIES = "org.freedesktop.DBus.Properties"

PLAYER_XML = f"""
<node>
  <interface name="{PLAYER}">
    <method name="PlayPause" />
    <method name="Next" />
    <method name="Previous" />
    <property name="PlaybackStatus" type="s" access="read" />
    <property name="Metadata" type="a{{sv}}" access="read" />
    <property name="CanGoNext" type="b" access="read" />
    <property name="CanGoPrevious" type="b" access="read" />
    <property name="CanPause" type="b" access="read" />
    <property name="CanPlay" type="b" access="read" />
    <property name="CanControl" type="b" access="read" />
  </interface>
</node>
"""

ROOT_XML = """
<node>
  <interface name="org.mpris.MediaPlayer2">
    <property name="CanQuit" type="b" access="read" />
    <property name="CanRaise" type="b" access="read" />
    <property name="HasTrackList" type="b" access="read" />
    <property name="Identity" type="s" access="read" />
    <property name="DesktopEntry" type="s" access="read" />
    <property name="SupportedUriSchemes" type="as" access="read" />
    <property name="SupportedMimeTypes" type="as" access="read" />
    <method name="Raise" />
    <method name="Quit" />
  </interface>
</node>
"""


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--no-control", action="store_true")
    args = parser.parse_args()
    state = {
        "playback": "Playing",
        "track": 1,
        "can_control": not args.no_control,
    }
    connection = Gio.bus_get_sync(Gio.BusType.SESSION, None)
    loop = GLib.MainLoop()
    player_info = Gio.DBusNodeInfo.new_for_xml(PLAYER_XML).interfaces[0]
    root_info = Gio.DBusNodeInfo.new_for_xml(ROOT_XML).interfaces[0]

    def metadata() -> GLib.Variant:
        return GLib.Variant("a{sv}", {
            "mpris:trackid": GLib.Variant(
                "o", f"/org/mpris/MediaPlayer2/track/{state['track']}",
            ),
            "xesam:title": GLib.Variant(
                "s", f"Aurora Visual Track {state['track']}",
            ),
            "xesam:artist": GLib.Variant("as", ["Aurora Visual Artist"]),
        })

    def emit_changed(name: str, value: GLib.Variant) -> None:
        connection.emit_signal(
            None,
            OBJECT_PATH,
            PROPERTIES,
            "PropertiesChanged",
            GLib.Variant("(sa{sv}as)", (PLAYER, {name: value}, [])),
        )

    def get_player_property(_connection, _sender, _path, _interface, name):
        if name == "PlaybackStatus":
            return GLib.Variant("s", state["playback"])
        if name == "Metadata":
            return metadata()
        if name in {"CanGoNext", "CanGoPrevious", "CanPause", "CanPlay"}:
            return GLib.Variant("b", True)
        if name == "CanControl":
            return GLib.Variant("b", state["can_control"])
        raise GLib.Error(f"Unsupported player property: {name}")

    def player_method(_connection, _sender, _path, _interface, method, _args, invocation):
        if method == "PlayPause":
            state["playback"] = (
                "Paused" if state["playback"] == "Playing" else "Playing"
            )
            emit_changed("PlaybackStatus", GLib.Variant("s", state["playback"]))
        elif method in {"Next", "Previous"}:
            state["track"] = max(
                1, state["track"] + (1 if method == "Next" else -1),
            )
            emit_changed("Metadata", metadata())
        invocation.return_value(GLib.Variant("()", ()))

    root_values = {
        "CanQuit": GLib.Variant("b", False),
        "CanRaise": GLib.Variant("b", True),
        "HasTrackList": GLib.Variant("b", False),
        "Identity": GLib.Variant("s", "Localzet Test Player"),
        "DesktopEntry": GLib.Variant("s", "localzet-test-player"),
        "SupportedUriSchemes": GLib.Variant("as", []),
        "SupportedMimeTypes": GLib.Variant("as", []),
    }

    def get_root_property(_connection, _sender, _path, _interface, name):
        return root_values[name]

    def root_method(_connection, _sender, _path, _interface, _method, _args, invocation):
        invocation.return_value(GLib.Variant("()", ()))

    connection.register_object(
        OBJECT_PATH, player_info, player_method, get_player_property, None,
    )
    connection.register_object(
        OBJECT_PATH, root_info, root_method, get_root_property, None,
    )
    Gio.bus_own_name_on_connection(
        connection, BUS_NAME, Gio.BusNameOwnerFlags.NONE, None, None,
    )
    loop.run()


if __name__ == "__main__":
    main()

import sys
import types
import unittest
from unittest.mock import patch

from localzet import appearance


class MissingSettingsSchemaTests(unittest.TestCase):
    def test_missing_gnome_interface_schema_uses_dark_fallback(self):
        class Style:
            def __init__(self):
                self.scheme = None
                self.handlers = {}
                self.next_handler = 1

            def set_color_scheme(self, scheme):
                self.scheme = scheme

            def get_color_scheme(self):
                return self.scheme

            def get_dark(self):
                return True

            def get_high_contrast(self):
                return False

            def connect(self, signal, callback):
                handler = self.next_handler
                self.next_handler += 1
                self.handlers[handler] = callback
                return handler

            def disconnect(self, handler):
                self.handlers.pop(handler, None)

        style = Style()

        class StyleManager:
            @staticmethod
            def get_default():
                return style

        class SettingsSchemaSource:
            @staticmethod
            def get_default():
                return SettingsSchemaSource()

            @staticmethod
            def lookup(_schema_id, _recursive):
                return None

        class Settings:
            @staticmethod
            def new(_schema_id):
                raise AssertionError("Gio.Settings.new must not run without its schema")

        class CssProvider:
            def load_from_data(self, _data):
                pass

        class StyleContext:
            added = []
            removed = []

            @classmethod
            def add_provider_for_display(cls, display, provider, priority):
                cls.added.append((display, provider, priority))

            @classmethod
            def remove_provider_for_display(cls, display, provider):
                cls.removed.append((display, provider))

        class Window:
            def __init__(self):
                self.classes = set()
                self.destroy_callback = None

            def get_display(self):
                return "test-display"

            def add_css_class(self, name):
                self.classes.add(name)

            def remove_css_class(self, name):
                self.classes.discard(name)

            def connect(self, signal, callback):
                if signal == "destroy":
                    self.destroy_callback = callback
                    return 1
                raise AssertionError(signal)

        adw = types.SimpleNamespace(
            StyleManager=StyleManager,
            ColorScheme=types.SimpleNamespace(PREFER_DARK="prefer-dark", PREFER_LIGHT="prefer-light"),
        )
        gio = types.SimpleNamespace(
            SettingsSchemaSource=SettingsSchemaSource,
            Settings=Settings,
        )
        gtk = types.SimpleNamespace(
            CssProvider=CssProvider,
            StyleContext=StyleContext,
            STYLE_PROVIDER_PRIORITY_APPLICATION=600,
        )
        repository = types.ModuleType("gi.repository")
        repository.Adw = adw
        repository.Gio = gio
        repository.Gtk = gtk
        gi = types.ModuleType("gi")
        gi.repository = repository

        with patch.dict(sys.modules, {"gi": gi, "gi.repository": repository}):
            window = Window()
            appearance.apply_midnight(window)

        self.assertEqual(style.scheme, "prefer-dark")
        self.assertIn("localzet-midnight", window.classes)
        self.assertEqual(len(StyleContext.added), 1)
        self.assertIsNotNone(window.destroy_callback)
        window.destroy_callback()
        self.assertEqual(len(StyleContext.removed), 1)



class SharedPaletteCompositionTests(unittest.TestCase):
    def test_extra_rules_share_the_same_named_color_scope(self):
        extra = b".localzet-midnight.test { background-color: @localzet_surface; }"
        combined = appearance.compose_dark_css(extra)
        self.assertEqual(combined, appearance.MIDNIGHT_CSS + b"\n" + extra)
        self.assertLess(combined.index(b"@define-color localzet_surface"),
                        combined.index(b"background-color: @localzet_surface"))

    def test_empty_extra_css_preserves_original_provider(self):
        self.assertEqual(appearance.compose_dark_css(), appearance.MIDNIGHT_CSS)

    def test_extra_css_must_be_bytes(self):
        with self.assertRaises(TypeError):
            appearance.compose_dark_css("not bytes")


if __name__ == "__main__":
    unittest.main()

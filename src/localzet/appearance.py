"""Shared, process-local Aurora Professional appearance for native Localzet applications."""
from __future__ import annotations

MIDNIGHT_CSS = b"""
@define-color window_bg_color #10091E;
@define-color window_fg_color #F4EEFF;
@define-color headerbar_bg_color #1A1028;
@define-color headerbar_fg_color #F4EEFF;
@define-color view_bg_color #10091E;
@define-color view_fg_color #F4EEFF;
@define-color card_bg_color #34234F;
@define-color card_fg_color #F4EEFF;
@define-color accent_bg_color #FF7E00;
@define-color accent_fg_color #10091E;
@define-color accent_color #9B72F2;
@define-color localzet_surface #28183F;
@define-color localzet_surface_elevated #34234F;
@define-color localzet_selection #6436B5;
@define-color localzet_violet #9B72F2;
@define-color localzet_orange #FF7E00;
@define-color localzet_secondary #B9A5D5;
@define-color localzet_border rgba(155, 114, 242, 0.18);
window.localzet-midnight {
    background-color: #10091E;
    color: #F4EEFF;
}
.localzet-midnight headerbar {
    background-color: #1A1028;
    color: #F4EEFF;
    border-bottom: none;
    box-shadow: none;
}
.localzet-midnight .boxed-list {
    background-color: #34234F;
    color: #F4EEFF;
    border-radius: 8px;
    border: none;
}
.localzet-midnight .boxed-list > row {
    border-radius: 6px;
}
.localzet-midnight .boxed-list > row:hover {
    background-color: #3F2B5B;
}
.localzet-midnight .boxed-list > row .subtitle,
.localzet-midnight .dim-label {
    color: #B9A5D5;
    opacity: 1;
}
.localzet-midnight .boxed-list > row + row {
    border-top: 1px solid rgba(155, 114, 242, .18);
}
.localzet-midnight .boxed-list > row:focus-visible {
    outline: 2px solid #FF7E00;
    outline-offset: -2px;
}
.localzet-midnight .boxed-list > row image {
    color: #B9A5D5;
}
.localzet-midnight entry {
    background-color: #10091E;
    color: #F4EEFF;
    border-radius: 8px;
}
.localzet-midnight button.suggested-action {
    background-color: #FF7E00;
    color: #10091E;
}
.localzet-midnight button.suggested-action:hover {
    background-color: #E86F00;
    color: #10091E;
}
"""


def compose_dark_css(extra_css: bytes = b"") -> bytes:
    """Append native-app rules to the shared palette provider."""
    if not isinstance(extra_css, bytes):
        raise TypeError("extra_css must be bytes")
    return MIDNIGHT_CSS + (b"\n" + extra_css if extra_css else b"")


def apply_midnight(window, *, extra_css: bytes = b""):
    """Follow GNOME's color preference, with a safe dark-first fallback."""
    from gi.repository import Adw, Gio, Gtk

    style = Adw.StyleManager.get_default()
    schema_source = Gio.SettingsSchemaSource.get_default()
    schema = schema_source.lookup("org.gnome.desktop.interface", True) if schema_source else None
    settings = Gio.Settings.new("org.gnome.desktop.interface") if schema is not None else None

    def sync_scheme(*_):
        preference = settings.get_string("color-scheme")
        if preference == "prefer-light":
            scheme = Adw.ColorScheme.PREFER_LIGHT
        else:
            # Localzet's OS dconf default is prefer-dark. GNOME's default
            # therefore remains dark-first without ignoring explicit light mode.
            scheme = Adw.ColorScheme.PREFER_DARK
        if style.get_color_scheme() != scheme:
            style.set_color_scheme(scheme)

    settings_handler = None
    if settings is not None:
        settings_handler = settings.connect("changed::color-scheme", sync_scheme)
        sync_scheme()
    else:
        # Minimal test sessions and non-GNOME GTK hosts may not ship this
        # optional schema. Do not let Gio abort the process on a missing schema.
        style.set_color_scheme(Adw.ColorScheme.PREFER_DARK)

    provider = Gtk.CssProvider()
    provider.load_from_data(compose_dark_css(extra_css))
    display = window.get_display()
    active = False

    def refresh(*_):
        nonlocal active
        wanted = style.get_dark() and not style.get_high_contrast()
        if wanted == active:
            return
        if wanted:
            Gtk.StyleContext.add_provider_for_display(
                display, provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
            window.add_css_class("localzet-midnight")
        else:
            Gtk.StyleContext.remove_provider_for_display(display, provider)
            window.remove_css_class("localzet-midnight")
        active = wanted

    handlers = [style.connect("notify::dark", refresh),
                style.connect("notify::high-contrast", refresh)]

    def cleanup(*_):
        nonlocal active
        for handler in handlers:
            style.disconnect(handler)
        if settings is not None and settings_handler is not None:
            settings.disconnect(settings_handler)
        if active:
            Gtk.StyleContext.remove_provider_for_display(display, provider)
            active = False

    window.connect("destroy", cleanup)
    refresh()
    return provider

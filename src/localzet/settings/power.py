"""Read and validate power-profiles-daemon state for Settings."""
from __future__ import annotations


PROFILE_LABELS = {
    "power-saver": "Экономия энергии",
    "balanced": "Сбалансированный",
    "performance": "Максимальная производительность",
}
POWER_PROFILES_INTERFACE = "org.freedesktop.UPower.PowerProfiles"


def profile_choices(rows) -> tuple[tuple[str, str], ...]:
    """Return supported profiles only, preserving daemon order."""
    choices = []
    seen = set()
    for row in rows or ():
        if not isinstance(row, dict):
            continue
        profile = row.get("Profile")
        if hasattr(profile, "unpack"):
            profile = profile.unpack()
        if not isinstance(profile, str) or not profile or profile in seen:
            continue
        seen.add(profile)
        choices.append((profile, PROFILE_LABELS.get(profile, profile)))
    return tuple(choices)


def active_profile_index(choices, active: str | None) -> int:
    for index, (profile, _label) in enumerate(choices):
        if profile == active:
            return index
    return -1


def profile_status(active: str | None, degraded: str | None = None,
                   inhibited: str | None = None) -> str:
    label = PROFILE_LABELS.get(active or "", active or "Профиль недоступен")
    messages = [f"Активен режим: {label}."]
    if degraded:
        messages.append(f"Производительность ограничена: {degraded}.")
    if inhibited:
        messages.append(f"Режим производительности недоступен: {inhibited}.")
    return " ".join(messages)


def set_active_profile(proxy, profile: str, Gio, GLib) -> None:
    available = proxy.get_cached_property("Profiles")
    choices = profile_choices(available.unpack() if available else ())
    if profile not in {name for name, _label in choices}:
        raise ValueError("profile is not advertised by power-profiles-daemon")
    owner = proxy.get_name_owner()
    if not owner:
        raise RuntimeError("power-profiles-daemon has no D-Bus owner")
    proxy.get_connection().call_sync(
        owner,
        proxy.get_object_path(),
        "org.freedesktop.DBus.Properties",
        "Set",
        GLib.Variant("(ssv)", (
            POWER_PROFILES_INTERFACE,
            "ActiveProfile",
            GLib.Variant("s", profile),
        )),
        GLib.VariantType.new("()"),
        Gio.DBusCallFlags.NONE,
        3000,
        None,
    )

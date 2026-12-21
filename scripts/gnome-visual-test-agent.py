#!/usr/bin/python3
"""Test-only, allowlisted control channel for an isolated GNOME guest."""
from __future__ import annotations

import ast
import configparser
import json
import os
from pathlib import Path
import select
import subprocess
import sys
import time
from urllib.parse import unquote, urlparse


PORT = Path("/dev/virtio-ports/org.localzet.visual-test")
TEST_MPRIS_SERVICE = Path("/usr/lib/localzet/gnome-test-mpris.py")
PROTOCOL = 1
MAX_LINE = 64 * 1024
THEMES = {"blue", "purple", "black"}
DISPLAY_SCALES = {"125": 1.25, "150": 1.5, "200": 2.0}
DISPLAY_CONFIG_SERVICE = "org.gnome.Mutter.DisplayConfig"
DISPLAY_CONFIG_PATH = "/org/gnome/Mutter/DisplayConfig"
DISPLAY_CONFIG_INTERFACE = "org.gnome.Mutter.DisplayConfig"
APPLY_MONITORS_CONFIG_SIGNATURE = "(uua(iiduba(ssa{sv}))a{sv})"
DISPLAY_SCALE_SNAPSHOT: dict | None = None
DOCK_READY_TIMEOUT = 15.0
APP_IDS = {
    "settings": "com.localzet.Settings.desktop",
    "files": "org.gnome.Nautilus.desktop",
    "terminal": "org.gnome.Ptyxis.desktop",
}
UPSTREAM_PLACES = (
    "folder",
    "folder-documents",
    "folder-download",
    "folder-music",
    "folder-pictures",
    "folder-templates",
    "folder-videos",
    "user-home",
)
ICON_THEMES = {
    "blue": ("Localzet", Path("/usr/share/icons/Yaru-blue")),
    "purple": ("Localzet-Purple", Path("/usr/share/icons/Yaru-purple")),
    "black": ("Localzet-Black", Path("/usr/share/icons/Yaru-purple-dark")),
}
UPSTREAM_ICON_ROOTS = (
    Path("/usr/share/icons/Yaru-blue"),
    Path("/usr/share/icons/Yaru-purple"),
    Path("/usr/share/icons/Yaru-purple-dark"),
    Path("/usr/share/icons/Yaru-dark"),
    Path("/usr/share/icons/Yaru"),
    Path("/usr/share/icons/Adwaita"),
)
WINDOW_NAMES = {
    "settings": ("Localzet Settings", "Параметры Localzet"),
    "files": ("Files", "Файлы", "Home", "Домашняя папка"),
    "terminal": ("Ptyxis", "Terminal", "Терминал"),
}
NAUTILUS_FIXTURE_FOLDERS = (
    "Desktop", "Documents", "Downloads", "Music", "Pictures", "Videos",
)
PAGES = {
    "home": ("Главная", "Localzet OS"),
    "appearance": ("Оформление", "Aurora"),
    "modules": ("Модули", "Модули Localzet OS"),
    "system": ("Система", "О системе"),
}
POPUPS = {
    "media": (
        ("Aurora Visual Track",),
        ("Aurora Visual Artist",),
        ("Пауза",),
    ),
    "notification": (
        ("Localzet Aurora notification",),
        ("Aurora visual capture",),
    ),
}
NO_ARGUMENTS = {
    "state", "prime_restore_source", "restore", "desktop_ready",
    "notify", "icon_resolution", "shell_logs", "restore_display_scale",
    "start_test_media", "start_test_media_uncontrollable", "stop_test_media", "wait_test_media",
    "wait_media_paused", "wait_media_playing", "wait_media_next_track",
    "wait_media_gone",
}
OPERATIONS = NO_ARGUMENTS | {
    "close_app", "open_app", "open_page", "open_popup", "select_theme",
    "wait_window", "wait_popup", "set_display_scale", "media_control",
    "wait_media_control_state", "glass_state", "installer_action", "installer_inspect",
    "installer_select", "installer_stage_test", "installer_prepare_test", "installer_review_state",
}
INSTALLER_PAGES = {
    "confirmation": ("ready to install", "review your choices", "confirm installation",
                     "write changes to disk", "готово к установке",
                     "просмотрите свой выбор", "подтвердите установку", "записать изменения"),
    "try-install": ("try or install", "try ubuntu", "try localzet", "попробовать или установить", "попробовать ubuntu", "попробовать localzet"),
    "language": ("choose your language", "выберите язык"),
    "accessibility": ("accessibility", "специальные возможности"),
    "keyboard": ("keyboard layout", "раскладка клавиатуры"),
    "filesystem-encryption": ("file system and encryption", "filesystem and encryption", "файловая система и шифрование"),
    "network": ("connect to the internet", "internet connection", "подключение к интернету", "подключитесь к интернету"),
    "installer-update": ("update available for the installer", "installer update available", "доступно обновление для программы установки"),
    "applications": ("what apps", "default selection", "extended selection", "выбор приложений", "набор приложений", "какие приложения хотели бы установить"),
    "installation-mode": ("interactive installation", "интерактивная установка"),
    "software": ("third-party software", "proprietary software", "стороннее программное обеспечение", "проприетарное"),
    "storage": ("disk setup", "disk partitioning", "erase disk and install", "manual partitioning", "install alongside", "настройка диска", "разметка диска", "стереть диск", "ручная разметка", "ручная установка", "установить рядом"),
}
SOURCE_ONBOARDING_PAGES = {
    "language", "accessibility", "keyboard", "network", "installer-update",
    "try-install", "installation-mode", "applications", "software",
}
SOURCE_ADVANCE = {"next", "continue", "далее", "продолжить"}
SOURCE_UPDATE_SKIP = {"skip", "пропустить"}
SOURCE_INTERACTIVE_LABELS = {"interactive installation", "интерактивная установка"}
SOURCE_AUTOMATED_LABELS = {
    "automated with autoinstall file", "automated with landscape", "автоматическая установка",
    "автоматизированно с помощью файла автоустановки", "автоматизированно с landscape",
}
INSTALLER_ACTIONS = {
    "next": {"next", "continue", "далее", "продолжить", "skip", "пропустить"},
    "source-next": SOURCE_ADVANCE | SOURCE_UPDATE_SKIP,
}
STORAGE_OPTIONS = {
    "alongside": {
        "install ubuntu alongside other partitions",
        "установить ubuntu рядом с другими разделами",
    },
    "erase": {
        "erase disk and install ubuntu",
        "стереть диск и установить ubuntu",
    },
    "manual": {
        "manual installation", "manual partitioning",
        "ручная установка", "ручная разметка",
    },
}
ALLOWED_STORAGE_OPTION_SETS = {
    frozenset({"erase", "manual"}),
    frozenset({"alongside", "erase", "manual"}),
}
ENCRYPTION_OPTIONS = {
    "none": {"no encryption", "without encryption", "без шифрования"},
    "encrypted": {"encrypt the installation", "encrypt my installation",
                  "use encryption", "шифровать установку", "зашифровать систему"},
}
SELECTABLE_CONTROL_ROLES = {
    "radio button", "radio", "check box", "checkbox", "toggle button",
    "switch", "button", "push button", "list item",
}
INSTALLER_ACTION_PAGES = {
    # Storage navigation is allowed only after an exact safe choice is verified.
    "next": set(INSTALLER_PAGES) - {"confirmation", "guided-storage"},
    "source-next": SOURCE_ONBOARDING_PAGES,
}
INSTALLER_BRAND_TOKENS = ("ubuntu", "localzet")
INSTALLER_APP_TOKENS = ("bootstrap", "install", "установ")
INSTALLER_WELCOME_TITLES = {
    "welcome to ubuntu", "добро пожаловать в ubuntu", "localzet os",
}
INSTALLER_CONFIRM_LABELS = {
    "install", "install now", "install ubuntu", "begin installation",
    "установить", "установить сейчас", "начать установку",
}
INSTALLER_TEST_TARGET = "LZ_UI_TARGET"
INSTALLER_TEST_IDENTITY = f"serial:{INSTALLER_TEST_TARGET}"
INSTALLER_TEST_TARGET_LABEL = f"Target disk: {INSTALLER_TEST_TARGET}"
INSTALLER_TEST_ROW_ROLES = {"list item", "list box", "table row"}
INSTALLER_TEST_REVIEW = "Подготовить и открыть финальную проверку Ubuntu"
INSTALLER_TEST_WARNING = (
    "Я понимаю, что все разделы и данные на диске "
    f"{INSTALLER_TEST_IDENTITY} будут удалены"
)
# GtkLabel mnemonic relations take precedence over a GtkEntry LABEL.
INSTALLER_TEST_ACCOUNT = {
    "Ваше имя": "Localzet Disposable Test",
    "Имя пользователя": "localzet-test",
    "Пароль": "Localzet-Test-12345!",
    "Повторите пароль": "Localzet-Test-12345!",
}
SUBIQUITY_SOCKET = Path("/run/subiquity/socket")
INSTALLER_TEST_FLOW_TIMEOUT = 360.0
# GTK allows the privileged helper 110 s; keep time for its completion on GLib.
INSTALLER_CHOOSER_CLOSE_TIMEOUT = 125.0
INSTALLER_REVIEW_STATE_TIMEOUT = 120.0
PREPARE_DIAGNOSTIC_CODES = {
    "restart-rejected", "restart-transport", "restart-response",
    "review-timeout", "review-backend-error", "review-state", "review-interactive",
    "review-probe", "review-target", "review-unverified", "review-baseline",
}
PREPARE_DIAGNOSTIC_LABEL = "Не удалось безопасно подготовить проверку Ubuntu. Код: {}."
# Match public, static GTK status labels only. Never return arbitrary UI text.
INSTALLER_CHOOSER_REFUSALS = {
    "Системный помощник не ответил вовремя. Диск не изменён.": "helper-timeout",
    "Не удалось запустить системный помощник. Диск не изменён.": "helper-unavailable",
    "Не удалось подготовить проверку Ubuntu. Проверьте права Live-сеанса и повторите попытку.":
        "helper-prepare-refused",
    "Системный помощник отклонил запрос. Диск не изменён.": "helper-rejected",
    "Системный помощник вернул неполный ответ. Диск не изменён.": "helper-response-invalid",
    "Ubuntu не подтвердила подготовку финальной проверки.": "review-not-verified",
}
MEDIA_CONTROLS = {
    "pause": "Пауза",
    "play": "Воспроизвести",
    "next": "Следующий трек",
    "previous": "Предыдущий трек",
}
TEST_MPRIS_PROCESS: subprocess.Popen | None = None
TEST_MPRIS_CONTROLLABLE: bool | None = None


class RequestError(ValueError):
    pass


def validate_request(request: object) -> tuple[int, str, dict[str, str]]:
    if not isinstance(request, dict) or set(request) != {"id", "op", "args"}:
        raise RequestError("request must contain only id, op, and args")
    request_id = request["id"]
    operation = request["op"]
    arguments = request["args"]
    if (not isinstance(request_id, int) or isinstance(request_id, bool)
            or request_id < 0 or request_id > 2**31 - 1):
        raise RequestError("id must be a non-negative 32-bit integer")
    if not isinstance(operation, str) or operation not in OPERATIONS:
        raise RequestError("unsupported operation")
    if not isinstance(arguments, dict) or any(
        not isinstance(key, str) or not isinstance(value, str)
        for key, value in arguments.items()
    ):
        raise RequestError("args must contain string values")

    required = {
        "close_app": {"app"},
        "open_app": {"app"},
        "open_page": {"page"},
        "open_popup": {"popup"},
        "media_control": {"control"},
        "wait_media_control_state": {"state"},
        "select_theme": {"theme"},
        "set_display_scale": {"scale"},
        "wait_window": {"app"},
        "glass_state": {"app"},
        "installer_action": {"action", "page"},
        "installer_inspect": {"page"},
        "installer_select": {"page", "option"},
        "installer_stage_test": {"stage"},
        "wait_popup": {"popup"},
    }.get(operation, set())
    if set(arguments) != required:
        raise RequestError("unexpected or missing operation arguments")
    if operation in {"close_app", "open_app", "wait_window", "glass_state"} \
            and arguments.get("app") not in APP_IDS:
        raise RequestError("unsupported application")
    if operation == "open_page" and arguments.get("page") not in PAGES:
        raise RequestError("unsupported Settings page")
    if operation == "open_popup" and arguments.get("popup") not in {"launcher", "quick_settings", "media"}:
        raise RequestError("unsupported shell popup action")
    if operation == "media_control" and arguments.get("control") not in MEDIA_CONTROLS:
        raise RequestError("unsupported media control")
    if (operation == "wait_media_control_state"
            and arguments.get("state") not in {"enabled", "disabled"}):
        raise RequestError("unsupported media control state")
    if operation == "select_theme" and arguments.get("theme") not in THEMES:
        raise RequestError("unsupported Aurora theme")
    if operation == "set_display_scale" and arguments.get("scale") not in DISPLAY_SCALES:
        raise RequestError("unsupported display scale")
    if operation == "installer_action":
        action, page = arguments["action"], arguments["page"]
        if action not in INSTALLER_ACTIONS or page not in INSTALLER_PAGES:
            raise RequestError("unsupported installer UI action or page")
        if page not in INSTALLER_ACTION_PAGES[action]:
            raise RequestError("installer UI action is not allowed on this page")
    if operation == "installer_stage_test" and arguments["stage"] not in {"open", "select", "focus"}:
        raise RequestError("unsupported fixed installer stage")
    if operation == "installer_inspect" and arguments.get("page") not in {
        "storage", "filesystem-encryption",
    }:
        raise RequestError("unsupported installer inspection page")
    if operation == "installer_select" and (arguments.get("page"), arguments.get("option")) not in {
        ("storage", "erase"), ("filesystem-encryption", "none"),
    }:
        raise RequestError("unsupported installer selection")
    if operation == "wait_popup" and arguments.get("popup") not in POPUPS:
        raise RequestError("unsupported shell popup")
    return request_id, operation, arguments


def _settings(schema: str, path: str | None = None):
    import gi
    gi.require_version("Gio", "2.0")
    from gi.repository import Gio

    source = Gio.SettingsSchemaSource.get_default()
    if source.lookup(schema, True) is None:
        raise RuntimeError(f"GSettings schema unavailable: {schema}")
    return Gio.Settings.new_with_path(schema, path) if path else Gio.Settings.new(schema)


def _scaled_logical_monitors(
    logical_monitors: list,
    current_modes: dict[str, str],
    scale: float,
) -> list:
    if len(logical_monitors) != 1:
        raise RuntimeError("visual scaling check requires one virtual monitor")

    x, y, _old_scale, transform, primary, outputs, _properties = logical_monitors[0]
    configured_outputs = []
    for output in outputs:
        connector = output[0]
        mode = current_modes.get(connector)
        if not mode:
            raise RuntimeError("current mode not found for a virtual output")
        configured_outputs.append((connector, mode, {}))
    return [(x, y, scale, transform, primary, configured_outputs)]


def _read_display_configuration():
    import gi
    gi.require_version("Gio", "2.0")
    from gi.repository import Gio

    connection = Gio.bus_get_sync(Gio.BusType.SESSION, None)
    reply = connection.call_sync(
        DISPLAY_CONFIG_SERVICE,
        DISPLAY_CONFIG_PATH,
        DISPLAY_CONFIG_INTERFACE,
        "GetCurrentState",
        None,
        None,
        Gio.DBusCallFlags.NONE,
        10000,
        None,
    )
    serial, monitors, logical_monitors, properties = reply.unpack()
    current_modes = {}
    for monitor_spec, modes, _monitor_properties in monitors:
        current = [
            mode for mode in modes
            if mode[6].get("is-current", False)
        ]
        if len(current) != 1:
            raise RuntimeError("virtual output has no unique current mode")
        current_modes[monitor_spec[0]] = current[0][0]
    return connection, serial, logical_monitors, properties, current_modes


def _apply_display_scale(scale: float) -> None:
    import gi
    gi.require_version("Gio", "2.0")
    from gi.repository import Gio, GLib

    connection, serial, logical, properties, current_modes = (
        _read_display_configuration()
    )
    configured = _scaled_logical_monitors(logical, current_modes, scale)
    layout_mode = properties.get("layout-mode")
    apply_properties = (
        {"layout-mode": GLib.Variant("u", layout_mode)}
        if isinstance(layout_mode, int) else {}
    )
    parameters = GLib.Variant(
        APPLY_MONITORS_CONFIG_SIGNATURE,
        (serial, 1, configured, apply_properties),
    )
    connection.call_sync(
        DISPLAY_CONFIG_SERVICE,
        DISPLAY_CONFIG_PATH,
        DISPLAY_CONFIG_INTERFACE,
        "ApplyMonitorsConfig",
        parameters,
        GLib.VariantType.new("()"),
        Gio.DBusCallFlags.NONE,
        20000,
        None,
    )
    _wait_for_display_scale(scale)


def _wait_for_display_scale(expected: float) -> None:
    deadline = time.monotonic() + 15
    while time.monotonic() < deadline:
        _connection, _serial, logical, _properties, _modes = (
            _read_display_configuration()
        )
        if (len(logical) == 1
                and abs(logical[0][2] - expected) < 0.01):
            return
        time.sleep(0.25)
    raise TimeoutError(f"Mutter did not apply display scale {expected:g}")


def _set_display_scale(scale_name: str) -> dict:
    global DISPLAY_SCALE_SNAPSHOT
    if DISPLAY_SCALE_SNAPSHOT is not None:
        raise RuntimeError("display scaling check is already active")
    settings = _settings("org.gnome.mutter")
    previous_features = settings.get_strv("experimental-features")
    _connection, _serial, logical, _properties, _modes = (
        _read_display_configuration()
    )
    if len(logical) != 1:
        raise RuntimeError("visual scaling check requires one virtual monitor")
    original_scale = float(logical[0][2])
    DISPLAY_SCALE_SNAPSHOT = {
        "scale": original_scale,
        "experimental_features": previous_features,
    }
    try:
        if "scale-monitor-framebuffer" not in previous_features:
            if not settings.set_strv(
                "experimental-features",
                [*previous_features, "scale-monitor-framebuffer"],
            ):
                raise RuntimeError("Mutter rejected fractional scaling opt-in")
        requested = DISPLAY_SCALES[scale_name]
        _apply_display_scale(requested)
        return {"scale": requested, "ready": True}
    except Exception:
        _restore_display_scale()
        raise


def _restore_display_scale() -> dict:
    global DISPLAY_SCALE_SNAPSHOT
    snapshot = DISPLAY_SCALE_SNAPSHOT
    if snapshot is None:
        return {"restored": True, "changed": False}

    settings = _settings("org.gnome.mutter")
    try:
        _apply_display_scale(snapshot["scale"])
    finally:
        if not settings.set_strv(
            "experimental-features", snapshot["experimental_features"]
        ):
            raise RuntimeError("Mutter did not restore experimental features")
        DISPLAY_SCALE_SNAPSHOT = None
    return {"scale": snapshot["scale"], "restored": True, "changed": True}


def _profile_settings():
    profile_uuid = _default_profile_uuid()
    if profile_uuid is None:
        return None
    path = f"/org/gnome/Ptyxis/Profiles/{profile_uuid}/"
    try:
        return _settings("org.gnome.Ptyxis.Profile", path)
    except RuntimeError:
        return None


def _default_profile_uuid() -> str | None:
    root = _settings("org.gnome.Ptyxis")
    raw_uuid = root.get_string("default-profile-uuid")
    if not raw_uuid:
        return None
    import uuid
    try:
        parsed_uuid = uuid.UUID(raw_uuid)
    except ValueError:
        return None
    return raw_uuid if raw_uuid in {str(parsed_uuid), parsed_uuid.hex} else None


def _profile_palette_details(profile_uuid: str | None) -> dict | None:
    if profile_uuid is None:
        return None
    profile = _profile_settings()
    if profile is None:
        return None
    palette_id = profile.get_string("palette")
    data_home = os.environ.get("XDG_DATA_HOME")
    base = Path(data_home) if data_home else Path.home() / ".local/share"
    palette_path = base / "org.gnome.Ptyxis" / "palettes" / f"{palette_id}.palette"
    details = {"id": palette_id, "file": str(palette_path), "background": None}
    if not palette_path.is_file():
        return details
    parser = configparser.ConfigParser(interpolation=None)
    parser.read(palette_path, encoding="utf-8")
    if parser.has_section("Palette"):
        details["name"] = parser["Palette"].get("Name")
        details["background"] = parser["Palette"].get("Background")
    return details


def _state() -> dict:
    interface = _settings("org.gnome.desktop.interface")
    background = _settings("org.gnome.desktop.background")
    shell = _settings("com.localzet.shell")
    profile = _profile_settings()
    state = {
        "appearance": shell.get_string("appearance"),
        "accent_color": interface.get_string("accent-color"),
        "color_scheme": interface.get_string("color-scheme"),
        "icon_theme": interface.get_string("icon-theme"),
        "gtk_theme": interface.get_string("gtk-theme"),
        "picture_uri": background.get_string("picture-uri"),
        "picture_uri_dark": background.get_string("picture-uri-dark"),
        "ptyxis_profile_uuid": _default_profile_uuid(),
        "ptyxis_palette": profile.get_string("palette") if profile else None,
        "restore_point": _state_file().is_file(),
        "session_type": os.environ.get("XDG_SESSION_TYPE", ""),
    }
    return state


def _state_file() -> Path:
    state_home = os.environ.get("XDG_STATE_HOME")
    base = Path(state_home) if state_home else Path.home() / ".local/state"
    return base / "localzet" / "appearance.json"


def _set_string(schema: str, key: str, value: str) -> None:
    settings = _settings(schema)
    if not settings.set_string(key, value):
        raise RuntimeError(f"GSettings rejected {schema} {key}")


def _accessible_nodes():
    import pyatspi

    desktop = pyatspi.Registry.getDesktop(0)
    pending = [(desktop, 0)]
    visited = 0
    while pending and visited < 5000:
        node, depth = pending.pop()
        visited += 1
        yield node
        if depth >= 24:
            continue
        try:
            count = min(node.getChildCount(), 500)
            pending.extend(
                (node.getChildAtIndex(index), depth + 1)
                for index in range(count)
            )
        except Exception:
            continue


def _node_name(node) -> str:
    try:
        return str(node.name or "").strip()
    except Exception:
        return ""


def _role_name(node) -> str:
    try:
        return str(node.getRoleName() or "").casefold()
    except Exception:
        return ""


def _is_showing(node) -> bool:
    try:
        import pyatspi
        return node.getState().contains(pyatspi.STATE_SHOWING)
    except Exception:
        return False


def _has_accessible_state(node, state) -> bool:
    try:
        return node.getState().contains(state)
    except Exception:
        return False


def _descendants(root, limit: int = 5000):
    pending = [root]
    visited = 0
    while pending and visited < limit:
        node = pending.pop()
        visited += 1
        yield node
        try:
            pending.extend(node.getChildAtIndex(index)
                           for index in range(min(node.getChildCount(), 500)))
        except Exception:
            continue


def _selected_storage_option(nodes, pyatspi) -> str:
    choices = []
    observed = []
    for node in nodes:
        role = _role_name(node)
        name = " ".join(_node_name(node).casefold().split())
        if not name or not _is_showing(node):
            continue
        flags = {
            "checked": _has_accessible_state(node, pyatspi.STATE_CHECKED),
            "selected": _has_accessible_state(node, pyatspi.STATE_SELECTED),
            "pressed": _has_accessible_state(node, pyatspi.STATE_PRESSED),
        }
        if (role in SELECTABLE_CONTROL_ROLES
                or any(token in name for token in (
                    "alongside", "erase", "стереть", "рядом", "manual", "ручн"
                ))):
            observed.append((role, name, flags))
        if role in SELECTABLE_CONTROL_ROLES:
            choices.append((role, name, any(flags.values())))

    def matches_choice(name, labels):
        return any(name == label or name.startswith(label + " ") for label in labels)

    matched = {
        option: [(role, name, checked) for role, name, checked in choices
                 if matches_choice(name, labels)]
        for option, labels in STORAGE_OPTIONS.items()
    }
    available = {option: items for option, items in matched.items() if items}
    selected = [option for option, items in available.items()
                if len(items) == 1 and items[0][2]]
    unknown_selected = [name for role, name, checked in choices
                        if checked and not any(
                            role == matched_role and name == matched_name
                            for items in available.values()
                            for matched_role, matched_name, _checked in items
                        )]
    valid = (frozenset(available) in ALLOWED_STORAGE_OPTION_SETS
             and all(len(items) == 1 for items in available.values())
             and len(selected) == 1
             and sum(1 for _role, _name, checked in choices if checked) == 1)
    valid = valid and not unknown_selected
    if not valid:
        summary = ", ".join(
            f"{role} {name!r} state={flags}" for role, name, flags in observed[:40]
        )
        raise RuntimeError(
            "cannot confirm one storage mode from active AT-SPI state; "
            f"observed accessible controls: {summary or 'none'}"
        )
    return selected[0]


def _active_installer_page(page: str, pyatspi):
    """Resolve one active, recognized installer window and requested page."""
    if page not in INSTALLER_PAGES:
        raise RequestError("unsupported installer page")
    windows = [node for node in _accessible_nodes()
               if _role_name(node) in {"frame", "window"}
               and _is_showing(node)
               and _has_accessible_state(node, pyatspi.STATE_ACTIVE)]
    if len(windows) != 1:
        raise RuntimeError(f"expected one active installer window; found {len(windows)}")
    window = windows[0]
    title = _node_name(window)
    normalized_title = " ".join(title.casefold().split())
    is_known_welcome = normalized_title in INSTALLER_WELCOME_TITLES
    if (not any(token in normalized_title for token in INSTALLER_BRAND_TOKENS)
            or not (is_known_welcome or any(
                token in normalized_title for token in INSTALLER_APP_TOKENS
            ))):
        raise RuntimeError(
            "active window is not the Ubuntu Desktop Bootstrap installer "
            f"(accessible title: {title!r})"
        )
    nodes = list(_descendants(window))
    visible_nodes = [node for node in nodes if _is_showing(node)]
    accessible_text = " ".join(_node_name(node).casefold() for node in (
        visible_nodes if page == "confirmation" else nodes
    ))
    page_marker = next((marker for marker in INSTALLER_PAGES[page]
                        if marker in accessible_text), None)
    if page_marker is None:
        raise RuntimeError(f"active installer window does not expose the {page} page")
    return window, title, nodes, page_marker


def _session_is_graphical_user() -> None:
    if os.geteuid() == 0:
        raise RuntimeError("installer UI diagnostics must run as the graphical user")
    if (os.environ.get("XDG_SESSION_TYPE") != "wayland"
            or not os.environ.get("WAYLAND_DISPLAY")
            or not os.environ.get("DBUS_SESSION_BUS_ADDRESS")):
        raise RuntimeError("installer UI diagnostics require the active Wayland user session")


def _installer_chooser_window(*, timeout: float = 45.0,
                              deadline: float | None = None, allow_focus_request: bool = True):
    import pyatspi

    deadline = min(time.monotonic() + timeout, deadline or float("inf"))
    last_titles = []
    focus_requested = False
    while time.monotonic() < deadline:
        windows = [node for node in _accessible_nodes()
                   if _role_name(node) in {"frame", "window"}
                   and _is_showing(node)
                   and " ".join(_node_name(node).casefold().split()) == "localzet installer"]
        last_titles = [_node_name(node) for node in windows]
        active = [node for node in windows
                  if _has_accessible_state(node, pyatspi.STATE_ACTIVE)]
        if len(active) == 1 and len(windows) == 1:
            return active[0]
        if len(windows) > 1:
            raise RuntimeError("multiple Localzet Installer windows are visible")
        if allow_focus_request and len(windows) == 1 and not focus_requested:
            focus_requested = True
            try:
                windows[0].queryComponent().grabFocus()
            except Exception:
                pass
        time.sleep(0.25)
    raise TimeoutError(f"Localzet Installer did not become the unique active window: {last_titles}")


def _open_installer_chooser(*, deadline: float):
    import gi
    gi.require_version("Gio", "2.0")
    from gi.repository import Gio

    _session_is_graphical_user()
    existing = [node for node in _accessible_nodes()
                if _role_name(node) in {"frame", "window"} and _is_showing(node)
                and " ".join(_node_name(node).casefold().split()) == "localzet installer"]
    if existing:
        raise RuntimeError("Localzet Installer was already open before the test operation")
    app = Gio.DesktopAppInfo.new("com.localzet.installer.desktop")
    if app is None:
        raise RuntimeError("Live-only Localzet Installer desktop entry is unavailable")
    if not app.launch([], None):
        raise RuntimeError("GNOME refused to launch Localzet Installer")
    return _installer_chooser_window(deadline=deadline)


def _chooser_descendants(window):
    return list(_descendants(window, limit=5000))


def _localzet_crash_report_visible(nodes) -> bool:
    markers = ("internal error localzet os", "внутренняя ошибка localzet os")
    return any(
        _is_showing(node)
        and _role_name(node) in {"label", "heading"}
        and any(marker in " ".join(_node_name(node).casefold().split())
                for marker in markers)
        for node in nodes
    )


def _installer_failure_diagnostics() -> str:
    """Collect bounded UI, journal, and crash evidence from the isolated Live guest."""
    nodes = list(_accessible_nodes())
    windows = []
    labels = []
    for node in nodes:
        if not _is_showing(node):
            continue
        role = _role_name(node)
        name = " ".join(_node_name(node).split())
        if not name:
            continue
        if role in {"frame", "window", "dialog", "alert"}:
            windows.append(f"{role}:{name[:160]}")
        elif role in {"label", "heading", "button", "push button", "list item"}:
            labels.append(f"{role}:{name[:160]}")

    # Expanding the known crash reporter is safe and can expose the Python traceback.
    if _localzet_crash_report_visible(nodes):
        details = [node for node in nodes if _is_showing(node)
                   and _role_name(node) in {"button", "push button"}
                   and _node_name(node).strip().casefold() in {
                       "show details", "показать подробности"}]
        if len(details) == 1:
            try:
                actions = details[0].queryAction()
                if actions.nActions == 1:
                    actions.doAction(0)
                    time.sleep(0.5)
                    nodes = list(_accessible_nodes())
                    labels = [
                        f"{_role_name(node)}:{' '.join(_node_name(node).split())[:240]}"
                        for node in nodes if _is_showing(node)
                        and _role_name(node) in {"label", "heading", "button", "push button"}
                        and _node_name(node).strip()
                    ]
            except Exception:
                pass

    def bounded_command(command: list[str], markers: tuple[str, ...], limit: int = 20) -> str:
        try:
            result = subprocess.run(command, check=False, capture_output=True,
                                    text=True, timeout=8)
            selected = [line.strip()[:240] for line in result.stdout.splitlines()
                        if any(marker in line.casefold() for marker in markers)]
            return " | ".join(selected[-limit:]) or "no matching entries"
        except (OSError, subprocess.SubprocessError) as error:
            return f"unavailable: {type(error).__name__}"

    journal = bounded_command(
        ["journalctl", "--boot", "--no-pager", "--quiet", "--output=cat", "--lines=240"],
        ("traceback", "exception", "error", "critical", "localzet-installer",
         "gtk-", "segfault", "core dumped", "apport"),
        limit=24,
    )
    crashes = bounded_command(
        ["coredumpctl", "--no-pager", "--no-legend", "list", "--since", "-20min"],
        ("python", "installer", "localzet"),
        limit=8,
    )

    return (
        f"windows={windows[-12:]}; controls={labels[-60:]}; "
        f"journal={journal[:7000]}; coredumps={crashes[:2000]}"
    )


def _unique_named_control(nodes, name: str, roles: set[str]):
    matches = [node for node in nodes
               if _role_name(node) in roles and _is_showing(node)
               and _node_name(node) == name]
    if len(matches) != 1:
        raise RuntimeError(f"expected one visible {name!r} control; found {len(matches)}")
    return matches[0]


def _wait_chooser_control(name: str, roles: set[str], *, timeout: float = 45.0,
                          deadline: float | None = None):
    deadline = min(time.monotonic() + timeout, deadline or float("inf"))
    last_count = 0
    while time.monotonic() < deadline:
        try:
            window = _installer_chooser_window(timeout=1.0, deadline=deadline)
            nodes = _chooser_descendants(window)
            if _localzet_crash_report_visible(_accessible_nodes()):
                raise RuntimeError(
                    "Localzet crash reporter appeared while waiting for "
                    f"{name!r}; {_installer_failure_diagnostics()}"
                )
            matches = [node for node in nodes
                       if _role_name(node) in roles and _is_showing(node)
                       and _node_name(node) == name]
            last_count = len(matches)
            if len(matches) == 1:
                return matches[0], window, nodes
            if len(matches) > 1:
                raise RuntimeError(f"ambiguous visible {name!r} controls")
        except TimeoutError:
            if _localzet_crash_report_visible(_accessible_nodes()):
                raise RuntimeError(
                    "Localzet crash reporter appeared while waiting for "
                    f"{name!r}; {_installer_failure_diagnostics()}"
                )
        time.sleep(0.25)
    raise TimeoutError(
        f"Localzet Installer control did not become ready: {name!r} ({last_count}); "
        f"{_installer_failure_diagnostics()}"
    )


def _require_test_target(row, *, selected: bool) -> tuple:
    import pyatspi

    # GTK 4 maps GtkAccessibleState.DISABLED to SENSITIVE, not ENABLED.
    states = row.getState()
    if not states.contains(pyatspi.STATE_SENSITIVE):
        raise RuntimeError("fixed disposable target row is not sensitive")
    if not states.contains(pyatspi.STATE_SELECTABLE):
        raise RuntimeError("fixed disposable target row is not selectable")
    parent = row.parent
    children = [parent.getChildAtIndex(i) for i in range(parent.getChildCount())]
    indexes = [i for i, node in enumerate(children)
               if _node_name(node) == INSTALLER_TEST_TARGET_LABEL]
    if len(indexes) != 1:
        raise RuntimeError("fixed disposable target row is not unique in its list")
    selected_indexes = [i for i, node in enumerate(children)
                        if node.getState().contains(pyatspi.STATE_SELECTED)]
    if selected_indexes != (indexes if selected else []):
        raise RuntimeError("unexpected disk selection in the Localzet chooser")
    return parent, indexes[0]


def _wait_test_target(*, deadline: float):
    return _wait_chooser_control(
        INSTALLER_TEST_TARGET_LABEL, INSTALLER_TEST_ROW_ROLES, timeout=90.0, deadline=deadline,
    )


def _select_test_target(*, deadline: float) -> None:
    row, _window, _nodes = _wait_test_target(deadline=deadline)
    parent, index = _require_test_target(row, selected=False)
    try:
        # GtkListBox.SelectChild is the native selection API. GtkListBoxRow's
        # generic Action list can expose unrelated actions, not a row click.
        selected = parent.querySelection().selectChild(index)
    except Exception as error:
        raise RuntimeError("AT-SPI could not select the fixed disposable target") from error
    if selected is not True:
        raise RuntimeError("AT-SPI did not select the fixed disposable target")
    _require_test_target(row, selected=True)


def _set_test_entry(nodes, label: str, value: str, *, password: bool = False) -> None:
    import pyatspi

    roles = {"text", "text entry", "entry", "password text"}
    control = _unique_named_control(nodes, label, roles)
    if not _has_accessible_state(control, pyatspi.STATE_SENSITIVE):
        raise RuntimeError(f"test field {label!r} is not sensitive")
    try:
        editable = control.queryEditableText()
        if editable.setTextContents(value) is False:
            raise RuntimeError(f"AT-SPI rejected test value for {label!r}")
        if not password:
            text = control.queryText()
            actual = text.getText(0, text.characterCount)
            if actual != value:
                raise RuntimeError(f"AT-SPI did not confirm test value for {label!r}")
    except RuntimeError:
        raise
    except Exception as error:
        raise RuntimeError(f"AT-SPI could not populate test field {label!r}") from error


def _test_acknowledgement_state(*, checked: bool, deadline: float, wait: bool = True):
    import pyatspi

    # The checkbox's explicit initial accessibility label is replaced by
    # GtkCheckButton.set_label once the serial-bound plan arrives.
    roles = {"check box", "checkbox"}
    if wait:
        control, window, nodes = _wait_chooser_control(
            INSTALLER_TEST_WARNING, roles, deadline=deadline,
        )
    else:
        # Keyboard permission is a passive reading, not a focus request or
        # interaction with a foreign window/crash dialog to "fix" focus.
        window = _installer_chooser_window(deadline=deadline, allow_focus_request=False)
        nodes = _chooser_descendants(window)
        control = _unique_named_control(nodes, INSTALLER_TEST_WARNING, roles)
    row = _unique_named_control(nodes, INSTALLER_TEST_TARGET_LABEL, INSTALLER_TEST_ROW_ROLES)
    _require_test_target(row, selected=True)
    button = _unique_named_control(nodes, INSTALLER_TEST_REVIEW, {"button", "push button"})
    if button.getState().contains(pyatspi.STATE_SENSITIVE):
        raise RuntimeError("final review must still be disabled before test account entry")
    state = control.getState()
    if not state.contains(pyatspi.STATE_SENSITIVE):
        raise RuntimeError("serial-bound acknowledgement is not sensitive")
    if state.contains(pyatspi.STATE_CHECKED) != checked:
        raise RuntimeError("unexpected acknowledgement state for the fixed disposable target")
    if not window.getState().contains(pyatspi.STATE_ACTIVE):
        raise RuntimeError("Localzet chooser lost focus")
    return {
        "window": _node_name(window), "target_serial": INSTALLER_TEST_TARGET,
        "target_selected": True, "warning": _node_name(control),
        "checked": checked, "focused": state.contains(pyatspi.STATE_FOCUSED),
    }, nodes


def _activate_test_review(*, deadline: float) -> str:
    import pyatspi

    control_deadline = min(time.monotonic() + 45.0, deadline)
    button, window, nodes = _wait_chooser_control(
        INSTALLER_TEST_REVIEW, {"button", "push button"},
        timeout=45.0, deadline=control_deadline,
    )
    while (not _has_accessible_state(button, pyatspi.STATE_SENSITIVE)
           and time.monotonic() < control_deadline):
        time.sleep(0.25)
        button, window, nodes = _wait_chooser_control(
            INSTALLER_TEST_REVIEW, {"button", "push button"},
            timeout=1.0, deadline=control_deadline,
        )
    if time.monotonic() >= control_deadline:
        raise TimeoutError("The Localzet review action did not become ready in time")
    row = _unique_named_control(nodes, INSTALLER_TEST_TARGET_LABEL, INSTALLER_TEST_ROW_ROLES)
    _require_test_target(row, selected=True)
    warning = _unique_named_control(nodes, INSTALLER_TEST_WARNING, {"check box", "checkbox"})
    if (not warning.getState().contains(pyatspi.STATE_CHECKED)
            or not window.getState().contains(pyatspi.STATE_ACTIVE)):
        raise RuntimeError("final review requires the active, acknowledged disposable target")
    actions = button.queryAction()
    if (not _has_accessible_state(button, pyatspi.STATE_SENSITIVE)
            or actions.nActions != 1 or actions.getName(0) != "click"):
        raise RuntimeError("final review click is not uniquely available")
    if not actions.doAction(0):
        raise RuntimeError("AT-SPI could not open the final Ubuntu review")
    return _node_name(button)


def _subiquity_confirmation_state() -> str | None:
    """Read only the fixed local status endpoint; permission denial is not elevated."""
    import http.client
    import socket

    class UnixConnection(http.client.HTTPConnection):
        def connect(self):
            self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            self.sock.settimeout(3)
            self.sock.connect(str(SUBIQUITY_SOCKET))

    try:
        connection = UnixConnection("localhost", timeout=3)
        try:
            connection.request("GET", "/meta/status", headers={"Accept": "application/json"})
            response = connection.getresponse()
            body = response.read(64 * 1024)
        finally:
            connection.close()
    except (OSError, http.client.HTTPException, TimeoutError):
        return None
    if response.status != 200:
        raise RuntimeError(f"read-only Subiquity status returned HTTP {response.status}")
    try:
        data = json.loads(body)
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        raise RuntimeError("Subiquity returned malformed status JSON") from error
    state = data.get("state") if isinstance(data, dict) else None
    if not isinstance(state, str) or not state:
        raise RuntimeError("Subiquity status did not include a state")
    return state


def _installer_review_state(*, timeout: float = INSTALLER_REVIEW_STATE_TIMEOUT,
                            deadline: float | None = None) -> dict:
    import pyatspi

    _session_is_graphical_user()
    deadline = min(time.monotonic() + timeout, deadline or float("inf"))
    last = None
    while time.monotonic() < deadline:
        try:
            window, title, nodes, marker = _active_installer_page("confirmation", pyatspi)
            if not _has_accessible_state(window, pyatspi.STATE_ACTIVE):
                raise RuntimeError("Ubuntu confirmation window is not active")
            buttons = []
            for node in nodes:
                name = " ".join(_node_name(node).casefold().split())
                if (_role_name(node) in {"button", "push button"}
                        and name in INSTALLER_CONFIRM_LABELS
                        and _is_showing(node)
                        and _has_accessible_state(node, pyatspi.STATE_ENABLED)):
                    buttons.append(node)
            if len(buttons) != 1 or buttons[0].queryAction().nActions < 1:
                raise RuntimeError("final installation confirmation button is missing or ambiguous")
            state = _subiquity_confirmation_state()
            if state is not None and state != "NEEDS_CONFIRMATION":
                raise RuntimeError(f"Subiquity is not awaiting user confirmation: {state}")
            return {
                "window": title,
                "page": "confirmation",
                "page_marker": marker,
                "active": True,
                "installer_state": state,
                "installer_state_source": "subiquity-read-only-api" if state else "unavailable-to-user",
                "confirmation_button": _node_name(buttons[0]),
                "final_confirmation_started": False,
            }
        except Exception as error:
            last = str(error)
        time.sleep(0.5)
    raise TimeoutError(f"Ubuntu final confirmation screen was not observed: {last}")


def _fixed_test_disk(*, deadline: float) -> dict:
    completed = subprocess.run(
        ["/usr/lib/localzet/localzet-installer-helper", "inventory"],
        check=True, capture_output=True, text=True,
        timeout=min(15.0, max(0.1, deadline - time.monotonic())),
    )
    try:
        inventory = json.loads(completed.stdout)
    except json.JSONDecodeError as error:
        raise RuntimeError("Localzet installer helper returned malformed inventory") from error
    disks = inventory.get("disks") if isinstance(inventory, dict) else None
    matches = [disk for disk in disks or []
               if isinstance(disk, dict) and disk.get("serial") == INSTALLER_TEST_TARGET]
    if len(matches) != 1 or matches[0].get("identity") != INSTALLER_TEST_IDENTITY:
        raise RuntimeError("fixed disposable target serial is missing or ambiguous")
    target_disk = matches[0]
    blockers = target_disk.get("blockers")
    details = "; ".join(item for item in blockers if isinstance(item, str)) \
        if isinstance(blockers, list) else "unavailable"
    target_status = target_disk.get("status")
    target_rotational = target_disk.get("rotational")
    if target_status != "manual_review_only" or target_rotational is not False:
        raise RuntimeError(
            "fixed disposable target is not eligible for review "
            f"(status={target_disk.get('status')!r}; "
            f"rotational={target_disk.get('rotational')!r}; blockers={details})"
        )

    return target_disk


def _installer_stage_test(stage: str) -> dict:
    """Only open or navigate the exact disposable target in the Localzet chooser."""
    _session_is_graphical_user()
    deadline = time.monotonic() + (5.0 if stage == "focus" else INSTALLER_TEST_FLOW_TIMEOUT)
    if stage == "open":
        _fixed_test_disk(deadline=deadline)
        _open_installer_chooser(deadline=deadline)
        row, window, _nodes = _wait_test_target(deadline=deadline)
        _require_test_target(row, selected=False)
        return {"window": _node_name(window), "target_serial": INSTALLER_TEST_TARGET,
                "target_selected": False}
    if stage == "select":
        _fixed_test_disk(deadline=deadline)
        _select_test_target(deadline=deadline)
    elif stage != "focus":
        raise RuntimeError("unsupported fixed installer stage")
    state, _nodes = _test_acknowledgement_state(
        checked=False, deadline=deadline, wait=stage != "focus",
    )
    return state


def _wait_for_chooser_handoff(*, deadline: float) -> None:
    close_deadline = min(time.monotonic() + INSTALLER_CHOOSER_CLOSE_TIMEOUT, deadline)
    while time.monotonic() < close_deadline:
        windows = [node for node in _accessible_nodes()
                   if _role_name(node) in {"frame", "window"} and _is_showing(node)
                   and " ".join(_node_name(node).casefold().split()) == "localzet installer"]
        if not windows:
            return
        if len(windows) != 1:
            raise RuntimeError("Multiple Localzet chooser windows during the handoff")
        for entry in _chooser_descendants(windows[0]):
            if _role_name(entry) != "label" or not _is_showing(entry):
                continue
            name = _node_name(entry)
            refusal = INSTALLER_CHOOSER_REFUSALS.get(name)
            if refusal is None:
                refusal = next((code for code in PREPARE_DIAGNOSTIC_CODES
                                if name == PREPARE_DIAGNOSTIC_LABEL.format(code)), None)
            if refusal is not None:
                raise RuntimeError(f"Localzet chooser reported a handoff refusal: {refusal}")
        time.sleep(0.25)
    raise TimeoutError("Localzet chooser did not close before the handoff deadline; final review not verified")


def _installer_prepare_test() -> dict:
    """Fill the fixed CI account and open, but do not confirm, final review."""
    _session_is_graphical_user()
    deadline = time.monotonic() + INSTALLER_TEST_FLOW_TIMEOUT
    target_disk = _fixed_test_disk(deadline=deadline)
    _state, nodes = _test_acknowledgement_state(checked=True, deadline=deadline)
    for label, value in INSTALLER_TEST_ACCOUNT.items():
        _set_test_entry(nodes, label, value, password=label in {"Пароль", "Повторите пароль"})
    review_button = _activate_test_review(deadline=deadline)

    # Closing is not proof; a separate active Bootstrap review is required.
    _wait_for_chooser_handoff(deadline=deadline)
    review = _installer_review_state(timeout=INSTALLER_REVIEW_STATE_TIMEOUT, deadline=deadline)
    review.update({"target_serial": INSTALLER_TEST_TARGET,
                   "target_identity": INSTALLER_TEST_IDENTITY,
                   "target_status": target_disk["status"],
                   "target_rotational": target_disk["rotational"],
                   "target_selected": True,
                   "review_action": review_button,
                   "ready": True})
    return review


def _selected_encryption_option(nodes, pyatspi) -> str:
    """Read a unique no-encryption choice or a single encryption toggle."""
    choices = []
    for node in nodes:
        role = _role_name(node)
        name = " ".join(_node_name(node).casefold().split())
        if role not in SELECTABLE_CONTROL_ROLES or not name or not _is_showing(node):
            continue
        if hasattr(pyatspi, "STATE_INDETERMINATE") and _has_accessible_state(
            node, pyatspi.STATE_INDETERMINATE
        ):
            if any(word in name for word in ("encrypt", "encryption", "шифр")):
                raise RuntimeError("filesystem encryption control has an indeterminate state")
        selected = any(_has_accessible_state(node, state) for state in (
            pyatspi.STATE_CHECKED, pyatspi.STATE_SELECTED, pyatspi.STATE_PRESSED,
        ))
        for option, labels in ENCRYPTION_OPTIONS.items():
            if any(name == label or name.startswith(label + " ") for label in labels):
                choices.append((option, node, selected))
    matched = {option: [item for item in choices if item[0] == option]
               for option in ENCRYPTION_OPTIONS}
    if all(len(items) == 1 for items in matched.values()):
        selected = [option for option, items in matched.items() if items[0][2]]
        if len(selected) == 1:
            return selected[0]

    encryption_words = ("encrypt", "encryption", "шифр")
    toggles = [node for node in nodes
               if _role_name(node) in {"check box", "checkbox", "switch", "toggle button"}
               and _is_showing(node)
               and any(word in _node_name(node).casefold() for word in encryption_words)]
    if len(toggles) == 1 and (not choices or all(item[1] is toggles[0] for item in choices)):
        node = toggles[0]
        selected = any(_has_accessible_state(node, state) for state in (
            pyatspi.STATE_CHECKED, pyatspi.STATE_SELECTED, pyatspi.STATE_PRESSED,
        ))
        return "encrypted" if selected else "none"
    raise RuntimeError("cannot confirm one filesystem encryption choice from active AT-SPI state")


def _installer_inspect(page: str = "storage") -> dict:
    """Read a selected installer choice without changing the UI."""
    import pyatspi
    _window, title, nodes, page_marker = _active_installer_page(page, pyatspi)
    selected = (_selected_storage_option(nodes, pyatspi) if page == "storage"
                else _selected_encryption_option(nodes, pyatspi))
    return {"window": title, "page": page, "page_marker": page_marker,
            "selected_option": selected}


def _installer_select(page: str, option: str) -> dict:
    """Select only the single approved storage mode or no-encryption option."""
    import pyatspi

    if (page, option) not in {("storage", "erase"), ("filesystem-encryption", "none")}:
        raise RequestError("unsupported installer selection")
    _window, title, nodes, page_marker = _active_installer_page(page, pyatspi)
    selected = (_selected_storage_option(nodes, pyatspi) if page == "storage"
                else _selected_encryption_option(nodes, pyatspi))
    if selected != option:
        target_labels = (STORAGE_OPTIONS[option] if page == "storage"
                         else ENCRYPTION_OPTIONS[option])
        candidates = []
        for node in nodes:
            role = _role_name(node)
            name = " ".join(_node_name(node).casefold().split())
            if (role not in SELECTABLE_CONTROL_ROLES or not _is_showing(node)
                    or not _has_accessible_state(node, pyatspi.STATE_ENABLED)):
                continue
            is_no_encryption_toggle = (
                page == "filesystem-encryption" and option == "none"
                and role in {"check box", "checkbox", "switch", "toggle button"}
                and any(word in name for word in ("encrypt", "encryption", "шифр"))
            )
            if (is_no_encryption_toggle or any(
                name == label or name.startswith(label + " ") for label in target_labels
            )):
                try:
                    if node.queryAction().nActions == 1:
                        candidates.append(node)
                except Exception:
                    continue
        if len(candidates) != 1:
            raise RuntimeError(f"expected one actionable {option} option; found {len(candidates)}")
        if not candidates[0].queryAction().doAction(0):
            raise RuntimeError(f"AT-SPI could not select the {option} option")
        _window, title, nodes, page_marker = _active_installer_page(page, pyatspi)
        selected = (_selected_storage_option(nodes, pyatspi) if page == "storage"
                    else _selected_encryption_option(nodes, pyatspi))
        if selected != option:
            raise RuntimeError(f"AT-SPI did not confirm the requested {option} selection")
    return {"window": title, "page": page, "page_marker": page_marker,
            "selected_option": selected}



def _require_interactive_install_mode(nodes, pyatspi):
    """Refuse the source-route action unless the native interactive radio is selected."""
    applicable = []
    for node in nodes:
        if _role_name(node) not in SELECTABLE_CONTROL_ROLES or not _is_showing(node):
            continue
        label = " ".join(_node_name(node).casefold().split())
        for mode, labels in (("interactive", SOURCE_INTERACTIVE_LABELS),
                             ("automated", SOURCE_AUTOMATED_LABELS)):
            if any(label == name or label.startswith(name + " ") for name in labels):
                checked = any(_has_accessible_state(node, state) for state in (
                    pyatspi.STATE_CHECKED, pyatspi.STATE_SELECTED, pyatspi.STATE_PRESSED,
                ))
                applicable.append((mode, checked))
                break
    if ([checked for mode, checked in applicable if mode == "interactive"] != [True]
            or any(mode == "automated" and checked for mode, checked in applicable)):
        raise RuntimeError("native interactive installation mode is not independently verified")


def _installer_action(action: str, page: str) -> dict:
    """Activate one fixed non-destructive Bootstrap action through AT-SPI."""
    import pyatspi

    if (action not in INSTALLER_ACTIONS or page not in INSTALLER_PAGES
            or page not in INSTALLER_ACTION_PAGES[action]):
        raise RequestError("unsupported installer UI action or page")

    windows = [node for node in _accessible_nodes()
               if _role_name(node) in {"frame", "window"}
               and _is_showing(node)
               and _has_accessible_state(node, pyatspi.STATE_ACTIVE)]
    if len(windows) != 1:
        raise RuntimeError(f"expected one active installer window; found {len(windows)}")
    window = windows[0]
    title = _node_name(window)
    normalized_title = " ".join(title.casefold().split())
    is_known_welcome = normalized_title in INSTALLER_WELCOME_TITLES
    if (not any(token in normalized_title for token in INSTALLER_BRAND_TOKENS)
            or not (is_known_welcome or any(
                token in normalized_title for token in INSTALLER_APP_TOKENS
            ))):
        raise RuntimeError(
            "active window is not the Ubuntu Desktop Bootstrap installer "
            f"(accessible title: {title!r})"
        )

    nodes = list(_descendants(window))
    if action == "source-next" and normalized_title != "localzet os":
        raise RuntimeError("source setup requires the exact active Localzet OS Bootstrap window")
    text_nodes = (node for node in nodes if _is_showing(node)) if action == "source-next" else nodes
    accessible_text = " ".join(_node_name(node).casefold() for node in text_nodes)
    page_marker = next((marker for marker in INSTALLER_PAGES[page]
                        if marker in accessible_text), None)
    if page_marker is None:
        raise RuntimeError(f"active installer window does not expose the {page} page")

    selected_option = None
    if action == "source-next" and page == "installation-mode":
        _require_interactive_install_mode(nodes, pyatspi)
        selected_option = "interactive"
    if page == "storage":
        selected_option = _selected_storage_option(nodes, pyatspi)
        if selected_option != "erase":
            raise RuntimeError("refusing Next unless erase mode is visibly selected")
    elif page == "filesystem-encryption":
        selected_option = _selected_encryption_option(nodes, pyatspi)
        if selected_option != "none":
            raise RuntimeError("refusing Next unless no-encryption is visibly selected")

    button_labels = INSTALLER_ACTIONS[action]
    if action == "source-next":
        button_labels = SOURCE_UPDATE_SKIP if page == "installer-update" else SOURCE_ADVANCE
    matches = []
    for node in nodes:
        if _role_name(node) not in {"button", "push button"}:
            continue
        if not _is_showing(node) or not _has_accessible_state(node, pyatspi.STATE_ENABLED):
            continue
        name = _node_name(node)
        if name.casefold() not in button_labels:
            continue
        try:
            if node.queryAction().nActions >= 1:
                matches.append((node, name))
        except Exception:
            continue
    if len(matches) != 1:
        raise RuntimeError(f"expected exactly one actionable {action} control; found {len(matches)}")

    button, name = matches[0]
    if not button.queryAction().doAction(0):
        raise RuntimeError(f"AT-SPI action failed: {name}")
    result = {"window": title, "page": page, "page_marker": page_marker,
              "action": action, "button": name}
    if selected_option is not None:
        result["selected_option"] = selected_option
    return result


def _find_name(
    names: tuple[str, ...], *, actionable: bool = False, showing_only: bool = True
):
    targets = {name.casefold() for name in names}
    for node in _accessible_nodes():
        if _node_name(node).casefold() not in targets:
            continue
        if showing_only and not _is_showing(node):
            continue
        if actionable:
            try:
                if node.queryAction().nActions < 1:
                    continue
            except Exception:
                continue
        return node
    return None


def _showing_name_fragment(fragment: str) -> bool:
    target = fragment.casefold()
    for node in _accessible_nodes():
        if target in _node_name(node).casefold():
            if _is_showing(node):
                return True
    return False


def _activate_name(names: tuple[str, ...]) -> str:
    node = _wait_for_action(names)
    if not node.queryAction().doAction(0):
        raise RuntimeError(f"accessible action failed: {_node_name(node)}")
    return _node_name(node)


def _action_count(node) -> int:
    try:
        return node.queryAction().nActions
    except Exception:
        return 0


def _activate_theme(theme: str) -> str:
    label = f"Применить Aurora {theme.title()}"
    action = _find_name((label,), actionable=True)
    if action is not None:
        if action.queryAction().doAction(0):
            return _node_name(action)
        raise RuntimeError(f"Appearance action failed for {theme}")

    target = f"Aurora {theme.title()}".casefold()
    for candidate in _accessible_nodes():
        if target not in _node_name(candidate).casefold():
            continue

        ancestor = candidate
        for _ in range(6):
            pending = [ancestor]
            actions = []
            visited = 0
            while pending and visited < 100:
                node = pending.pop()
                visited += 1
                if "button" in _role_name(node) and _action_count(node) > 0:
                    actions.append(node)
                try:
                    pending.extend(
                        node.getChildAtIndex(index)
                        for index in range(min(node.getChildCount(), 50))
                    )
                except Exception:
                    continue
            if len(actions) == 1:
                button = actions[0]
                if not button.queryAction().doAction(0):
                    raise RuntimeError(f"Appearance action failed for {theme}")
                return _node_name(button)
            try:
                ancestor = ancestor.parent
            except Exception:
                ancestor = None
            if ancestor is None:
                break

    available = [
        f"{_role_name(node)}:{_node_name(node)}"
        for node in _accessible_nodes()
        if _is_showing(node) and _action_count(node) > 0
    ][:20]
    raise RuntimeError(
        f"Appearance action not found for {theme}; accessible actions: {available}"
    )


def _wait_for_name(names: tuple[str, ...], timeout: float = 30.0) -> str:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        node = _find_name(names, showing_only=True)
        if node is not None:
            return _node_name(node)
        time.sleep(0.25)
    raise TimeoutError(f"accessible UI did not become ready: {names[0]}")


def _wait_for_action(names: tuple[str, ...], timeout: float = 30.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        node = _find_name(names, actionable=True, showing_only=True)
        if node is not None:
            return node
        time.sleep(0.25)
    raise TimeoutError(f"accessible action did not become ready: {names[0]}")


def _wait_for_dock_launcher():
    deadline = time.monotonic() + DOCK_READY_TIMEOUT
    while time.monotonic() < deadline:
        launcher = _find_name(("Приложения",))
        if launcher is not None:
            return launcher
        time.sleep(0.25)
    raise RuntimeError("Localzet Dock launcher is not visible")


def _find_window(app: str) -> dict | None:
    names = WINDOW_NAMES[app]
    for node in _accessible_nodes():
        role = _role_name(node)
        if role not in {"frame", "window"}:
            continue
        if not _is_showing(node):
            continue
        name = _node_name(node)
        if any(candidate.casefold() in name.casefold() for candidate in names):
            return {"app": app, "title": name, "role": role, "ready": True}
    return None


def _shell_window_title(app: str) -> str | None:
    if app not in APP_IDS:
        raise RequestError("unsupported application")
    completed = subprocess.run(
        [
            "gdbus", "call", "--session", "--dest", "org.localzet.VisualTest",
            "--object-path", "/org/localzet/VisualTest", "--method",
            "org.localzet.VisualTest.FindWindow", app,
        ],
        check=True,
        capture_output=True,
        text=True,
        timeout=5,
    )
    try:
        result = ast.literal_eval(completed.stdout.strip())
    except (SyntaxError, ValueError) as error:
        raise RuntimeError(
            "GNOME returned an invalid visual-test window response"
        ) from error
    if (not isinstance(result, tuple) or len(result) != 1
            or not isinstance(result[0], str)):
        raise RuntimeError("GNOME returned an invalid visual-test window response")
    return result[0] or None


def _shell_window_glass_state(app: str) -> dict:
    if app not in APP_IDS:
        raise RequestError("unsupported application")
    completed = subprocess.run(
        [
            "gdbus", "call", "--session", "--dest", "org.localzet.VisualTest",
            "--object-path", "/org/localzet/VisualTest", "--method",
            "org.localzet.VisualTest.GlassWindowState", app,
        ],
        check=True,
        capture_output=True,
        text=True,
        timeout=5,
    )
    try:
        result = ast.literal_eval(completed.stdout.strip())
    except (SyntaxError, ValueError) as error:
        raise RuntimeError(
            "GNOME returned an invalid glass-state response"
        ) from error
    if (not isinstance(result, tuple) or len(result) != 1
            or not isinstance(result[0], str)):
        raise RuntimeError("GNOME returned an invalid glass-state response")
    try:
        state = json.loads(result[0])
    except json.JSONDecodeError as error:
        raise RuntimeError("GNOME returned invalid glass-state JSON") from error
    if not isinstance(state, dict):
        raise RuntimeError("GNOME returned a non-object glass state")
    return state


def _close_app(app: str) -> dict:
    if app not in APP_IDS:
        raise RequestError("unsupported application")
    completed = subprocess.run(
        [
            "gdbus", "call", "--session", "--dest", "org.localzet.VisualTest",
            "--object-path", "/org/localzet/VisualTest", "--method",
            "org.localzet.VisualTest.CloseWindow", app,
        ],
        check=True,
        capture_output=True,
        text=True,
        timeout=5,
    )
    if completed.stdout.strip() != "(true,)":
        raise RuntimeError(f"GNOME did not request closing the {app} window")

    deadline = time.monotonic() + 15
    while time.monotonic() < deadline:
        if _shell_window_title(app) is None:
            return {"app": app, "closed": True, "ready": True}
        time.sleep(0.25)
    raise TimeoutError(f"{app} window remained visible after close request")


def _wait_window(app: str) -> dict:
    deadline = time.monotonic() + 30
    while time.monotonic() < deadline:
        title = _shell_window_title(app)
        if title:
            return {
                "app": app,
                "title": title,
                "role": "window",
                "ready": True,
                "visible": True,
                "focused": True,
                "workspace_visible": True,
                "source": "gnome-shell",
            }
        time.sleep(0.25)
    raise TimeoutError(f"{app} window was not visible in GNOME")


def _open_app(app: str) -> dict:
    if app == "terminal":
        subprocess.Popen(
            ["ptyxis", "--standalone", "--new-window"],
            close_fds=True,
            start_new_session=True,
        )
    else:
        import gi
        gi.require_version("Gio", "2.0")
        from gi.repository import Gio

        fixtures = prepare_nautilus_icon_fixtures(Path.home()) if app == "files" else []
        info = Gio.DesktopAppInfo.new(APP_IDS[app])
        if info is None or not info.launch([], None):
            raise RuntimeError(f"could not launch allowlisted app: {app}")
    window = _wait_window(app)
    if app == "files":
        time.sleep(2.0)
        window["icon_gallery"] = fixtures
    if app == "terminal":
        profile_uuid = _default_profile_uuid()
        window["profile_uuid"] = profile_uuid
        window["palette"] = _profile_palette_details(profile_uuid)
        window["profile_palette"] = (
            window["palette"]["id"] if window["palette"] else None
        )
    return window


def prepare_nautilus_icon_fixtures(home: Path) -> list[str]:
    for name in NAUTILUS_FIXTURE_FOLDERS:
        (home / name).mkdir(parents=True, exist_ok=True)
    sample = home / "Aurora sample.txt"
    sample.touch(exist_ok=True)
    return [*NAUTILUS_FIXTURE_FOLDERS, sample.name]


def _page_ready(page: str) -> dict:
    tab, marker = PAGES[page]
    window = _wait_window("settings")
    _activate_name((tab,))
    _wait_for_name((marker,))
    return {"page": page, "window": window, "ready": True}


def _apply_theme(theme: str) -> dict:
    _activate_theme(theme)
    expected_wallpaper = (
        f"file:///usr/share/backgrounds/localzet/aurora-{theme}.webp"
    )
    expected_state = {
        "appearance": theme,
        "accent_color": "blue" if theme == "blue" else "purple",
        "color_scheme": "prefer-dark",
        "icon_theme": ICON_THEMES[theme][0],
        "gtk_theme": f"Localzet-Aurora-{theme.title()}",
        "picture_uri": expected_wallpaper,
        "picture_uri_dark": expected_wallpaper,
    }
    expected_palette = f"Aurora {theme.title()}"
    deadline = time.monotonic() + 15
    while time.monotonic() < deadline:
        state = _state()
        palette_ready = (
            state.get("ptyxis_profile_uuid") is None
            or state.get("ptyxis_palette") == expected_palette
        )
        if (all(state.get(key) == value for key, value in expected_state.items())
                and palette_ready):
            return {
                "theme": theme,
                "state": state,
                "window": _wait_window("settings"),
                "ready": True,
            }
        time.sleep(0.25)
    raise TimeoutError(
        f"Aurora {theme.title()} settings did not settle in Appearance: {_state()}"
    )


def _restore() -> dict:
    _activate_name((
        "Восстановить исходные настройки оформления",
        "Восстановить исходный вид",
    ))
    expected_wallpaper = "file:///usr/share/backgrounds/localzet/aurora-black.webp"
    deadline = time.monotonic() + 15
    while time.monotonic() < deadline:
        state = _state()
        if (state["appearance"] == "purple"
                and state["icon_theme"] == "Adwaita"
                and state["gtk_theme"] == "Yaru-dark"
                and state["picture_uri"] == expected_wallpaper
                and state["picture_uri_dark"] == expected_wallpaper
                and state["color_scheme"] == "default"
                and not state["restore_point"]):
            return {"state": state, "window": _wait_window("settings"), "ready": True}
        time.sleep(0.25)
    raise TimeoutError("Appearance restore did not return the saved GNOME values")


def _start_test_media(*, controllable: bool = True) -> dict:
    global TEST_MPRIS_PROCESS
    global TEST_MPRIS_CONTROLLABLE
    if not TEST_MPRIS_SERVICE.is_file() or not Path(
        "/usr/lib/localzet/localzet-visual-test-mode"
    ).is_file():
        raise RuntimeError("test-only MPRIS service is unavailable")
    if TEST_MPRIS_PROCESS and TEST_MPRIS_PROCESS.poll() is None:
        if TEST_MPRIS_CONTROLLABLE is not controllable:
            raise RuntimeError("test-only MPRIS player is already running in another mode")
        return {"started": True, "pid": TEST_MPRIS_PROCESS.pid}
    command = [sys.executable, str(TEST_MPRIS_SERVICE)]
    if not controllable:
        command.append("--no-control")
    TEST_MPRIS_PROCESS = subprocess.Popen(
        command,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        close_fds=True,
        start_new_session=True,
    )
    TEST_MPRIS_CONTROLLABLE = controllable
    return {"started": True, "pid": TEST_MPRIS_PROCESS.pid}


def _stop_test_media() -> dict:
    global TEST_MPRIS_PROCESS
    global TEST_MPRIS_CONTROLLABLE
    process = TEST_MPRIS_PROCESS
    if not process:
        return {"stopped": True, "was_running": False}
    if process.poll() is None:
        process.terminate()
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=5)
    TEST_MPRIS_PROCESS = None
    TEST_MPRIS_CONTROLLABLE = None
    return {"stopped": True, "was_running": True}


def _wait_for_media_fragment(
    fragment: str, *, present: bool = True, playback_status: str = "Playing",
) -> dict:
    """Check Shell's rendered media island state through the isolated test bus."""
    deadline = time.monotonic() + 10
    last_state = None
    while time.monotonic() < deadline:
        last_state = _media_popup_state()
        island = last_state.get("island")
        controls = last_state.get("controls")
        if present:
            title = island.get("title") if isinstance(island, dict) else None
            title_matches = (
                isinstance(title, str)
                and (title == fragment or title.startswith(f"{fragment} "))
            )
            found = (
                isinstance(island, dict)
                and island.get("visible") is True
                and title_matches
                and isinstance(controls, dict)
                and controls.get("identity") == "Localzet Test Player"
                and controls.get("playbackStatus") == playback_status
                and controls.get("title") == title
                and island.get("accessibleName") == f"Сейчас воспроизводится: {title}"
            )
        else:
            found = (
                isinstance(island, dict)
                and island.get("visible") is False
                and controls is None
            )
        if found:
            return {
                "fragment": fragment,
                "visible": present,
                "island": island,
                "ready": True,
            }
        time.sleep(0.25)
    raise TimeoutError(
        f"media island state did not settle for {fragment}: {last_state}"
    )


def _wait_test_media() -> dict:
    return _wait_for_media_fragment("Aurora Visual Track")


def _wait_media_paused() -> dict:
    _wait_for_media_fragment("Aurora Visual Track", playback_status="Paused")
    return _wait_media_status("Paused")


def _wait_media_playing() -> dict:
    _wait_for_media_fragment("Aurora Visual Track")
    return _wait_media_status("Playing")


def _wait_media_next_track() -> dict:
    return _wait_media_status("Playing", title="Aurora Visual Track 2")


def _wait_media_gone() -> dict:
    return _wait_for_media_fragment("Aurora Visual Track", present=False)


def _media_popup_state() -> dict:
    completed = subprocess.run(
        [
            "gdbus", "call", "--session", "--dest", "org.localzet.VisualTest",
            "--object-path", "/org/localzet/VisualTest", "--method",
            "org.localzet.VisualTest.PopupState", "media",
        ],
        check=True, capture_output=True, text=True, timeout=5,
    )
    try:
        response = ast.literal_eval(completed.stdout.strip())
        state = json.loads(response[0])
    except (SyntaxError, ValueError, TypeError, IndexError) as error:
        raise RuntimeError("GNOME returned an invalid media popup state") from error
    if not isinstance(state, dict) or not state.get("available"):
        raise RuntimeError("GNOME media popup is unavailable")
    return state


def _wait_media_status(status: str, *, title: str | None = None) -> dict:
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        controls = _media_popup_state().get("controls")
        if (isinstance(controls, dict)
                and controls.get("playbackStatus") == status
                and controls.get("identity") == "Localzet Test Player"
                and (title is None or controls.get("title") == title)):
            return {
                "status": status,
                "title": controls.get("title"),
                "identity": controls.get("identity"),
                "ready": True,
            }
        time.sleep(0.25)
    raise TimeoutError(f"media playback did not reach {status}: {_media_popup_state()}")


def _wait_media_control_state(state: str) -> dict:
    expected = state == "enabled"
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        popup = _media_popup_state()
        controls = popup.get("controls")
        if isinstance(controls, dict) and all(
            controls.get(name) is expected
            for name in ("canControl", "previous", "playPause", "next")
        ) and controls.get("playerDesktopId") == "localzet-test-player.desktop" \
                and controls.get("playerIconResolved") is True:
            return {"state": state, "controls": controls, "ready": True}
        time.sleep(0.25)
    raise TimeoutError(f"media controls did not become {state}: {_media_popup_state()}")


def _select_media_control(control: str) -> dict:
    if control not in MEDIA_CONTROLS:
        raise RequestError("unsupported media control")
    completed = subprocess.run(
        [
            "gdbus", "call", "--session", "--dest", "org.localzet.VisualTest",
            "--object-path", "/org/localzet/VisualTest", "--method",
            "org.localzet.VisualTest.MediaControl", control,
        ],
        check=False, capture_output=True, text=True, timeout=5,
    )
    if completed.returncode != 0:
        detail = completed.stderr.strip() or completed.stdout.strip()
        raise RuntimeError(f"GNOME media control call failed: {detail}")
    response = completed.stdout.strip()
    if response not in {"(true,)", "(false,)"}:
        raise RuntimeError("GNOME returned an invalid media control response")
    return {"control": control, "requested": response == "(true,)", "ready": True}


def _wait_popup(popup: str) -> dict:
    control_groups = POPUPS[popup]
    deadline = time.monotonic() + 15
    while time.monotonic() < deadline:
        visible = []
        for alternatives in control_groups:
            name = next(
                (name for name in alternatives if _showing_name_fragment(name)),
                None,
            )
            if name is None:
                break
            visible.append(name)
        if len(visible) == len(control_groups):
            return {"popup": popup, "visible_controls": visible, "ready": True}
        time.sleep(0.25)
    last_visible = []
    for node in _accessible_nodes():
        if _is_showing(node):
            name = _node_name(node).strip()
            if name and name not in last_visible:
                last_visible.append(name)
            if len(last_visible) >= 30:
                break
    raise TimeoutError(
        f"GNOME {popup} popup is not accessible; visible accessible names: "
        f"{last_visible}"
    )


def _open_popup(popup: str) -> dict:
    methods = {
        "launcher": "OpenLauncher",
        "quick_settings": "OpenQuickSettings",
        "media": "OpenMediaCapsule",
    }
    method = methods.get(popup)
    if method is None:
        raise RequestError("unsupported shell popup action")
    completed = subprocess.run(
        [
            "gdbus", "call", "--session", "--dest", "org.localzet.VisualTest",
            "--object-path", "/org/localzet/VisualTest", "--method",
            f"org.localzet.VisualTest.{method}",
        ],
        check=True,
        capture_output=True,
        text=True,
        timeout=5,
    )
    if completed.stdout.strip() != "(true,)":
        raise RuntimeError(f"GNOME {popup} menu did not report an open state")
    deadline = time.monotonic() + 5
    state = {}
    while time.monotonic() < deadline:
        state = _shell_popup_state(popup)
        if (state.get("available") is True
                and state.get("is_open") is True
                and state.get("visible") is True):
            return {
                "popup": popup,
                "ready": True,
                "action": method,
                "popup_state": state,
            }
        time.sleep(0.1)
    raise RuntimeError(f"GNOME {popup} menu did not become visible: {state}")


def _shell_popup_state(popup: str) -> dict:
    completed = subprocess.run(
        [
            "gdbus", "call", "--session", "--dest", "org.localzet.VisualTest",
            "--object-path", "/org/localzet/VisualTest", "--method",
            "org.localzet.VisualTest.PopupState", popup,
        ],
        check=True,
        capture_output=True,
        text=True,
        timeout=5,
    )
    response = ast.literal_eval(completed.stdout.strip())
    if not isinstance(response, tuple) or len(response) != 1:
        raise RuntimeError("GNOME popup state returned an invalid D-Bus tuple")
    state = json.loads(response[0])
    if not isinstance(state, dict):
        raise RuntimeError("GNOME popup state did not return an object")
    return state


def _send_notification() -> None:
    result = subprocess.run(
        [
            "notify-send", "--app-name=Localzet", "--expire-time=60000",
            "Localzet Aurora notification", "Aurora visual capture",
        ],
        capture_output=True,
        text=True,
        check=False,
        timeout=5,
    )
    if result.returncode != 0:
        detail = result.stderr.strip() or result.stdout.strip() or "no diagnostic"
        raise RuntimeError(
            f"notify-send exited with status {result.returncode}: {detail}"
        )


def _desktop_ready() -> dict:
    state = _state()
    wallpaper = urlparse(state["picture_uri"])
    if wallpaper.scheme != "file" or not Path(unquote(wallpaper.path)).is_file():
        raise RuntimeError("desktop wallpaper is missing or is not a local file")
    dock_launcher = _wait_for_dock_launcher()
    return {
        "scene": "desktop",
        "ready": True,
        "wallpaper_uri": state["picture_uri"],
        "icon_theme": state["icon_theme"],
        "dock_launcher": _node_name(dock_launcher),
    }


def _application_icon_resolution(desktop_path: Path, lookup, theme_root: Path) -> dict:
    result = {
        "desktop": desktop_path.name, "icon": "", "resolved": None, "uses_upstream": False,
    }
    if not desktop_path.is_file():
        return {**result, "problem": "missing-desktop-entry"}
    entry = configparser.ConfigParser(interpolation=None)
    entry.read(desktop_path, encoding="utf-8")
    icon = entry.get("Desktop Entry", "Icon", fallback="")
    result["icon"] = icon
    if not icon:
        return {**result, "problem": "missing-icon-key"}
    resolved = lookup(icon)
    result["resolved"] = str(resolved) if resolved is not None else None
    if resolved is None:
        return {**result, "problem": "unresolved-icon"}
    if resolved.is_relative_to(theme_root):
        return {**result, "problem": "local-icon-instead-of-upstream"}
    return {**result, "uses_upstream": True}


def _icon_resolution() -> dict:
    import gi
    gi.require_version("Gtk", "4.0")
    from gi.repository import Gdk, Gio, Gtk

    Gtk.init()
    display = Gdk.Display.get_default()
    if display is None:
        raise RuntimeError("GTK has no graphical display")
    theme_name = Gio.Settings.new("org.gnome.desktop.interface").get_string("icon-theme")
    theme = Gtk.IconTheme.new()
    theme.set_search_path(["/usr/share/icons"])
    theme.set_theme_name(theme_name)
    appearance = _settings("com.localzet.shell").get_string("appearance")
    expected_icon_theme, expected_upstream_root = ICON_THEMES.get(
        appearance, ICON_THEMES["blue"],
    )
    icon_root = Path("/usr/share/icons") / theme_name
    icon_files = sorted(icon_root.rglob("*.svg"))
    local = []
    missing = []
    for path in icon_files:
        paintable = theme.lookup_icon(
            path.stem, None, 32, 1, Gtk.TextDirection.LTR,
            Gtk.IconLookupFlags.NONE,
        )
        resolved_file = paintable.get_file() if paintable else None
        resolved = Path(resolved_file.get_path()) if resolved_file else None
        if resolved is None or not resolved.is_relative_to(icon_root):
            missing.append(path.stem)
        else:
            local.append({"name": path.stem, "resolved": str(resolved)})

    places = []
    for icon_name in UPSTREAM_PLACES:
        paintable = theme.lookup_icon(
            icon_name, None, 32, 1, Gtk.TextDirection.LTR,
            Gtk.IconLookupFlags.NONE,
        )
        icon_file = paintable.get_file() if paintable else None
        resolved = Path(icon_file.get_path()) if icon_file else None
        uses_upstream = bool(
            resolved and any(resolved.is_relative_to(root) for root in UPSTREAM_ICON_ROOTS)
        )
        uses_expected_upstream = bool(
            resolved and resolved.is_relative_to(expected_upstream_root)
        )
        places.append({
            "name": icon_name,
            "resolved": str(resolved) if resolved else None,
            "uses_upstream": uses_upstream,
            "uses_expected_upstream": uses_expected_upstream,
        })

    def lookup_application_icon(icon_name: str) -> Path | None:
        if not theme.has_icon(icon_name):
            return None
        paintable = theme.lookup_icon(
            icon_name, None, 32, 1, Gtk.TextDirection.LTR,
            Gtk.IconLookupFlags.NONE,
        )
        icon_file = paintable.get_file() if paintable else None
        icon_path = icon_file.get_path() if icon_file else None
        return Path(icon_path) if icon_path else None

    upstream = []
    for desktop_path in (
        Path("/usr/share/applications/org.gnome.Nautilus.desktop"),
        Path("/usr/share/applications/org.gnome.Epiphany.desktop"),
        Path("/usr/share/applications/org.gnome.Ptyxis.desktop"),
        Path("/usr/share/applications/org.gnome.Calculator.desktop"),
        Path("/usr/share/applications/org.gnome.TextEditor.desktop"),
    ):
        upstream.append(
            _application_icon_resolution(desktop_path, lookup_application_icon, icon_root)
        )
    failures = []
    if theme_name != expected_icon_theme:
        failures.append(f"theme={theme_name!r}, expected={expected_icon_theme!r}")
    if missing:
        failures.append(f"local icons unresolved: {missing}")
    failures.extend(
        f"place {item['name']} resolved to {item['resolved']!r}, expected {expected_upstream_root}"
        for item in places if not item.get("uses_expected_upstream")
    )
    failures.extend(
        f"application {item['desktop']}: {item['problem']}, "
        f"icon={item['icon']!r}, resolved={item['resolved']!r}; expected upstream icon"
        for item in upstream if not item.get("uses_upstream")
    )
    result = {
        "passed": not failures,
        "failures": failures,
        "theme": theme_name,
        "appearance": appearance,
        "expected_upstream": str(expected_upstream_root),
        "local_icons": len(local),
        "missing_local": missing,
        "places": places,
        "upstream": upstream,
        "resolved": local,
    }
    if failures:
        raise RuntimeError(json.dumps(result, ensure_ascii=False, sort_keys=True))
    return result


def dispatch(operation: str, arguments: dict[str, str]) -> dict:
    if operation == "state":
        return _state()
    if operation == "installer_stage_test":
        return _installer_stage_test(arguments["stage"])
    if operation == "installer_prepare_test":
        return _installer_prepare_test()
    if operation == "installer_review_state":
        return _installer_review_state()
    if operation == "installer_action":
        return _installer_action(arguments["action"], arguments["page"])
    if operation == "installer_inspect":
        return _installer_inspect(arguments["page"])
    if operation == "installer_select":
        return _installer_select(arguments["page"], arguments["option"])
    if operation == "prime_restore_source":
        wallpaper = "file:///usr/share/backgrounds/localzet/aurora-black.webp"
        for key, value in (
            ("picture-uri", wallpaper),
            ("picture-uri-dark", wallpaper),
        ):
            _set_string("org.gnome.desktop.background", key, value)
        for key, value in (
            ("icon-theme", "Adwaita"),
            ("gtk-theme", "Yaru-dark"),
            ("accent-color", "blue"),
            ("color-scheme", "default"),
        ):
            _set_string("org.gnome.desktop.interface", key, value)
        _set_string("com.localzet.shell", "appearance", "purple")
        return {"state": _state(), "ready": True}
    if operation == "open_app":
        return _open_app(arguments["app"])
    if operation == "close_app":
        return _close_app(arguments["app"])
    if operation == "wait_window":
        return _wait_window(arguments["app"])
    if operation == "glass_state":
        return _shell_window_glass_state(arguments["app"])
    if operation == "open_page":
        return _page_ready(arguments["page"])
    if operation == "select_theme":
        return _apply_theme(arguments["theme"])
    if operation == "restore":
        return _restore()
    if operation == "set_display_scale":
        return _set_display_scale(arguments["scale"])
    if operation == "restore_display_scale":
        return _restore_display_scale()
    if operation == "desktop_ready":
        ready_windows = [
            window for app in WINDOW_NAMES
            if (window := _find_window(app)) is not None
        ]
        if ready_windows:
            raise RuntimeError(f"desktop still has app windows: {ready_windows}")
        return _desktop_ready()
    if operation == "wait_popup":
        return _wait_popup(arguments["popup"])
    if operation == "open_popup":
        return _open_popup(arguments["popup"])
    if operation == "start_test_media":
        return _start_test_media()
    if operation == "start_test_media_uncontrollable":
        return _start_test_media(controllable=False)
    if operation == "stop_test_media":
        return _stop_test_media()
    if operation == "wait_test_media":
        return _wait_test_media()
    if operation == "wait_media_paused":
        return _wait_media_paused()
    if operation == "wait_media_playing":
        return _wait_media_playing()
    if operation == "wait_media_next_track":
        return _wait_media_next_track()
    if operation == "wait_media_gone":
        return _wait_media_gone()
    if operation == "media_control":
        return _select_media_control(arguments["control"])
    if operation == "wait_media_control_state":
        return _wait_media_control_state(arguments["state"])
    if operation == "notify":
        _send_notification()
        return {"sent": True, "popup": "notification"}
    if operation == "icon_resolution":
        return _icon_resolution()
    if operation == "shell_logs":
        result = subprocess.run(
            ["journalctl", "--user", "-b", "--no-pager", "--output=cat"],
            check=True, capture_output=True, text=True, timeout=15,
        )
        errors = [line for line in result.stdout.splitlines() if "JS ERROR:" in line]
        return {"js_errors": errors, "count": len(errors), "passed": not errors}
    raise RequestError("unsupported operation")


def _write_all(descriptor: int, payload: bytes) -> None:
    offset = 0
    while offset < len(payload):
        offset += os.write(descriptor, payload[offset:])


def serve(descriptor: int) -> None:
    greeting = {
        "event": "ready",
        "protocol": PROTOCOL,
        "session_type": os.environ.get("XDG_SESSION_TYPE", ""),
        "wayland": bool(os.environ.get("WAYLAND_DISPLAY")),
    }
    _write_all(descriptor, json.dumps(greeting, separators=(",", ":")).encode() + b"\n")
    buffer = bytearray()
    while True:
        readable, _, _ = select.select([descriptor], [], [], 1)
        if not readable:
            continue
        chunk = os.read(descriptor, 4096)
        if not chunk:
            return
        buffer.extend(chunk)
        if len(buffer) > MAX_LINE:
            raise RequestError("request exceeds protocol limit")
        while b"\n" in buffer:
            line, _, remainder = buffer.partition(b"\n")
            buffer = bytearray(remainder)
            request_id = None
            try:
                request_id, operation, arguments = validate_request(json.loads(line))
                response = {
                    "id": request_id,
                    "ok": True,
                    "result": dispatch(operation, arguments),
                }
            except Exception as error:
                response = {
                    "id": request_id,
                    "ok": False,
                    "error": str(error)[:1000],
                }
            payload = json.dumps(response, ensure_ascii=False, separators=(",", ":"))
            _write_all(descriptor, payload.encode("utf-8") + b"\n")


def main() -> int:
    while True:
        try:
            if PORT.exists():
                descriptor = os.open(PORT, os.O_RDWR | os.O_NONBLOCK | os.O_CLOEXEC)
                try:
                    serve(descriptor)
                finally:
                    os.close(descriptor)
        except (OSError, RequestError) as error:
            print(f"Localzet visual test agent: {error}", flush=True)
        time.sleep(1)


if __name__ == "__main__":
    raise SystemExit(main())

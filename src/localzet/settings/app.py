"""Localzet Settings: native GTK4/libadwaita app, not an installer.

The only actions here launch predefined unprivileged system applications.
Not-yet-implemented modules have informational rows, never fake switches.
"""
from __future__ import annotations

from pathlib import Path
import sys
import os
import shutil
from localzet.settings.appearance import (
    AppearanceError,
    EXTENSION_SCHEMA,
    apply_appearance,
    apply_layout,
    current_appearance,
    current_layout,
    restore_point_available,
    restore_appearance,
)
from localzet.settings.core import (
    load_modules,
    nvidia_runtime_status,
    status_label,
    system_info,
)
from localzet.settings.power import (
    active_profile_index,
    profile_choices,
    profile_status,
    set_active_profile,
)


SETTINGS_PAGES = {"home", "appearance", "modules", "system"}
NAVIGATION_ICONS = (
    "go-home-symbolic",
    "preferences-desktop-appearance-symbolic",
    "application-x-addon-symbolic",
    "preferences-system-details-symbolic",
)


def _icon_theme_fallback(current_theme, adwaita_theme) -> str | None:
    if all(current_theme.has_icon(name) for name in NAVIGATION_ICONS):
        return None
    if all(adwaita_theme.has_icon(name) for name in NAVIGATION_ICONS):
        return "Adwaita"
    return None


def _desktop_app_info(desktop_app_info_type, desktop_id):
    try:
        return desktop_app_info_type.new(desktop_id)
    except TypeError:
        # PyGObject raises when an optional desktop entry is missing.
        return None


def _appearance_scope_summary(appearance: str, shell_active: bool) -> str:
    title = appearance.title()
    if shell_active:
        return (
            f"Активна Aurora {title}. Обои, значки и панель Localzet; "
            "User Themes не требуется."
        )
    return f"Aurora {title} выбрана; Localzet Shell не активен, панель не меняется."


def _page_argument(arguments: list[str]) -> str | None:
    if arguments in ([], ["--help"], ["-h"]):
        return "home"
    if len(arguments) == 2 and arguments[0] == "--page" and arguments[1] in SETTINGS_PAGES:
        return arguments[1]
    raise ValueError("Использование: localzet-settings [--page home|appearance|modules|system]")


def _settings_stylesheet_path(
    module_file: Path = Path(__file__),
    installed_path: Path = Path("/usr/share/localzet/styles/settings.css"),
) -> Path | None:
    checkout_path = Path(module_file).resolve().parents[3] / "apps/localzet-settings/settings.css"
    return next((path for path in (checkout_path, installed_path) if path.is_file()), None)


def _window_size(width: int, height: int, scale: int = 1) -> tuple[int, int]:
    logical_width = max(1, width // max(scale, 1))
    logical_height = max(1, height // max(scale, 1))
    dock_clearance = 96
    top_panel_height = 32
    return (
        min(930, max(640, logical_width - 80)),
        min(
            960,
            max(1, logical_height - top_panel_height - 2 * dock_clearance),
        ),
    )


def _extension_info_is_healthy(info: dict[str, object]) -> bool:
    return info.get("enabled") is True and not info.get("error")


def _game_launch_option(gamemode_available: bool) -> str:
    wrapper = "gamemoderun " if gamemode_available else ""
    return f"localzet-game-run --profile performance -- {wrapper}%command%"


def _localzet_shell_is_healthy(Gio, GLib) -> bool:
    try:
        proxy = Gio.DBusProxy.new_for_bus_sync(
            Gio.BusType.SESSION,
            Gio.DBusProxyFlags.NONE,
            None,
            "org.gnome.Shell.Extensions",
            "/org/gnome/Shell/Extensions",
            "org.gnome.Shell.Extensions",
            None,
        )
        response = proxy.call_sync(
            "GetExtensionInfo",
            GLib.Variant("(s)", ("localzet-shell@localzet.com",)),
            Gio.DBusCallFlags.NONE,
            2000,
            None,
        )
        return _extension_info_is_healthy(response.unpack()[0])
    except Exception:
        return False


def main() -> int:
    try:
        import gi
        gi.require_version("Adw", "1")
        gi.require_version("GioUnix", "2.0")
        gi.require_version("Gtk", "4.0")
        from gi.repository import Adw, Gdk, Gio, GioUnix, GLib, Gtk
    except (ImportError, ValueError) as exc:
        print(f"Localzet Settings requires GTK4, libadwaita and python3-gi: {exc}", file=sys.stderr)
        return 2

    # Aurora variants are dark; Adwaita follows the user's preferred dark mode.
    Adw.StyleManager.get_default().set_color_scheme(Adw.ColorScheme.FORCE_DARK)
    display = Gdk.Display.get_default()
    if display is not None:
        current_icon_theme = Gtk.IconTheme.get_for_display(display)
        adwaita_icon_theme = Gtk.IconTheme.new()
        adwaita_icon_theme.set_search_path(["/usr/share/icons"])
        adwaita_icon_theme.set_theme_name("Adwaita")
        if _icon_theme_fallback(current_icon_theme, adwaita_icon_theme):
            # Keep fallback local to this process; never rewrite the user's theme setting.
            Gtk.Settings.get_for_display(display).set_property(
                "gtk-icon-theme-name", "Adwaita",
            )

    class SettingsApp(Adw.Application):
        def __init__(self):
            super().__init__(
                application_id="com.localzet.Settings",
                flags=Gio.ApplicationFlags.HANDLES_COMMAND_LINE,
            )
            self.window = None
            self.stack = None
            self.requested_page = "home"
            self._power_proxy = None
            self._power_profile_ids = ()
            self._power_dropdown = None
            self._power_status = None
            self._power_syncing = False

        def do_command_line(self, command_line):
            arguments = list(command_line.get_arguments())[1:]
            if arguments in (["--help"], ["-h"]):
                command_line.print_literal(
                    "Usage: localzet-settings [--page home|appearance|modules|system]\n"
                )
                if not command_line.get_is_remote():
                    self.quit()
                return 0
            try:
                self.requested_page = _page_argument(arguments)
            except ValueError as error:
                command_line.printerr_literal(f"{error}\n")
                return 2
            self.activate()
            if self.stack:
                self.stack.set_visible_child_name(self.requested_page)
            return 0

        def _start(self, command: list[str]) -> None:
            try:
                Gio.Subprocess.new(command, Gio.SubprocessFlags.NONE)
            except Exception as error:
                self.toasts.add_toast(Adw.Toast.new(f"Не удалось открыть приложение: {error}"))

        def _row(self, title: str, detail: str, command: list[str] | None = None):
            row = Adw.ActionRow(title=title, subtitle=detail)
            if command:
                button = Gtk.Button(icon_name="go-next-symbolic")
                button.add_css_class("flat")
                button.set_valign(Gtk.Align.CENTER)
                button.set_tooltip_text("Открыть")
                button.connect("clicked", lambda _button, args=command: self._start(args))
                row.add_suffix(button)
                row.set_activatable_widget(button)
            return row

        def _power_property(self, name: str):
            if not self._power_proxy:
                return None
            value = self._power_proxy.get_cached_property(name)
            return value.unpack() if value else None

        def _refresh_power_profiles(self):
            choices = profile_choices(self._power_property("Profiles"))
            active = self._power_property("ActiveProfile")
            if self._power_dropdown and choices:
                index = active_profile_index(choices, active)
                self._power_syncing = True
                self._power_dropdown.set_selected(
                    index if index >= 0 else Gtk.INVALID_LIST_POSITION
                )
                self._power_syncing = False
            if self._power_status:
                self._power_status.set_subtitle(profile_status(
                    active,
                    self._power_property("PerformanceDegraded"),
                    self._power_property("PerformanceInhibited"),
                ))

        def _select_power_profile(self, dropdown, _property):
            if self._power_syncing or not self._power_proxy:
                return
            index = dropdown.get_selected()
            if index >= len(self._power_profile_ids):
                return
            profile = self._power_profile_ids[index]
            if profile == self._power_property("ActiveProfile"):
                return
            try:
                set_active_profile(self._power_proxy, profile, Gio, GLib)
            except (GLib.Error, RuntimeError, ValueError) as error:
                detail = getattr(error, "message", str(error))
                self.toasts.add_toast(Adw.Toast.new(
                    f"Не удалось изменить режим питания: {detail}"
                ))
                self._refresh_power_profiles()

        def _power_profiles_page(self):
            group = Adw.PreferencesGroup(
                title="Питание",
                description="Доступные режимы определяются драйверами и возможностями устройства.",
            )
            try:
                self._power_proxy = Gio.DBusProxy.new_for_bus_sync(
                    Gio.BusType.SYSTEM,
                    Gio.DBusProxyFlags.NONE,
                    None,
                    "org.freedesktop.UPower.PowerProfiles",
                    "/org/freedesktop/UPower/PowerProfiles",
                    "org.freedesktop.UPower.PowerProfiles",
                    None,
                )
            except GLib.Error:
                self._power_proxy = None
            choices = profile_choices(self._power_property("Profiles"))
            if self._power_proxy and choices:
                self._power_profile_ids = tuple(profile for profile, _label in choices)
                dropdown = Gtk.DropDown.new_from_strings(
                    [label for _profile, label in choices]
                )
                dropdown.set_valign(Gtk.Align.CENTER)
                dropdown.set_tooltip_text("Режим энергопотребления системы")
                self._power_dropdown = dropdown
                row = Adw.ActionRow(title="Режим энергопотребления")
                row.add_suffix(dropdown)
                group.add(row)
                self._power_status = Adw.ActionRow(title="Состояние устройства")
                group.add(self._power_status)
                dropdown.connect("notify::selected", self._select_power_profile)
                self._power_proxy.connect(
                    "g-properties-changed",
                    lambda *_args: self._refresh_power_profiles(),
                )
                self._refresh_power_profiles()
            else:
                group.add(self._row(
                    "Режимы устройства недоступны",
                    "Можно открыть системные параметры питания.",
                    ["gnome-control-center", "power"],
                ))
            return group

        def _appearance_wallpaper(self, appearance: str) -> Path | None:
            candidates = (
                Path(__file__).resolve().parents[3] / "assets/wallpapers" / f"aurora-{appearance}.webp",
                Path("/usr/share/backgrounds/localzet") / f"aurora-{appearance}.webp",
            )
            return next((path for path in candidates if path.is_file()), None)

        def _appearance_preview_paintable(self, appearance: str):
            wallpaper = self._appearance_wallpaper(appearance)
            if not wallpaper:
                return None
            try:
                return Gdk.Texture.new_from_filename(str(wallpaper))
            except (GLib.Error, OSError):
                return None

        def _layout_preview(self, layout: str, paintable):
            picture = Gtk.Picture()
            if paintable:
                picture.set_paintable(paintable)
            else:
                picture.add_css_class("localzet-layout-preview-placeholder")
            picture.set_content_fit(Gtk.ContentFit.COVER)
            picture.set_size_request(120, 68)
            picture.set_can_shrink(True)
            picture.set_overflow(Gtk.Overflow.HIDDEN)
            picture.set_tooltip_text(f"Предпросмотр раскладки {layout}")
            picture.update_property(
                [Gtk.AccessibleProperty.LABEL],
                [f"Предпросмотр раскладки {layout}"],
            )
            picture.add_css_class("localzet-layout-preview-wallpaper")

            overlay = Gtk.Overlay()
            overlay.set_child(picture)
            dock = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=3)
            dock.add_css_class("localzet-layout-preview-dock")
            dock.add_css_class(f"localzet-layout-preview-dock-{layout}")
            icon_size = 17 if layout == "macos" else 14
            for desktop_id in (
                "org.gnome.Nautilus.desktop",
                "org.gnome.Ptyxis.desktop",
                "org.gnome.Calculator.desktop",
            ):
                desktop_app = _desktop_app_info(GioUnix.DesktopAppInfo, desktop_id)
                icon = desktop_app.get_icon() if desktop_app else None
                image = Gtk.Image.new_from_gicon(icon) if icon else Gtk.Image.new_from_icon_name(
                    "applications-utilities-symbolic"
                )
                image.set_pixel_size(icon_size)
                image.add_css_class("localzet-layout-preview-app-icon")
                dock.append(image)
            dock.set_valign(Gtk.Align.END)
            dock.set_margin_bottom(4)
            if layout == "windows":
                dock.set_halign(Gtk.Align.FILL)
                dock.set_hexpand(True)
                dock.set_margin_start(3)
                dock.set_margin_end(3)
            else:
                dock.set_halign(Gtk.Align.CENTER)
            overlay.add_overlay(dock)

            frame = Gtk.Frame()
            frame.add_css_class("localzet-layout-preview-frame")
            frame.set_child(overlay)
            return frame

        def _refresh_layout_previews(self, appearance: str):
            paintable = self._appearance_preview_paintable(appearance)
            for preview in self._layout_previews:
                if paintable:
                    preview.set_paintable(paintable)
                    preview.remove_css_class("localzet-layout-preview-placeholder")
                else:
                    preview.set_paintable(None)
                    preview.add_css_class("localzet-layout-preview-placeholder")

        def _overview_page(self):
            page = Adw.PreferencesPage()
            system = Adw.PreferencesGroup(
                title="Localzet OS",
                description="Ваше пространство. Ваши правила.",
            )
            system.add_css_class("localzet-summary")
            for name, subtitle, command in (
                ("Сеть", "Wi-Fi, Ethernet и сетевые подключения", ["gnome-control-center", "network"]),
                ("Мониторы", "Разрешение, расположение и масштабирование", ["gnome-control-center", "display"]),
                ("Звук", "Устройства ввода и вывода", ["gnome-control-center", "sound"]),
            ):
                system.add(self._row(name, subtitle, command))
            page.add(system)
            page.add(self._power_profiles_page())
            apps = Adw.PreferencesGroup(title="Приложения")
            apps.add(self._row("Файлы", "Папки и накопители", ["nautilus"]))
            apps.add(self._row("Терминал", "Командная строка", ["ptyxis"]))
            apps.add(self._row("Windows-приложения", "Localzet Windows Runtime · Wine", ["localzet-windows"]))
            phone = Adw.PreferencesGroup(title="Localzet Connect")
            client = Path("/usr/bin/nectarlink-desktop")
            status = "Android · NectarLink" if client.is_file() and os.access(client, os.X_OK) else "Настроить связь с Android"
            phone.add(self._row("Связь с телефоном", status, ["localzet-connect"]))
            page.add(apps)
            page.add(phone)
            return page

        def _modules_page(self):
            page = Adw.PreferencesPage()
            group = Adw.PreferencesGroup(
                title="Модули Localzet OS",
                description="Каталог возможностей. Установка появится после проверки системного backend.",
            )
            root = Path(__file__).resolve().parents[3]
            options = (Path("/opt/localzet-os/config/modules"), root / "config/modules")
            catalog = next((path for path in options if path.is_dir()), None)
            if catalog:
                try:
                    for module in load_modules(catalog):
                        group.add(self._row(
                            f"{module.title} · {status_label(module.status)}",
                            module.description,
                        ))
                except (OSError, ValueError) as error:
                    group.add(self._row("Каталог недоступен", str(error)))
            else:
                group.add(self._row("Каталог недоступен", "Не найдены описания модулей"))
            page.add(group)

            game_group = Adw.PreferencesGroup(
                title="Игровой запуск",
                description=(
                    "Добавьте параметр для конкретной игры в свойствах Steam. "
                    "Профиль производительности действует только во время игры."
                ),
            )
            launch_option = _game_launch_option(shutil.which("gamemoderun") is not None)
            row = Adw.ActionRow(
                title="Параметр запуска игры",
                subtitle=launch_option,
            )
            copy = Gtk.Button(label="Копировать")
            copy.set_valign(Gtk.Align.CENTER)
            copy.set_tooltip_text("Скопировать параметр в буфер обмена")
            copy.connect(
                "clicked",
                lambda _button, value=launch_option: self._copy_text(value),
            )
            row.add_suffix(copy)
            game_group.add(row)
            page.add(game_group)
            return page

        def _copy_text(self, value: str):
            display = Gdk.Display.get_default()
            if display is None:
                self.toasts.add_toast(Adw.Toast.new("Буфер обмена недоступен"))
                return
            display.get_clipboard().set_content(Gdk.ContentProvider.new_for_value(value))
            self.toasts.add_toast(Adw.Toast.new("Параметр запуска скопирован"))

        def _system_page(self):
            page = Adw.PreferencesPage()
            data = system_info()
            group = Adw.PreferencesGroup(
                title="О системе", description="Только чтение, без телеметрии",
            )
            rows = (
                ("Система", data.system),
                ("Ядро Linux", data.kernel),
                ("Архитектура", data.architecture),
                ("Процессор", data.processor_model),
                ("Логических процессоров", data.processors),
                ("Оперативная память", data.memory),
                ("Графика", data.graphics),
                ("Аккумулятор", data.battery),
                ("Звук", data.audio),
                ("Камеры", data.cameras),
                ("Системный диск", data.root_storage),
            )
            for name, value in rows:
                group.add(self._row(name, value))
            if data.nvidia_present:
                nvidia_status = Adw.ActionRow(
                    title="Состояние NVIDIA", subtitle="Проверка NVML…",
                )
                group.add(nvidia_status)
                self._probe_nvidia_runtime(nvidia_status)
            page.add(group)
            return page

        def _probe_nvidia_runtime(self, row):
            executable = shutil.which("nvidia-smi")
            if not executable:
                row.set_subtitle("nvidia-smi не установлен")
                return
            try:
                process = Gio.Subprocess.new(
                    [executable, "--query-gpu=driver_version", "--format=csv,noheader"],
                    Gio.SubprocessFlags.STDOUT_PIPE | Gio.SubprocessFlags.STDERR_PIPE,
                )
            except GLib.Error:
                row.set_subtitle("Не удалось запустить проверку NVIDIA")
                return

            state = {"timed_out": False, "timeout_source": 0}

            def timed_out():
                state["timed_out"] = True
                state["timeout_source"] = 0
                try:
                    process.force_exit()
                except GLib.Error:
                    pass
                row.set_subtitle("Проверка NVIDIA превысила лимит 2 с")
                return GLib.SOURCE_REMOVE

            def completed(command, result):
                if state["timeout_source"]:
                    GLib.source_remove(state["timeout_source"])
                    state["timeout_source"] = 0
                if state["timed_out"]:
                    return
                try:
                    _communicated, stdout, stderr = command.communicate_utf8_finish(result)
                    success = command.get_successful()
                except GLib.Error:
                    row.set_subtitle("Не удалось получить ответ NVIDIA NVML")
                    return
                row.set_subtitle(
                    nvidia_runtime_status(success, stdout or "", stderr or "")
                )

            state["timeout_source"] = GLib.timeout_add(2000, timed_out)
            process.communicate_utf8_async(None, None, completed)

        def _appearance_page(self):
            page = Adw.PreferencesPage()
            current = current_appearance()
            self._appearance_buttons = {}
            group = Adw.PreferencesGroup(
                title="Aurora",
                description="Выберите одну из трёх утверждённых тёмных тем.",
            )
            choices = (
                ("blue", "Aurora Blue", "Сине-графитовые поверхности и голубые акценты"),
                ("purple", "Aurora Purple", "Сливовые поверхности и мягкие фиолетовые акценты"),
                ("black", "Aurora Black", "Почти чёрные поверхности и приглушённый фиолетовый акцент"),
            )
            for key, title, detail in choices:
                row = self._row(title, detail)
                selected = key == current
                button = Gtk.Button(label="Выбрано" if selected else "Применить")
                button.add_css_class("suggested-action" if selected else "flat")
                button.set_valign(Gtk.Align.CENTER)
                button.set_tooltip_text(
                    f"Текущая тема {title}" if selected else f"Применить тему {title}"
                )
                button.update_property(
                    [Gtk.AccessibleProperty.LABEL],
                    [f"Выбрана тема {title}" if selected else f"Применить {title}"],
                )
                button.connect("clicked", lambda _button, value=key: self._choose_appearance(value))
                row.add_suffix(button)
                group.add(row)
                self._appearance_buttons[key] = button

            self._appearance_status = self._row(
                "Область применения",
                _appearance_scope_summary(
                    current, _localzet_shell_is_healthy(Gio, GLib),
                ),
            )
            group.add(self._appearance_status)
            page.add(group)

            layout = current_layout()
            self._layout_buttons = {}
            self._layout_previews = []
            paintable = self._appearance_preview_paintable(current)
            layout_group = Adw.PreferencesGroup(
                title="Стиль рабочего стола",
                description=(
                    "Меняются Dock и оформление верхней панели. Окна и функции GNOME сохраняются."
                ),
            )
            layout_choices = (
                ("localzet", "Localzet", "Компактный центрированный Dock и панель"),
                (
                    "windows", "Windows-подобная панель задач",
                    "Закреплённые и запущенные приложения слева внизу; плоская верхняя панель",
                ),
                (
                    "macos", "macOS-подобный Dock",
                    "Увеличенный центрированный Dock и выразительная верхняя панель",
                ),
            )
            for key, title, detail in layout_choices:
                row = self._row(title, detail)
                preview = self._layout_preview(key, paintable)
                row.add_prefix(preview)
                self._layout_previews.append(preview.get_child().get_child())
                selected = key == layout
                button = Gtk.Button(label="Выбрано" if selected else "Применить")
                button.add_css_class("suggested-action" if selected else "flat")
                button.set_valign(Gtk.Align.CENTER)
                button.set_tooltip_text(
                    f"Текущая раскладка {title}"
                    if selected else f"Применить раскладку {title}"
                )
                button.update_property(
                    [Gtk.AccessibleProperty.LABEL],
                    [f"Выбрана раскладка {title}" if selected else f"Применить {title}"],
                )
                button.connect(
                    "clicked", lambda _button, value=key: self._choose_layout(value),
                )
                row.add_suffix(button)
                layout_group.add(row)
                self._layout_buttons[key] = button
            self._layout_status = self._row(
                "Активная раскладка",
                {
                    "localzet": "Компактный Dock по центру; верхняя панель Localzet",
                    "windows": "Приложения слева внизу; системные индикаторы остаются сверху",
                    "macos": "Увеличенный Dock по центру; панель с мягкой тенью",
                }.get(layout, "Компактный Dock по центру экрана"),
            )
            layout_group.add(self._layout_status)
            page.add(layout_group)

            recovery = Adw.PreferencesGroup(
                title="Восстановление",
                description="Сохраняется снимок значений GNOME до первого изменения.",
            )
            restore = Gtk.Button(label="Восстановить исходный вид")
            self._restore_button = restore
            restore.update_property(
                [Gtk.AccessibleProperty.LABEL],
                ["Восстановить исходные настройки оформления"],
            )
            restore.set_valign(Gtk.Align.CENTER)
            restore.connect("clicked", lambda _button: self._restore_appearance())
            self._refresh_restore_button()
            row = self._row(
                "Предыдущие параметры GNOME",
                "Обои, цветовая схема, тема значков и доступные параметры Localzet Shell",
            )
            row.add_suffix(restore)
            recovery.add(row)
            page.add(recovery)
            return page

        def _refresh_appearance_selection(self):
            selected = current_appearance()
            for theme, button in self._appearance_buttons.items():
                active = theme == selected
                button.set_label("Выбрано" if active else "Применить")
                button.set_tooltip_text(
                    f"Текущая тема Aurora {theme.title()}"
                    if active else f"Применить тему Aurora {theme.title()}"
                )
                button.update_property(
                    [Gtk.AccessibleProperty.LABEL],
                    [
                        f"Выбрана тема Aurora {theme.title()}"
                        if active else f"Применить Aurora {theme.title()}"
                    ],
                )
                button.remove_css_class("suggested-action")
                button.remove_css_class("flat")
                button.add_css_class("suggested-action" if active else "flat")
            self._appearance_status.set_subtitle(_appearance_scope_summary(
                selected, _localzet_shell_is_healthy(Gio, GLib),
            ))

        def _refresh_layout_selection(self):
            selected = current_layout()
            for layout, button in self._layout_buttons.items():
                active = layout == selected
                title = {
                    "localzet": "Localzet",
                    "windows": "Windows-подобная панель задач",
                    "macos": "macOS-подобный Dock",
                }[layout]
                button.set_label("Выбрано" if active else "Применить")
                button.set_tooltip_text(
                    f"Текущая раскладка {title}"
                    if active else f"Применить раскладку {title}"
                )
                button.update_property(
                    [Gtk.AccessibleProperty.LABEL],
                    [f"Выбрана раскладка {title}" if active else f"Применить {title}"],
                )
                button.remove_css_class("suggested-action")
                button.remove_css_class("flat")
                button.add_css_class("suggested-action" if active else "flat")
            self._layout_status.set_subtitle({
                "localzet": "Компактный Dock по центру экрана",
                "windows": (
                    "Закреплённые и запущенные приложения слева внизу; "
                    "плоская верхняя системная панель сохранена"
                ),
                "macos": "Крупный центрированный Dock; верхняя панель с мягкой тенью",
            }.get(selected, "Компактный Dock по центру экрана"))

        def _choose_layout(self, layout: str):
            try:
                apply_layout(layout)
            except AppearanceError as error:
                self.toasts.add_toast(Adw.Toast.new(str(error)))
                return
            self._refresh_layout_selection()
            self._refresh_restore_button()
            title = {
                "localzet": "Localzet",
                "windows": "Windows-подобная панель задач",
                "macos": "macOS-подобный Dock",
            }[layout]
            self.toasts.add_toast(Adw.Toast.new(f"Раскладка {title} применена"))

        def _refresh_restore_button(self):
            available = restore_point_available()
            self._restore_button.set_sensitive(available)
            self._restore_button.set_tooltip_text(
                "Восстановить исходные настройки оформления"
                if available else "Станет доступно после первого изменения оформления"
            )

        def _refresh_shell_glass_fallback(self):
            if not self.window:
                return
            if _localzet_shell_is_healthy(Gio, GLib):
                self.window.remove_css_class("aurora-no-shell-blur")
            else:
                self.window.add_css_class("aurora-no-shell-blur")

        def _refresh_appearance_css(self):
            if not self.window:
                return
            widgets = (self.window, *getattr(self, "_appearance_surfaces", ()))
            for theme in ("blue", "purple", "black"):
                for widget in widgets:
                    widget.remove_css_class(f"aurora-{theme}")
            theme_class = f"aurora-{current_appearance()}"
            for widget in widgets:
                widget.add_css_class(theme_class)

        def _choose_appearance(self, theme: str):
            try:
                changed = apply_appearance(theme)
            except AppearanceError as error:
                self.toasts.add_toast(Adw.Toast.new(str(error)))
                return
            self._refresh_appearance_css()
            self._refresh_appearance_selection()
            self._refresh_layout_previews(theme)
            self._refresh_layout_selection()
            self._refresh_restore_button()
            if f"{EXTENSION_SCHEMA} appearance" in changed:
                detail = "Localzet Shell обновится, если расширение включено; User Themes не требуется."
            else:
                detail = "Расширение Localzet Shell недоступно; применены обои, значки и тёмная схема."
            self._appearance_status.set_subtitle(f"Aurora {theme.title()} активна. {detail}")
            self.toasts.add_toast(Adw.Toast.new(f"Aurora {theme.title()} применена"))

        def _restore_appearance(self):
            try:
                result = restore_appearance()
            except AppearanceError as error:
                self.toasts.add_toast(Adw.Toast.new(str(error)))
                return
            self._refresh_appearance_css()
            self._refresh_appearance_selection()
            self._refresh_layout_previews(current_appearance())
            self._refresh_layout_selection()
            self._refresh_restore_button()
            if result.pending:
                self._appearance_status.set_subtitle(
                    "Основные параметры восстановлены. Настройка Localzet Shell сохранена "
                    "до появления расширения."
                )
                self.toasts.add_toast(Adw.Toast.new(
                    f"Восстановлено: {result.restored}; ожидает Shell: {result.pending}"
                ))
                return
            self._appearance_status.set_subtitle(
                "Восстановлены исходные параметры GNOME. User Themes не изменялся."
            )
            self.toasts.add_toast(Adw.Toast.new(f"Восстановлено параметров: {result.restored}"))

        def do_activate(self):
            if self.window:
                self._refresh_shell_glass_fallback()
                if self.stack:
                    self.stack.set_visible_child_name(self.requested_page)
                self.window.present()
                return
            self.window = Adw.ApplicationWindow(
                application=self, title="Localzet Settings",
            )
            display = Gdk.Display.get_default()
            monitors = display.get_monitors() if display else None
            if monitors and monitors.get_n_items():
                monitor = monitors.get_item(0)
                geometry = monitor.get_geometry()
                size = _window_size(
                    geometry.width, geometry.height, monitor.get_scale_factor(),
                )
            else:
                size = (930, 800)
            self.window.set_default_size(*size)
            self.window.add_css_class("localzet-settings")
            self._refresh_shell_glass_fallback()
            stack = Adw.ViewStack()
            self.stack = stack
            for page, name, title, icon in (
                (self._overview_page(), "home", "Главная", "go-home-symbolic"),
                (self._appearance_page(), "appearance", "Оформление", "preferences-desktop-appearance-symbolic"),
                (self._modules_page(), "modules", "Модули", "application-x-addon-symbolic"),
                (self._system_page(), "system", "Система", "preferences-system-details-symbolic"),
            ):
                stack.add_titled_with_icon(page, name, title, icon)
            header = Adw.HeaderBar()
            header.set_title_widget(Adw.ViewSwitcher(
                stack=stack, policy=Adw.ViewSwitcherPolicy.WIDE,
            ))
            toolbar = Adw.ToolbarView()
            toolbar.add_top_bar(header)
            toolbar.set_content(stack)
            toolbar.add_css_class("aurora-surface")
            stack.add_css_class("aurora-surface")
            self._appearance_surfaces = (toolbar, stack)
            self._refresh_appearance_css()
            self.toasts = Adw.ToastOverlay()
            self.toasts.set_child(toolbar)
            self.window.set_content(self.toasts)
            stack.set_visible_child_name(self.requested_page)

            path = _settings_stylesheet_path()
            if path:
                css = Gtk.CssProvider()
                css.load_from_path(str(path))
                display = Gdk.Display.get_default()
                if display:
                    Gtk.StyleContext.add_provider_for_display(
                        display, css, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION,
                    )
            self.window.present()

    return SettingsApp().run(sys.argv)


if __name__ == "__main__":
    raise SystemExit(main())

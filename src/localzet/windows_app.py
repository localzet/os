"""Native Windows Runtime front end. It never runs a selected file automatically."""
from __future__ import annotations

import json
import os
from pathlib import Path
import sys

from localzet import windows_runtime

PKEXEC = Path("/usr/bin/pkexec")


def main() -> int:
    import gi
    gi.require_version("Adw", "1")
    gi.require_version("Gtk", "4.0")
    from gi.repository import Adw, Gio, Gtk

    initial = Path(sys.argv[1]) if len(sys.argv) == 2 else None

    class Runtime(Adw.Application):
        def __init__(self):
            super().__init__(application_id="com.localzet.WindowsRuntime",
                             flags=Gio.ApplicationFlags.NON_UNIQUE)
            self.file = None
            self.window = None
            self._wine_plan_hash = None
            self._wine_operation = None
            self._auto_launch = False
            self._file_valid = False

        def do_activate(self):
            if self.window:
                self.window.present()
                return
            Adw.StyleManager.get_default().set_color_scheme(Adw.ColorScheme.FORCE_DARK)
            self.window = Adw.ApplicationWindow(application=self, title="Localzet Windows Runtime")
            self.window.set_default_size(650, 480)
            toolbar = Adw.ToolbarView()
            toolbar.add_top_bar(Adw.HeaderBar())
            self.window.set_content(toolbar)
            scroll = Gtk.ScrolledWindow()
            toolbar.set_content(scroll)
            page = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=18,
                           margin_top=24, margin_bottom=24, margin_start=28, margin_end=28)
            scroll.set_child(page)
            title = Gtk.Label(label="Windows-приложения", xalign=0)
            title.add_css_class("title-1")
            page.append(title)
            description = Gtk.Label(
                label="Запускайте доверенные EXE и MSI через Wine. "
                      "Отдельный профиль хранит настройки и библиотеки приложения.",
                wrap=True, xalign=0)
            description.add_css_class("dim-label")
            page.append(description)
            group = Adw.PreferencesGroup(title="Приложение")
            self.file_row = Adw.ActionRow(title="Выберите файл EXE или MSI")
            choose = Gtk.Button(label="Выбрать")
            choose.set_valign(Gtk.Align.CENTER)
            choose.connect("clicked", self.choose)
            self.choose_button = choose
            self.file_row.add_suffix(choose)
            group.add(self.file_row)
            self.profile = Adw.EntryRow(title="Профиль Wine")
            self.profile.set_text("default")
            self.profile.connect("changed", lambda *_: self.update())
            group.add(self.profile)
            page.append(group)
            self.trusted = Gtk.CheckButton(label="Я доверяю этому файлу и разрешаю его запуск")
            self.trusted.connect("toggled", lambda *_: self.update())
            page.append(self.trusted)
            warning = Gtk.Label(
                label="Wine не является песочницей. Windows-приложение может читать "
                      "ваши файлы и использовать сеть. Совместимость не гарантируется.",
                wrap=True, xalign=0)
            warning.add_css_class("warning")
            page.append(warning)
            self.launch = Gtk.Button(label="Запустить")
            self.launch.add_css_class("suggested-action")
            self.launch.set_halign(Gtk.Align.START)
            self.launch.connect("clicked", self.run_file)
            page.append(self.launch)
            self.install_wine = Gtk.Button(label="Подготовить установку Wine")
            self.install_wine.set_halign(Gtk.Align.START)
            self.install_wine.connect("clicked", self.install_wine_package)
            self.install_wine.set_visible(False)
            page.append(self.install_wine)
            self.wine_plan = Gtk.Label(wrap=True, xalign=0, selectable=True)
            self.wine_plan.add_css_class("monospace")
            self.wine_plan.set_visible(False)
            page.append(self.wine_plan)
            self.confirm_wine = Gtk.Button(label="Установить показанные пакеты")
            self.confirm_wine.set_halign(Gtk.Align.START)
            self.confirm_wine.connect("clicked", self.confirm_wine_install)
            self.confirm_wine.set_visible(False)
            self.confirm_wine.set_sensitive(False)
            page.append(self.confirm_wine)
            self.status = Gtk.Label(wrap=True, xalign=0, selectable=True)
            page.append(self.status)
            if initial:
                self.set_file(initial, auto_launch=True)
            else:
                self.update()
            self.window.present()
            if self._auto_launch and self._file_valid:
                if windows_runtime.WINE.is_file() and os.access(windows_runtime.WINE, os.X_OK):
                    self._confirm_auto_launch()
                else:
                    self.install_wine_package()
            elif self._auto_launch:
                self._auto_launch = False

        def choose(self, *_):
            dialog = Gtk.FileDialog(title="Выберите Windows-приложение")
            model = Gio.ListStore.new(Gtk.FileFilter)
            file_filter = Gtk.FileFilter()
            file_filter.set_name("Windows EXE / MSI")
            for pattern in ("*.exe", "*.EXE", "*.msi", "*.MSI"):
                file_filter.add_pattern(pattern)
            model.append(file_filter)
            dialog.set_filters(model)
            dialog.open(self.window, None, self.chosen)

        def chosen(self, dialog, result):
            try:
                file = dialog.open_finish(result)
                path = file.get_path()
                if not path:
                    raise ValueError("Поддерживаются только локальные файлы.")
                self.set_file(Path(path))
            except Exception:
                # Closing the native chooser must not start anything.
                return

        def set_file(self, path, auto_launch=False):
            self.file = path
            self._auto_launch = auto_launch
            self._clear_wine_plan()
            self.file_row.set_subtitle(str(path))
            self.trusted.set_active(False)
            self.update()

        def plan(self):
            if not self.file:
                raise ValueError("Выберите файл EXE или MSI.")
            data_home = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local/share")
            return windows_runtime.launch_plan(self.file, self.profile.get_text(), data_home)

        def update(self):
            self.launch.set_sensitive(False)
            self.install_wine.set_visible(False)
            self._file_valid = False
            try:
                if os.geteuid() == 0:
                    raise ValueError("Запуск Windows-приложений от root запрещён.")
                plan = self.plan()
                self._file_valid = True
                if not windows_runtime.WINE.is_file() or not os.access(windows_runtime.WINE, os.X_OK):
                    self.status.set_label(
                        "Для Windows-приложений нужен Wine. Установка запросит пароль "
                        "администратора; сначала будет показан план пакетов из архива Ubuntu."
                    )
                    self.install_wine.set_visible(Path("/usr/lib/localzet/install-wine-runtime").is_file())
                    return
                self.status.set_label(f"Профиль: {plan['profile']} · совместимость не проверена")
                self.launch.set_sensitive(self.trusted.get_active())
            except (OSError, ValueError, RuntimeError) as error:
                self.status.set_label(str(error))

        def install_wine_package(self, *_):
            """Prepare an authenticated package plan without installing packages."""
            helper = Path("/usr/lib/localzet/install-wine-runtime")
            if not helper.is_file():
                self._auto_launch = False
                self.status.set_label("Установщик Wine не найден в системе.")
                self.install_wine.set_visible(False)
                return
            self._clear_wine_plan()
            self._set_wine_operation("preview")
            self.status.set_label("Обновляю список пакетов и готовлю план Ubuntu…")
            self._run_wine_helper(["preview"])

        def confirm_wine_install(self, *_):
            if not self._wine_plan_hash:
                return
            self._set_wine_operation("install")
            self.status.set_label("Проверяю план и устанавливаю Wine…")
            self._run_wine_helper(["install", self._wine_plan_hash])

        def _set_wine_operation(self, operation):
            self._wine_operation = operation
            self.install_wine.set_sensitive(False)
            self.confirm_wine.set_sensitive(False)
            self.choose_button.set_sensitive(False)

        def _run_wine_helper(self, arguments):
            try:
                if not PKEXEC.is_file() or not os.access(PKEXEC, os.X_OK):
                    raise FileNotFoundError("/usr/bin/pkexec is unavailable")
                helper = Path("/usr/lib/localzet/install-wine-runtime")
                process = Gio.Subprocess.new(
                    [str(PKEXEC), str(helper), *arguments],
                    Gio.SubprocessFlags.STDOUT_PIPE | Gio.SubprocessFlags.STDERR_PIPE,
                )
                process.communicate_utf8_async(None, None, self.wine_install_finished)
            except Exception as error:
                self._auto_launch = False
                self._finish_wine_operation()
                self.status.set_label(f"Не удалось подготовить установку Wine: {error}")

        def wine_install_finished(self, process, result):
            try:
                _success, stdout, _stderr = process.communicate_utf8_finish(result)
                payload = json.loads(stdout or "{}")
                status = payload.get("status")
                if self._wine_operation == "preview" and status == "ready":
                    self._show_wine_plan(payload)
                    self.status.set_label(
                        "Проверьте источник и список пакетов, затем подтвердите установку."
                    )
                elif status == "plan_changed":
                    self._show_wine_plan(payload)
                    self.status.set_label(
                        "Состав пакетов изменился. Проверьте новый план и подтвердите ещё раз."
                    )
                elif status == "already_installed":
                    self._clear_wine_plan()
                    self.update()
                    self.status.set_label("Wine уже установлен. Подтвердите запуск файла отдельно.")
                    if self._auto_launch:
                        self._confirm_auto_launch()
                elif status == "complete":
                    self._clear_wine_plan()
                    self.update()
                    self.status.set_label(
                        "Wine установлен. Проверьте файл и подтвердите запуск отдельно."
                    )
                    if payload.get("transaction_log_recorded") is False:
                        self.status.set_label(
                            "Wine установлен, но итоговый журнал не обновился. "
                            "Проверьте системный журнал APT."
                        )
                    if self._auto_launch:
                        self._confirm_auto_launch()
                elif status in {"rolled_back", "failed_no_changes", "recovery_required", "failed"}:
                    self._auto_launch = False
                    messages = {
                        "rolled_back": "Установка Wine не удалась; новые пакеты удалены.",
                        "failed_no_changes": "Установка Wine не удалась; пакеты не изменились.",
                        "recovery_required": "Установщик остановлен: APT требует восстановления.",
                        "failed": "Установка Wine не завершена.",
                    }
                    message = messages[status]
                    log_path = payload.get("transaction_log")
                    suffix = f" Журнал: {log_path}" if log_path else ""
                    if payload.get("transaction_log_recorded") is False:
                        suffix += " Итог журнала не записан; проверьте системный журнал APT."
                    self._clear_wine_plan()
                    self.status.set_label(message + suffix)
                else:
                    self._auto_launch = False
                    self.status.set_label("Операция установки Wine отменена или завершилась ошибкой.")
            except Exception as error:
                self._auto_launch = False
                self.status.set_label(f"Не удалось прочитать результат Wine installer: {error}")
            finally:
                self._finish_wine_operation()

        def _show_wine_plan(self, payload):
            packages = payload.get("packages", [])
            self._wine_plan_hash = payload.get("plan_hash")
            lines = [
                f"{item['package']} {item['version']} · {item['origin']} · "
                f"{'установка' if item['action'] == 'install' else 'настройка'}"
                for item in packages
            ]
            self.wine_plan.set_label("План пакетов:\n" + "\n".join(lines))
            self.wine_plan.set_label(
                self.wine_plan.get_label()
                + "\n\nПри сбое откатятся только новые пакеты из плана. "
                + "Если APT затронет другие пакеты, откат остановится."
            )
            self.wine_plan.set_visible(True)
            self.confirm_wine.set_visible(bool(self._wine_plan_hash and packages))

        def _clear_wine_plan(self):
            self._wine_plan_hash = None
            self.wine_plan.set_label("")
            self.wine_plan.set_visible(False)
            self.confirm_wine.set_visible(False)
            self.confirm_wine.set_sensitive(False)

        def _finish_wine_operation(self):
            self._wine_operation = None
            self.install_wine.set_sensitive(True)
            self.confirm_wine.set_sensitive(bool(self._wine_plan_hash))
            self.choose_button.set_sensitive(True)

        def _confirm_auto_launch(self):
            self._auto_launch = False
            dialog = Adw.MessageDialog.new(
                self.window,
                "Запустить Windows-приложение?",
                f"{self.file.name} будет запущен через Wine с доступом к вашим файлам и сети. Wine не является песочницей.",
            )
            dialog.add_response("cancel", "Не запускать")
            dialog.add_response("run", "Запустить")
            dialog.set_response_appearance("run", Adw.ResponseAppearance.SUGGESTED)
            dialog.set_default_response("cancel")
            dialog.set_close_response("cancel")
            dialog.connect("response", self.auto_launch_response)
            dialog.present()

        def auto_launch_response(self, _dialog, response):
            if response == "run":
                self.trusted.set_active(True)
                self.run_file()
            else:
                self.status.set_label("Запуск Windows-приложения отменён.")

        def run_file(self, *_):
            try:
                if not self.trusted.get_active():
                    return
                self.plan()
                process = Gio.Subprocess.new(
                    [sys.executable, str(Path(windows_runtime.__file__).resolve()),
                     str(self.file.resolve()), "--profile", self.profile.get_text(), "--run"],
                    Gio.SubprocessFlags.NONE,
                )
                self.trusted.set_active(False)
                self.status.set_label("Wine запущен. При первом запуске создаётся профиль.")
                process.wait_async(None, self.finished)
            except Exception as error:
                self.status.set_label(f"Не удалось запустить приложение: {error}")

        def finished(self, process, result):
            try:
                process.wait_finish(result)
                if not process.get_successful():
                    self.status.set_label("Windows-приложение завершилось с ошибкой. Проверьте совместимость.")
                else:
                    self.status.set_label("Windows-приложение завершено.")
            except Exception as error:
                self.status.set_label(str(error))

    return Runtime().run([sys.argv[0]])


if __name__ == "__main__":
    raise SystemExit(main())

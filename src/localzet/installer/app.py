"""Native interactive installer candidate; no privileged actions until confirmation."""
from __future__ import annotations

import json
import sys
from pathlib import Path

from localzet.installer.interactive import (
    confirmation_for, eligible_plan, live_source_disk, qemu_installer_enabled, validate_request
)
from localzet.installer.preflight import read_lsblk
from localzet.installer.target import identity
from localzet.installer.storage_diagnostics import report, describe, storage_controllers


def spawn_backend():
    from gi.repository import Gio
    return Gio.Subprocess.new(
        ["/usr/bin/sudo", "-n", "/usr/lib/localzet/installer-backend"],
        Gio.SubprocessFlags.STDIN_PIPE | Gio.SubprocessFlags.STDOUT_PIPE |
        Gio.SubprocessFlags.STDERR_MERGE,
    )


def create_application():
    import gi
    gi.require_version("Adw", "1")
    gi.require_version("Gtk", "4.0")
    from gi.repository import Adw, Gio, Gtk

    class Installer(Adw.Application):
        def __init__(self):
            super().__init__(application_id="com.localzet.Installer",
                             flags=Gio.ApplicationFlags.DEFAULT_FLAGS)
            self.plan = None
            self.plans = []
            self.qemu_engineering = qemu_installer_enabled()
            self._setting_disk_model = False
            self.running = False
            self.window = None

        def do_activate(self):
            from localzet.appearance import apply_midnight
            if self.window:
                self.window.present()
                return
            window_title = ("Установка Localzet OS — QEMU" if self.qemu_engineering
                            else "Диагностика накопителей — Localzet OS")
            self.window = Adw.ApplicationWindow(application=self, title=window_title)
            self.appearance = apply_midnight(self.window)
            self.window.set_default_size(740, 660)
            self.window.connect("close-request", lambda *_: self.running)
            toolbar = Adw.ToolbarView()
            toolbar.add_top_bar(Adw.HeaderBar())
            self.window.set_content(toolbar)
            scroll = Gtk.ScrolledWindow()
            scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
            toolbar.set_content(scroll)
            page = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=18)
            page.set_margin_top(24)
            page.set_margin_bottom(24)
            page.set_margin_start(32)
            page.set_margin_end(32)
            scroll.set_child(page)

            title = Gtk.Label(label=("Установка Localzet OS — тест только для QEMU"
                                     if self.qemu_engineering
                                     else "Диагностика накопителей"))
            title.add_css_class("title-1")
            title.set_xalign(0)
            page.append(title)
            introduction = Gtk.Label(
                label=("Тестовая установка на пустой виртуальный диск QEMU/KVM. "
                       "Физические накопители этим инженерным образом изменять нельзя."
                       if self.qemu_engineering else
                       "Только чтение: проверка видимых накопителей и контроллеров. "
                       "Физическая установка в этом инженерном образе отключена."),
                wrap=True, xalign=0)
            introduction.add_css_class("dim-label")
            page.append(introduction)

            self.disk_group = Adw.PreferencesGroup(title="1. Целевой накопитель",
                                                  description="Проверка не изменяет разделы и данные.")
            self.disk_info = Adw.ActionRow(title="Накопитель не выбран")
            self.disk_group.add(self.disk_info)
            refresh = Gtk.Button(label="Проверить накопители")
            refresh.set_halign(Gtk.Align.START)
            refresh.connect("clicked", self.refresh)
            page.append(self.disk_group)
            page.append(refresh)
            select_hint = Gtk.Label(
                label="Выберите целевой SSD вручную. По умолчанию накопитель не выбран.",
                wrap=True, xalign=0)
            page.append(select_hint)
            select_hint.set_visible(self.qemu_engineering)
            self.disk_select = Gtk.DropDown()
            self.disk_select.set_hexpand(True)
            self.disk_select.set_model(Gtk.StringList.new([]))
            self.disk_select.connect("notify::selected", self.select_target)
            self.disk_select.set_visible(self.qemu_engineering)
            page.append(self.disk_select)
            self.diagnostics = Gtk.Label(wrap=True, selectable=True, xalign=0)
            self.diagnostics.add_css_class("dim-label")
            page.append(self.diagnostics)
            self.refresh_button = refresh

            account = Adw.PreferencesGroup(title="2. Учётная запись")
            self.username = Adw.EntryRow(title="Имя пользователя")
            self.password = Adw.PasswordEntryRow(title="Пароль")
            self.repeat = Adw.PasswordEntryRow(title="Повторите пароль")
            for row in (self.username, self.password, self.repeat):
                account.add(row)
            page.append(account)
            account.set_visible(self.qemu_engineering)

            self.automatic_hardware = Gtk.CheckButton(label="Автоматически настроить оборудование, драйверы и CUDA (экспериментально)")
            self.automatic_hardware.set_visible(self.qemu_engineering and Path("/usr/lib/localzet/hardware-auto-enabled").is_file())
            self.automatic_hardware.set_tooltip_text("Загружает firmware, микрокод, графические драйверы и CUDA из подписанных репозиториев после первого запуска. Может потребоваться перезагрузка; при ошибке настройка останавливается.")
            page.append(self.automatic_hardware)
            confirmation = Adw.PreferencesGroup(title="3. Подтверждение установки",
                                                description="На выбранном SSD будет создана новая таблица разделов.")
            self.confirm = Adw.EntryRow(title="Введите указанную фразу")
            confirmation.add(self.confirm)
            self.phrase = Gtk.Label(wrap=True, selectable=True, xalign=0)
            confirmation.add(self.phrase)
            page.append(confirmation)
            confirmation.set_visible(self.qemu_engineering)
            self.backup = Gtk.CheckButton(label="Я проверил накопитель и сохранил важные данные")
            self.backup.set_visible(self.qemu_engineering)
            page.append(self.backup)

            buttons = Gtk.Box(spacing=12)
            self.install = Gtk.Button(label="Установить Localzet OS")
            self.install.add_css_class("suggested-action")
            self.install.connect("clicked", self.start)
            self.install.set_sensitive(False)
            self.spinner = Gtk.Spinner()
            buttons.append(self.install)
            buttons.append(self.spinner)
            page.append(buttons)
            buttons.set_visible(self.qemu_engineering)
            self.install.set_visible(self.qemu_engineering)
            self.status = Gtk.Label(wrap=True, xalign=0, selectable=True)
            page.append(self.status)
            for row in (self.username, self.password, self.repeat, self.confirm):
                row.connect("changed", lambda *_: self.update())
            self.backup.connect("toggled", lambda *_: self.update())
            self.refresh()
            self.window.present()

        def set_disk_options(self, plans):
            self._setting_disk_model = True
            self.plans = list(plans)
            options = ["— выберите SSD вручную —"] + [
                f'{plan["target"]["model"] or "SSD"} · '
                f'{plan["target"]["size_bytes"] / 1024**3:.1f} GiB · '
                f'{plan["selected_identity"]}'
                for plan in self.plans
            ]
            self.disk_select.set_model(Gtk.StringList.new(options))
            # Index 0 is a non-target placeholder. Gtk.DropDown must never
            # select a real disk merely because it is the first model item.
            self.disk_select.set_selected(0)
            self.disk_select.set_sensitive(bool(self.plans))
            self._setting_disk_model = False
            self.plan = None
            self.disk_info.set_title("Накопитель не выбран")
            self.disk_info.set_subtitle("")
            self.phrase.set_label("")

        def select_target(self, *_):
            if self._setting_disk_model or self.running:
                return
            selected = self.disk_select.get_selected()
            if selected == Gtk.INVALID_LIST_POSITION or selected == 0 or selected > len(self.plans):
                self.plan = None
                self.disk_info.set_title("Накопитель не выбран")
                self.disk_info.set_subtitle("")
                self.phrase.set_label("")
                self.status.set_label("Выберите целевой SSD вручную. Ничего не выбрано.")
                self.update()
                return
            self.plan = self.plans[selected - 1]
            target = self.plan["target"]
            self.disk_info.set_title(target["model"] or "SSD")
            self.disk_info.set_subtitle(
                f'{self.plan["selected_identity"]} · '
                f'{target["size_bytes"] / 1024**3:.1f} GiB · {target["path"]}')
            self.phrase.set_label(confirmation_for(self.plan))
            self.status.set_label("Проверьте модель и идентификатор SSD, затем подтвердите резервную копию.")
            self.update()

        def refresh(self, *_):
            if self.running:
                return
            if not self.qemu_engineering:
                self.set_disk_options([])
                self.confirm.set_text("")
                self.backup.set_active(False)
                self.diagnostics.set_label("")
                try:
                    payload = read_lsblk()
                    try:
                        boot_disk = live_source_disk()
                    except Exception:
                        self.diagnostics.set_label(describe(report(
                            payload, None, storage_controllers(), source_known=False)))
                        raise
                    self.diagnostics.set_label(describe(report(
                        payload, boot_disk, storage_controllers())))
                    self.status.set_label(
                        "Только read-only диагностика. Запись на физические накопители отключена.")
                except Exception as error:
                    self.status.set_label(f"Диагностика недоступна: {error}")
                self.install.set_sensitive(False)
                return
            self.set_disk_options([])
            self.confirm.set_text("")
            self.backup.set_active(False)
            self.diagnostics.set_label("")
            try:
                payload = read_lsblk()
                try:
                    boot_disk = live_source_disk()
                except Exception:
                    self.diagnostics.set_label(describe(report(payload, None, storage_controllers(), source_known=False)))
                    raise
                self.diagnostics.set_label(describe(report(payload, boot_disk, storage_controllers())))
                plans = []
                errors = []
                for disk in payload["blockdevices"]:
                    selected = identity(disk)
                    if not selected or disk.get("path") == boot_disk:
                        continue
                    try:
                        plans.append(eligible_plan(payload, selected, boot_disk))
                    except ValueError as error:
                        errors.append(str(error))
                if len(plans) != 1:
                    raise ValueError(errors[0] if errors else "Не найден единственный подходящий пустой SSD.")
                # The only eligible disk is shown, never selected implicitly.
                # A user must make a separate selection before consent is valid.
                self.set_disk_options(plans)
                self.status.set_label("Выберите целевой SSD вручную. Автоматического выбора нет.")
            except Exception as error:
                self.plan = None
                self.disk_info.set_title("Установка недоступна")
                self.disk_info.set_subtitle("")
                self.phrase.set_label("")
                self.status.set_label(str(error))
            self.update()

        def request(self):
            if not self.plan:
                raise ValueError("Нет подтверждённого SSD.")
            if self.password.get_text() != self.repeat.get_text():
                raise ValueError("Пароли не совпадают.")
            data = {
                "plan": self.plan,
                "confirmation": self.confirm.get_text(),
                "backup_acknowledged": self.backup.get_active(),
                "username": self.username.get_text(),
                "password": self.password.get_text(),
                "automatic_hardware": self.automatic_hardware.get_visible() and self.automatic_hardware.get_active(),
            }
            validate_request(data)
            return data

        def update(self):
            if not self.qemu_engineering:
                self.install.set_sensitive(False)
                return
            if self.running:
                self.install.set_sensitive(False)
                return
            try:
                self.request()
                self.install.set_sensitive(True)
            except ValueError:
                self.install.set_sensitive(False)

        def start(self, *_):
            if not self.qemu_engineering:
                self.status.set_label("Физическая установка отключена; доступна только read-only диагностика.")
                return
            if self.running:
                return
            try:
                data = self.request()
            except ValueError as error:
                self.status.set_label(str(error))
                self.update()
                return
            try:
                self.running = True
                self.install.set_sensitive(False)
                for widget in (self.refresh_button, self.disk_select, self.username, self.password,
                               self.repeat, self.confirm, self.backup, self.automatic_hardware):
                    widget.set_sensitive(False)
                self.spinner.start()
                self.status.set_label("Идёт установка. Не выключайте компьютер и не отключайте SSD.")
                process = spawn_backend()
                payload = json.dumps(data, ensure_ascii=False)
                process.communicate_utf8_async(payload, None, self.finished)
                self.password.set_text("")
                self.repeat.set_text("")
            except Exception as error:
                self.running = False
                self.spinner.stop()
                self.status.set_label(f"Не удалось запустить установку: {error}")
                self.reset_review()

        def reset_review(self):
            # Require a fresh read-only review and clear consent on any
            # backend attempt, including an exception during launch.
            self.set_disk_options([])
            self.confirm.set_text("")
            self.backup.set_active(False)
            self.automatic_hardware.set_active(False)
            self.password.set_text("")
            self.repeat.set_text("")
            self.phrase.set_label("")
            self.disk_info.set_title("Требуется повторная проверка SSD")
            self.disk_info.set_subtitle("")
            self.refresh_button.set_sensitive(True)
            self.disk_select.set_sensitive(bool(self.plans))
            for widget in (self.username, self.password, self.repeat, self.confirm, self.backup, self.automatic_hardware):
                widget.set_sensitive(True)
            self.update()

        def finished(self, process, result):
            self.running = False
            self.spinner.stop()
            try:
                _, output, _ = process.communicate_utf8_finish(result)
                if process.get_successful():
                    self.status.set_label("Localzet OS установлена. Выключите компьютер, извлеките "
                                          "загрузочный носитель и загрузитесь с выбранного SSD.")
                else:
                    self.status.set_label("Установка остановлена. Не запускайте её повторно на этом "
                                          "диске без проверки.\n" + (output or "")[-2500:])
            except Exception as error:
                self.status.set_label(f"Не удалось получить результат: {error}")
            # Require a new read-only review after any attempt. Never retry
            # automatically on a possibly partially written disk.
            self.reset_review()

    return Installer()


def main() -> int:
    return create_application().run(sys.argv)


if __name__ == "__main__":
    raise SystemExit(main())

"""NectarLink launcher and read-only paired-phone status for Localzet OS."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import os
from pathlib import Path
import sys
import tomllib

from localzet import nectarlink_status

CLIENT = Path("/usr/bin/nectarlink-desktop")
BACKEND = Path("/usr/lib/localzet/install-nectarlink")
LOCK = Path("/opt/localzet-os/packaging/nectarlink/release.toml")


def main() -> int:
    import gi
    gi.require_version("Adw", "1")
    gi.require_version("Gtk", "4.0")
    from gi.repository import Adw, Gio, GLib, Gtk

    class Connect(Adw.Application):
        def __init__(self):
            super().__init__(application_id="com.localzet.Connect")
            self.window = None
            self.running = False
            self.refreshing = False
            self.poll_source = 0
            self.pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="nectarlink-status")

        def do_activate(self):
            from localzet.appearance import apply_midnight
            if self.window:
                self.window.present()
                return
            self.window = Adw.ApplicationWindow(application=self, title="NectarLink — настройка")
            self.appearance = apply_midnight(self.window)
            self.window.set_default_size(700, 600)
            self.window.set_size_request(560, 480)
            self.window.connect("close-request", lambda *_: self.running)
            toolbar = Adw.ToolbarView()
            toolbar.add_top_bar(Adw.HeaderBar())
            self.window.set_content(toolbar)
            page = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=14,
                           margin_top=22, margin_bottom=22, margin_start=26, margin_end=26)
            toolbar.set_content(page)
            icon = Gtk.Image.new_from_icon_name("phone-symbolic")
            icon.set_pixel_size(52)
            icon.set_halign(Gtk.Align.START)
            page.append(icon)
            title = Gtk.Label(label="Связь с телефоном", xalign=0)
            title.add_css_class("title-1")
            page.append(title)
            page.append(Gtk.Label(label="NectarLink · проект thtbee", xalign=0))
            page.append(Gtk.Label(
                label="Уведомления, файлы, буфер обмена и другие функции через локальную сеть. "
                      "Сопряжение и разрешения настраиваются в оригинальном клиенте NectarLink.",
                wrap=True, xalign=0))

            device_header = Gtk.Box(spacing=10)
            self.api_status = Gtk.Label(wrap=True, xalign=0, hexpand=True)
            self.api_status.add_css_class("dim-label")
            device_header.append(self.api_status)
            self.device_refresh = Gtk.Button(icon_name="view-refresh-symbolic",
                                             tooltip_text="Обновить статус телефона")
            self.device_refresh.connect("clicked", self.refresh_devices)
            device_header.append(self.device_refresh)
            page.append(device_header)

            self.device_group = Adw.PreferencesGroup(title="Подключённые устройства")
            self.device_list = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
            self.device_group.add(self.device_list)
            page.append(self.device_group)

            self.version = Gtk.Label(wrap=True, xalign=0)
            self.version.add_css_class("dim-label")
            page.append(self.version)
            self.status = Gtk.Label(wrap=True, xalign=0, selectable=True)
            page.append(self.status)
            self.action = Gtk.Button()
            self.action.add_css_class("suggested-action")
            self.action.set_halign(Gtk.Align.START)
            self.action.connect("clicked", self.activate_client)
            page.append(self.action)
            link = Gtk.LinkButton(uri="https://github.com/thtbee/nectarlink", label="NectarLink на GitHub · thtbee")
            link.set_halign(Gtk.Align.START)
            page.append(link)
            self.refresh()
            self.refresh_devices()
            self.poll_source = GLib.timeout_add_seconds(15, self.refresh_devices)
            self.window.present()

        def refresh(self):
            installed = CLIENT.is_file() and os.access(CLIENT, os.X_OK)
            if installed:
                self.version.set_label("Оригинальный клиент установлен.")
                self.status.set_label("Сопряжение, функции и разрешения остаются под управлением NectarLink.")
                self.action.set_label("Открыть NectarLink")
                self.action.set_visible(True)
                self.action.set_sensitive(not self.running)
                return
            try:
                with LOCK.open("rb") as stream:
                    version = tomllib.load(stream)["version"]
            except (OSError, ValueError, KeyError):
                self.version.set_label("Пакет NectarLink не включён в этот образ.")
                self.status.set_label(
                    "Получите официальный клиент у разработчика. Localzet OS не скачивает и не "
                    "устанавливает его автоматически."
                )
                self.action.set_label("Пакет недоступен")
                self.action.set_sensitive(False)
                self.action.set_visible(False)
                return
            self.version.set_label(f"Официальный пакет {version}; SHA-256 проверяется перед установкой.")
            live = "boot=casper" in Path("/proc/cmdline").read_text().split()
            self.action.set_label("Установить NectarLink")
            self.action.set_visible(True)
            self.status.set_label(
                "Сначала установите Localzet OS на SSD." if live else
                "Пакет будет загружен с GitHub upstream. Потребуется подтверждение администратора."
            )
            self.action.set_sensitive(not live and BACKEND.is_file()
                                      and Path("/usr/bin/pkexec").is_file() and not self.running)

        def refresh_devices(self, *_):
            if self.window is None:
                return GLib.SOURCE_REMOVE
            if not self.refreshing:
                self.refreshing = True
                self.device_refresh.set_sensitive(False)
                future = self.pool.submit(nectarlink_status.read_snapshot)
                future.add_done_callback(lambda result: GLib.idle_add(self.devices_finished, result))
            return GLib.SOURCE_CONTINUE

        def devices_finished(self, future):
            self.refreshing = False
            if self.window is None:
                return GLib.SOURCE_REMOVE
            self.device_refresh.set_sensitive(True)
            try:
                snapshot = future.result()
            except Exception:
                snapshot = nectarlink_status.Snapshot("error", "Не удалось прочитать состояние NectarLink.")

            installed = CLIENT.is_file() and os.access(CLIENT, os.X_OK)
            if snapshot.state == "disabled":
                self.api_status.set_label(
                    "Чтобы видеть телефон, включите Local automation API в настройках NectarLink. "
                    "По умолчанию API выключен; Localzet OS не включает его автоматически."
                    if installed else "Сначала установите и запустите NectarLink, затем включите Local automation API."
                )
            elif snapshot.state == "unreachable":
                self.api_status.set_label("NectarLink не отвечает на 127.0.0.1. Откройте оригинальный клиент и обновите статус.")
            elif snapshot.state == "unauthorized":
                self.api_status.set_label("NectarLink отклонил API-токен. Перезапустите оригинальный клиент и обновите статус.")
            elif snapshot.state == "unavailable":
                self.api_status.set_label("Локальный API NectarLink временно недоступен.")
            elif snapshot.state == "error":
                self.api_status.set_label(snapshot.message)
            else:
                self.api_status.set_label(
                    f"Локальный API · только чтение · устройств: {len(snapshot.devices)}"
                )

            child = self.device_list.get_first_child()
            while child is not None:
                following = child.get_next_sibling()
                self.device_list.remove(child)
                child = following

            if snapshot.state == "ready" and snapshot.devices:
                links = {"lan": "LAN", "usb": "USB", "relay": "Ретранслятор",
                         "bluetooth": "Bluetooth", "connecting": "Подключение", "offline": "Не в сети"}
                for device in snapshot.devices:
                    state = "В сети" if device.online else ("Подключается" if device.link == "connecting" else "Не в сети")
                    details = [device.platform, state, links[device.link]]
                    if device.battery_level is not None:
                        battery = f"{device.battery_level}%"
                        if device.charging:
                            battery += " · заряжается"
                        details.append(battery)
                    row = Adw.ActionRow(title=device.name, subtitle=" · ".join(details),
                                        title_lines=1, subtitle_lines=2)
                    row.set_use_markup(False)
                    state_label = Gtk.Label(label=state, xalign=1)
                    state_label.add_css_class("success" if device.online else "dim-label")
                    row.add_suffix(state_label)
                    self.device_list.append(row)
            else:
                if snapshot.state == "ready":
                    title = "Нет сопряжённых устройств"
                    subtitle = "Откройте NectarLink и добавьте телефон по QR-коду."
                else:
                    title = "Статус телефона не подключён"
                    subtitle = "Сопряжение и управление доступны в оригинальном клиенте NectarLink."
                row = Adw.ActionRow(title=title, subtitle=subtitle, title_lines=1, subtitle_lines=2)
                row.set_use_markup(False)
                self.device_list.append(row)
            return GLib.SOURCE_REMOVE

        def activate_client(self, *_):
            if self.running or os.geteuid() == 0:
                return
            if CLIENT.is_file() and os.access(CLIENT, os.X_OK):
                try:
                    Gio.Subprocess.new([str(CLIENT)], Gio.SubprocessFlags.NONE)
                except Exception as error:
                    self.status.set_label(str(error))
                return
            try:
                self.running = True
                self.action.set_sensitive(False)
                self.status.set_label("Подтвердите установку. Не закрывайте приложение до завершения.")
                process = Gio.Subprocess.new(
                    ["/usr/bin/pkexec", str(BACKEND)],
                    Gio.SubprocessFlags.STDOUT_PIPE | Gio.SubprocessFlags.STDERR_MERGE
                )
                process.communicate_utf8_async(None, None, self.finished)
            except Exception as error:
                self.running = False
                self.refresh()
                self.status.set_label(str(error))

        def finished(self, process, result):
            self.running = False
            try:
                _, output, _ = process.communicate_utf8_finish(result)
                self.refresh()
                self.refresh_devices()
                if not process.get_successful():
                    self.status.set_label("Установка не завершена.\n" + (output or "")[-1500:])
            except Exception as error:
                self.refresh()
                self.status.set_label(str(error))

        def do_shutdown(self):
            self.window = None
            if self.poll_source:
                GLib.source_remove(self.poll_source)
                self.poll_source = 0
            self.pool.shutdown(wait=False, cancel_futures=True)
            Adw.Application.do_shutdown(self)

    return Connect().run(sys.argv)


if __name__ == "__main__":
    raise SystemExit(main())

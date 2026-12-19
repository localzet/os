#!/usr/bin/env python3
"""Live-session chooser that prepares the Ubuntu installer for final review."""

from __future__ import annotations

import json
import re
import subprocess
import threading
from pathlib import Path

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gio, GLib, Gtk

from localzet_installer_contract import (
    format_size,
    parse_helper_json,
    validate_account,
    validate_inventory,
    validate_plan,
)


HELPER = "/usr/lib/localzet/localzet-installer-helper"
# Allow bounded inventory, password hashing, restart and read-only review verification.
PREPARE_HELPER_TIMEOUT = 110
PREPARE_DIAGNOSTIC_CODES = {
    "restart-rejected", "restart-transport", "restart-response",
    "review-timeout", "review-backend-error", "review-state", "review-interactive",
    "review-probe", "review-target", "review-unverified", "review-baseline",
}
PREPARE_DIAGNOSTIC_LABEL = "Не удалось безопасно подготовить проверку Ubuntu. Код: {}."
IDENTITY_SERIAL = re.compile(r"^serial:.+$")


def _prepare_diagnostic(raw: bytes) -> str | None:
    if len(raw) > 512:
        return None
    try:
        payload = parse_helper_json(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        return None
    if set(payload) != {"status", "diagnostic_code"} or payload["status"] != "rejected":
        return None
    code = payload["diagnostic_code"]
    return code if isinstance(code, str) and code in PREPARE_DIAGNOSTIC_CODES else None


def call_helper(arguments: list[str], payload: dict | None = None,
                *, privileged: bool = False) -> dict:
    command = (["sudo", "-n"] if privileged else []) + [HELPER, *arguments]
    request = None if payload is None else json.dumps(payload, ensure_ascii=False).encode("utf-8")
    try:
        result = subprocess.run(
            command,
            input=request,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=PREPARE_HELPER_TIMEOUT if privileged else 90,
            check=False,
        )
    except subprocess.TimeoutExpired as exc:
        raise RuntimeError("Системный помощник не ответил вовремя. Диск не изменён.") from exc
    except OSError as exc:
        raise RuntimeError("Не удалось запустить системный помощник. Диск не изменён.") from exc
    if result.returncode != 0:
        if privileged and arguments == ["prepare"] and result.returncode == 2:
            diagnostic = _prepare_diagnostic(result.stdout)
            if diagnostic is not None:
                raise RuntimeError(PREPARE_DIAGNOSTIC_LABEL.format(diagnostic))
        if privileged and result.returncode == 1:
            raise RuntimeError(
                "Не удалось подготовить проверку Ubuntu. Проверьте права Live-сеанса и повторите попытку."
            )
        raise RuntimeError("Системный помощник отклонил запрос. Диск не изменён.")
    try:
        return parse_helper_json(result.stdout.decode("utf-8"))
    except (UnicodeDecodeError, ValueError) as exc:
        raise RuntimeError("Системный помощник вернул неполный ответ. Диск не изменён.") from exc


def _label(text: str, css_class: str | None = None) -> Gtk.Label:
    label = Gtk.Label(label=text)
    label.set_xalign(0)
    label.set_wrap(True)
    if css_class:
        label.add_css_class(css_class)
    return label


def _set_accessible_label(widget: Gtk.Widget, label: str) -> None:
    widget.update_property([Gtk.AccessibleProperty.LABEL], [label])


def _field(title: str, placeholder: str = "", *, password: bool = False) -> tuple[Gtk.Box, Gtk.Entry]:
    box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
    label = Gtk.Label(label=title)
    label.set_xalign(0)
    entry = Gtk.Entry()
    entry.set_placeholder_text(placeholder)
    entry.set_hexpand(True)
    label.set_mnemonic_widget(entry)
    if password:
        entry.set_visibility(False)
        entry.set_input_purpose(Gtk.InputPurpose.PASSWORD)
    box.append(label)
    box.append(entry)
    return box, entry


class InstallerChooser(Adw.Application):
    def __init__(self) -> None:
        super().__init__(application_id="com.localzet.installer",
                         flags=Gio.ApplicationFlags.DEFAULT_FLAGS)
        self.window: Adw.ApplicationWindow | None = None
        self.disk_list: Gtk.ListBox | None = None
        self.empty_state: Gtk.Label | None = None
        self.summary: Gtk.Label | None = None
        self.acknowledgement: Gtk.CheckButton | None = None
        self.status: Gtk.Label | None = None
        self.action: Gtk.Button | None = None
        self.real_name: Gtk.Entry | None = None
        self.username: Gtk.Entry | None = None
        self.password: Gtk.Entry | None = None
        self.password_confirmation: Gtk.Entry | None = None
        # Keep each PyGObject wrapper alive as long as it represents a disk.
        self.disks_by_row: dict[Gtk.ListBoxRow, dict] = {}
        self.current_plan: dict | None = None
        self.plan_request_id = 0
        self.busy = False

    def do_activate(self) -> None:
        if self.window is not None:
            self.window.present()
            return

        self.window = Adw.ApplicationWindow(application=self)
        self.window.set_title("Localzet Installer")
        self.window.set_default_size(720, 820)

        toolbar = Adw.ToolbarView()
        header = Adw.HeaderBar()
        title = Gtk.Label(label="Установка Localzet OS")
        title.add_css_class("title")
        header.set_title_widget(title)
        toolbar.add_top_bar(header)

        scroll = Gtk.ScrolledWindow()
        scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        scroll.set_vexpand(True)
        clamp = Adw.Clamp()
        clamp.set_maximum_size(640)
        clamp.set_tightening_threshold(560)
        body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=18)
        body.set_margin_top(24)
        body.set_margin_bottom(24)
        body.set_margin_start(24)
        body.set_margin_end(24)

        heading = Gtk.Label(label="Выберите диск и создайте учётную запись")
        heading.set_xalign(0)
        heading.add_css_class("title-1")
        body.append(heading)
        body.append(_label(
            "Установщик покажет отдельную финальную проверку Ubuntu перед началом установки. "
            "На этом экране диски только проверяются; разделы не меняются."
        ))

        disk_heading = Gtk.Label(label="Целевой диск")
        disk_heading.set_xalign(0)
        disk_heading.add_css_class("heading")
        body.append(disk_heading)
        self.disk_list = Gtk.ListBox()
        self.disk_list.set_selection_mode(Gtk.SelectionMode.SINGLE)
        self.disk_list.add_css_class("boxed-list")
        self.disk_list.connect("row-selected", self._on_disk_selected)
        disk_scroll = Gtk.ScrolledWindow()
        disk_scroll.set_min_content_height(180)
        disk_scroll.set_max_content_height(250)
        disk_scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        disk_scroll.set_child(self.disk_list)
        body.append(disk_scroll)
        self.empty_state = _label("Сканируем диски…", "dim-label")
        body.append(self.empty_state)

        self.summary = _label("Выберите доступный SSD, чтобы проверить его серийный номер и разделы.")
        self.summary.add_css_class("card")
        self.summary.set_margin_top(4)
        self.summary.set_margin_bottom(4)
        self.summary.set_margin_start(8)
        self.summary.set_margin_end(8)
        body.append(self.summary)

        self.acknowledgement = Gtk.CheckButton()
        self.acknowledgement.set_label("Я понимаю, что все разделы и данные на выбранном диске будут удалены")
        _set_accessible_label(self.acknowledgement, "I understand this disk will be erased")
        self.acknowledgement.set_sensitive(False)
        self.acknowledgement.connect("toggled", self._refresh_action_state)
        body.append(self.acknowledgement)

        account_heading = Gtk.Label(label="Учётная запись")
        account_heading.set_xalign(0)
        account_heading.add_css_class("heading")
        body.append(account_heading)
        fields = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        real_name_box, self.real_name = _field("Ваше имя", "Например, Алексей")
        username_box, self.username = _field("Имя пользователя", "Например, alexey")
        password_box, self.password = _field("Пароль", "Не менее 8 символов", password=True)
        confirm_box, self.password_confirmation = _field(
            "Повторите пароль", "Введите пароль ещё раз", password=True
        )
        for box, entry, accessible_label in (
            (real_name_box, self.real_name, "Full name"),
            (username_box, self.username, "Username"),
            (password_box, self.password, "Password"),
            (confirm_box, self.password_confirmation, "Confirm password"),
        ):
            fields.append(box)
            _set_accessible_label(entry, accessible_label)
            entry.connect("changed", self._refresh_action_state)
        body.append(fields)

        body.append(_label(
            "Передача настроек только открывает финальную проверку Ubuntu. "
            "Установка начнётся лишь после отдельного подтверждения в установщике.",
            "dim-label",
        ))

        footer = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        self.status = _label("", "dim-label")
        self.status.set_selectable(True)
        footer.append(self.status)
        self.action = Gtk.Button(label="Подготовить и открыть финальную проверку Ubuntu")
        _set_accessible_label(self.action, "Open final review")
        self.action.add_css_class("suggested-action")
        self.action.set_halign(Gtk.Align.END)
        self.action.set_sensitive(False)
        self.action.connect("clicked", self._on_prepare)
        footer.append(self.action)
        body.append(footer)

        clamp.set_child(body)
        scroll.set_child(clamp)
        toolbar.set_content(scroll)
        self.window.set_content(toolbar)
        self.window.present()
        self._load_inventory()

    def _set_status(self, message: str, *, error: bool = False) -> None:
        if self.status is None:
            return
        self.status.set_text(message)
        if error:
            self.status.add_css_class("error")
        else:
            self.status.remove_css_class("error")

    def _run_async(self, work, done) -> None:
        def runner() -> None:
            try:
                result = work()
                error = None
            except Exception as exc:  # Present a bounded, user-facing failure.
                result = None
                error = str(exc)[:500]
            GLib.idle_add(done, result, error)

        threading.Thread(target=runner, daemon=True).start()

    def _load_inventory(self) -> None:
        if self.disk_list is None or self.empty_state is None:
            return
        self.empty_state.set_text("Сканируем диски…")
        self._set_status("Проверяем доступные SSD…")

        def work():
            result = call_helper(["inventory"])
            return validate_inventory(result)

        def done(disks, error):
            if self.disk_list is None or self.empty_state is None:
                return GLib.SOURCE_REMOVE
            child = self.disk_list.get_first_child()
            while child is not None:
                next_child = child.get_next_sibling()
                self.disk_list.remove(child)
                child = next_child
            self.disks_by_row.clear()
            if error:
                self.empty_state.set_text("Не удалось безопасно прочитать список дисков.")
                self._set_status(error, error=True)
                return GLib.SOURCE_REMOVE
            if not disks:
                self.empty_state.set_text("Системный помощник не обнаружил дисков.")
                self._set_status("Проверьте накопители и повторите сканирование.")
                return GLib.SOURCE_REMOVE
            self.empty_state.set_text("Выберите SSD. Накопители без уникального серийного номера недоступны.")
            for disk in disks:
                self._append_disk(disk)
            self._set_status("Выбор диска не изменяет его данные.")
            return GLib.SOURCE_REMOVE

        self._run_async(work, done)

    def _append_disk(self, disk: dict) -> None:
        assert self.disk_list is not None
        row = Gtk.ListBoxRow()
        details = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        details.set_margin_top(12)
        details.set_margin_bottom(12)
        details.set_margin_start(14)
        details.set_margin_end(14)

        model = str(disk.get("model") or "Накопитель без названия").strip()
        identity = str(disk.get("identity") or "")
        serial = str(disk.get("serial") or "")
        size = format_size(disk.get("size_bytes"))
        title = Gtk.Label(label=f"{model} · {size}")
        title.set_xalign(0)
        title.set_wrap(True)
        title.add_css_class("heading")
        details.append(title)

        if serial:
            subtitle_text = f"Серийный номер: {serial}"
        elif identity.startswith("wwn:"):
            subtitle_text = f"WWN: {identity.removeprefix('wwn:')}"
        else:
            subtitle_text = "Уникальный серийный номер не найден"
        subtitle = _label(subtitle_text, "dim-label")
        details.append(subtitle)

        reasons = []
        if not IDENTITY_SERIAL.fullmatch(identity):
            reasons.append("Нужен уникальный серийный номер для привязки установщика.")
        if disk.get("status") != "manual_review_only":
            reasons.extend(str(item) for item in (disk.get("blockers") or []))
            if not reasons:
                reasons.append("Этот диск заблокирован для подготовки установки.")
        if reasons:
            reason_label = _label("Недоступен: " + " ".join(reasons), "dim-label")
            details.append(reason_label)
            row.set_activatable(False)
            row.set_selectable(False)
            if serial:
                _set_accessible_label(row, f"Unavailable disk: {serial}")
        else:
            row.set_activatable(True)
            row.set_selectable(True)
            _set_accessible_label(row, f"Target disk: {serial}")
        row.set_child(details)
        self.disk_list.append(row)
        self.disks_by_row[row] = disk

    def _on_disk_selected(self, _listbox, row) -> None:
        self.plan_request_id += 1
        request_id = self.plan_request_id
        # Never leave a stale plan actionable after a changed or rejected selection.
        self.current_plan = None
        if self.acknowledgement is not None:
            self.acknowledgement.set_active(False)
            self.acknowledgement.set_sensitive(False)
        self._refresh_action_state()
        if self.summary is not None:
            self.summary.set_text("Выберите доступный SSD, чтобы проверить его серийный номер и разделы.")
        disk = self.disks_by_row.get(row)
        if not disk or disk.get("status") != "manual_review_only":
            return
        identity = str(disk.get("identity") or "")
        if not IDENTITY_SERIAL.fullmatch(identity):
            self._set_status("Для этого диска нет уникального серийного номера.", error=True)
            return
        if self.summary is not None:
            self.summary.set_text("Повторно проверяем идентификатор и текущую разметку…")
        self._set_status("Проверяем выбранный диск…")

        def work():
            result = call_helper(["plan", identity])
            return validate_plan(result, identity)

        def done(plan, error):
            if request_id != self.plan_request_id:
                return GLib.SOURCE_REMOVE
            if error:
                if self.summary is not None:
                    self.summary.set_text("План диска не подтверждён. Выберите диск ещё раз.")
                self._set_status(error, error=True)
                return GLib.SOURCE_REMOVE
            self.current_plan = plan
            target = plan["target"]
            model = str(target.get("model") or disk.get("model") or "Накопитель")
            serial = str(target.get("serial") or disk.get("serial") or "")
            identity_label = f"serial:{serial}" if serial else identity
            warnings = [str(value) for value in (target.get("warnings") or [])
                        if str(value).strip()]
            summary_lines = [
                f"Выбран: {model} · {format_size(target.get('size_bytes') or disk.get('size_bytes'))}",
                f"Стабильный идентификатор: {identity_label}",
                "При установке будут удалены все разделы и данные этого диска.",
            ]
            if warnings:
                summary_lines.extend(warnings)
            if self.summary is not None:
                self.summary.set_text("\n".join(summary_lines))
            if self.acknowledgement is not None:
                self.acknowledgement.set_label(
                    f"Я понимаю, что все разделы и данные на диске {identity_label} будут удалены"
                )
                self.acknowledgement.set_sensitive(True)
            self._set_status("План только прочитан. Продолжение ещё не изменяет диск.")
            self._refresh_action_state()
            return GLib.SOURCE_REMOVE

        self._run_async(work, done)

    def _account_error(self) -> str | None:
        if any(value is None for value in (
            self.real_name, self.username, self.password, self.password_confirmation
        )):
            return "Форма учётной записи недоступна."
        return validate_account(
            self.real_name.get_text(),
            self.username.get_text(),
            self.password.get_text(),
            self.password_confirmation.get_text(),
        )

    def _refresh_action_state(self, *_args) -> None:
        if self.action is None or self.acknowledgement is None:
            return
        self.action.set_sensitive(
            not self.busy
            and self.current_plan is not None
            and self.acknowledgement.get_active()
            and self._account_error() is None
        )

    def _on_prepare(self, _button) -> None:
        if self.busy or self.current_plan is None or self.acknowledgement is None:
            return
        if not self.acknowledgement.get_active():
            self._set_status("Подтвердите предупреждение о данных на выбранном диске.", error=True)
            return
        problem = self._account_error()
        if problem:
            self._set_status(problem, error=True)
            return

        payload = {
            "selected_identity": self.current_plan["selected_identity"],
            "hardware_fingerprint": self.current_plan["hardware_fingerprint"],
            "layout_fingerprint": self.current_plan["layout_fingerprint"],
            "real_name": self.real_name.get_text().strip(),
            "username": self.username.get_text(),
            "password": self.password.get_text(),
            "password_confirmation": self.password_confirmation.get_text(),
        }
        self.busy = True
        for widget in (self.disk_list, self.acknowledgement, self.real_name,
                       self.username, self.password, self.password_confirmation):
            if widget is not None:
                widget.set_sensitive(False)
        self._refresh_action_state()
        self._set_status("Подготавливаем конфигурацию и открываем финальную проверку Ubuntu…")

        def work():
            result = call_helper(["prepare"], payload, privileged=True)
            if result.get("status") != "prepared":
                raise RuntimeError("Ubuntu не подтвердила подготовку финальной проверки.")
            return result

        def done(_result, error):
            self.busy = False
            if error:
                for widget in (self.disk_list, self.acknowledgement, self.real_name,
                               self.username, self.password, self.password_confirmation):
                    if widget is not None:
                        widget.set_sensitive(True)
                self._set_status(error, error=True)
                self._refresh_action_state()
                return GLib.SOURCE_REMOVE
            # Return focus to the still-open Ubuntu installer for its own confirmation.
            if self.window is not None:
                self.window.close()
            return GLib.SOURCE_REMOVE

        self._run_async(work, done)


def main() -> int:
    Adw.init()
    app = InstallerChooser()
    return app.run(None)


if __name__ == "__main__":
    raise SystemExit(main())

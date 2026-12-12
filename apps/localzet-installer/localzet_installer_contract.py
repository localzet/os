"""Pure validation helpers shared by the GTK installer chooser and tests."""

from __future__ import annotations

import json
import re


USERNAME = re.compile(r"^[a-z_][a-z0-9_-]{0,31}$")


def format_size(size_bytes: object) -> str:
    try:
        value = int(size_bytes)
    except (TypeError, ValueError):
        return "Размер не определён"
    if value <= 0:
        return "Размер не определён"
    gib = 1024**3
    tib = 1024**4
    if value >= tib:
        return f"{value / tib:.1f} TiB"
    if value >= gib:
        return f"{value / gib:.0f} GiB"
    return f"{value / (1024**2):.0f} MiB"


def parse_helper_json(stdout: str) -> dict:
    try:
        result = json.loads(stdout)
    except (TypeError, json.JSONDecodeError) as exc:
        raise ValueError("Системный помощник вернул некорректный ответ.") from exc
    if not isinstance(result, dict):
        raise ValueError("Системный помощник вернул неожиданный ответ.")
    return result


def validate_inventory(result: dict) -> list[dict]:
    if (result.get("operation") != "read_only_inventory"
            or result.get("writable_operations_available") is not False):
        raise ValueError("Помощник не подтвердил режим инвентаризации без записи.")
    disks = result.get("disks")
    if not isinstance(disks, list) or any(not isinstance(item, dict) for item in disks):
        raise ValueError("Помощник вернул некорректный список дисков.")
    return disks


def validate_plan(result: dict, selected_identity: str) -> dict:
    target = result.get("target")
    if (result.get("operation") != "read_only_target_plan"
            or result.get("selected_identity") != selected_identity
            or not isinstance(target, dict)
            or target.get("status") != "manual_review_only"
            or result.get("install_ready") is not False
            or result.get("write_operations_available") is not False
            or result.get("requires_backup") is not True
            or result.get("requires_destructive_confirmation") is not True
            or not isinstance(result.get("hardware_fingerprint"), str)
            or not result.get("hardware_fingerprint")
            or not isinstance(result.get("layout_fingerprint"), str)
            or not result.get("layout_fingerprint")):
        raise ValueError("Не удалось подтвердить неизменный план выбранного диска.")
    return result


def validate_account(real_name: str, username: str, password: str,
                     password_confirmation: str) -> str | None:
    if not isinstance(real_name, str) or not real_name.strip() or len(real_name.strip()) > 128:
        return "Введите имя длиной не более 128 символов."
    if not isinstance(username, str) or not USERNAME.fullmatch(username):
        return "Имя пользователя: латинские строчные буквы, цифры, дефис или подчёркивание; первый символ — буква или подчёркивание."
    if not isinstance(password, str) or len(password) < 8:
        return "Пароль должен содержать не менее 8 символов."
    if password != password_confirmation:
        return "Пароли не совпадают."
    return None

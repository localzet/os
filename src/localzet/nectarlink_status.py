"""Read-only phone status from NectarLink's opt-in loopback API.

The API is disabled by default by NectarLink. This module never enables it,
never writes its settings, never follows redirects and never contacts a host
other than 127.0.0.1. The bearer token is read from the upstream 0600 token file
and is never returned, cached, logged or sent anywhere else.
"""
from __future__ import annotations

from dataclasses import dataclass
import http.client
import json
import os
from pathlib import Path
import re
import stat

MAX_TOKEN_FILE = 4096
MAX_RESPONSE = 64 * 1024
MAX_DEVICES = 32
_LINKS = frozenset(("lan", "usb", "relay", "bluetooth", "connecting", "offline"))
_TOKEN = re.compile(r"[0-9a-fA-F]{64}\\Z")


@dataclass(frozen=True)
class PhoneDevice:
    id: str
    name: str
    platform: str
    online: bool
    link: str
    battery_level: int | None = None
    charging: bool | None = None


@dataclass(frozen=True)
class Snapshot:
    state: str
    message: str
    devices: tuple[PhoneDevice, ...] = ()


def data_home() -> Path:
    configured = os.environ.get("XDG_DATA_HOME")
    return Path(configured) if configured else Path.home() / ".local" / "share"


def token_file_path(root: Path | None = None) -> Path:
    """Return the path used by NectarLink v0.1.5 on Linux."""
    return (root if root is not None else data_home()) / "Nectarlink" / "api-token.json"


def _safe_text(value: object, limit: int) -> str:
    if not isinstance(value, str):
        raise ValueError("invalid device text")
    value = "".join(" " if ord(ch) < 0x20 or ord(ch) == 0x7f else ch for ch in value)
    value = " ".join(value.split())[:limit]
    if not value:
        raise ValueError("empty device text")
    return value


def _read_token(path: Path) -> tuple[int, str]:
    flags = os.O_RDONLY | getattr(os, "O_CLOEXEC", 0) | getattr(os, "O_NOFOLLOW", 0)
    fd = os.open(path, flags)
    try:
        info = os.fstat(fd)
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid()
                or stat.S_IMODE(info.st_mode) & 0o077 or info.st_size > MAX_TOKEN_FILE):
            raise ValueError("unsafe NectarLink token file")
        raw = os.read(fd, MAX_TOKEN_FILE + 1)
        if len(raw) > MAX_TOKEN_FILE:
            raise ValueError("oversized NectarLink token file")
    finally:
        os.close(fd)

    try:
        document = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        raise ValueError("invalid NectarLink token file") from error
    if not isinstance(document, dict):
        raise ValueError("invalid NectarLink token file")
    port, token = document.get("port"), document.get("token")
    if type(port) is not int or not 1024 <= port <= 65535:
        raise ValueError("invalid NectarLink API port")
    if not isinstance(token, str) or not _TOKEN.fullmatch(token):
        raise ValueError("invalid NectarLink API token")
    return port, token


def _parse_devices(document: object) -> tuple[PhoneDevice, ...]:
    if not isinstance(document, dict) or document.get("ok") is not True:
        raise ValueError("invalid NectarLink API response")
    rows = document.get("devices")
    if not isinstance(rows, list) or len(rows) > MAX_DEVICES:
        raise ValueError("invalid NectarLink device list")
    devices: list[PhoneDevice] = []
    for row in rows:
        if not isinstance(row, dict) or type(row.get("online")) is not bool:
            raise ValueError("invalid NectarLink device")
        identity = _safe_text(row.get("id"), 128)
        name = _safe_text(row.get("name"), 80)
        platform = _safe_text(row.get("platform"), 40)
        link = row.get("link")
        if not isinstance(link, str) or link not in _LINKS:
            raise ValueError("invalid NectarLink connection type")
        level = charging = None
        battery = row.get("battery")
        if battery is not None:
            if not isinstance(battery, dict):
                raise ValueError("invalid NectarLink battery")
            candidate_level = battery.get("level")
            candidate_charging = battery.get("charging")
            if (type(candidate_level) is not int or not 0 <= candidate_level <= 100
                    or type(candidate_charging) is not bool):
                raise ValueError("invalid NectarLink battery")
            level, charging = candidate_level, candidate_charging
        devices.append(PhoneDevice(identity, name, platform, row["online"], link, level, charging))
    return tuple(devices)


def read_snapshot(root: Path | None = None) -> Snapshot:
    """Read one bounded snapshot. Missing token means API is disabled, not failure."""
    try:
        port, token = _read_token(token_file_path(root))
    except FileNotFoundError:
        return Snapshot("disabled", "Локальный API NectarLink выключен.")
    except (OSError, ValueError):
        return Snapshot("error", "Не удалось безопасно прочитать настройки локального API NectarLink.")

    connection: http.client.HTTPConnection | None = None
    try:
        # Fixed loopback destination and fixed read-only route. No redirects,
        # Origin header, proxy environment, external DNS or caller-supplied URL.
        connection = http.client.HTTPConnection("127.0.0.1", port, timeout=1.5)
        connection.request(
            "GET", "/v1/devices",
            headers={"Authorization": f"Bearer {token}", "Accept": "application/json", "Connection": "close"},
        )
        response = connection.getresponse()
        if response.status in (401, 403):
            return Snapshot("unauthorized", "NectarLink отклонил локальный API-токен.")
        if response.status != 200:
            return Snapshot("unavailable", "Локальный API NectarLink вернул ошибку.")
        declared = response.getheader("Content-Length")
        if declared is not None:
            try:
                if int(declared) > MAX_RESPONSE:
                    return Snapshot("error", "Ответ NectarLink превышает допустимый размер.")
            except ValueError:
                return Snapshot("error", "Некорректный размер ответа NectarLink.")
        body = response.read(MAX_RESPONSE + 1)
        if len(body) > MAX_RESPONSE:
            return Snapshot("error", "Ответ NectarLink превышает допустимый размер.")
        try:
            document = json.loads(body.decode("utf-8"))
            devices = _parse_devices(document)
        except (UnicodeDecodeError, json.JSONDecodeError, ValueError):
            return Snapshot("error", "NectarLink вернул некорректный список устройств.")
        return Snapshot("ready", "", devices)
    except (OSError, TimeoutError, http.client.HTTPException):
        return Snapshot("unreachable", "NectarLink не отвечает на локальном API. Откройте клиент и обновите статус.")
    finally:
        if connection is not None:
            connection.close()

"""Read-only system summary and module catalogue for Localzet Settings."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
import os
import platform
import re
import shutil

from localzet.modules import Module, load_catalog


@dataclass(frozen=True)
class SystemInfo:
    system: str
    kernel: str
    architecture: str
    processors: str
    processor_model: str
    memory: str
    root_storage: str
    graphics: str
    nvidia_present: bool
    battery: str
    audio: str
    cameras: str


def readable_bytes(value: int) -> str:
    if not isinstance(value, int) or value < 0:
        raise ValueError("byte count must be a nonnegative integer")
    for unit, scale in (("GiB", 1024**3), ("MiB", 1024**2), ("KiB", 1024)):
        if value >= scale:
            return f"{value / scale:.1f} {unit}"
    return f"{value} B"


def memory_total(meminfo: str) -> int | None:
    for line in meminfo.splitlines():
        if line.startswith("MemTotal:"):
            fields = line.split()
            if len(fields) != 3 or fields[2] != "kB":
                return None
            try:
                return int(fields[1]) * 1024
            except ValueError:
                return None
    return None


def _read(path: Path) -> str:
    try:
        return path.read_text().strip()
    except OSError:
        return ""


def processor_model(cpuinfo: str) -> str:
    for line in cpuinfo.splitlines():
        key, separator, value = line.partition(":")
        if separator and key.strip() in ("model name", "Hardware") and value.strip():
            return value.strip()
    return "Неизвестно"


def graphics_devices(sys_root: Path) -> tuple[str, ...]:
    names = []
    vendors = {"0x8086": "Intel", "0x1002": "AMD", "0x10de": "NVIDIA"}
    for card in sorted((sys_root / "class/drm").glob("card[0-9]*")):
        if not re.fullmatch(r"card\d+", card.name):
            continue
        device = card / "device"
        vendor = _read(device / "vendor").lower()
        driver_path = device / "driver"
        try:
            driver = driver_path.resolve(strict=True).name
        except OSError:
            driver = "драйвер не определён"
        version = _read(driver_path / "module/version")
        if version:
            driver = f"{driver} {version}"
        identity = vendors.get(vendor, f"PCI {vendor[2:]}" if vendor.startswith("0x") else "GPU")
        model = _read(device / "product_name") or _read(device / "gpu_name")
        device_id = _read(device / "device")
        model = model or (f"[{device_id[2:]}]" if device_id.startswith("0x") else "")
        label = f"{identity} {model}".strip()
        names.append(f"{label} · {driver}")
    return tuple(dict.fromkeys(names))


def battery_devices(sys_root: Path) -> tuple[str, ...]:
    labels = []
    states = {
        "Charging": "заряжается",
        "Discharging": "работает от батареи",
        "Full": "заряжена",
        "Not charging": "не заряжается",
    }
    for device in sorted((sys_root / "class/power_supply").glob("*")):
        if _read(device / "type").lower() != "battery":
            continue
        model = _read(device / "model_name")
        capacity = _read(device / "capacity")
        capacity_label = (
            f"{capacity}%" if capacity.isdigit() and 0 <= int(capacity) <= 100 else ""
        )
        parts = [part for part in (
            model,
            capacity_label,
            states.get(_read(device / "status"), ""),
        ) if part]
        labels.append(" · ".join(parts) or device.name)
    return tuple(labels)


def named_devices(directory: Path, pattern: str, filename: str) -> tuple[str, ...]:
    names = (_read(device / filename) for device in sorted(directory.glob(pattern)))
    return tuple(dict.fromkeys(name for name in names if name))


def nvidia_runtime_status(success: bool, stdout: str, stderr: str) -> str:
    if success:
        versions = tuple(dict.fromkeys(
            line.strip() for line in stdout.splitlines() if line.strip()
        ))
        if versions:
            return f"NVML доступна · драйвер {', '.join(versions)}"
        return "GPU не найдена в NVML"
    output = f"{stdout}\n{stderr}".lower()
    if "driver/library version mismatch" in output:
        return "Несовпадение версии драйвера ядра и библиотеки NVML"
    return "NVML не ответила; проверьте состояние драйвера"


def system_info(
    sys_root: Path = Path("/sys"),
    proc_root: Path = Path("/proc"),
    root_path: Path = Path("/"),
) -> SystemInfo:
    uname = platform.uname()
    try:
        memory = memory_total((proc_root / "meminfo").read_text())
    except OSError:
        memory = None
    try:
        disk = shutil.disk_usage(root_path)
        storage = f"{readable_bytes(disk.free)} свободно из {readable_bytes(disk.total)}"
    except OSError:
        storage = "Недоступно"
    graphics = graphics_devices(sys_root)
    batteries = battery_devices(sys_root)
    audio = named_devices(sys_root / "class/sound", "card[0-9]*", "id")
    cameras = named_devices(sys_root / "class/video4linux", "video[0-9]*", "name")
    return SystemInfo(
        system="Localzet OS (Ubuntu-based)",
        kernel=uname.release,
        architecture=uname.machine,
        processors=str(os.cpu_count() or "Неизвестно"),
        processor_model=processor_model(_read(proc_root / "cpuinfo")),
        memory=readable_bytes(memory) if memory is not None else "Недоступно",
        root_storage=storage,
        graphics="; ".join(graphics) if graphics else "Не обнаружена",
        nvidia_present=any(item.startswith("NVIDIA ") for item in graphics),
        battery="; ".join(batteries) if batteries else "Не обнаружена",
        audio=", ".join(audio) if audio else "Не обнаружено",
        cameras=", ".join(cameras) if cameras else "Не обнаружена",
    )


def load_modules(directory: Path) -> tuple[Module, ...]:
    """Describes capabilities, NOT whether they are installed or enabled."""
    return tuple(sorted(load_catalog(directory).values(), key=lambda x: x.title.casefold()))


def status_label(status: str) -> str:
    return {"planned": "В планах", "prototype": "Прототип", "supported": "Поддерживается"}.get(status, "Неизвестно")

#!/usr/bin/env python3
"""CI-only, non-destructive discovery of the real Desktop Bootstrap UI.

Only newly created scratch disk files are attached. No NoCloud seed, host
block device, automated final confirmation, or release artifact is allowed.
Discovery success is deliberately not interactive installation acceptance.
"""
import argparse
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import tempfile
import time

from PIL import Image, ImageStat

spec = importlib.util.spec_from_file_location(
    "qemu_live_visual", Path(__file__).with_name("qemu-live-visual.py")
)
visual = importlib.util.module_from_spec(spec)
spec.loader.exec_module(visual)

DISK_SIZE = 40 * 1024**3
WIDTH, HEIGHT = 1536, 1024
TARGET_SERIAL = "LZ_UI_TARGET"
CONTROL_SERIAL = "LZ_UI_KEEP"
CONSOLE = re.compile(r"gnu grub|kernel panic|display output is not active|systemd\s*\[\s*1\s*\]|\btty\d+\b|login:|run a command", re.I)
SCREENS = {
    "confirmation": ("ready to install", "review your choices", "confirm installation", "write changes to disk", "готово к установке", "просмотрите свой выбор", "подтвердите установку", "записать изменения"),
    "guided-storage": ("choose where to install", "select drive:", "выберите диск:", "диск будет использован целиком"),
    "storage": ("disk setup", "disk partitioning", "erase disk and install", "manual partitioning", "install alongside", "настройка диска", "разметка диска", "стереть диск", "ручная разметка", "ручная установка", "установить рядом"),
    "try-install": ("try or install", "try ubuntu", "try localzet", "попробовать или установить", "попробовать ubuntu", "попробовать localzet"),
    "language": ("choose your language", "welcome to ubuntu", "welcome to localzet", "выберите язык", "добро пожаловать"),
    "accessibility": ("accessibility", "специальные возможности"),
    "keyboard": ("keyboard layout", "раскладка клавиатуры"),
    "network": ("connect to the internet", "internet connection", "подключение к интернету", "подключитесь к интернету"),
    "applications": ("what apps", "default selection", "extended selection", "выбор приложений", "набор приложений"),
    "installation-mode": ("interactive installation", "интерактивная установка"),
    "software": ("third-party software", "proprietary software", "стороннее программное обеспечение", "проприетарное"),
}
NEXT = {"next", "далее", "продолжить", "continue"}
# Localized strings reviewed against upstream source, not a guarantee of the seeded snap revision.
PRODUCTS = ("ubuntu", "ubuntu 26.04", "ubuntu 26.04 lts", "localzet", "localzet os")
INSTALL_OPTIONS = {f"{verb} {product}" for verb in ("install", "установить") for product in PRODUCTS}
ERASE_OPTIONS = {f"{verb} {product}" for verb in ("erase disk and install", "стереть диск и установить") for product in PRODUCTS}
DATA_LOSS = ("all data and partitions on the disk will be erased", "all data", "все данные", "все разделы")


def classify_screen(text):
    normalized = " ".join(text.casefold().split())
    if not normalized or CONSOLE.search(normalized):
        return None
    for screen, phrases in SCREENS.items():
        if any(phrase in normalized for phrase in phrases):
            return screen
    return None


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def create_disks(scratch):
    target = scratch / "target.raw"
    control = scratch / "control.raw"
    for path in (target, control):
        with path.open("xb") as stream:
            stream.truncate(DISK_SIZE)
    # Construct an existing GPT and ext4 partition in a regular scratch file,
    # never on a loop device or host block device.
    subprocess.run(["sfdisk", "--no-reread", "--no-tell-kernel", str(control)],
                   input="label: gpt\nstart=2048, size=2097152, type=linux\n",
                   text=True, check=True, timeout=30)
    subprocess.run(["mkfs.ext4", "-F", "-b", "4096", "-L", "LZ_KEEP_DATA",
                    "-E", "offset=1048576", str(control), "262144"],
                   check=True, timeout=60)
    return target, control


def disk_arguments(scratch, target, control):
    if target == control:
        raise ValueError("two distinct scratch disks are required")
    result = []
    for path, name, serial in ((target, "target", TARGET_SERIAL),
                               (control, "control", CONTROL_SERIAL)):
        if (path.parent != scratch or path.is_symlink()
                or not stat.S_ISREG(path.stat().st_mode)
                or path.stat().st_nlink != 1):
            raise ValueError("only new regular scratch disk files are permitted")
        result.extend(["-drive", f"if=none,id={name},file={path},format=raw",
                       "-device", f"virtio-blk-pci,drive={name},serial={serial}"])
    return result


def frame(qmp, output, name, records):
    raw = output / f".{name}.ppm"
    png = output / f"{name}.png"
    qmp.execute("screendump", {"filename": str(raw)})
    with Image.open(raw) as image:
        rgb = image.convert("RGB")
        stats = ImageStat.Stat(rgb)
        size = list(rgb.size)
        rgb.save(png)
    raw.unlink()
    ocr = subprocess.run(["tesseract", str(png), "stdout", "-l", "eng+rus",
                          "--psm", "11"], capture_output=True, text=True,
                         check=True, timeout=40).stdout
    record = {"file": png.name, "sha256": digest(png), "resolution": size,
              "ocr": ocr, "screen": classify_screen(ocr),
              "active_frame": (size == [WIDTH, HEIGHT] and max(stats.stddev) >= 3
                               and max(stats.mean) >= 8 and bool(ocr.strip())
                               and not CONSOLE.search(ocr))}
    records.append(record)
    print(f"QMP {name}: {record['screen']} active={record['active_frame']}", flush=True)
    return record


def click_exact(qmp, png, choices, *, bottom=False):
    """Only click one exact visible text line; ambiguity must stop navigation."""
    import csv
    import io
    data = subprocess.run(["tesseract", str(png), "stdout", "-l", "eng+rus",
                           "--psm", "11", "tsv"], capture_output=True, text=True,
                          check=True, timeout=40).stdout
    lines = {}
    for row in csv.DictReader(io.StringIO(data), delimiter="\t"):
        if row["text"].strip() and float(row["conf"]) >= 60:
            key = tuple(row[k] for k in ("block_num", "par_num", "line_num"))
            lines.setdefault(key, []).append(row)
    matches = []
    for words in lines.values():
        text = " ".join(w["text"].casefold() for w in words)
        if text not in choices:
            continue
        x = (int(words[0]["left"]) + int(words[-1]["left"]) + int(words[-1]["width"])) // 2
        y = int(words[0]["top"]) + int(words[0]["height"]) // 2
        if not bottom or y >= HEIGHT * 2 // 3:
            matches.append((x, y))
    if len(matches) != 1:
        raise RuntimeError(f"expected exactly one safe visible action {sorted(choices)}; found {matches}")
    x, y = matches[0]
    qmp.execute("input-send-event", {"events": [
        {"type": "abs", "data": {"axis": "x", "value": round(x * 32767 / (WIDTH - 1))}},
        {"type": "abs", "data": {"axis": "y", "value": round(y * 32767 / (HEIGHT - 1))}},
        {"type": "btn", "data": {"button": "left", "down": True}},
        {"type": "btn", "data": {"button": "left", "down": False}},
    ]})


def launch(qmp):
    visual.press(qmp, "alt", "f2")
    time.sleep(1)
    for char in "snap run ubuntu-desktop-bootstrap":
        visual.press(qmp, {" ": "spc", "-": "minus"}.get(char, char))
        time.sleep(0.13)
    visual.press(qmp, "enter")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("iso", type=Path)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--firmware", choices=("bios", "uefi"), required=True)
    parser.add_argument("--accel", choices=("kvm", "tcg"), default="kvm")
    parser.add_argument("--ovmf-code", type=Path)
    parser.add_argument("--ovmf-vars", type=Path)
    args = parser.parse_args()
    if os.environ.get("GITHUB_ACTIONS") != "true":
        parser.error("this discovery runner is restricted to GitHub Actions")
    iso = args.iso.resolve(strict=True)
    if not iso.is_file():
        parser.error("ISO must be a regular file")
    if args.firmware == "uefi" and not all(p and p.is_file() for p in (args.ovmf_code, args.ovmf_vars)):
        parser.error("UEFI requires OVMF code and variable files")
    args.out = args.out.resolve()
    args.out.mkdir(parents=True, exist_ok=False)
    accel = visual.choose_acceleration(args.accel)
    records = []
    report = {"firmware": args.firmware, "source_sha": os.environ.get("GITHUB_SHA"),
              "capture_method": "real QEMU QMP screendump", "interactive_acceptance": False,
              "final_confirmation_sent": False, "frames": records, "status": "incomplete"}
    with tempfile.TemporaryDirectory(prefix="localzet-interactive-") as temp:
        scratch = Path(temp)
        target, control = create_disks(scratch)
        report["before"] = {p.name: digest(p) for p in (target, control)}
        serial = args.out / "guest-serial.log"
        stderr = args.out / "qemu-stderr.log"
        monitor = scratch / "qmp.sock"
        agent_socket = scratch / "agent.sock"
        command = ["qemu-system-x86_64", "-machine", "q35", "-accel", accel,
                   "-cpu", "host" if accel == "kvm" else "max", "-m", "6144", "-smp", "2",
                   "-nic", "user,model=virtio-net-pci", "-device", f"virtio-vga,xres={WIDTH},yres={HEIGHT},edid=on",
                   "-device", "qemu-xhci,id=xhci", "-device", "usb-tablet,bus=xhci.0",
                   "-device", "virtio-serial-pci", "-chardev", f"socket,id=visual-control,path={agent_socket},server=on,wait=off",
                   "-device", "virtserialport,chardev=visual-control,name=org.localzet.visual-test",
                   "-display", "none", "-monitor", "none", "-no-reboot",
                   "-qmp", f"unix:{monitor},server=on,wait=off", "-serial", f"file:{serial}",
                   "-cdrom", str(iso), "-boot", "order=d",
                   *disk_arguments(scratch, target, control)]
        if args.firmware == "uefi":
            variables = scratch / "vars.fd"
            shutil.copyfile(args.ovmf_vars, variables)
            command += ["-drive", f"if=pflash,format=raw,readonly=on,file={args.ovmf_code.resolve()}",
                        "-drive", f"if=pflash,format=raw,file={variables}"]
        qmp = agent = None
        with stderr.open("wb") as errors:
            process = subprocess.Popen(command, stdout=subprocess.DEVNULL, stderr=errors)
            try:
                qmp = visual.QMP(monitor, timeout=30)
                agent = visual.GuestControl(agent_socket, timeout=30)
                report["graphical_vt"] = visual.wait_for_ready(serial, process, 480, stderr)
                report["wayland_agent"] = agent.wait_ready(timeout=90)
                report["desktop"] = agent.call("desktop_ready")
                desktop = frame(qmp, args.out, "00-live-desktop", records)
                if not desktop["active_frame"] or not report["desktop"].get("ready"):
                    raise RuntimeError("GNOME desktop was not visible")
                # Allow the normal snap seed to settle; never launch a terminal.
                time.sleep(20)
                launch(qmp)
                deadline = time.monotonic() + 180
                current = None
                for attempt in range(25):
                    time.sleep(6)
                    current = frame(qmp, args.out, f"01-launch-{attempt:02d}", records)
                    if (current["active_frame"] and current["screen"]
                            and current["sha256"] != desktop["sha256"]):
                        break
                    if time.monotonic() >= deadline:
                        break
                if not current or not current["active_frame"] or not current["screen"]:
                    raise RuntimeError("no recognized real installer screen after launch")
                for step in range(12):
                    screen = current["screen"]
                    if screen == "guided-storage":
                        report["status"] = "guided-disk-screen-captured-review-required"
                        report["target_serial_visible"] = TARGET_SERIAL.casefold() in current["ocr"].casefold()
                        report["control_serial_visible"] = CONTROL_SERIAL.casefold() in current["ocr"].casefold()
                        # Stop without choosing a disk: the screenshot must establish
                        # whether an explicit persistent identity is actually offered.
                        break
                    if screen == "storage":
                        report["storage_mode_frame"] = current["file"]
                        normalized = " ".join(current["ocr"].casefold().split())
                        if not any(warning in normalized for warning in DATA_LOSS):
                            raise RuntimeError("no visible data-loss warning on storage mode page")
                        # This chooses a storage *mode*, not a target disk and not
                        # the final Install action. Upstream renders the disk chooser next.
                        click_exact(qmp, args.out / current["file"], ERASE_OPTIONS)
                        time.sleep(1)
                        current = frame(qmp, args.out, f"04-erase-mode-{step:02d}", records)
                        if not current["active_frame"] or current["screen"] != "storage":
                            raise RuntimeError("unexpected state after choosing storage mode")
                        click_exact(qmp, args.out / current["file"], NEXT, bottom=True)
                        time.sleep(5)
                        current = frame(qmp, args.out, f"05-guided-disk-{step:02d}", records)
                        if not current["active_frame"] or current["screen"] != "guided-storage":
                            raise RuntimeError("expected separate guided disk chooser; no further input sent")
                        continue
                    if screen not in {"language", "accessibility", "keyboard", "network",
                                      "applications", "try-install", "installation-mode", "software"}:
                        raise RuntimeError(f"stopping at unapproved navigation state: {screen}")
                    png = args.out / current["file"]
                    if screen == "try-install":
                        click_exact(qmp, png, INSTALL_OPTIONS)
                        time.sleep(1)
                        current = frame(qmp, args.out, f"02-choice-{step:02d}", records)
                        png = args.out / current["file"]
                    if screen == "installation-mode":
                        click_exact(qmp, png, {"interactive installation", "интерактивная установка"})
                        time.sleep(1)
                        current = frame(qmp, args.out, f"02-mode-{step:02d}", records)
                        png = args.out / current["file"]
                    if not current["active_frame"] or current["screen"] != screen:
                        raise RuntimeError("unexpected screen after non-destructive selection")
                    click_exact(qmp, png, NEXT, bottom=True)
                    time.sleep(5)
                    current = frame(qmp, args.out, f"03-navigation-{step:02d}", records)
                    if not current["active_frame"]:
                        raise RuntimeError("inactive navigation frame")
                else:
                    raise RuntimeError("guided disk chooser not reached within navigation limit")
            except Exception as error:
                report["error"] = str(error)
                if qmp:
                    try:
                        frame(qmp, args.out, "99-failure", records)
                    except Exception as capture_error:
                        report["diagnostic_capture_error"] = str(capture_error)
                raise
            finally:
                if process.poll() is None:
                    process.terminate()
                    try:
                        process.wait(timeout=15)
                    except subprocess.TimeoutExpired:
                        process.kill()
                        process.wait()
                if agent:
                    agent.close()
                if qmp:
                    qmp.close()
                report["after"] = {p.name: digest(p) for p in (target, control)}
                report["disks_unchanged"] = report["before"] == report["after"]
                (args.out / "manifest.json").write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n")
                if not report["disks_unchanged"]:
                    raise RuntimeError("a disposable disk changed before final confirmation")
    print("Discovery evidence captured; visual review and destructive confirmation remain blocked.", flush=True)


if __name__ == "__main__":
    main()

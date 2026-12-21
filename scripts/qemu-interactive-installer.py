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
READONLY_SERIAL = "LZ_UI_READONLY"
LUKS_SERIAL = "LZ_UI_LUKS"
APPLIED_PLAN_ATTESTATION = "subiquity-applied-actions-v1"
EXPECTED_SOURCE_ID = "localzet-desktop"
CONSOLE = re.compile(r"gnu grub|kernel panic|display output is not active|systemd\s*\[\s*1\s*\]|\btty\d+\b|login:|run a command", re.I)
SCREENS = {
    "confirmation": ("ready to install", "review your choices", "confirm installation", "write changes to disk", "готово к установке", "просмотрите свой выбор", "подтвердите установку", "записать изменения"),
    "guided-storage": ("choose where to install", "select drive:", "выберите диск:", "диск будет использован целиком"),
    "filesystem-encryption": ("file system and encryption", "filesystem and encryption", "файловая система и шифрование"),
    "storage": ("disk setup", "disk partitioning", "erase disk and install", "manual partitioning", "install alongside", "настройка диска", "разметка диска", "стереть диск", "ручная разметка", "ручная установка", "установить рядом"),
    "try-install": ("try or install", "try ubuntu", "try localzet", "попробовать или установить", "попробовать ubuntu", "попробовать localzet"),
    "language": ("choose your language", "выберите язык"),
    "accessibility": ("accessibility", "специальные возможности"),
    "keyboard": ("keyboard layout", "раскладка клавиатуры"),
    "network": ("connect to the internet", "internet connection", "подключение к интернету", "подключитесь к интернету"),
    "installer-update": ("update available for the installer", "installer update available", "доступно обновление для программы установки"),
    "applications": ("what apps", "default selection", "extended selection", "выбор приложений", "набор приложений", "какие приложения хотели бы установить"),
    "installation-mode": ("interactive installation", "интерактивная установка"),
    "software": ("third-party software", "proprietary software", "стороннее программное обеспечение", "проприетарное"),
}
NEXT = {"next", "далее", "продолжить", "continue", "skip", "пропустить"}
LOADING = ("preparing ubuntu", "preparing localzet", "подготовка ubuntu", "подготовка localzet")
OVERVIEW = ("type to search", "введите для поиска")
OCR_TIMEOUT = 90
HANDOFF_TIMEOUT = 240
REVIEW_REFUSAL_EVIDENCE_WAIT = 20
REVIEW_TARGET_REFUSAL = (
    "guest operation installer_prepare_test failed: "
    "Localzet chooser reported a handoff refusal: review-target"
)
INSTALLER_GUEST_FLOW_TIMEOUT = 370
# The independent guest review check is bounded at 120 s.
INSTALLER_REVIEW_STATE_RPC_TIMEOUT = 130
INSTALLER_TAB_LIMIT = 12
SOURCE_ONBOARDING_TIMEOUT = 240
SOURCE_FRAME_ATTEMPTS = 6
INSTALLER_WARNING = (
    "Я понимаю, что все разделы и данные на диске "
    f"serial:{TARGET_SERIAL} будут удалены"
)
def classify_screen(text):
    normalized = " ".join(text.casefold().split())
    if not normalized or CONSOLE.search(normalized):
        return None
    if any(phrase in normalized for phrase in LOADING):
        return "loading"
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


def create_protected_disks(scratch):
    readonly = scratch / "readonly.raw"
    luks = scratch / "luks.raw"
    for path in (readonly, luks):
        with path.open("xb") as stream:
            stream.truncate(DISK_SIZE)
    # A real LUKS signature in a new regular scratch file. The random key
    # is intentionally discarded; this is a fixture, not user encryption.
    subprocess.run(["cryptsetup", "luksFormat", "--type", "luks2", "--batch-mode",
                    "--pbkdf", "pbkdf2", "--pbkdf-force-iterations", "10000",
                    "--key-file", "-", str(luks)], input=os.urandom(64),
                   check=True, timeout=60)
    signature = subprocess.run(["blkid", "-p", "-s", "TYPE", "-o", "value", str(luks)],
                               check=True, capture_output=True, text=True, timeout=15)
    if signature.stdout.strip() != "crypto_LUKS":
        raise RuntimeError("LUKS fixture signature was not created")
    return readonly, luks


def disk_arguments(scratch, target, control, protected=None):
    devices = [(target, "target", TARGET_SERIAL, False),
               (control, "control", CONTROL_SERIAL, False)]
    if protected is not None:
        readonly, luks = protected
        devices += [(readonly, "readonly", READONLY_SERIAL, True),
                    (luks, "luks", LUKS_SERIAL, False)]
    if len({path for path, _, _, _ in devices}) != len(devices):
        raise ValueError("distinct scratch disks are required")
    result = ["-device", "virtio-scsi-pci,id=installer-scsi"]
    for scsi_id, (path, name, serial, readonly) in enumerate(devices):
        if (path.parent != scratch or path.is_symlink()
                or not stat.S_ISREG(path.stat().st_mode)
                or path.stat().st_nlink != 1):
            raise ValueError("only new regular scratch disk files are permitted")
        drive = f"if=none,id={name},file={path},format=raw"
        if readonly:
            drive += ",readonly=on"
        result.extend(["-drive", drive,
                       "-device", (f"scsi-hd,bus=installer-scsi.0,scsi-id={scsi_id},"
                                   f"drive={name},serial={serial},rotation_rate=1")])
    return result



# v10.2.1 matches the Actions VM. Query device backends, not anonymous
# parent/raw-file nodes: the top-level device name is our fixed -drive id.
# https://github.com/qemu/qemu/blob/v10.2.1/block/qapi.c#L732-L772
QMP_FIXTURE_ROLES = {"target": "target", "control": "keep", "readonly": "readonly", "luks": "luks"}
QMP_MUTATION_FIELDS = (
    "wr_operations", "wr_bytes", "unmap_operations", "unmap_bytes", "flush_operations",
    "failed_wr_operations", "invalid_wr_operations", "failed_unmap_operations",
    "invalid_unmap_operations", "failed_flush_operations", "invalid_flush_operations",
)


def fixture_block_counters(qmp):
    """Observe only scratch disk backends. Unknown data is never emitted."""
    try:
        rows = qmp.execute("query-blockstats", {"query-nodes": False})
    except (OSError, RuntimeError, ValueError):
        return None
    if not isinstance(rows, list) or not 1 <= len(rows) <= 64:
        return None
    result = {}
    for row in rows:
        if not isinstance(row, dict):
            return None
        name = row.get("device")
        if not isinstance(name, str) or name not in QMP_FIXTURE_ROLES:
            continue
        role = QMP_FIXTURE_ROLES[name]
        stats = row.get("stats")
        if role in result or not isinstance(stats, dict):
            return None
        counters = tuple(stats.get(field) for field in QMP_MUTATION_FIELDS)
        if any(type(value) is not int or not 0 <= value < 2**64 for value in counters):
            return None
        result[role] = counters
    return result if set(result) == set(QMP_FIXTURE_ROLES.values()) else None


def fixture_block_window(before, after):
    """Keep only fixed role/field names, not values, filenames or QMP data."""
    if before is None or after is None:
        return {"status": "unavailable"}
    result = {}
    for role, counters in after.items():
        row = dict(zip(QMP_MUTATION_FIELDS, zip(before[role], counters, strict=True), strict=True))
        result[role] = {
            "increased": [field for field, (previous, current) in row.items() if current > previous],
            "regressed": [field for field, (previous, current) in row.items() if current < previous],
        }
    return {"status": "observed", "roles": result}


def read_evidence(path):
    if not path.is_file():
        return []
    records = []
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        try:
            record = json.loads(line)
        except ValueError:
            continue  # Last record can still be in flight while QEMU runs.
        if isinstance(record, dict):
            records.append(record)
    return records


def wait_for_handoff_record(path, process, timeout=HANDOFF_TIMEOUT, *, phase="post-handoff"):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        records = read_evidence(path)
        record = next((item for item in reversed(records)
                       if item.get("type") == "storage"
                       and item.get("phase") == phase), None)
        if record is not None:
            return record
        if process.poll() is not None:
            raise RuntimeError(f"QEMU exited before {phase} storage evidence arrived")
        time.sleep(1)
    raise TimeoutError(f"Subiquity {phase} storage evidence was not observed")



def wait_for_review_refusal_evidence(path, process, timeout=REVIEW_REFUSAL_EVIDENCE_WAIT):
    """Leave a refused scratch guest alive briefly for read-only independent evidence."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        for record in read_evidence(path):
            if (record.get("type") == "post-handoff-attestation-refused"
                    and record.get("code") == "protected-action-drift"
                    and type(record.get("changed_action_count")) is int
                    and record["changed_action_count"] > 0
                    and isinstance(record.get("groups"), list) and record["groups"]):
                return "protected-drift-observed"
            target = record.get("target")
            if (record.get("type") == "storage" and record.get("phase") == "post-handoff"
                    and record.get("installer_state") == "NEEDS_CONFIRMATION"
                    and isinstance(target, dict) and target.get("attestation") == APPLIED_PLAN_ATTESTATION):
                return "independent-attestation-observed"
        if process.poll() is not None:
            return "unavailable-guest-exit"
        time.sleep(min(0.5, max(0.0, deadline - time.monotonic())))
    return "unavailable-timeout"


REVIEW_DRIFT_REASON_CODES = frozenset({
    "devlinks-format", "devlinks-membership", "stat-format", "stat-in-flight",
    "stat-write-discard-flush", "stat-read-counter-regressed",
})


def review_drift_reason_codes(records):
    """Report only classified public enums, never guest-provided values."""
    codes = set()
    for record in records:
        if (record.get("type") != "post-handoff-attestation-refused"
                or record.get("code") != "protected-action-drift"):
            continue
        groups = record.get("groups")
        if not isinstance(groups, list) or not 1 <= len(groups) <= 64:
            continue
        for group in groups:
            value = group.get("equivalence_refusal") if isinstance(group, dict) else None
            if isinstance(value, str) and value in REVIEW_DRIFT_REASON_CODES:
                codes.add(value)
    return sorted(codes)


def prepare_handoff_and_preserve_refusal(agent, evidence_file, process, report):
    try:
        return agent.call("installer_prepare_test", timeout=INSTALLER_GUEST_FLOW_TIMEOUT)
    except RuntimeError as error:
        if str(error) == REVIEW_TARGET_REFUSAL:
            # The privileged helper can refuse before the separate observer's
            # next poll. Record only whether independent evidence arrived; the
            # original refusal must remain terminal, whatever it reports.
            try:
                report["review_refusal_observation"] = wait_for_review_refusal_evidence(
                    evidence_file, process,
                )
            except OSError:
                report["review_refusal_observation"] = "unavailable-read"
            observation = report["review_refusal_observation"]
            if observation in {"protected-drift-observed", "independent-attestation-observed",
                               "unavailable-timeout", "unavailable-guest-exit", "unavailable-read"}:
                # The report is still saved in the artifact. Surface only a
                # fixed outcome in CI so the refusal can be triaged from logs.
                print(f"review-target independent observation: {observation}", flush=True)
            if observation == "protected-drift-observed":
                try:
                    codes = review_drift_reason_codes(read_evidence(evidence_file))
                except OSError:
                    codes = []
                if codes:
                    report["protected_drift_reason_codes"] = codes
                    print("review-target protected changes: " + ",".join(codes), flush=True)
        raise


def assess_backend(record):
    """Observe actual guided eligibility, not permission to write or manual refusal."""
    if record.get("type") != "storage":
        raise ValueError("missing completed backend snapshot")
    if record.get("phase") != "pre-handoff":
        raise ValueError("guided discovery snapshot must be pre-handoff")
    storage, guided = record["storage"], record["guided"]
    if (storage.get("status") != "DONE" or guided.get("status") != "DONE"
            or guided.get("configured_present") is not False):
        raise ValueError("backend probe not completed")
    devices = record["inventory"]["blockdevices"]
    expected = {TARGET_SERIAL, CONTROL_SERIAL, READONLY_SERIAL, LUKS_SERIAL}
    physical = [d for d in devices if d.get("type") == "disk"]
    if len(physical) != len(expected) or {d.get("serial") for d in physical} != expected:
        raise ValueError("unexpected guest physical disks")
    by_serial = {d["serial"]: d for d in physical}
    if by_serial[READONLY_SERIAL].get("ro") is not True:
        raise ValueError("read-only fixture was not read-only in the guest")
    if by_serial[LUKS_SERIAL].get("fstype") != "crypto_LUKS":
        raise ValueError("LUKS fixture not detected by guest lsblk")
    control = by_serial[CONTROL_SERIAL]
    if control.get("pttype") != "gpt" or not any(
            p.get("fstype") == "ext4" for p in (control.get("children") or [])):
        raise ValueError("existing GPT/ext4 control fixture not detected")
    if not isinstance(storage.get("disks"), list) or not isinstance(guided.get("targets"), list):
        raise ValueError("malformed backend response")
    media_path = record.get("live_source")
    if not any(d.get("type") == "rom" and d.get("path") == media_path and
               d.get("ro") is True for d in devices):
        raise ValueError("could not bind mounted Live optical medium to guest inventory")
    fixture_paths = [d.get("path") for d in physical] + [media_path]
    if (any(not isinstance(path, str) or not re.fullmatch(r"/dev/[a-zA-Z0-9_-]+", path)
            for path in fixture_paths) or len(set(fixture_paths)) != len(fixture_paths)):
        raise ValueError("ambiguous or invalid guest fixture path")
    disk_paths = {}
    disk_ids = set()
    for disk in storage["disks"]:
        disk_id = disk.get("id")
        path = disk.get("path")
        if not isinstance(disk_id, str) or not disk_id or disk_id in disk_ids:
            raise ValueError("ambiguous backend disk id")
        disk_ids.add(disk_id)
        # Absence is meaningful only if every backend disk can be bound to
        # exactly one observed fixture. Unknown aliases must fail closed;
        # never infer a device identity from a label or enumeration order.
        if not isinstance(path, str) or path not in fixture_paths:
            raise ValueError(f"unbound backend disk path: {path!r}")
        if path in disk_paths:
            raise ValueError("ambiguous backend disk path")
        disk_paths[path] = disk_id
    offered = {}
    for target in guided["targets"]:
        allowed = target.get("allowed")
        if not isinstance(allowed, list) or any(
                not isinstance(capability, str) or not capability for capability in allowed):
            raise ValueError("unknown guided capability list")
        disk_id = target.get("disk_id")
        if disk_id is None:
            if allowed != ["MANUAL"]:
                raise ValueError("unbound guided candidate is not the manual option")
            continue  # Manual mode has no disk id: cannot prove manual exclusion.
        if not isinstance(disk_id, str) or disk_id not in disk_ids:
            raise ValueError("guided target references unknown backend disk")
        offered.setdefault(disk_id, set()).update(str(capability) for capability in allowed)

    def observation(path):
        disk_id = disk_paths.get(path)
        capabilities = sorted(offered.get(disk_id, set()))
        return {"path": path, "backend_disk_id": disk_id,
                "allowed_guided_capabilities": capabilities,
                "guided_offered": bool(capabilities)}

    target = observation(by_serial[TARGET_SERIAL]["path"])
    if not target["guided_offered"]:
        raise ValueError("positive control target is not offered for guided install")
    protected = {CONTROL_SERIAL: observation(control["path"]),
                 READONLY_SERIAL: observation(by_serial[READONLY_SERIAL]["path"]),
                 LUKS_SERIAL: observation(by_serial[LUKS_SERIAL]["path"]),
                 "live-medium": observation(media_path)}
    return {"target": target, "control": observation(control["path"]),
            "protected": protected,
            "protected_guided_offered": [name for name, result in protected.items()
                                         if result["guided_offered"]],
            "manual_path_unverified": True, "write_boundary_verified": False}


def require_post_handoff_evidence(record, target_serial, hashes_before, hashes_after, *, firmware):
    """Require a real final-review screen and unchanged disposable disks."""
    if not isinstance(record, dict) or record.get("type") != "storage":
        raise ValueError("missing post-handoff installer evidence")
    if record.get("phase") != "post-handoff":
        raise ValueError("installer evidence must be post-handoff")
    if record.get("installer_state") != "NEEDS_CONFIRMATION":
        raise ValueError("Subiquity is not waiting for final confirmation")
    if record.get("final_confirmation_started") is not False:
        raise ValueError("final confirmation must not have started")
    config = record.get("autoinstall")
    target = record.get("target")
    if (not isinstance(config, dict) or config.get("target_serial") != target_serial
            or not isinstance(target, dict) or target.get("target_serial") != target_serial
            or type(target.get("configured_target_count")) is not int
            or target.get("configured_target_count") != 1
            or target.get("attestation") != APPLIED_PLAN_ATTESTATION
            or target.get("partition_table") != "gpt"
            or firmware not in {"bios", "uefi"} or target.get("bootloader") != firmware.upper()
            or not isinstance(target.get("configured_disk_id"), str)
            or not target["configured_disk_id"]):
        raise ValueError("applied storage plan is not bound to the selected serial")
    partitions = target.get("partitions")
    boot_kind = "efi-system" if firmware == "uefi" else "bios-grub"
    if (not isinstance(partitions, list) or len(partitions) != 2
            or any(not isinstance(part, dict) or type(part.get("size_bytes")) is not int
                   or part["size_bytes"] <= 0 or type(part.get("number")) is not int
                   or part["number"] != number or part.get("role") != role
                   for part, number, role in zip(partitions, (1, 2), (boot_kind, "ext4-root")))):
        raise ValueError("applied storage plan is missing the exact root and firmware partitions")

    ui = record.get("ui")
    if (not isinstance(ui, dict) or ui.get("page") != "confirmation"
            or ui.get("active") is not True
            or ui.get("final_confirmation_started") is not False):
        raise ValueError("active installer confirmation page was not proven")
    title = ui.get("window")
    if (not isinstance(title, str) or not title.strip()
            or not any(token in title.casefold() for token in (
                "ubuntu", "localzet", "убунту", "локалзет",
            ))):
        raise ValueError("active confirmation window is not a recognized installer")

    frame_record = record.get("frame")
    frame_hash = frame_record.get("sha256") if isinstance(frame_record, dict) else None
    resolution = frame_record.get("resolution") if isinstance(frame_record, dict) else None
    if (not isinstance(frame_record, dict) or frame_record.get("active_frame") is not True
            or frame_record.get("screen") != "confirmation"
            or not isinstance(frame_hash, str) or not re.fullmatch(r"[0-9a-f]{64}", frame_hash)
            or resolution != [WIDTH, HEIGHT]):
        raise ValueError("QMP framebuffer does not prove the active confirmation screen")
    ocr = frame_record.get("ocr")
    if not isinstance(ocr, str):
        raise ValueError("Missing framebuffer text for the final review")
    ocr = ocr.casefold()
    firmware_words = ("efi",) if firmware == "uefi" else ("bios", "grub")
    if (not all(word in ocr for word in (target_serial.casefold(), "gpt", "ext4"))
            or not any(word in ocr for word in firmware_words)):
        raise ValueError("QMP review does not visibly show the selected target and partition/boot plan")

    hashes_valid = (
        isinstance(hashes_before, dict) and bool(hashes_before)
        and isinstance(hashes_after, dict)
        and set(hashes_before) == set(hashes_after)
        and all(isinstance(value, str) and re.fullmatch(r"[0-9a-f]{64}", value)
                for value in hashes_before.values())
        and all(isinstance(value, str) and re.fullmatch(r"[0-9a-f]{64}", value)
                for value in hashes_after.values())
    )
    if not hashes_valid or hashes_before != hashes_after:
        raise ValueError("scratch disk hashes changed during handoff")
    return {"phase": "post-handoff", "target_serial": target_serial,
            "installer_state": "NEEDS_CONFIRMATION", "frame_sha256": frame_hash,
            "disks_unchanged": True, "final_confirmation_started": False}


def recognize(png):
    args = ["tesseract", str(png), "stdout", "-l", "eng+rus", "--psm", "11"]
    # QEMU and Tesseract compete for the same CI CPUs. Avoid OpenMP
    # oversubscription on noisy full-desktop screenshots.
    return subprocess.run(args, capture_output=True, text=True, check=True,
                          timeout=OCR_TIMEOUT, env=os.environ | {"OMP_THREAD_LIMIT": "1"}).stdout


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
    ocr_error = None
    try:
        ocr = recognize(png)
    except subprocess.TimeoutExpired:
        ocr = ""
        ocr_error = "OCR timed out; frame retained, no navigation allowed"
    record = {"file": png.name, "sha256": digest(png), "resolution": size,
              "ocr": ocr, "ocr_error": ocr_error, "screen": classify_screen(ocr),
              "active_frame": (size == [WIDTH, HEIGHT] and max(stats.stddev) >= 3
                               and max(stats.mean) >= 8 and bool(ocr.strip())
                               and not CONSOLE.search(ocr))}
    records.append(record)
    print(f"QMP {name}: {record['screen']} active={record['active_frame']}", flush=True)
    return record


# Pinned Bootstrap 665 onboarding only. CodecsAndDrivers.Next saves the
# chosen install source; the first StoragePage load merely reads the model.
# The historical route is proven in real BIOS and UEFI frames (run #559).
SOURCE_NEXT = {
    "language": {"accessibility", "keyboard"},
    "accessibility": {"keyboard"},
    "keyboard": {"network"},
    "network": {"installer-update", "try-install", "installation-mode", "applications", "software"},
    "installer-update": {"try-install", "installation-mode", "applications", "software"},
    "try-install": {"installation-mode", "applications", "software"},
    "installation-mode": {"applications", "software"},
    "applications": {"software"},
    "software": {"storage"},
}
SOURCE_BUTTONS = {"next", "continue", "далее", "продолжить"}
SOURCE_UPDATE_SKIP = {"skip", "пропустить"}
SOURCE_STORAGE_TITLES = {"disk setup", "настройка диска"}


ACCESSIBLE_ACTION_BUTTONS = {
    "next": NEXT,
    "source-next": SOURCE_BUTTONS | SOURCE_UPDATE_SKIP,
}
ACCESSIBLE_ACTION_PAGES = {
    "next": set(SCREENS) - {
        "confirmation", "guided-storage", "loading",
    },
    "source-next": set(SOURCE_NEXT),
}
STORAGE_OPTIONS = {"alongside", "erase", "manual"}
KNOWN_INSTALLER_OPTIONS = {
    "storage": STORAGE_OPTIONS,
    "filesystem-encryption": {"none", "encrypted"},
}
SAFE_ACTION_OPTIONS = {
    "storage": {"erase"},
    "filesystem-encryption": {"none"},
}


def activate_installer_action(agent, action, page):
    """Use AT-SPI only after the guest validates any storage choice."""
    if (action not in ACCESSIBLE_ACTION_BUTTONS
            or page not in ACCESSIBLE_ACTION_PAGES[action]):
        raise ValueError(f"unapproved installer UI action/page: {action}/{page}")
    result = agent.call("installer_action", {"action": action, "page": page})
    if (result.get("action") != action or result.get("page") != page
            or result.get("button", "").casefold() not in ACCESSIBLE_ACTION_BUTTONS[action]
            or result.get("page_marker", "").casefold() not in SCREENS.get(page, ())
            or not any(token in result.get("window", "").casefold()
                       for token in ("ubuntu", "localzet"))
            or not result.get("page_marker")):
        raise RuntimeError(f"guest did not confirm the requested accessible installer action: {result}")
    if (page == "filesystem-encryption"
            and result.get("selected_option") != "none"):
        raise RuntimeError("guest did not confirm that filesystem encryption is disabled")
    if page == "storage" and result.get("selected_option") != "erase":
        raise RuntimeError("guest did not confirm that erase mode is selected")
    return result


def inspect_installer_option(agent, page):
    """Read the selected option on one known storage-related page."""
    if page not in SAFE_ACTION_OPTIONS:
        raise ValueError(f"unsupported installer inspection page: {page}")
    result = agent.call("installer_inspect", {"page": page})
    if (result.get("page") != page
            or result.get("page_marker", "").casefold() not in SCREENS[page]
            or result.get("selected_option") not in KNOWN_INSTALLER_OPTIONS[page]
            or not any(token in result.get("window", "").casefold()
                       for token in ("ubuntu", "localzet"))):
        raise RuntimeError(f"guest did not confirm the selected {page} option: {result}")
    return result


def inspect_storage_mode(agent):
    return inspect_installer_option(agent, "storage")


def select_installer_option(agent, page, option):
    """Set one explicitly approved non-write choice and verify it in guest."""
    if option not in SAFE_ACTION_OPTIONS.get(page, set()):
        raise ValueError(f"unapproved installer option: {page}/{option}")
    result = agent.call("installer_select", {"page": page, "option": option})
    if (result.get("page") != page or result.get("selected_option") != option
            or result.get("page_marker", "").casefold() not in SCREENS.get(page, ())
            or not any(token in result.get("window", "").casefold()
                       for token in ("ubuntu", "localzet"))):
        raise RuntimeError(f"guest did not confirm the requested installer option: {result}")
    return result


def require_target_identity_evidence(report):
    if report.get("status") != "guided-disk-screen-captured-review-required":
        raise RuntimeError("no explicit guided disk chooser was reached")
    if report.get("target_serial_visible") is not True:
        raise RuntimeError("guided disk chooser does not show the target's persistent identity")
    if report.get("control_serial_visible") is not True:
        raise RuntimeError("guided disk chooser does not distinguish the existing data disk")


def require_screen_transition(previous, current):
    if not current.get("active_frame"):
        raise RuntimeError("inactive QMP framebuffer after installer action")
    if not current.get("screen") or current["screen"] == previous:
        raise RuntimeError(f"installer page did not advance from {previous}: {current.get('screen')}")
    return current


def wait_for_graphical_frame(qmp, output, records, vt):
    """Do not classify a stale kernel console as the Wayland desktop."""
    if not isinstance(vt, int) or not 1 <= vt <= 12:
        raise ValueError("invalid active graphical VT")
    # Select only the VT reported by the real guest session probe.
    visual.press(qmp, "ctrl", "alt", f"f{vt}")
    for attempt in range(20):
        time.sleep(3)
        current = frame(qmp, output, f"00-graphical-{attempt:02d}", records)
        if current["active_frame"]:
            return current
    raise RuntimeError("no active graphical QMP frame after GNOME readiness")


def wait_for_snap_ready(evidence_file, process, timeout=180):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        for record in read_evidence(evidence_file):
            snap = record.get("snap")
            if (record.get("type") == "snap-ready" and isinstance(snap, dict)
                    and snap.get("name") == "ubuntu-desktop-bootstrap"
                    and snap.get("status") == "active"
                    and isinstance(snap.get("revision"), str) and snap["revision"].isdigit()):
                return record
        if process.poll() is not None:
            raise RuntimeError("guest exited before installer snap was ready")
        time.sleep(2)
    raise RuntimeError("installer snap readiness not observed in guest evidence")


def wait_for_installer(qmp, output, records, timeout=360):
    """The actual upstream Live autostart owns launching the installer."""
    deadline = time.monotonic() + timeout
    attempt = 0
    overview_dismissed = False
    while time.monotonic() < deadline:
        current = frame(qmp, output, f"01-autostart-{attempt:02d}", records)
        attempt += 1
        if current["active_frame"]:
            normalized = " ".join(current["ocr"].casefold().split())
            if not overview_dismissed and any(phrase in normalized for phrase in OVERVIEW):
                visual.press(qmp, "esc")
                overview_dismissed = True
            elif current["screen"] and current["screen"] != "loading":
                return current
        time.sleep(6)
    raise RuntimeError("upstream autostart did not reach a recognized installer page; no relaunch or input")




def complete_bootstrap_source(qmp, agent, output, records, initial, actions,
                              timeout=SOURCE_ONBOARDING_TIMEOUT):
    """Use only the genuine onboarding wizard, stopping on first storage view."""
    current = initial
    deadline = time.monotonic() + timeout
    if not current.get("active_frame") or current.get("screen") != "language":
        raise RuntimeError("expected the active Bootstrap language page before source setup")
    for step in range(len(SOURCE_NEXT)):
        page = current["screen"]
        if page not in SOURCE_NEXT or not current.get("active_frame") or time.monotonic() >= deadline:
            raise RuntimeError("Bootstrap source setup stopped on an unapproved or expired page")
        result = activate_installer_action(agent, "source-next", page)
        labels = SOURCE_UPDATE_SKIP if page == "installer-update" else SOURCE_BUTTONS
        if (result.get("window") != "Localzet OS" or result.get("button", "").casefold() not in labels
                or (page == "installation-mode" and result.get("selected_option") != "interactive")):
            raise RuntimeError("Bootstrap did not attest the expected non-storage onboarding action")
        actions.append(result)

        for attempt in range(SOURCE_FRAME_ATTEMPTS):
            if time.monotonic() >= deadline:
                raise TimeoutError("Bootstrap source setup did not finish in time")
            time.sleep(2)
            observed = frame(qmp, output, f"01-source-{step:02d}-{attempt:02d}", records)
            screen = observed.get("screen")
            if not observed.get("active_frame") or screen in {None, "loading", page}:
                continue  # Inspect frames only; never retry the action.
            if screen not in SOURCE_NEXT[page]:
                raise RuntimeError("Bootstrap source setup reached an unexpected wizard page")
            if screen == "storage":
                text = " ".join(observed.get("ocr", "").casefold().split())
                if (page != "software" or not any(title in text for title in SOURCE_STORAGE_TITLES)):
                    raise RuntimeError("could not prove the initial, read-only Bootstrap storage page")
                return observed
            current = observed
            break
        else:
            raise TimeoutError("no verified Bootstrap source page transition")
    raise RuntimeError("Bootstrap source setup did not reach the storage boundary")


def capture_chooser_and_acknowledge(qmp, agent, output, records, report):
    """Drive only the focused, unchecked warning for the disposable test SSD."""
    def stage(name, selected, timeout):
        result = agent.call("installer_stage_test", {"stage": name}, timeout=timeout)
        if (result.get("window") != "Localzet Installer"
                or result.get("target_serial") != TARGET_SERIAL
                or result.get("target_selected") is not selected):
            raise RuntimeError(f"unverified Localzet chooser at stage {name}")
        if selected and (result.get("warning") != INSTALLER_WARNING
                         or result.get("checked") is not False
                         or type(result.get("focused")) is not bool):
            raise RuntimeError("unverified serial-bound warning; no keyboard input")
        return result

    report["chooser_ui"] = stage("open", False, INSTALLER_GUEST_FLOW_TIMEOUT)
    if not frame(qmp, output, "02-localzet-chooser", records)["active_frame"]:
        raise RuntimeError("QMP did not capture the active Localzet chooser")
    report["wipe_warning_ui"] = stage("select", True, INSTALLER_GUEST_FLOW_TIMEOUT)
    if not frame(qmp, output, "03-serial-bound-warning", records)["active_frame"]:
        raise RuntimeError("QMP did not capture the active serial-bound warning")

    # GTK 4 does not expose a click action for GtkCheckButton or implement
    # Component.GrabFocus. Only send Tab within the verified chooser, then
    # one Space to its exact focused warning. Never send keys to Bootstrap.
    for tab_count in range(INSTALLER_TAB_LIMIT + 1):
        state = stage("focus", True, 10)
        if state["focused"]:
            report["wipe_warning_focused_ui"] = state
            visual.press(qmp, "spc")
            # Let the event reach GTK before reading CHECKED over AT-SPI.
            time.sleep(0.25)
            return
        if tab_count < INSTALLER_TAB_LIMIT:
            visual.press(qmp, "tab")
            time.sleep(0.25)
    raise RuntimeError("serial-bound warning could not be focused; no acknowledgement")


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
        protected = create_protected_disks(scratch)
        disks = (target, control, *protected)
        report["before"] = {p.name: digest(p) for p in disks}
        serial = args.out / "guest-serial.log"
        stderr = args.out / "qemu-stderr.log"
        monitor = scratch / "qmp.sock"
        agent_socket = scratch / "agent.sock"
        evidence_file = args.out / "guest-storage-evidence.jsonl"
        command = ["qemu-system-x86_64", "-machine", "q35", "-accel", accel,
                   "-cpu", "host" if accel == "kvm" else "max", "-m", "6144", "-smp", "2",
                   "-nic", "user,model=virtio-net-pci", "-device", f"virtio-vga,xres={WIDTH},yres={HEIGHT},edid=on",
                   "-device", "qemu-xhci,id=xhci", "-device", "usb-tablet,bus=xhci.0",
                   "-device", "virtio-serial-pci", "-chardev", f"socket,id=visual-control,path={agent_socket},server=on,wait=off",
                   "-device", "virtserialport,chardev=visual-control,name=org.localzet.visual-test",
                   "-chardev", f"file,id=installer-evidence,path={evidence_file}",
                   "-device", "virtserialport,chardev=installer-evidence,name=org.localzet.installer-evidence",
                   "-display", "none", "-monitor", "none", "-no-reboot",
                   "-qmp", f"unix:{monitor},server=on,wait=off", "-serial", f"file:{serial}",
                   "-cdrom", str(iso), "-boot", "order=d",
                   *disk_arguments(scratch, target, control, protected)]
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
                # The earliest QMP sample is cumulative from backend creation.
                # Guest boot is not paused, so earlier activity belongs to this
                # first window rather than being assumed absent.
                initial_block = fixture_block_counters(qmp)
                empty_block = {role: (0,) * len(QMP_MUTATION_FIELDS)
                               for role in QMP_FIXTURE_ROLES.values()}
                io_windows = {"initial_qmp": fixture_block_window(empty_block, initial_block)}
                report["fixture_block_io"] = io_windows
                agent = visual.GuestControl(agent_socket, timeout=30)
                report["graphical_vt"] = visual.wait_for_ready(serial, process, 480, stderr)
                report["wayland_agent"] = agent.wait_ready(timeout=90)
                wait_for_graphical_frame(qmp, args.out, records, report["graphical_vt"])
                report["snap_ready"] = wait_for_snap_ready(evidence_file, process)
                report["launch_method"] = "upstream-autostart"
                # The guest test channel follows the actual Localzet UI and
                # stages only a serial-bound review. It never confirms install.
                initial = wait_for_installer(qmp, args.out, records)
                report["source_onboarding_actions"] = []
                source_boundary = complete_bootstrap_source(
                    qmp, agent, args.out, records, initial, report["source_onboarding_actions"],
                )
                report["source_storage_boundary_frame"] = source_boundary["file"]
                baseline = wait_for_handoff_record(evidence_file, process, timeout=60, phase="pre-handoff")
                if (baseline.get("graph_attestation_ready") is not True
                        or baseline.get("source_id") != EXPECTED_SOURCE_ID):
                    raise RuntimeError("no untouched storage baseline for the expected Localzet source")
                report["pre_handoff_source_id"] = baseline["source_id"]
                capture_chooser_and_acknowledge(qmp, agent, args.out, records, report)
                pre_stage = fixture_block_counters(qmp)
                io_windows["boot_to_pre_stage"] = fixture_block_window(initial_block, pre_stage)
                try:
                    report["handoff_ui"] = prepare_handoff_and_preserve_refusal(
                        agent, evidence_file, process, report,
                    )
                finally:
                    # On the expected typed refusal, the observation-only wait
                    # has completed and the guest is still running untouched.
                    # Sample before any review call, failure frame or VM exit.
                    post_attempt = fixture_block_counters(qmp) if process.poll() is None else None
                    attempt_window = fixture_block_window(pre_stage, post_attempt)
                    io_windows["attempt_before_review_or_teardown"] = attempt_window
                    if report.get("review_refusal_observation"):
                        # Fixed fixture roles and counter categories only; no raw stats.
                        for label, window in (
                            ("boot-to-review", io_windows["boot_to_pre_stage"]),
                            ("review-to-refusal-observer", attempt_window),
                        ):
                            if window["status"] != "observed":
                                print(f"review-target QMP {label}: unavailable", flush=True)
                                continue
                            for role in ("keep", "readonly", "luks"):
                                categories = window["roles"][role]
                                up = ",".join(categories["increased"]) or "none"
                                down = ",".join(categories["regressed"]) or "none"
                                print(
                                    f"review-target QMP {label} {role}: increased={up} regressed={down}",
                                    flush=True,
                                )
                storage_record = wait_for_handoff_record(evidence_file, process)
                storage_record["ui"] = agent.call(
                    "installer_review_state", timeout=INSTALLER_REVIEW_STATE_RPC_TIMEOUT,
                )
                storage_record["final_confirmation_started"] = False
                review_frame = frame(qmp, args.out, "07-final-review", records)
                storage_record["frame"] = review_frame
                report["target_serial"] = TARGET_SERIAL
                report["final_review"] = require_post_handoff_evidence(
                    storage_record, TARGET_SERIAL, report["before"],
                    {p.name: digest(p) for p in disks}, firmware=args.firmware,
                )
                report["status"] = "serial-bound-final-review-captured"
                report["confirmation_ui"] = storage_record["ui"]
                report["storage_phase"] = storage_record["phase"]
                report["installer_state"] = storage_record["installer_state"]
                report["final_confirmation_sent"] = False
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
                guest_records = read_evidence(evidence_file)
                storage_record = next((r for r in guest_records if r.get("type") == "storage"
                                       and r.get("phase") == "pre-handoff"), None)
                try:
                    report["backend_assessment"] = assess_backend(storage_record or {})
                except (KeyError, TypeError, ValueError) as error:
                    report["backend_assessment_error"] = str(error)
                report["after"] = {p.name: digest(p) for p in disks}
                report["disks_unchanged"] = report["before"] == report["after"]
                (args.out / "manifest.json").write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n")
                if report.get("review_refusal_observation"):
                    # Report only fixed fixture roles and post-teardown equality.
                    # Equal final bytes do not exclude a transient mutation.
                    for role, path in zip(("target", "keep", "readonly", "luks"), disks, strict=True):
                        unchanged = report["before"][path.name] == report["after"][path.name]
                        verdict = "unchanged" if unchanged else "changed"
                        print(f"review-target fixture SHA256 after teardown {role}: {verdict}",
                              flush=True)
                if not report["disks_unchanged"]:
                    raise RuntimeError("a disposable disk changed before final confirmation")
                if "error" not in report:
                    # In this path `guided.targets` are potential choices;
                    # only Subiquity's attested applied model is active.
                    if ("backend_assessment_error" in report
                            and report.get("status") != "serial-bound-final-review-captured"):
                        raise RuntimeError(report["backend_assessment_error"])
                    if (report.get("status") != "serial-bound-final-review-captured"
                            and report.get("backend_assessment", {}).get("protected_guided_offered")):
                        raise RuntimeError("protected disk offered by real guided storage API: " +
                                           repr(report["backend_assessment"]["protected_guided_offered"]))
    if report.get("status") != "serial-bound-final-review-captured":
        raise RuntimeError("serial-bound final review acceptance was not completed")
    print("Serial-bound Ubuntu final review captured; final confirmation was not sent.", flush=True)


if __name__ == "__main__":
    main()

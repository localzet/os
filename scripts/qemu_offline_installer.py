#!/usr/bin/env python3
"""Opt-in GitHub Actions prototype: one synthetic install target, no NIC.

Use the existing authenticated CI ISO build and pass its assembled SHA-256.
That hash binds the input, but is not a replacement for upstream verification.
The default only checks paused QMP inventory. Install and negative proof are
separate explicit, mutually exclusive CI modes.
"""
from __future__ import annotations

import argparse
from contextlib import ExitStack
from dataclasses import dataclass, replace
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import socket
import stat
import subprocess
import tempfile
import time

from qemu_accel import ensure_kvm_access_for_user, validate_kvm_acl_user
from qemu_detached_tty_login import TtyLoginRefused, connect_tty_login, prove_tty_password, tty_login_args
from qemu_serial import installed_evidence_args, installed_failure, normalized_serial_lines
from subiquity_autoinstall import TARGET_SERIAL, prepare_autoinstall_iso


TARGET_SIZE = 32 * 1024**3
EARLY = b"LOCALZET_AUTOINSTALL_EARLY_COMMANDS_STARTED"
LATE = b"LOCALZET_AUTOINSTALL_LATE_COMMANDS_DONE"
CHECKS_STARTED = b"LOCALZET_INSTALLED_CHECKS_STARTED"
READY = b"LOCALZET_INSTALLED_READY"
FIRMWARE_MARKER = b"LOCALZET_INSTALLED_FIRMWARE="
ROOT_MARKER = b"LOCALZET_INSTALLED_ROOT_ON_TARGET="
ESP_MARKER = b"LOCALZET_INSTALLED_ESP_ON_TARGET="
DETACHED_ATTESTATION_SWITCH = "org.localzet.offline-boot-attestation"
SERIAL_WINDOW = 512 * 1024
SNAPSHOT_START = b"=== LOCALZET AUTOINSTALL DIAGNOSTICS ==="
SNAPSHOT_END = b"=== END LOCALZET AUTOINSTALL DIAGNOSTICS ==="
EXPECTED_BOOT_FLAGS = {
    b"boot=casper", b"ds=nocloud", b"autoinstall", b"layerfs-path=localzet-live.squashfs",
}
CLOUD_STATES = {b"running", b"done", b"disabled", b"error", b"degraded", b"not run"}
BACKEND_STATES = {
    b"STARTING_UP", b"CLOUD_INIT_WAIT", b"EARLY_COMMANDS", b"WAITING",
    b"NEEDS_CONFIRMATION", b"RUNNING", b"POST_WAIT", b"LATE_COMMANDS",
    b"DONE", b"ERROR", b"EXITED", b"UU_RUNNING",
}
CURTIN_STAGES = {
    b"initial", b"partitioning", b"formatting", b"extract", b"swap",
    b"curthooks", b"populate recovery",
}
INSTALL_MONITOR_REFUSALS = {
    "late-marker-before-early", "offline-installer-failed-or-missing-markers",
    "offline-install-early-marker-timeout", "offline-install-late-marker-timeout",
    "offline-install-shutdown-timeout", "offline-install-confirmed-curthooks-failure",
}
TARGET_PCI_ID = "localzet-target"
SEED_PCI_ID = "localzet-seed"
FAULT_NODE = "paused-fault"
FAULT_PCI_ID = "localzet-paused-fault"
PAUSED_FAULT_REFUSALS = {
    "extra-writable": "unexpected-qmp-frontends",
    "wrong-backing": "unexpected-qmp-backing-or-access",
}
PAUSED_FAULT_QUERIES = {"query-status", "query-block", "query-named-block-nodes", "query-pci"}
QMP_REQUESTS = {
    "qmp_capabilities", "query-status", "query-block", "query-named-block-nodes",
    "query-pci", "query-blockstats", "cont",
}
QMP_PROBE_SECONDS = 1.0
QMP_RUNNING_PROBE_INTERVAL = 15
TERMINAL_STAGE_MAX_INTERVAL = 60
QMP_MACHINE_STATES = {
    "running", "prelaunch", "paused", "shutdown", "io-error", "internal-error",
    "watchdog", "guest-panicked",
}
QMP_READ_FIELDS = ("rd_operations", "failed_rd_operations", "invalid_rd_operations")
UEFI_BLOCK_ROLES = {"target", "install-media", "seed", "firmware-code", "firmware-vars"}
OFFLINE_STAGE_PREFIX = b"LOCALZET_OFFLINE_INSTALL_STAGE"
OFFLINE_STAGE_PHASES = {
    b"unseen", b"apt-configure", b"curtin-initial", b"curtin-partitioning",
    b"curtin-formatting", b"curtin-extract", b"curtin-swap", b"curtin-curthooks",
    b"curtin-populate-recovery", b"curthooks-packages", b"curthooks-kernel",
    b"curthooks-bootloader", b"curthooks-apt-config", b"curthooks-storage-config",
    b"curthooks-kernel-final", b"curthooks-swap", b"curthooks-target-config",
    b"curthooks-system-upgrade", b"curthooks-media-metadata",
    b"postinstall", b"postinstall-apt-restore",
}
OFFLINE_STAGE_OUTCOMES = {b"unseen", b"started", b"completed", b"warned", b"failed"}


class Refused(RuntimeError):
    """Only fixed, non-secret reason labels and facts cross the report boundary."""

    def __init__(self, reason: str, observations: dict | None = None):
        super().__init__(reason)
        self.observations = observations


@dataclass(frozen=True)
class Medium:
    name: str
    path: Path
    read_only: bool
    frontend: str


def virtio_frontend(pci_id: str) -> str:
    # The drive property belongs to the unnamed child, so query-block returns
    # its QOM path rather than the enclosing virtio-blk-pci device ID.
    return f"/machine/peripheral/{pci_id}/virtio-backend"


def media_layout(root: Path, firmware: str, *, install: bool) -> tuple[Medium, ...]:
    media = [Medium("target", root / "target.raw", False, virtio_frontend(TARGET_PCI_ID))]
    if install:
        media += [
            Medium("install-media", root / "install.iso", True, "localzet-cd"),
            Medium("seed", root / "cidata.iso", True, virtio_frontend(SEED_PCI_ID)),
        ]
    if firmware == "uefi":
        media += [
            Medium("firmware-code", root / "ovmf-code.fd", True, "/machine/system.flash0"),
            Medium("firmware-vars", root / "ovmf-vars.fd", False, "/machine/system.flash1"),
        ]
    elif firmware != "bios":
        raise Refused("unknown-firmware")
    return tuple(media)


def regular_identity(path: Path) -> tuple[int, int, int]:
    st = path.lstat()
    if not stat.S_ISREG(st.st_mode) or st.st_nlink != 1 or st.st_size <= 0:
        raise Refused("not-private-regular-file")
    return st.st_dev, st.st_ino, st.st_size


def private_inventory(root: Path, disks: tuple[Medium, ...]) -> dict[str, tuple[int, int, int]]:
    root_stat = root.lstat()
    if (not stat.S_ISDIR(root_stat.st_mode) or root_stat.st_uid != os.getuid()
            or stat.S_IMODE(root_stat.st_mode) != 0o700):
        raise Refused("nonprivate-scratch")
    paths = {m.name: m.path for m in disks}
    paths["unattached-canary"] = root / "canary.raw"
    if len(paths) != len(disks) + 1 or any(p.parent != root for p in paths.values()):
        raise Refused("unexpected-scratch-path")
    identities = {name: regular_identity(path) for name, path in paths.items()}
    if len({identity[:2] for identity in identities.values()}) != len(identities):
        raise Refused("aliased-backing")
    if identities["target"][2] != TARGET_SIZE:
        raise Refused("unexpected-target-size")
    return identities


def blockdev_options(disk: Medium) -> list[str]:
    leaf = f"{disk.name}-file"
    return [
        "-blockdev", json.dumps({
            "driver": "file", "node-name": leaf, "filename": str(disk.path),
            "read-only": disk.read_only,
        }),
        "-blockdev", json.dumps({
            "driver": "raw", "node-name": disk.name, "file": leaf,
            "read-only": disk.read_only,
        }),
    ]


def vm_command(root: Path, firmware: str, accel: str, *, install: bool) -> list[str]:
    media = media_layout(root, firmware, install=install)
    machine = "q35"
    if firmware == "uefi":
        machine += ",pflash0=firmware-code,pflash1=firmware-vars"
    command = [
        "qemu-system-x86_64", "-machine", machine, "-accel", accel, "-cpu",
        "host" if accel == "kvm" else "max", "-m", "6144", "-smp", "2",
        "-S", "-nodefaults", "-no-user-config", "-nic", "none", "-monitor", "none",
        "-no-reboot", "-device", "virtio-vga", "-display", "none",
        "-qmp", f"unix:{root / 'qmp.sock'},server=on,wait=off",
        "-serial", f"file:{root / 'guest.serial'}",
    ]
    for disk in media:
        command += blockdev_options(disk)
    bootindex = 2 if install else 1
    command += [
        "-device", f"virtio-blk-pci,id={TARGET_PCI_ID},drive=target,serial={TARGET_SERIAL},bootindex={bootindex}",
    ]
    if install:
        command += [
            "-device", "ide-cd,id=localzet-cd,drive=install-media,bootindex=1",
            "-device", f"virtio-blk-pci,id={SEED_PCI_ID},drive=seed,serial=LZ_NOCLOUD_SEED",
        ]
    else:
        command += installed_evidence_args(root / "installed.evidence")
        # No host file or data transport: only request extra guest attestation.
        command += [
            "-chardev", "null,id=offline-attestation-switch",
            "-device", f"virtserialport,chardev=offline-attestation-switch,name={DETACHED_ATTESTATION_SWITCH}",
        ]
    return command


def fault_medium(root: Path) -> Medium:
    return Medium(FAULT_NODE, root / "fault.raw", False, virtio_frontend(FAULT_PCI_ID))


def inject_paused_fault(command: list[str], root: Path, fault: str) -> list[str]:
    if (command.count("-S") != 1 or "-nodefaults" not in command or "-no-user-config" not in command
            or command.count("-nic") != 1 or command[command.index("-nic") + 1:][:1] != ["none"]
            or any(option in command for option in ("-netdev", "-net", "-incoming"))):
        raise Refused("negative-test-missing-paused-isolation-flags")
    injected = fault_medium(root)
    if fault == "extra-writable":
        return [
            *command, *blockdev_options(injected),
            "-device", f"virtio-blk-pci,id={FAULT_PCI_ID},drive={FAULT_NODE},serial=LZ_PAUSED_FAULT",
        ]
    if fault != "wrong-backing":
        raise Refused("unknown-paused-test-fault")
    target_leaf = json.dumps({
        "driver": "file", "node-name": "target-file", "filename": str(root / "target.raw"),
        "read-only": False,
    })
    slots = [i + 1 for i, opt in enumerate(command[:-1])
             if opt == "-blockdev" and command[i + 1] == target_leaf]
    if len(slots) != 1:
        raise Refused("negative-test-missing-intended-target")
    result = command.copy()
    result[slots[0]] = json.dumps({**json.loads(target_leaf), "filename": str(injected.path)})
    return result


def index_inventory(rows, key: str) -> dict:
    if not isinstance(rows, list) or not all(isinstance(row, dict) for row in rows):
        raise Refused("malformed-qmp-inventory")
    index = {}
    for row in rows:
        name = row.get(key)
        if not isinstance(name, str) or not name or name in index:
            raise Refused("unknown-or-duplicate-qmp-node")
        index[name] = row
    return index


def plain_node(row: dict, driver: str, read_only: bool, children: list[dict]) -> bool:
    return (
        row.get("drv") == driver
        and row.get("ro") is read_only
        and row.get("active") is True
        and type(row.get("backing_file_depth")) is int
        and row["backing_file_depth"] == 0
        and "backing_file" not in row
        and row.get("encrypted") is False
        and row.get("children") == children
    )


def verify_attachment(disk: Medium, file_node: dict, raw_node: dict, attachment) -> None:
    leaf = f"{disk.name}-file"
    children = [{"child": "file", "node-name": leaf}]
    if (
        not plain_node(file_node, "file", disk.read_only, [])
        or file_node.get("file") != str(disk.path)
        or not plain_node(raw_node, "raw", disk.read_only, children)
        or not isinstance(attachment, dict)
        or attachment.get("node-name") != disk.name
        or not plain_node(attachment, "raw", disk.read_only, children)
    ):
        raise Refused("unexpected-qmp-backing-or-access")


def verify_block_graph(disks: tuple[Medium, ...], inserted, named) -> None:
    writable = {disk.name for disk in disks if not disk.read_only}
    if writable not in ({"target"}, {"target", "firmware-vars"}):
        raise Refused("unexpected-writable-policy")
    frontends = index_inventory(inserted, "qdev")
    nodes = index_inventory(named, "node-name")
    if set(frontends) != {m.frontend for m in disks}:
        raise Refused("unexpected-qmp-frontends")
    if set(nodes) != {name for disk in disks for name in (disk.name, f"{disk.name}-file")}:
        raise Refused("unexpected-qmp-block-nodes")
    for disk in disks:
        verify_attachment(
            disk, nodes[f"{disk.name}-file"], nodes[disk.name],
            frontends[disk.frontend].get("inserted"),
        )


def verify_no_nic(buses) -> None:
    def devices(rows):
        if not isinstance(rows, list):
            raise Refused("malformed-pci-inventory")
        for dev in rows:
            if not isinstance(dev, dict) or not isinstance(dev.get("class_info"), dict):
                raise Refused("malformed-pci-inventory")
            cls = dev["class_info"].get("class")
            if type(cls) is not int or not 0 <= cls <= 0xffff:
                raise Refused("malformed-pci-class")
            if cls >> 8 == 2:
                raise Refused("unexpected-nic")
            if "pci_bridge" in dev:
                bridge = dev["pci_bridge"]
                if not isinstance(bridge, dict):
                    raise Refused("malformed-pci-inventory")
                devices(bridge.get("devices", []))

    if not isinstance(buses, list) or not buses:
        raise Refused("missing-pci-inventory")
    for bus in buses:
        if not isinstance(bus, dict):
            raise Refused("malformed-pci-inventory")
        devices(bus.get("devices"))


class QMP:
    def __init__(self, stream, *, deadline: float | None = None):
        self.stream = stream
        self.sequence = 0
        self.deadline = deadline
        if not isinstance(self.read().get("QMP"), dict):
            raise Refused("missing-qmp-greeting")
        self.request("qmp_capabilities")

    def read(self) -> dict:
        if self.deadline is not None and time.monotonic() >= self.deadline:
            raise Refused("qmp-probe-deadline")
        line = self.stream.readline(256 * 1024 + 1)
        if not line.endswith(b"\n") or len(line) > 256 * 1024:
            raise Refused("incomplete-qmp-frame")
        response = json.loads(line)
        if not isinstance(response, dict):
            raise Refused("malformed-qmp-frame")
        return response

    def request(self, name: str):
        if name not in QMP_REQUESTS:
            raise Refused("unexpected-qmp-command")
        self.sequence += 1
        self.stream.write(json.dumps({"execute": name, "id": self.sequence}).encode("ascii") + b"\r\n")
        self.stream.flush()
        for _ in range(32):
            reply = self.read()
            if "event" in reply and "id" not in reply:
                continue
            if reply.get("id") != self.sequence or "error" in reply or "return" not in reply:
                raise Refused("invalid-qmp-reply")
            return reply["return"]
        raise Refused("too-many-qmp-events")


def require_prelaunch(qmp) -> None:
    status = qmp.request("query-status")
    if not isinstance(status, dict) or status.get("running") is not False or status.get("status") != "prelaunch":
        raise Refused("guest-not-paused-before-boot")


def check_and_release(qmp, root: Path, disks: tuple[Medium, ...], before: dict, *, release: bool) -> None:
    require_prelaunch(qmp)
    verify_block_graph(disks, qmp.request("query-block"), qmp.request("query-named-block-nodes"))
    verify_no_nic(qmp.request("query-pci"))
    if private_inventory(root, disks) != before:
        raise Refused("backing-identity-changed")
    if release:
        qmp.request("cont")


class PausedFaultMonitor:
    """The negative trial can query, but cannot physically transmit a resume."""

    def __init__(self, qmp):
        self._qmp = qmp
        self.resume_attempted = False

    def request(self, name: str):
        if name == "cont":
            self.resume_attempted = True
            raise Refused("negative-guard-attempted-resume")
        if name not in PAUSED_FAULT_QUERIES:
            raise Refused("unexpected-paused-fault-command")
        return self._qmp.request(name)


def verify_fault_observed(qmp, root: Path, disks: tuple[Medium, ...], fault: str) -> None:
    """Accept an exact observed injection, never a generic QEMU startup error."""
    require_prelaunch(qmp)
    inserted = qmp.request("query-block")
    named = qmp.request("query-named-block-nodes")
    verify_no_nic(qmp.request("query-pci"))
    medium = fault_medium(root)
    try:
        if fault == "wrong-backing":
            altered = tuple(replace(disk, path=medium.path) if disk.name == "target" else disk
                            for disk in disks)
            verify_block_graph(altered, inserted, named)
        elif fault == "extra-writable":
            frontends = index_inventory(inserted, "qdev")
            nodes = index_inventory(named, "node-name")
            frontend = frontends.pop(medium.frontend)
            verify_attachment(medium, nodes.pop(f"{medium.name}-file"), nodes.pop(medium.name),
                              frontend.get("inserted"))
            # The remainder must be exactly the ordinary verified graph.
            verify_block_graph(disks, list(frontends.values()), list(nodes.values()))
        else:
            raise Refused("unknown-paused-test-fault")
    except (KeyError, Refused):
        raise Refused("negative-test-fault-not-observed") from None


def prove_paused_refusal(qmp, root: Path, disks: tuple[Medium, ...], before: dict, fault: str) -> None:
    monitor = PausedFaultMonitor(qmp)
    verify_fault_observed(monitor, root, disks, fault)
    reason = None
    try:
        # Exercise the actual resume boundary, not the inventory-only branch.
        check_and_release(monitor, root, disks, before, release=True)
    except Refused as failure:
        reason = str(failure)
    if monitor.resume_attempted:
        raise Refused("negative-guard-attempted-resume")
    if reason != PAUSED_FAULT_REFUSALS[fault]:
        raise Refused("negative-guard-did-not-refuse-expected")
    require_prelaunch(monitor)


def require_empty_guest_serial(root: Path) -> None:
    try:
        serial = (root / "guest.serial").lstat()
    except FileNotFoundError:
        raise Refused("negative-test-missing-serial") from None
    if not stat.S_ISREG(serial.st_mode) or serial.st_nlink != 1 or serial.st_size != 0:
        raise Refused("negative-test-serial-not-empty-regular-file")


def connect_monitor(path: Path, process, *, wait: float = 10) -> socket.socket:
    deadline = time.monotonic() + wait
    client = socket.socket(socket.AF_UNIX)
    client.settimeout(min(4, wait))
    while process.poll() is None and time.monotonic() < deadline:
        try:
            client.connect(str(path))
            return client
        except (FileNotFoundError, ConnectionRefusedError):
            time.sleep(0.1)
        except OSError:
            break
    client.close()
    raise Refused("qmp-unavailable")


def block_read_counts(disks: tuple[Medium, ...], report) -> dict[str, tuple[int, ...]]:
    rows = index_inventory(report, "qdev")
    if set(rows) != {disk.frontend for disk in disks}:
        raise Refused("unrecognized-qmp-read-frontends")
    counters = {}
    for disk in disks:
        row = rows[disk.frontend]
        if row.get("node-name") != disk.name or not isinstance(row.get("stats"), dict):
            raise Refused("unrecognized-qmp-read-backing")
        stats = row["stats"]
        fields = tuple(stats.get(key) for key in QMP_READ_FIELDS)
        if any(type(value) is not int or value < 0 for value in fields):
            raise Refused("unrecognized-qmp-read-stats")
        counters[disk.name] = fields
    return counters


def sample_block_reads(path: Path, process, disks: tuple[Medium, ...], *,
                       include_status: bool) -> tuple[dict[str, tuple[int, ...]] | None, str]:
    counts = None
    status = "unavailable"
    try:
        # A separate, read-only monitor session cannot affect the authoritative
        # inventory/cont exchange if QMP times out or returns an unknown shape.
        with connect_monitor(path, process, wait=QMP_PROBE_SECONDS) as client:
            client.settimeout(QMP_PROBE_SECONDS / 2)
            deadline = time.monotonic() + QMP_PROBE_SECONDS
            with client.makefile("rwb") as stream:
                qmp = QMP(stream, deadline=deadline)
                if include_status:
                    report = qmp.request("query-status")
                    value = report.get("status") if isinstance(report, dict) else None
                    if isinstance(value, str) and value in QMP_MACHINE_STATES:
                        status = value
                counts = block_read_counts(disks, qmp.request("query-blockstats"))
    except (OSError, ValueError, Refused):
        pass
    return counts, status


def classify_uefi_reads(before, after, status: str) -> dict:
    observation = {"sample": "unavailable", "machine": "unavailable"}
    if isinstance(status, str) and status in QMP_MACHINE_STATES:
        observation["machine"] = status
    if before is None or after is None or set(before) != UEFI_BLOCK_ROLES or set(after) != UEFI_BLOCK_ROLES:
        return observation
    deltas = {key: tuple(b - a for a, b in zip(before[key], after[key])) for key in UEFI_BLOCK_ROLES}
    if any(n < 0 for counts in deltas.values() for n in counts):
        return observation
    observation["sample"] = "observed"
    for role, counts in deltas.items():
        reads, failed, invalid = counts
        observation[role] = (
            "read-error-observed" if failed or invalid
            else "read-observed" if reads
            else "no-reads-observed"
        )
    return observation


def report_uefi_reads(before, after, status: str, last_running) -> dict:
    observation = classify_uefi_reads(before, after, status)
    checkpoint = "at-refusal"
    if observation["sample"] != "observed" and last_running is not None:
        previous = classify_uefi_reads(before, *last_running)
        if previous["sample"] == "observed":
            observation = previous
            checkpoint = "last-running-sample"
    observation["checkpoint"] = checkpoint if observation["sample"] == "observed" else "unavailable"
    observation["baseline"] = "observed" if before is not None else "unavailable"
    observation["machine_at_refusal"] = (
        status if isinstance(status, str) and status in QMP_MACHINE_STATES else "unavailable"
    )
    return observation


def bounded_serial_lines(path: Path) -> list[bytes | None]:
    with path.open("rb") as stream:
        end = stream.seek(0, 2)
        stream.seek(0)
        if end <= 2 * SERIAL_WINDOW:
            return normalized_serial_lines(stream.read(2 * SERIAL_WINDOW))[:-1]
        head = normalized_serial_lines(stream.read(SERIAL_WINDOW))[:-1]
        stream.seek(end - SERIAL_WINDOW)
        # Do not join windows or take a partial line from either cut.
        tail = normalized_serial_lines(stream.read(SERIAL_WINDOW))[1:-1]
        return head + [None] + tail


def parse_offline_stage(line: bytes) -> dict | None:
    match = re.fullmatch(
        OFFLINE_STAGE_PREFIX + rb" uptime_s=(0|[1-9][0-9]{0,5}|unknown)"
        rb" backend=([A-Z_]{1,30}) phase=([a-z-]{1,40}) outcome=([a-z]{1,12})",
        line,
    )
    if not match:
        return None
    uptime, backend, phase, outcome = match.groups()
    if (
        backend in BACKEND_STATES | {b"UNKNOWN"}
        and phase in OFFLINE_STAGE_PHASES
        and outcome in OFFLINE_STAGE_OUTCOMES
        and (phase != b"unseen" or outcome == b"unseen")
    ):
        return {
            "sample_uptime_s": int(uptime) if uptime != b"unknown" else None,
            "backend": backend.decode("ascii"), "phase": phase.decode("ascii"),
            "outcome": outcome.decode("ascii"),
        }
    return None


def last_offline_stage(lines: list[bytes | None]) -> dict | None:
    for line in reversed(lines):
        if line is not None and (stage := parse_offline_stage(line)) is not None:
            return stage
    return None


def confirmed_curthooks_failure(lines: list[bytes | None], elapsed: float) -> bool:
    samples = []
    for line in reversed(lines):
        if line is None:
            # Never infer consecutive samples across a missing capture window.
            return False
        if not line.startswith(OFFLINE_STAGE_PREFIX):
            continue
        sample = parse_offline_stage(line)
        if sample is None:
            return False
        samples.append(sample)
        if len(samples) == 2:
            break
    if len(samples) != 2:
        return False
    latest, previous = samples
    a, b = previous["sample_uptime_s"], latest["sample_uptime_s"]
    phase = latest["phase"]
    return (
        isinstance(a, int) and isinstance(b, int) and 0 < b - a <= TERMINAL_STAGE_MAX_INTERVAL
        and -5 <= elapsed - b <= TERMINAL_STAGE_MAX_INTERVAL
        and (phase == "curtin-curthooks" or phase.startswith("curthooks-"))
        and previous["phase"] == phase
        and all(sample["backend"] == "ERROR" and sample["outcome"] == "failed" for sample in samples)
    )


def observed_install_progress(lines: list[bytes | None]) -> dict:
    """Summarize private observations; no arbitrary guest text enters the result."""
    cmdline = None
    kernel = False
    snapshot = "unseen"
    cloud = backend = curtin = apt = "unseen"
    seed_seen = None
    section = None
    for line in lines:
        if line is None:
            section = None
            continue
        if re.match(rb"^(?:\[\s*\d+(?:\.\d+)?\]\s*)?Linux version ", line):
            kernel = True
        if re.match(rb"^(?:\[\s*\d+(?:\.\d+)?\]\s*)?Kernel command line:", line):
            flags = set(line.partition(b"Kernel command line:")[2].split())
            cmdline = EXPECTED_BOOT_FLAGS <= flags
        if line == SNAPSHOT_START:
            snapshot, section = "partial", ""
            cloud = backend = curtin = apt = "unseen"
            seed_seen = None
            continue
        if line == SNAPSHOT_END and section is not None:
            snapshot, section = "complete", None
            continue
        if section is None:
            continue
        if line == b"--- Cloud-init status ---":
            section = "cloud"
        elif line == b"--- NoCloud devices ---":
            section = "seed"
            seed_seen = False
        elif line.startswith(b"--- "):
            section = ""
        elif section == "cloud" and line.startswith(b"status: "):
            state = line.removeprefix(b"status: ").strip()
            if state in CLOUD_STATES:
                cloud = state.decode("ascii").replace(" ", "-")
        elif section == "seed" and re.search(rb'\b(?:LABEL="CIDATA"|CIDATA\s+->)', line, re.I):
            seed_seen = True
        match = re.search(rb'/Meta/status_GET: SUCCESS: 200 \{"state": "([A-Z_]{1,30})"', line)
        if match and match[1] in BACKEND_STATES:
            backend = match[1].decode("ascii")
        step = re.fullmatch(rb"---- \[\[ subiquity step ([a-z ]{1,32}) \]\] ----", line.strip())
        if not step:
            step = re.search(rb"executing curtin install ([a-z ]{1,32}) step\s*$", line)
        if step and step[1] in CURTIN_STAGES:
            curtin = step[1].decode("ascii").replace(" ", "-")
        if line.endswith(b"Skipping mirror check since network is not available."):
            apt = "mirror-skipped-no-network"
        elif line.endswith(b"reverting to an offline install since no primary mirror is usable"):
            apt = "offline-fallback"
        elif line.endswith(b"aborting the install since no primary mirror is usable"):
            apt = "no-usable-mirror-abort"

    return {
        "sample": "private-serial",
        "serial_lines": "observed" if any(lines) else "unseen",
        "kernel_console": kernel,
        "expected_boot_flags": cmdline,
        "early_marker": EARLY in lines,
        "late_marker": LATE in lines,
        # The guest diagnostic timer fires once at +90s; not a current status.
        "boot_snapshot": snapshot,
        "snapshot_cidata": seed_seen,
        "snapshot_cloud_init": cloud,
        "snapshot_bootstrap": backend,
        "snapshot_curtin": curtin,
        "snapshot_apt": apt,
    }


def collect_install_progress(root: Path) -> dict:
    try:
        lines = bounded_serial_lines(root / "guest.serial")
    except OSError:
        lines = []
    summary = observed_install_progress(lines)
    stage = last_offline_stage(lines)
    if stage is not None:
        summary["last_stage"] = stage
    try:
        disk = root / "target.raw"
        if regular_identity(disk)[2] != TARGET_SIZE:
            raise Refused("unexpected-target-size")
        with disk.open("rb") as stream:
            stream.seek(512)
            summary["scratch_gpt_observed"] = stream.read(8) == b"EFI PART"
    except (OSError, Refused):
        summary["scratch_gpt_observed"] = None
    return summary


def monitor_install(process, root: Path, timeout: int, *, observe_reads=None) -> None:
    starts = time.monotonic()
    next_probe = starts
    early = late = False
    while time.monotonic() - starts < timeout:
        serial = root / "guest.serial"
        data = serial.read_bytes() if serial.exists() else b""
        # Require a terminated line rather than a partially written marker.
        lines = normalized_serial_lines(data)[:-1]
        markers = [line for line in lines if line in (EARLY, LATE)]
        if markers and markers[0] == LATE:
            raise Refused("late-marker-before-early")
        early = EARLY in markers
        late = LATE in markers
        result = process.poll()
        if result is not None:
            if result == 0 and early and late:
                return
            exit_kind = "clean" if result == 0 else "signal" if result < 0 else "nonzero"
            raise Refused("offline-installer-failed-or-missing-markers", {"qemu_exit": exit_kind})
        now = time.monotonic()
        if early and not late and confirmed_curthooks_failure(lines, now - starts):
            raise Refused("offline-install-confirmed-curthooks-failure")
        if not early and now - starts >= 300:
            raise Refused("offline-install-early-marker-timeout")
        # No probe may postpone a failure decision or add another cont.
        remaining = starts + (timeout if early else min(300, timeout)) - now
        if observe_reads is not None and now >= next_probe and remaining > 3 * QMP_PROBE_SECONDS:
            next_probe = now + QMP_RUNNING_PROBE_INTERVAL
            observe_reads()
        time.sleep(1)
    if not early:
        raise Refused("offline-install-early-marker-timeout")
    if not late:
        raise Refused("offline-install-late-marker-timeout")
    raise Refused("offline-install-shutdown-timeout")


def detached_ready(evidence: bytes, firmware: str) -> bool:
    if installed_failure(evidence) is not None:
        raise Refused("installed-readiness-failed")
    lines = normalized_serial_lines(evidence)[:-1]
    if READY not in lines:
        return False
    if firmware not in ("bios", "uefi"):
        raise Refused("unknown-firmware")
    actual = [
        line for line in lines if line in (CHECKS_STARTED, READY)
        or line.startswith((FIRMWARE_MARKER, ROOT_MARKER, ESP_MARKER))
    ]
    expected = [
        CHECKS_STARTED,
        FIRMWARE_MARKER + firmware.encode("ascii"),
        ROOT_MARKER + b"ext4",
        ESP_MARKER + (b"vfat" if firmware == "uefi" else b"absent"),
        READY,
    ]
    if actual != expected:
        raise Refused("detached-firmware-or-target-evidence-mismatch")
    return True


def monitor_detached_boot(process, root: Path, firmware: str, timeout: int) -> None:
    starts = time.monotonic()
    while time.monotonic() - starts < timeout:
        path = root / "installed.evidence"
        evidence = path.read_bytes() if path.exists() else b""
        if detached_ready(evidence, firmware):
            return
        if process.poll() is not None:
            raise Refused("detached-guest-exited")
        time.sleep(1)
    raise Refused("detached-boot-timeout")


def observe_tty_getty(lines: list[bytes | None]) -> dict:
    """Summarize only the private, post-READY stock getty state witness."""
    summary = {"witness": "unavailable"}
    if lines.count(READY) != 1:
        return summary
    first = lines.index(READY) + 1
    for line in lines[first:]:
        if line is None:
            continue
        match = re.fullmatch(
            rb"LOCALZET_TTY_PHASE unit=(active|activating|deactivating|inactive|failed|unknown)"
            rb" process=(agetty|login|other|unseen) nologin=(none|runtime|persistent|both)"
            rb" user_sessions=(active|activating|deactivating|inactive|failed|unknown)",
            line,
        )
        if match is None:
            continue
        unit, process, nologin, user_sessions = (field.decode("ascii") for field in match.groups())
        summary = {
            "witness": "observed", "last_unit": unit, "last_process": process,
            "agetty_seen": summary.get("agetty_seen", False) or process == "agetty",
            "login_seen": summary.get("login_seen", False) or process == "login",
            "nologin_last": nologin, "nologin_seen": summary.get("nologin_seen", False) or nologin != "none",
            "user_sessions_last": user_sessions,
        }
    return summary


def collect_tty_getty(root: Path) -> dict:
    try:
        return observe_tty_getty(bounded_serial_lines(root / "installed.evidence"))
    except OSError:
        return {"witness": "unavailable"}


def run_guest(root: Path, args, *, install: bool, release: bool, fault: str | None = None,
              tty_password: str | None = None) -> str | None:
    if tty_password is not None and (install or not release or fault is not None or not args.exercise_install):
        raise Refused("invalid-tty-login-mode")
    if fault is not None and (fault not in PAUSED_FAULT_REFUSALS or not install or release
                              or args.accel != "tcg" or args.kvm_acl_user is not None):
        raise Refused("invalid-paused-fault-mode")
    disks = media_layout(root, args.firmware, install=install)
    before = private_inventory(root, disks)
    monitor_path = root / "qmp.sock"
    command = vm_command(root, args.firmware, args.accel, install=install)
    if fault is not None:
        identity = regular_identity(fault_medium(root).path)
        if any(identity[:2] == other[:2] for other in before.values()):
            raise Refused("aliased-fault-backing")
        command = inject_paused_fault(command, root, fault)
    if tty_password is not None:
        command += tty_login_args(root)  # Only after the normal first UART.
    if args.kvm_acl_user is not None:
        try:
            ensure_kvm_access_for_user(args.kvm_acl_user)
        except (OSError, RuntimeError, subprocess.SubprocessError):
            raise Refused("kvm-access-denied") from None
    pam_language = None
    with (
        subprocess.Popen(command, cwd=root, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL) as process,
        ExitStack() as tty_scope,
    ):
        try:
            tty = (tty_scope.enter_context(connect_tty_login(root, process))
                   if tty_password is not None else None)
            track_uefi = install and release and args.firmware == "uefi"
            before_reads = None
            last_running = None
            if track_uefi:
                before_reads, _ = sample_block_reads(monitor_path, process, disks, include_status=False)

            def remember_running_reads():
                nonlocal last_running
                counts, status = sample_block_reads(monitor_path, process, disks, include_status=True)
                if counts is not None:
                    last_running = (counts, status)

            with connect_monitor(monitor_path, process) as client, client.makefile("rwb") as stream:
                qmp = QMP(stream)
                if fault is None:
                    check_and_release(qmp, root, disks, before, release=release)
                else:
                    prove_paused_refusal(qmp, root, disks, before, fault)
                    if process.poll() is not None:
                        raise Refused("negative-test-qemu-exited-before-cleanup")
            if release:
                if install:
                    try:
                        monitor_install(process, root, args.install_timeout,
                                        observe_reads=remember_running_reads if track_uefi else None)
                    except Refused as failure:
                        if track_uefi and str(failure) in INSTALL_MONITOR_REFUSALS:
                            after_reads, status = sample_block_reads(
                                monitor_path, process, disks, include_status=True,
                            )
                            failure.observations = {
                                **(failure.observations or {}),
                                "uefi_block_reads": report_uefi_reads(
                                    before_reads, after_reads, status, last_running,
                                ),
                            }
                        raise
                else:
                    boot_deadline = time.monotonic() + args.boot_timeout
                    monitor_detached_boot(process, root, args.firmware, args.boot_timeout)
                    if tty_password is not None:
                        if tty is None:
                            raise Refused("tty-login-transport")
                        pam_language = prove_tty_password(tty, tty_password, boot_deadline=boot_deadline)
        finally:
            if process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait()
            monitor_path.unlink(missing_ok=True)
    if private_inventory(root, disks) != before:
        raise Refused("backing-identity-changed-after-guest")
    if fault is not None:
        require_empty_guest_serial(root)
    return pam_language


def file_digest(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def whole_backing(path: Path) -> tuple[tuple[int, int, int], str]:
    identity = regular_identity(path)
    digest = file_digest(path)
    if regular_identity(path) != identity:
        raise Refused("negative-test-backing-changed-while-hashing")
    return identity, digest


def run(args, *, fault: str | None = None, exercise_password_login: bool = False) -> dict:
    if exercise_password_login and (not args.exercise_install or fault is not None):
        raise Refused("invalid-tty-login-mode")
    if fault is not None and (fault not in PAUSED_FAULT_REFUSALS or args.exercise_install
                              or args.accel != "tcg" or args.kvm_acl_user is not None):
        raise Refused("invalid-paused-fault-mode")
    iso = args.iso.resolve(strict=True)
    regular_identity(iso)
    if file_digest(iso) != args.iso_sha256:
        raise Refused("input-iso-checksum-mismatch")
    with tempfile.TemporaryDirectory(prefix="localzet-offline-", dir="/tmp") as work:
        root = Path(work)
        canary = root / "canary.raw"
        with canary.open("xb") as stream:
            stream.write(os.urandom(2 * 1024**2))
        canary_identity = regular_identity(canary)
        keep = file_digest(canary)
        target = root / "target.raw"
        with target.open("xb") as stream:
            stream.truncate(TARGET_SIZE)
        if fault is not None:
            injected = fault_medium(root).path
            with injected.open("xb") as stream:
                stream.write(os.urandom(2 * 1024**2))
            scratch_paths = {"target": target, "synthetic_fault": injected, "unattached_canary": canary}
            scratch_before = {
                "target": whole_backing(target), "synthetic_fault": whole_backing(injected),
                "unattached_canary": (canary_identity, keep),
            }
        if args.firmware == "uefi":
            for source, output in (
                (args.ovmf_code, root / "ovmf-code.fd"), (args.ovmf_vars, root / "ovmf-template.fd"),
            ):
                source = source.resolve(strict=True)
                regular_identity(source)
                shutil.copyfile(source, output)
            shutil.copyfile(root / "ovmf-template.fd", root / "ovmf-vars.fd")
        try:
            tty_password = pam_language = None
            if exercise_password_login:
                tty_password = prepare_autoinstall_iso(
                    iso, root / "install.iso", root / "cidata.iso", root,
                    retain_test_password=True,
                )
                if tty_password is None:
                    raise Refused("tty-login-missing-fixture")
            else:
                prepare_autoinstall_iso(iso, root / "install.iso", root / "cidata.iso", root)
            if file_digest(iso) != args.iso_sha256:
                raise Refused("input-iso-changed-during-staging")
            if fault is None:
                run_guest(root, args, install=True, release=args.exercise_install)
            else:
                run_guest(root, args, install=True, release=False, fault=fault)
            if args.exercise_install:
                if args.firmware == "uefi":
                    (root / "ovmf-vars.fd").unlink()
                    shutil.copyfile(root / "ovmf-template.fd", root / "ovmf-vars.fd")
                if exercise_password_login:
                    pam_language = run_guest(root, args, install=False, release=True, tty_password=tty_password)
                    if pam_language not in ("en", "ru"):
                        raise Refused("tty-login-missing-pam-evidence")
                else:
                    run_guest(root, args, install=False, release=True)
        except TtyLoginRefused as refusal:
            if str(refusal) == "tty-login-password-prompt-timeout":
                raise Refused(str(refusal), {
                    "tty_password_wait": refusal.observations or {},
                    "tty_getty": collect_tty_getty(root),
                }) from None
            if refusal.observations:
                raise Refused(str(refusal), {"tty_auth": refusal.observations}) from None
            raise Refused(str(refusal)) from None
        except Refused as failure:
            # run_guest has stopped QEMU; collect only allowlisted facts from its
            # private serial and the generated scratch file before they vanish.
            if args.exercise_install and str(failure) in INSTALL_MONITOR_REFUSALS:
                progress = collect_install_progress(root)
                progress.update(failure.observations or {})
                raise Refused(str(failure), progress) from None
            raise
        finally:
            if fault is None:
                if regular_identity(canary) != canary_identity or file_digest(canary) != keep:
                    raise Refused("unattached-canary-changed")
            else:
                scratch_after = {key: whole_backing(path) for key, path in scratch_paths.items()}
                if scratch_after["unattached_canary"] != scratch_before["unattached_canary"]:
                    raise Refused("unattached-canary-changed")
                if scratch_after != scratch_before:
                    raise Refused("negative-test-whole-backing-changed")
        if fault is not None:
            return {
                "firmware": args.firmware, "result": "paused-fault-refused-before-resume",
                "fault": fault, "expected_guard_refusal": PAUSED_FAULT_REFUSALS[fault],
                "prelaunch_after_refusal": True, "resume_attempted": False, "guest_serial_empty": True,
                "nic": "none", "canary_unchanged": True, "whole_backings_unchanged": True,
                "input_iso_sha256": args.iso_sha256,
                "whole_file_sha256": {key: digest for key, (_, digest) in scratch_after.items()},
            }
        report = {
            "firmware": args.firmware,
            "result": "offline-install-and-detached-boot" if args.exercise_install else "paused-inventory",
            "canary_unchanged": True, "nic": "none", "writable_guest_disks": 1,
            "input_iso_sha256": args.iso_sha256, "canary_sha256": keep,
        }
        if args.exercise_install:
            report.update(
                early=True, late=True, clean_shutdown=True, detached_ready=True,
                detached_root="ext4-on-target",
                detached_esp="vfat-on-target" if args.firmware == "uefi" else "absent",
            )
        if exercise_password_login:
            report.update(wrong_password_rejected=True, detached_tty_pam_login=True,
                          tty_pam_prompt_language=pam_language)
        return report


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("iso", type=Path)
    parser.add_argument("--iso-sha256", required=True)
    parser.add_argument("--firmware", required=True, choices=["bios", "uefi"])
    parser.add_argument("--ovmf-code", type=Path)
    parser.add_argument("--ovmf-vars", type=Path)
    parser.add_argument("--accel", choices=["kvm", "tcg"], default="kvm")
    parser.add_argument("--kvm-acl-user")
    parser.add_argument("--disposable-ci", action="store_true", required=True)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--exercise-install", action="store_true")
    mode.add_argument("--prove-paused-refusal", choices=PAUSED_FAULT_REFUSALS,
                      help="Prove a fixed synthetic fault is refused while the guest remains paused")
    parser.add_argument("--exercise-password-login", action="store_true",
                        help="Also verify a real TTY/PAM login on the detached scratch target")
    parser.add_argument("--install-timeout", type=int, default=1800)
    parser.add_argument("--boot-timeout", type=int, default=480)
    args = parser.parse_args()
    if os.environ.get("GITHUB_ACTIONS") != "true":
        parser.error("this scratch-only prototype requires GitHub Actions")
    if not re.fullmatch(r"[a-f0-9]{64}", args.iso_sha256):
        parser.error("expected a lowercase assembled ISO SHA-256")
    if (args.firmware == "uefi" and not (args.ovmf_code and args.ovmf_vars)
            or args.firmware == "bios" and (args.ovmf_code or args.ovmf_vars)):
        parser.error("OVMF code and clean variables are required only together for UEFI")
    if args.install_timeout <= 0 or args.boot_timeout <= 0:
        parser.error("timeouts must be greater than zero")
    if args.exercise_password_login and not args.exercise_install:
        parser.error("--exercise-password-login requires --exercise-install")
    if args.prove_paused_refusal is not None and args.accel != "tcg":
        parser.error("paused refusal trials require TCG and do not boot")
    if args.kvm_acl_user is not None:
        if not args.exercise_install or args.accel != "kvm":
            parser.error("temporary KVM access is supported only for the explicit exercise")
        try:
            args.kvm_acl_user = validate_kvm_acl_user(args.kvm_acl_user)
        except ValueError:
            parser.error("invalid runner user for temporary KVM access")
    try:
        report = run(args, fault=args.prove_paused_refusal, exercise_password_login=args.exercise_password_login)
    except Refused as error:
        refusal = {"firmware": args.firmware, "result": "refused", "reason": str(error)}
        if args.prove_paused_refusal is not None:
            refusal["fault"] = args.prove_paused_refusal
        if error.observations is not None:
            refusal["observations"] = error.observations
        print(json.dumps(refusal, sort_keys=True))
        return 1
    except (OSError, ValueError, subprocess.SubprocessError):
        print(json.dumps({"firmware": args.firmware, "result": "refused", "reason": "host-input-or-transport-error"}))
        return 1
    print(json.dumps(report, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

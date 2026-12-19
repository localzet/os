#!/usr/bin/env python3
"""Fixed phase telemetry for the disposable Live autoinstall test only.

Subiquity e3ba1544 writes its enumerated state to /run/subiquity/server-state
and logs named contexts via the root logger. Inspect only those local sources.
Do not query or steer the installer, export descriptions, or read its config.
"""
import os
from pathlib import Path
import re
import stat
import time

STATE = Path("/run/subiquity/server-state")
LOG = Path("/var/log/installer/subiquity-server-debug.log")
UPTIME = Path("/proc/uptime")
INTERVAL = 20
LOG_WINDOW = 128 * 1024
BACKEND_STATES = {
    b"STARTING_UP", b"CLOUD_INIT_WAIT", b"EARLY_COMMANDS", b"WAITING",
    b"NEEDS_CONFIRMATION", b"RUNNING", b"POST_WAIT", b"LATE_COMMANDS",
    b"DONE", b"ERROR", b"EXITED", b"UU_RUNNING",
}
UNSEEN = ("unseen", "unseen")
OUTCOME = {b"SUCCESS": "completed", b"WARN": "warned", b"FAIL": "failed"}

# Pinned Curtin ReportingEvent.as_string and Subiquity setup_logger format.
# Match the exact root-logger context, not a phase name in a diagnostic message.
CONTEXT_EVENT = re.compile(
    rb"[0-9]{4}-[0-9]{2}-[0-9]{2} [0-9]{2}:[0-9]{2}:[0-9]{2},[0-9]{3} "
    rb"(?:DEBUG|INFO|WARNING|ERROR) root:[0-9]{1,6} "
    rb"(start|finish): subiquity/Install/install/([a-zA-Z0-9_/-]{1,140}): (.*)"
)
RUN_STEP = b"curtin_install/run_curtin_step"
STEPS = {
    b"initial": "curtin-initial", b"partitioning": "curtin-partitioning",
    b"formatting": "curtin-formatting", b"extract": "curtin-extract",
    b"swap": "curtin-swap", b"curthooks": "curtin-curthooks",
    b"populate recovery": "curtin-populate-recovery",
}
STEP_DESCRIPTION = re.compile(rb"executing curtin install ([a-z ]{1,32}) step")
# Curtin ab0c9258 Stage.run exports cmd-install/stage-curthooks/builtin;
# the separate "curtin curthooks" CLI appends cmd-curthooks before emitting
# the child events. Match that complete pinned namespace, not bare suffixes.
CURT_HOOK = RUN_STEP + b"/cmd-install/stage-curthooks/builtin/cmd-curthooks"
CURT_PHASES = {
    b"writing-apt-config": "curthooks-apt-config",
    b"installing-missing-packages": "curthooks-packages",
    b"configuring-iscsi-service": "curthooks-storage-config",
    b"configuring-mdadm-service": "curthooks-storage-config",
    b"configuring-nvme-over-tcp": "curthooks-storage-config",
    b"writing-etc-fstab": "curthooks-storage-config",
    b"configuring-multipath": "curthooks-storage-config",
    b"installing-kernel": "curthooks-kernel",
    b"final-kernel-configuration": "curthooks-kernel-final",
    b"setting-up-swap": "curthooks-swap",
    b"apply-networking-config": "curthooks-target-config",
    b"pollinate-user-agent": "curthooks-target-config",
    b"configuring-kernel-crash-dumps": "curthooks-target-config",
    b"system-upgrade": "curthooks-system-upgrade",
    b"configuring-bootloader": "curthooks-bootloader",
    b"install-grub": "curthooks-bootloader",
    b"copy-cdrom-metadata": "curthooks-media-metadata",
}
PHASES = {
    b"configure_apt": "apt-configure",
    b"postinstall": "postinstall",
    b"postinstall/restore_apt_config": "postinstall-apt-restore",
}


def open_root_readonly(path):
    # The current log is a symlink to a root-owned regular file by design.
    # Do not block on or read a substituted pipe or device.
    fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_CLOEXEC)
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_uid != 0:
            raise OSError("unexpected observation source")
        return os.fdopen(fd, "rb")
    except BaseException:
        os.close(fd)
        raise


def scalar(path, maximum):
    try:
        with open_root_readonly(path) as stream:
            value = stream.read(maximum + 1)
    except OSError:
        return b""
    return value if len(value) <= maximum else b""


def backend_state():
    value = scalar(STATE, 48).strip()
    return value.decode("ascii") if value in BACKEND_STATES else "UNKNOWN"


def sample_uptime():
    value = scalar(UPTIME, 80).split(maxsplit=1)
    if value and (match := re.fullmatch(rb"(0|[1-9][0-9]{0,5})\.[0-9]+", value[0])):
        return match[1].decode("ascii")
    return "unknown"


class StageMonitor:
    def __init__(self):
        self.identity = None
        self.offset = 0
        self.outer_step = None
        self.last = UNSEEN
        self.clear_curthooks()

    def clear_curthooks(self):
        self.started_hooks = set()
        self.failed_hook = None

    def observe_curthooks(self, context, outcome):
        if self.outer_step != "curtin-curthooks":
            return
        if context == CURT_HOOK:
            # A fresh child command, or one which reports success/warning,
            # cannot certify the earlier failure as the failing outer phase.
            if outcome != "failed":
                self.clear_curthooks()
                self.last = "curtin-curthooks", "started"
            return
        substage = context.removeprefix(CURT_HOOK + b"/")
        if b"/" in substage:
            return
        phase = CURT_PHASES.get(substage)
        if outcome == "started":
            # Any subsequent direct sibling marks progress, even an unknown
            # one. Do not retain an earlier child failure across that point.
            self.failed_hook = None
            if phase is not None:
                self.started_hooks.add(substage)
                self.last = phase, outcome
            else:
                self.last = "curtin-curthooks", "started"
        elif substage in self.started_hooks:
            self.started_hooks.remove(substage)
            self.last = phase, outcome
            if outcome == "failed":
                self.failed_hook = phase
            else:
                self.failed_hook = None

    def observe_line(self, line):
        match = CONTEXT_EVENT.fullmatch(line)
        if match is None:
            return
        kind, context, description = match.groups()
        outcome = "started"
        if kind == b"finish":
            result, separator, description = description.partition(b": ")
            if not separator or result not in OUTCOME:
                return
            outcome = OUTCOME[result]

        if context == CURT_HOOK or context.startswith(CURT_HOOK + b"/"):
            self.observe_curthooks(context, outcome)
            return
        if context != RUN_STEP:
            if phase := PHASES.get(context):
                self.last = phase, outcome
            return
        step = STEP_DESCRIPTION.fullmatch(description)
        phase = STEPS.get(step[1]) if step else None
        if outcome == "started":
            self.clear_curthooks()
            self.outer_step = phase
        elif phase is None and outcome == "failed":
            # A failed context's description is the exception, not the phase
            # name. Attribute only to a witnessed start in this log generation.
            phase = self.outer_step
        if (phase == self.outer_step == "curtin-curthooks"
                and outcome == "failed" and self.failed_hook is not None):
            # Preserve the explicit child failure across its unwinding parent,
            # not a merely started/completed phase nor an inferred APT cause.
            phase = self.failed_hook
        if phase is not None:
            self.last = phase, outcome
        if outcome != "started":
            self.outer_step = None
            self.clear_curthooks()

    def advance(self, stream, identity, size):
        if identity != self.identity or size < self.offset:
            self.identity, self.offset = identity, 0
            self.outer_step, self.last = None, UNSEEN
            self.clear_curthooks()
        position = max(self.offset, size - LOG_WINDOW)
        if position > self.offset:
            # Records may have been lost. Do not assign a generic failure to a
            # start which may have finished inside the unread span.
            if self.outer_step == "curtin-curthooks" and self.failed_hook is not None:
                # A child had failed, but the omitted records may contain
                # later work. Retain the witnessed outer phase, not its cause.
                self.last = "curtin-curthooks", "started"
            self.outer_step = None
            self.clear_curthooks()
            stream.seek(position - 1)
            aligned = stream.read(1) == b"\n"
        else:
            aligned = True
        stream.seek(position)
        data = stream.read(min(size - position, LOG_WINDOW))
        end = data.rfind(b"\n")
        if end == -1:
            return self.last
        self.offset = position + end + 1
        lines = data[:end].split(b"\n")
        for line in (lines if aligned else lines[1:]):
            self.observe_line(line)
        return self.last

    def poll(self):
        try:
            with open_root_readonly(LOG) as stream:
                info = os.fstat(stream.fileno())
                return self.advance(stream, (info.st_dev, info.st_ino), info.st_size)
        except OSError:
            return self.last


def status_line(monitor):
    phase, outcome = monitor.poll()
    return (
        f"LOCALZET_OFFLINE_INSTALL_STAGE uptime_s={sample_uptime()} "
        f"backend={backend_state()} phase={phase} outcome={outcome}"
    )


def main():
    monitor = StageMonitor()
    while True:
        # Lightweight and independent of the install state; one complete line
        # on the existing guest serial about every 20 seconds.
        print("\n" + status_line(monitor), flush=True)
        time.sleep(INTERVAL)


if __name__ == "__main__":
    main()

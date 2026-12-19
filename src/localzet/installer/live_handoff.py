"""Prepare a serial-bound Subiquity configuration without writing disks."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import stat
import subprocess
import tempfile
import time
from typing import Any, Callable

from localzet.installer.applied_plan import (
    ACTIONS_PATH,
    STATUS_PATH,
    STORAGE_PATH,
    AppliedPlanError,
    Baseline,
    attest_pending,
    baseline_plan,
    running_firmware,
    stable_waiting,
)
from localzet.installer.preflight import inventory, read_lsblk
from localzet.installer.target import (
    TargetSelectionError,
    identity,
    read_only_target_plan,
)
from localzet.installer.udev_serial import (
    DeviceSerials,
    LITERAL_MATCH,
    PropertyReader,
    SerialBindingError,
    bind_serial,
    disk_serials,
)


EXPECTED_BOOTSTRAP_VERSION = "26.04.1"
EXPECTED_BOOTSTRAP_REVISION = "665"
AUTOINSTALL_PATH = Path("/autoinstall.yaml")
SUBIQUITY_SOCKET = Path("/run/subiquity/socket")
SUBIQUITY_REVIEW_WAIT = 40.0
MAX_REVIEW_JSON = 1024 * 1024
MAX_STAGED_CONFIG = 16 * 1024
SUBIQUITY_PRE_REVIEW_STATES = {"STARTING_UP", "CLOUD_INIT_WAIT", "EARLY_COMMANDS", "WAITING"}
BOOTSTRAP_META = Path("/snap/ubuntu-desktop-bootstrap/current/meta/snap.yaml")
KERNEL_CMDLINE = Path("/proc/cmdline")
LOCALZET_MARKER = "# Localzet OS installer handoff v1\n"
REQUEST_KEYS = {
    "selected_identity", "hardware_fingerprint", "layout_fingerprint",
    "real_name", "username", "password", "password_confirmation",
}
USERNAME = re.compile(r"^[a-z_][a-z0-9_-]{0,31}$")
PASSWORD_HASH = re.compile(r"^\$6\$[A-Za-z0-9./]{1,16}\$[A-Za-z0-9./]{86}$")
SNAP_VERSION = re.compile(r"(?m)^version:\s*['\"]?([^\s'\"#]+)")
SNAP_NAME = re.compile(r"(?m)^name:\s*['\"]?([^\s'\"#]+)")


PREPARE_DIAGNOSTIC_CODES = {
    "restart-rejected", "restart-transport", "restart-response",
    "review-timeout", "review-backend-error", "review-state", "review-interactive",
    "review-probe", "review-target", "review-unverified", "review-baseline",
}


class HandoffError(ValueError):
    """The requested read-only installer handoff is not safe to prepare."""

    def __init__(self, message: str, *, diagnostic_code: str | None = None):
        super().__init__(message)
        self.diagnostic_code = diagnostic_code


class DefinitiveRestartError(HandoffError):
    """Subiquity rejected the restart request before restarting."""


class RestartOutcomeUncertain(HandoffError):
    """The backend did not prove a pending review; preserve the staged file."""


class RestartConnectionClosed(RestartOutcomeUncertain):
    """Bootstrap may terminate its socket before sending HTTP headers."""


_SIGNATURE_FIELDS = ("pttype", "fstype", "uuid", "partuuid")


def _blank_layout_blockers(device: dict[str, Any]) -> list[str]:
    """Keep the experimental erase/review flow off existing layouts."""
    blockers: list[str] = []
    children = device.get("children")
    if children is not None and not isinstance(children, list):
        blockers.append("Partition inventory is invalid")
    elif children:
        blockers.append("Existing partitions are protected")
    if any(key not in device for key in _SIGNATURE_FIELDS):
        blockers.append("Disk signature inventory is incomplete")
    if any(device.get(key) not in (None, "") for key in _SIGNATURE_FIELDS):
        blockers.append("Existing partition-table or filesystem signatures are protected")
    return blockers


def build_inventory(payload: dict[str, Any]) -> dict[str, Any]:
    """Return Live installer eligibility, without changing generic inventory."""
    result = inventory(payload)
    devices = [item for item in payload.get("blockdevices", [])
               if item.get("type") == "disk"]
    serial_counts: dict[str, int] = {}
    identity_counts: dict[str, int] = {}
    for device in devices:
        serial = str(device.get("serial") or "").strip()
        stable_id = identity(device)
        if serial:
            serial_counts[serial] = serial_counts.get(serial, 0) + 1
        if stable_id:
            identity_counts[stable_id] = identity_counts.get(stable_id, 0) + 1

    for info, device in zip(result["disks"], devices, strict=True):
        stable_id = identity(device)
        serial = str(device.get("serial") or "").strip()
        info["identity"] = stable_id
        blockers = info["blockers"]
        blockers.extend(_blank_layout_blockers(device))
        if not serial:
            blockers.append("A disk serial is required by the supported installer")
        elif serial_counts[serial] != 1:
            blockers.append("Disk serial is not unique")
        if stable_id and identity_counts[stable_id] != 1:
            blockers.append("Disk identity is not unique")
        if blockers:
            info["status"] = "blocked"
        info["serial"] = serial
        info["wwn"] = str(device.get("wwn") or "").strip()
    return result


def _serial_for_unused_identity(payload: dict[str, Any], selected_identity: str) -> str:
    devices = payload.get("blockdevices")
    if not isinstance(devices, list):
        raise HandoffError("lsblk inventory is malformed")
    disks = [device for device in devices if device.get("type") == "disk"]
    matches = [device for device in disks if identity(device) == selected_identity]
    if len(matches) != 1:
        raise HandoffError("Selected disk identity is missing or ambiguous")
    serial = str(matches[0].get("serial") or "").strip()
    if not serial or sum(str(d.get("serial") or "").strip() == serial for d in disks) != 1:
        raise HandoffError("Selected disk needs one unique serial for the installer")
    if any(char in serial for char in "*?[]\\") or any(ord(char) < 32 for char in serial):
        raise HandoffError("Selected disk serial contains unsupported match characters")
    blockers = _blank_layout_blockers(matches[0])
    if blockers:
        raise HandoffError("Selected disk is not eligible: " + "; ".join(blockers))
    return serial


def _bound_plan(payload: dict[str, Any], selected_identity: str,
                read_properties: PropertyReader | None) -> tuple[dict[str, Any], DeviceSerials]:
    try:
        result = read_only_target_plan(payload, selected_identity)
        serial = _serial_for_unused_identity(payload, selected_identity)
        binding = bind_serial(disk_serials(payload, read_properties), serial)
    except (TargetSelectionError, SerialBindingError) as exc:
        raise HandoffError(str(exc)) from exc
    if binding.path != result["current_device_path_unstable"]:
        raise HandoffError("The reviewed disk and the verified udev node do not agree")
    # Keep the existing request shape, while binding confirmation to both
    # identities and this exact kernel device. A changed node must be reviewed again.
    fingerprint = [result["hardware_fingerprint"], binding.observed, binding.canonical,
                   binding.path, binding.device_number]
    result["hardware_fingerprint"] = hashlib.sha256(
        json.dumps(fingerprint, separators=(",", ":")).encode("utf-8")
    ).hexdigest()
    return result, binding


def plan(payload: dict[str, Any], selected_identity: str, *,
         read_properties: PropertyReader | None = None) -> dict[str, Any]:
    """Review an unused disk bound to a unique canonical udev serial."""
    result, _binding = _bound_plan(payload, selected_identity, read_properties)
    return result


def build_autoinstall_config(*, serial: str, real_name: str, username: str,
                             hostname: str, password_hash: str) -> dict[str, Any]:
    """Build a fully specified config; interactive sections disable disk matching."""
    if not isinstance(serial, str) or not LITERAL_MATCH.fullmatch(serial):
        raise HandoffError("A literal canonical disk serial is required")
    if not PASSWORD_HASH.fullmatch(password_hash):
        raise HandoffError("Password hashing did not return a valid SHA-512 hash")
    return {
        "version": 1,
        "source": {"id": "localzet-desktop"},
        "locale": "ru_RU.UTF-8",
        "identity": {
            "realname": real_name,
            "username": username,
            "hostname": hostname,
            "password": password_hash,
        },
        "storage": {
            "layout": {
                "name": "direct",
                "match": {"serial": serial},
            }
        },
    }


def _validated_account(request: dict[str, Any]) -> tuple[str, str, str]:
    real_name = request.get("real_name")
    username = request.get("username")
    password = request.get("password")
    confirmation = request.get("password_confirmation")
    if not isinstance(real_name, str) or not real_name.strip() or len(real_name) > 128:
        raise HandoffError("Enter a name between 1 and 128 characters")
    real_name = real_name.strip()
    if any(ord(char) < 32 for char in real_name):
        raise HandoffError("Name contains unsupported control characters")
    if not isinstance(username, str) or not USERNAME.fullmatch(username):
        raise HandoffError("Username must use lowercase letters, digits, _ or -")
    if not isinstance(password, str) or not 8 <= len(password) <= 256:
        raise HandoffError("Password must contain between 8 and 256 characters")
    if password != confirmation:
        raise HandoffError("Password confirmation does not match")
    if any(char in password for char in "\r\n\x00"):
        raise HandoffError("Password contains unsupported line characters")
    return real_name, username, password


def hash_password(password: str) -> str:
    try:
        result = subprocess.run(
            ["openssl", "passwd", "-6", "-stdin"], input=password + "\n",
            capture_output=True, text=True, check=True, timeout=10,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        raise HandoffError("Could not securely hash the account password") from exc
    hashed = result.stdout.strip()
    if not PASSWORD_HASH.fullmatch(hashed):
        raise HandoffError("Password hashing returned an invalid value")
    return hashed


def read_bootstrap_runtime(meta_path: Path = BOOTSTRAP_META) -> tuple[str, str]:
    try:
        resolved = meta_path.resolve(strict=True)
        content = resolved.read_text(encoding="utf-8")
    except OSError as exc:
        raise HandoffError("Ubuntu Desktop installer metadata is unavailable") from exc
    version_match = SNAP_VERSION.search(content)
    name_match = SNAP_NAME.search(content)
    revision = resolved.parent.parent.name
    version = version_match.group(1) if version_match else ""
    name = name_match.group(1) if name_match else ""
    if name != "ubuntu-desktop-bootstrap":
        raise HandoffError("The active installer is not Ubuntu Desktop Bootstrap")
    return version, revision


def require_supported_bootstrap(meta_path: Path = BOOTSTRAP_META) -> None:
    version, revision = read_bootstrap_runtime(meta_path)
    if (version, revision) != (EXPECTED_BOOTSTRAP_VERSION, EXPECTED_BOOTSTRAP_REVISION):
        raise HandoffError("This Ubuntu Desktop installer revision is not validated")


def require_interactive_confirmation(cmdline_path: Path = KERNEL_CMDLINE) -> None:
    try:
        tokens = cmdline_path.read_text(encoding="utf-8").split()
    except OSError as exc:
        raise HandoffError("Cannot verify the Live boot confirmation mode") from exc
    if any(token == "autoinstall" or token.startswith("autoinstall=")
           or token.startswith("subiquity.autoinstallpath=")
           for token in tokens):
        raise HandoffError("This Live session would bypass the final install confirmation")


class UnixHTTPConnection:
    """Small HTTP/1.1 adapter for the local Subiquity Unix socket."""

    def __init__(self, path: Path, timeout: float = 10):
        import http.client

        class Connection(http.client.HTTPConnection):
            def connect(self):
                import socket
                self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
                self.sock.settimeout(self.timeout)
                self.sock.connect(str(path))

        self._connection = Connection("localhost", timeout=timeout)

    def request(self, method: str, path: str) -> tuple[int, bytes]:
        import http.client

        try:
            self._connection.request(method, path, body=b"", headers={"Content-Length": "0"})
            response = self._connection.getresponse()
            return response.status, response.read(MAX_REVIEW_JSON + 1)
        except http.client.RemoteDisconnected as exc:
            if method == "POST" and path == "/meta/restart":
                raise RestartConnectionClosed("Subiquity closed the restart connection") from exc
            raise RestartOutcomeUncertain("Subiquity did not return a response") from exc
        except (OSError, http.client.HTTPException) as exc:
            raise RestartOutcomeUncertain("Subiquity connection ended without a final status") from exc
        finally:
            self._connection.close()


def request_subiquity_restart(socket_path: Path = SUBIQUITY_SOCKET) -> None:
    """Request once. An early EOF or 2xx is not proof of a pending review."""
    connection = UnixHTTPConnection(socket_path)
    try:
        status, _body = connection.request("POST", "/meta/restart")
    except RestartConnectionClosed:
        # The pinned Bootstrap client expects this when the server restarts.
        # The caller must independently verify a new serial-bound review.
        return
    if 200 <= status < 300:
        return
    if status in {400, 401, 403, 404, 405, 422}:
        raise DefinitiveRestartError(
            f"Subiquity rejected restart with HTTP {status}", diagnostic_code="restart-rejected",
        )
    raise RestartOutcomeUncertain(
        f"Unexpected Subiquity restart response HTTP {status}", diagnostic_code="restart-response",
    )


def _review_reader(socket_path: Path, deadline: float) -> Callable[[str], dict[str, Any]]:
    def pairs(items):
        result = {}
        for key, value in items:
            if key in result:
                raise ValueError("Duplicate key in Subiquity response")
            result[key] = value
        return result

    def read(path: str) -> dict[str, Any]:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise RestartOutcomeUncertain("Timed out verifying the serial-bound Subiquity review",
                                          diagnostic_code="review-timeout")
        if path not in {STATUS_PATH, ACTIONS_PATH, STORAGE_PATH}:
            raise HandoffError("Unapproved read-only review endpoint", diagnostic_code="review-probe")
        connection = UnixHTTPConnection(socket_path, timeout=min(remaining, 2.0))
        status, body = connection.request("GET", path)
        if status != 200 or len(body) > MAX_REVIEW_JSON:
            raise HandoffError("Read-only Subiquity review endpoint rejected verification",
                               diagnostic_code="review-probe")
        try:
            result = json.loads(body, object_pairs_hook=pairs)
        except (UnicodeDecodeError, ValueError, RecursionError) as error:
            raise HandoffError("Subiquity review returned malformed JSON",
                               diagnostic_code="review-probe") from error
        if not isinstance(result, dict):
            raise HandoffError("Subiquity review did not return an object",
                               diagnostic_code="review-probe")
        return result
    return read


def capture_storage_baseline(binding: DeviceSerials, inventory: dict[str, Any], *,
                             socket_path: Path = SUBIQUITY_SOCKET) -> Baseline:
    """Before staging, require the pinned interactive server's untouched model."""
    read = _review_reader(socket_path, time.monotonic() + 8.0)
    try:
        if not stable_waiting(read(STATUS_PATH), post=False):
            raise AppliedPlanError("Subiquity baseline is not the waiting interactive model")
        graph = read(ACTIONS_PATH)
        baseline = baseline_plan(graph, inventory, binding, running_firmware())
        if graph != read(ACTIONS_PATH) or not stable_waiting(read(STATUS_PATH), post=False):
            raise AppliedPlanError("Initial model changed before staging")
        return baseline
    except (ValueError, OSError, subprocess.SubprocessError) as error:
        raise HandoffError("Could not verify an untouched Subiquity baseline",
                           diagnostic_code="review-baseline") from error


def wait_for_bound_review(baseline: Baseline, *, read_inventory: Callable[[], dict[str, Any]],
                          socket_path: Path = SUBIQUITY_SOCKET,
                          timeout: float = SUBIQUITY_REVIEW_WAIT) -> dict[str, Any]:
    """Wait for the proved applied model via GET only; never confirm or retry the POST."""
    deadline = time.monotonic() + timeout
    read = _review_reader(socket_path, deadline)
    while time.monotonic() < deadline:
        try:
            status = read(STATUS_PATH)
            state = status.get("state")
            if state == "NEEDS_CONFIRMATION":
                if not stable_waiting(status, post=True):
                    raise HandoffError("Subiquity did not load the staged noninteractive plan",
                                       diagnostic_code="review-interactive")
                try:
                    return attest_pending(read, read_inventory, baseline)
                except (AppliedPlanError, OSError, subprocess.SubprocessError) as error:
                    raise HandoffError("Applied Subiquity plan could not be verified",
                                       diagnostic_code="review-target") from error
            if not isinstance(state, str) or state not in SUBIQUITY_PRE_REVIEW_STATES:
                raise HandoffError("Subiquity entered a state outside the pending review path",
                                   diagnostic_code="review-backend-error" if state == "ERROR" else "review-state")
        except RestartOutcomeUncertain:
            # Startup may transiently close the read-only socket. A lost
            # connection can never make an unverified plan succeed.
            pass
        time.sleep(min(0.5, max(0.0, deadline - time.monotonic())))
    raise RestartOutcomeUncertain("Timed out verifying the serial-bound Subiquity review",
                                  diagnostic_code="review-timeout")


def read_staged_configuration(path: Path) -> bytes:
    """Read only the exact root-owned 0600 staging file, not a symlink."""
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as stream:
        info = os.fstat(stream.fileno())
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid()
                or stat.S_IMODE(info.st_mode) != 0o600 or not 1 <= info.st_size <= MAX_STAGED_CONFIG):
            raise HandoffError("The staging file is not a bounded private regular file",
                               diagnostic_code="review-target")
        data = stream.read(MAX_STAGED_CONFIG + 1)
        if len(data) != info.st_size:
            raise HandoffError("The staged configuration changed during read",
                               diagnostic_code="review-target")
        return data


def _read_previous_config(path: Path) -> bytes | None:
    try:
        info = path.lstat()
    except FileNotFoundError:
        return None
    if not stat.S_ISREG(info.st_mode) or info.st_uid != 0:
        raise HandoffError("Existing autoinstall config is not a trusted regular root-owned file")
    previous = path.read_bytes()
    if not previous.startswith(LOCALZET_MARKER.encode("utf-8")):
        raise HandoffError("An existing user autoinstall config will not be overwritten")
    return previous


def _atomic_write(path: Path, data: bytes) -> None:
    fd, temp_name = tempfile.mkstemp(prefix=".localzet-autoinstall-", dir=path.parent)
    temp_path = Path(temp_name)
    try:
        os.fchmod(fd, 0o600)
        with os.fdopen(fd, "wb", closefd=True) as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temp_path, path)
        directory_fd = os.open(path.parent, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0))
        try:
            os.fsync(directory_fd)
        finally:
            os.close(directory_fd)
    except Exception:
        try:
            temp_path.unlink()
        except FileNotFoundError:
            pass
        raise


def _restore_previous(path: Path, previous: bytes | None, expected_current: bytes) -> None:
    try:
        info = path.lstat()
        current = path.read_bytes() if stat.S_ISREG(info.st_mode) else None
    except FileNotFoundError:
        current = None
    if current != expected_current:
        raise HandoffError("Staged installer config changed; preserving it for recovery")
    if previous is None:
        path.unlink()
        return
    _atomic_write(path, previous)


def _revalidate_staging_target(payload: dict[str, Any], proposed: dict[str, Any],
                              read_properties: PropertyReader | None,
                              ) -> tuple[dict[str, Any], DeviceSerials]:
    target_plan, binding = _bound_plan(payload, proposed["selected_identity"], read_properties)
    for key in ("hardware_fingerprint", "layout_fingerprint"):
        if not proposed.get(key) or proposed[key] != target_plan[key]:
            raise HandoffError(f"Target changed since review: {key}")
    return target_plan, binding


def prepare_handoff(request: dict[str, Any], *,
                    read_inventory: Callable[[], dict[str, Any]] | None = None,
                    read_properties: PropertyReader | None = None,
                    config_path: Path = AUTOINSTALL_PATH,
                    restart: Callable[[], None] = request_subiquity_restart,
                    capture_baseline: Callable[..., Baseline] = capture_storage_baseline,
                    verify_review: Callable[..., Any] = wait_for_bound_review,
                    password_hasher: Callable[[str], str] = hash_password) -> dict[str, Any]:
    """Revalidate before staging; this cannot guard the later partition writes."""
    if set(request) != REQUEST_KEYS:
        raise HandoffError("Installer request has an unsupported shape")
    previous = _read_previous_config(config_path)
    selected_identity = request["selected_identity"]
    proposed = {
        "operation": "read_only_target_plan",
        "selected_identity": selected_identity,
        "hardware_fingerprint": request["hardware_fingerprint"],
        "layout_fingerprint": request["layout_fingerprint"],
    }
    real_name, username, password = _validated_account(request)
    read_inventory = read_inventory if read_inventory is not None else read_lsblk
    _revalidate_staging_target(read_inventory(), proposed, read_properties)
    password_hash = password_hasher(password)
    hostname = f"localzet-{username.replace('_', '-')}-pc"
    # Do not let a valid pre-hash snapshot authorize staging after a slow hash.
    pre_inventory = read_inventory()
    target_plan, binding = _revalidate_staging_target(pre_inventory, proposed, read_properties)
    baseline = capture_baseline(binding, pre_inventory)
    checked_plan, checked_binding = _revalidate_staging_target(read_inventory(), proposed, read_properties)
    if checked_plan != target_plan or checked_binding != binding:
        raise HandoffError("The reviewed disk identity changed before staging")
    config = build_autoinstall_config(
        serial=binding.canonical, real_name=real_name, username=username,
        hostname=hostname, password_hash=password_hash,
    )
    content = (LOCALZET_MARKER + json.dumps(
        config, ensure_ascii=False, separators=(",", ":"),
    ) + "\n").encode("utf-8")
    try:
        _atomic_write(config_path, content)
    except Exception:
        try:
            _restore_previous(config_path, previous, content)
        except (FileNotFoundError, HandoffError):
            pass
        raise
    try:
        restart()
    except DefinitiveRestartError:
        _restore_previous(config_path, previous, content)
        raise
    except RestartOutcomeUncertain as exc:
        if exc.diagnostic_code is not None:
            raise
        raise RestartOutcomeUncertain(str(exc), diagnostic_code="restart-transport") from exc
    except Exception as exc:
        raise RestartOutcomeUncertain(
            "Subiquity restart outcome is unknown; staged config was retained",
            diagnostic_code="restart-transport",
        ) from exc
    def reviewed_inventory() -> dict[str, Any]:
        if read_staged_configuration(config_path) != content:
            raise HandoffError("The root-only staged configuration changed during review",
                               diagnostic_code="review-target")
        snapshot = read_inventory()
        _plan, current_binding = _revalidate_staging_target(snapshot, proposed, read_properties)
        if current_binding != binding:
            raise HandoffError("The reviewed disk identity changed during restart")
        return snapshot

    try:
        verify_review(baseline, read_inventory=reviewed_inventory)
    except RestartOutcomeUncertain:
        raise
    except Exception as exc:
        # A POST was already attempted. Do not retry it or roll back a file
        # that the restarted service may now rely on.
        reason = exc.diagnostic_code if isinstance(exc, HandoffError) else None
        raise RestartOutcomeUncertain(
            "Subiquity did not prove the pending serial-bound review; staged config was retained",
            diagnostic_code=reason or "review-unverified",
        ) from exc
    return {
        "status": "prepared",
        "installer_state": "NEEDS_CONFIRMATION",
        "review_target_verified": True,
        "selected_identity": selected_identity,
        "selected_serial": binding.observed,
        "target": target_plan["target"],
        "final_confirmation_required": True,
        "disk_writes_started": False,
    }


def main(argv: list[str] | None = None) -> int:
    import argparse
    import sys

    parser = argparse.ArgumentParser(description="Localzet Live installer handoff")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("inventory", help="Read disk inventory without changes")
    plan_parser = commands.add_parser("plan", help="Review one serial-bound target")
    plan_parser.add_argument("identity")
    commands.add_parser("prepare", help="Stage target config and request Subiquity reload")
    args = parser.parse_args(argv)
    try:
        if args.command == "inventory":
            result = build_inventory(read_lsblk())
        elif args.command == "plan":
            result = plan(read_lsblk(), args.identity)
        else:
            if os.geteuid() != 0:
                raise HandoffError("Preparing an installer handoff requires administrator authorization")
            require_supported_bootstrap()
            require_interactive_confirmation()
            if not SUBIQUITY_SOCKET.exists():
                raise HandoffError("The Ubuntu installer service is not running")
            raw = sys.stdin.buffer.read(MAX_STAGED_CONFIG + 1)
            if len(raw) > MAX_STAGED_CONFIG:
                raise HandoffError("Installer request is too large")
            try:
                request = json.loads(raw.decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError) as exc:
                raise HandoffError("Installer request is not valid JSON") from exc
            if not isinstance(request, dict):
                raise HandoffError("Installer request must be a JSON object")
            result = prepare_handoff(request, config_path=AUTOINSTALL_PATH)
        print(json.dumps(result, ensure_ascii=False, separators=(",", ":")))
        return 0
    except (OSError, ValueError, subprocess.SubprocessError, HandoffError) as exc:
        if args.command == "prepare":
            reason = exc.diagnostic_code if isinstance(exc, HandoffError) else None
            if isinstance(reason, str) and reason in PREPARE_DIAGNOSTIC_CODES:
                print(json.dumps({"status": "rejected", "diagnostic_code": reason},
                                 separators=(",", ":")))
            # Never forward a command's stdout/stderr or arbitrary API text.
        else:
            print(f"Installer handoff stopped safely: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())

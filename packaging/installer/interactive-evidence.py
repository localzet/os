#!/usr/bin/env python3
"""CI-only, read-only snapshot of the real Desktop Bootstrap storage API.

The output channel is one-way. No host requests, no arbitrary endpoint or
command, and no POST/PUT/DELETE. Never runs in an ordinary installed system.
"""
import http.client
import json
from pathlib import Path
import re
import socket
import subprocess
import sys
import time

# The Live profile carries the same root-owned source as the launcher.
live_source = Path("/opt/localzet-os/src")
if live_source.is_dir():
    sys.path.insert(0, str(live_source))
else:
    sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))
from localzet.installer.applied_plan import (
    ACTIONS_PATH, STATUS_PATH, STORAGE_PATH, AppliedPlanError, ProtectedActionDrift, attest_pending,
    _stat_counters, baseline_plan, running_firmware, stable_waiting,
)
from localzet.installer.live_handoff import (
    EXPECTED_BOOTSTRAP_REVISION, EXPECTED_BOOTSTRAP_VERSION, read_staged_configuration,
)
from localzet.installer.udev_serial import NODE, SerialBindingError, bind_serial, disk_serials

PORT = Path("/dev/virtio-ports/org.localzet.installer-evidence")
SOCKET = "/run/subiquity/socket"
SNAP_SOCKET = "/run/snapd.socket"
SNAP_ENDPOINT = "/v2/snaps/ubuntu-desktop-bootstrap"
GUIDED_DISCOVERY = "/storage/v2/guided?wait=false"
SOURCE_PATH = "/source"
EXPECTED_SOURCE_ID = "localzet-desktop"
STATUS_ENDPOINT = STATUS_PATH
ENDPOINTS = {ACTIONS_PATH, STORAGE_PATH, STATUS_PATH, GUIDED_DISCOVERY, SOURCE_PATH}
READONLY_ENDPOINTS = {SOCKET: ENDPOINTS, SNAP_SOCKET: {SNAP_ENDPOINT}}
MAX_RESPONSE = 1024 * 1024
TARGET_SERIAL = "LZ_UI_TARGET"
FIXTURE_ROLES = {
    TARGET_SERIAL: "target", "LZ_UI_KEEP": "keep",
    "LZ_UI_READONLY": "readonly", "LZ_UI_LUKS": "luks",
}
SERIALS = set(FIXTURE_ROLES)
DEVICE_NUMBER = re.compile(r"[0-9]{1,7}:[0-9]{1,7}")
# Zero-based Linux 17-field ABI. Fixed labels only; never export the values.
STAT_OBSERVATION_FIELDS = {
    4: "write-requests", 5: "write-merges", 6: "write-sectors", 7: "write-ticks",
    8: "in-flight", 11: "discard-requests", 12: "discard-merges",
    13: "discard-sectors", 14: "discard-ticks", 15: "flush-requests", 16: "flush-ticks",
}
AUTOINSTALL_PATH = Path("/autoinstall.yaml")
AUTOINSTALL_MARKER = "# Localzet OS installer handoff v1"


class UnixHTTPConnection(http.client.HTTPConnection):
    def __init__(self, path, *, timeout=10):
        super().__init__("localhost", timeout=timeout)
        self.path = path

    def connect(self):
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.sock.settimeout(self.timeout)
        self.sock.connect(self.path)


def get_json(endpoint, *, path=SOCKET):
    if endpoint not in READONLY_ENDPOINTS.get(path, set()):
        raise ValueError("unapproved read-only endpoint")
    conn = UnixHTTPConnection(path, timeout=10)
    try:
        conn.request("GET", endpoint, headers={"Accept": "application/json",
                                               "Content-Type": "application/json"})
        response = conn.getresponse()
        if response.status != 200:
            raise RuntimeError(f"{endpoint}: HTTP {response.status}")
        raw = response.read(MAX_RESPONSE + 1)
        if len(raw) > MAX_RESPONSE:
            raise RuntimeError("local API response exceeds evidence limit")
        def unique_keys(items):
            result = {}
            for key, value in items:
                if key in result:
                    raise RuntimeError("local API response contains duplicate keys")
                result[key] = value
            return result
        value = json.loads(raw, object_pairs_hook=unique_keys)
        if not isinstance(value, dict):
            raise RuntimeError("unexpected local API response type")
        return value
    finally:
        conn.close()


def installer_snap():
    # The snap CLI attempts to read /root/.snap/auth.json, which must stay
    # inaccessible under ProtectHome. Local GET needs no stored credentials.
    response = get_json(SNAP_ENDPOINT, path=SNAP_SOCKET)
    result = response.get("result")
    if (response.get("type") != "sync" or response.get("status-code") != 200
            or not isinstance(result, dict)
            or result.get("name") != "ubuntu-desktop-bootstrap"
            or result.get("status") != "active"
            or result.get("revision") != EXPECTED_BOOTSTRAP_REVISION
            or result.get("version") != EXPECTED_BOOTSTRAP_VERSION):
        raise RuntimeError("installer snap is not an active asserted revision")
    # Export only the fields needed to identify the active seed.
    return {"name": result["name"], "status": result["status"],
            "revision": result["revision"], "version": result.get("version")}


def run(*args):
    return subprocess.run(args, check=True, capture_output=True, text=True,
                          timeout=15).stdout.strip()


def inventory():
    return json.loads(run("lsblk", "--json", "--bytes", "--output",
                          "NAME,PATH,MAJ:MIN,TYPE,SIZE,RO,RM,ROTA,MODEL,SERIAL,WWN,TRAN,"
                          "MOUNTPOINTS,FSTYPE,PTTYPE,PARTUUID,UUID,START"))


def fixture_graph_stat(devices, actions):
    """Match only the fixed VM fixtures before classifying serialized stat."""
    rows = devices.get("blockdevices")
    if (not isinstance(rows, list) or not all(isinstance(row, dict) for row in rows)
            or not isinstance(actions, list) or len(actions) > 512
            or not all(isinstance(action, dict) for action in actions)):
        return None
    fixtures = {}
    for row in rows:
        if row.get("type") != "disk":
            continue
        serial = row.get("serial")
        if not isinstance(serial, str) or serial not in FIXTURE_ROLES:
            return None
        role = FIXTURE_ROLES[serial]
        if role in fixtures:
            return None
        fixtures[role] = row
        children = row.get("children")
        if role == "keep":
            if (not isinstance(children, list) or len(children) != 1
                    or not isinstance(children[0], dict) or children[0].get("type") != "part"
                    or children[0].get("children") not in (None, [])):
                return None
            fixtures["keep-partition"] = children[0]
        elif children not in (None, []):
            return None
    if set(fixtures) != set(FIXTURE_ROLES.values()) | {"keep-partition"}:
        return None

    result, paths, numbers = {}, set(), set()
    for role, row in fixtures.items():
        path, number = row.get("path"), row.get("maj:min")
        if (not isinstance(path, str) or not NODE.fullmatch(path) or path in paths
                or not isinstance(number, str) or not DEVICE_NUMBER.fullmatch(number)
                or number in numbers):
            return None
        paths.add(path)
        numbers.add(number)
        kind = "partition" if role == "keep-partition" else "disk"
        matches = [action for action in actions if action.get("path") == path]
        if len(matches) != 1 or matches[0].get("type") != kind:
            return None
        action = matches[0]
        if kind == "partition":
            keep = [candidate for candidate in actions
                    if candidate.get("path") == fixtures["keep"].get("path")]
            if (len(keep) != 1 or not isinstance(keep[0].get("id"), str)
                    or action.get("device") != keep[0]["id"]):
                return None
        info = action.get("info")
        metadata = info.get(path) if isinstance(info, dict) and set(info) == {path} else None
        major, minor = number.split(":")
        if (not isinstance(metadata, dict) or metadata.get("DEVNAME") != path
                or metadata.get("DEVTYPE") != kind or metadata.get("MAJOR") != major
                or metadata.get("MINOR") != minor or not isinstance(metadata.get("attrs"), dict)):
            return None
        counters = _stat_counters(metadata["attrs"].get("stat"))
        if counters is None:
            return None
        result[role] = ((path, number), counters)
    return result


def fixture_graph_stat_delta(before, after):
    """Redacted diagnosis, not an alternative to the protected-action check."""
    if (before is None or after is None or before.keys() != after.keys()
            or any(binding != after[role][0] for role, (binding, _) in before.items())):
        return {"status": "unavailable"}
    result = {}
    for role, (_, previous) in before.items():
        current = after[role][1]
        result[role] = {
            "increased": [name for i, name in STAT_OBSERVATION_FIELDS.items() if current[i] > previous[i]],
            "regressed": [name for i, name in STAT_OBSERVATION_FIELDS.items() if current[i] < previous[i]],
        }
    return {"status": "observed", "roles": result}


def boot_state():
    tokens = Path("/proc/cmdline").read_text().split()
    if not {"boot=casper", "localzet.visual-test=1"}.issubset(tokens):
        raise RuntimeError("not a CI visual Casper boot")
    if any(t == "autoinstall" or t.startswith(("ds=nocloud", "autoinstall="))
           for t in tokens):
        raise RuntimeError("NoCloud/autoinstall is not permitted")
    if run("findmnt", "-n", "-o", "FSTYPE", "/") != "overlay":
        raise RuntimeError("not an overlay Live root")
    if run("systemd-detect-virt") not in {"kvm", "qemu"}:
        raise RuntimeError("not a disposable QEMU guest")
    if AUTOINSTALL_PATH.exists():
        raise RuntimeError("unexpected pre-existing autoinstall configuration")
    return {"casper": True, "visual_test": True, "autoinstall": False}


def staged_configuration():
    return read_staged_configuration(AUTOINSTALL_PATH)


def autoinstall_summary(devices, *, read_properties=None):
    """Validate the Localzet handoff without exporting password material."""
    raw = AUTOINSTALL_PATH.read_text(encoding="utf-8")
    marker, separator, body = raw.partition("\n")
    if marker != AUTOINSTALL_MARKER or not separator:
        raise RuntimeError("Localzet autoinstall marker is missing")
    if not raw.endswith("\n"):
        raise RuntimeError("Localzet autoinstall file is incomplete")
    config = json.loads(body)
    if not isinstance(config, dict):
        raise RuntimeError("Localzet autoinstall config is not an object")
    if "interactive-sections" in config:
        raise RuntimeError("autoinstall interactive-sections could ignore serial matching")
    source = config.get("source")
    storage = config.get("storage")
    identity = config.get("identity")
    layout = storage.get("layout") if isinstance(storage, dict) else None
    match = layout.get("match") if isinstance(layout, dict) else None
    serial = match.get("serial") if isinstance(match, dict) else None
    password_hash = identity.get("password") if isinstance(identity, dict) else None
    username = identity.get("username") if isinstance(identity, dict) else None
    if (config.get("version") != 1
            or not isinstance(source, dict)
            or source.get("id") != EXPECTED_SOURCE_ID
            or not isinstance(serial, str)
            or not isinstance(match, dict) or set(match) != {"serial"}
            or not isinstance(layout, dict)
            or layout.get("name") != "direct"
            or not isinstance(username, str)
            or not username
            or not isinstance(password_hash, str)
            or not password_hash.startswith("$6$")):
        raise RuntimeError("autoinstall config does not match the Localzet serial-bound contract")
    try:
        binding = bind_serial(disk_serials(devices, read_properties), TARGET_SERIAL)
    except SerialBindingError as exc:
        raise RuntimeError("Fixed disposable target has no unique canonical udev identity") from exc
    if serial != binding.canonical:
        raise RuntimeError("autoinstall config does not match the Localzet serial-bound contract")
    return {"target_serial": binding.observed, "source_id": source["id"],
            "layout": layout["name"], "password_hash_present": True,
            "interactive_sections": False}


PUBLIC_BACKEND_STATES = {
    "STARTING_UP", "CLOUD_INIT_WAIT", "EARLY_COMMANDS", "WAITING", "NEEDS_CONFIRMATION",
    "RUNNING", "POST_WAIT", "POST_RUNNING", "UU_RUNNING", "DONE", "ERROR", "EXITED",
}


def public_handoff_state(status, *, applied_plan_attested=False):
    """Expose only fixed enums/booleans, not backend messages or account data."""
    state = status.get("state")
    interactive = status.get("interactive")
    return {
        "type": "handoff-state",
        "installer_state": state if isinstance(state, str) and state in PUBLIC_BACKEND_STATES
            else "UNRECOGNIZED",
        "interactive": interactive if isinstance(interactive, bool) else None,
        "applied_plan_attested": applied_plan_attested is True,
    }



PROBE_STATES = {"PROBING", "FAILED", "DONE"}


def public_state(value, accepted):
    return value if isinstance(value, str) and value in accepted else "UNRECOGNIZED"


def expected_localzet_source(record):
    """Match the single default source compiled into this instrumented Live ISO."""
    items = record.get("sources")
    return (record.get("current_id") == EXPECTED_SOURCE_ID
            and isinstance(items, list) and len(items) == 1
            and isinstance(items[0], dict) and items[0].get("id") == EXPECTED_SOURCE_ID
            and items[0].get("default") is True)


def inspect_pre_handoff(read_json):
    """Observe the existing preconditions without ever exporting raw API data."""
    initial = read_json(STATUS_PATH)
    graph = read_json(ACTIONS_PATH)
    storage = read_json(STORAGE_PATH)
    guided = read_json(GUIDED_DISCOVERY)
    diagnostic = {
        "type": "pre-handoff-check",
        "initial_state": public_state(initial.get("state"), PUBLIC_BACKEND_STATES),
        "initial_interactive": initial.get("interactive")
            if type(initial.get("interactive")) is bool else None,
        "graph_status": public_state(graph.get("status"), PROBE_STATES),
        "storage_status": public_state(storage.get("status"), PROBE_STATES),
        "guided_status": public_state(guided.get("status"), PROBE_STATES),
        "guided_unconfigured": guided.get("configured") is None,
        "blockers": [],
    }
    checks = [
        (stable_waiting(initial, post=False), "initial-status"),
        (storage.get("status") == "DONE", "storage-probe"),
        (guided.get("status") == "DONE", "guided-probe"),
        (guided.get("configured") is None, "guided-already-configured"),
    ]
    diagnostic["blockers"] = [reason for ok, reason in checks if not ok]
    if diagnostic["blockers"]:
        return None, diagnostic

    source = read_json(SOURCE_PATH)
    repeated = read_json(ACTIONS_PATH)
    repeated_source = read_json(SOURCE_PATH)
    final = read_json(STATUS_PATH)
    source_ok = (expected_localzet_source(source) and expected_localzet_source(repeated_source))
    diagnostic.update({
        "repeated_graph_status": public_state(repeated.get("status"), PROBE_STATES),
        "exact_localzet_source": source_ok,
        "original_actions_unchanged": graph.get("orig_config") == repeated.get("orig_config"),
        "applied_actions_unchanged": graph.get("config") == repeated.get("config"),
        "closing_state": public_state(final.get("state"), PUBLIC_BACKEND_STATES),
        "closing_interactive": final.get("interactive")
            if type(final.get("interactive")) is bool else None,
    })
    if graph != repeated:
        diagnostic["blockers"].append("graph-changed")
    if not source_ok:
        diagnostic["blockers"].append("wrong-source")
    if not stable_waiting(final, post=False):
        diagnostic["blockers"].append("closing-status")
    verified = None if diagnostic["blockers"] else (graph, storage, guided)
    return verified, diagnostic


def emit(channel, data):
    channel.write(json.dumps(data, ensure_ascii=False, separators=(",", ":")) + "\n")
    channel.flush()


def main():
    state = boot_state()
    with PORT.open("w", buffering=1, encoding="utf-8") as channel:
        emit(channel, {"type": "boot", **state})
        deadline = time.monotonic() + 540
        last_error = "not ready"
        snap_reported = False
        baseline = None
        fixture_baseline = None
        last_pre_handoff_check = None
        last_handoff_state = None
        last_protected_drift = None
        while time.monotonic() < deadline:
            try:
                devices = inventory()
                serials = [d.get("serial") for d in devices["blockdevices"]
                           if d.get("type") == "disk"]
                if set(serials) != SERIALS or len(serials) != len(SERIALS):
                    raise RuntimeError("unexpected physical disk inventory")
                snap = installer_snap()
                if not snap_reported:
                    emit(channel, {"type": "snap-ready", "snap": snap})
                    snap_reported = True
                try:
                    media = run("findmnt", "-n", "-o", "SOURCE", "/cdrom")
                except subprocess.SubprocessError:
                    media = None
                if not Path(SOCKET).is_socket():
                    raise RuntimeError("Subiquity socket not available")
                if baseline is None:
                    if AUTOINSTALL_PATH.is_file():
                        raise RuntimeError("No untouched pre-handoff storage baseline")
                    snapshot, check = inspect_pre_handoff(get_json)
                    if check != last_pre_handoff_check:
                        emit(channel, check)
                        last_pre_handoff_check = check
                    if snapshot is None:
                        raise RuntimeError("storage pre-handoff check: " + ",".join(check["blockers"]))
                    graph, storage, guided = snapshot
                    binding = bind_serial(disk_serials(devices), TARGET_SERIAL)
                    baseline = baseline_plan(graph, devices, binding, running_firmware())
                    fixture_baseline = fixture_graph_stat(devices, graph.get("config"))
                    emit(channel, {"type": "storage", "phase": "pre-handoff",
                                   "snap": snap, "inventory": devices,
                                   "live_source": media, "graph_attestation_ready": True,
                                   "source_id": EXPECTED_SOURCE_ID,
                                   "storage": {key: storage.get(key) for key in
                                               ("status", "disks", "install_minimum_size")},
                                   "guided": {"status": guided["status"],
                                              "configured_present": False,
                                              "targets": guided.get("targets")}})
                if AUTOINSTALL_PATH.is_file():
                    staged = staged_configuration()
                    config = autoinstall_summary(devices)
                    status = get_json(STATUS_PATH)
                    observation = public_handoff_state(status)
                    if observation != last_handoff_state:
                        emit(channel, observation)
                        last_handoff_state = observation
                    if not stable_waiting(status, post=True):
                        raise RuntimeError("Subiquity has not reached final confirmation state")

                    observed_inventory = None
                    observed_graph = None

                    def read_verified_inventory():
                        nonlocal observed_inventory
                        current = inventory()
                        binding = bind_serial(disk_serials(current), TARGET_SERIAL)
                        if binding != baseline.binding:
                            raise AppliedPlanError("The fixed disposable target identity changed")
                        if observed_inventory is None:
                            observed_inventory = current
                        return current

                    def read_observed(endpoint):
                        nonlocal observed_graph
                        response = get_json(endpoint)
                        if endpoint == ACTIONS_PATH and observed_graph is None:
                            observed_graph = response
                        return response

                    try:
                        target = attest_pending(read_observed, read_verified_inventory, baseline)
                    except ProtectedActionDrift as drift:
                        fixture_current = (fixture_graph_stat(observed_inventory, observed_graph.get("config"))
                                           if observed_inventory is not None and observed_graph is not None else None)
                        diagnosis = drift.diagnostic | {
                            "fixture_graph_stat": fixture_graph_stat_delta(fixture_baseline, fixture_current),
                        }
                        if diagnosis != last_protected_drift:
                            emit(channel, {"type": "post-handoff-attestation-refused",
                                           "code": "protected-action-drift", **diagnosis})
                            last_protected_drift = diagnosis
                        raise
                    if staged != staged_configuration():
                        raise RuntimeError("Staged autoinstall configuration changed during review")
                    emit(channel, public_handoff_state(status, applied_plan_attested=True))
                    emit(channel, {"type": "storage", "phase": "post-handoff",
                                   "snap": snap, "installer_state": "NEEDS_CONFIRMATION",
                                   "autoinstall": config, "target": target})
                    return
                last_error = "waiting for Localzet serial-bound handoff"
                time.sleep(3)
            except (OSError, ValueError, RuntimeError, RecursionError, subprocess.SubprocessError,
                    http.client.HTTPException) as error:
                message = str(error)
                if isinstance(error, subprocess.CalledProcessError) and error.stderr:
                    message += ": " + str(error.stderr).strip()
                message = message[:500]
                if message != last_error:
                    emit(channel, {"type": "waiting", "reason": message})
                    last_error = message
                time.sleep(3)
        emit(channel, {"type": "error", "reason": last_error})
        raise RuntimeError("real storage evidence not available: " + last_error)


if __name__ == "__main__":
    main()

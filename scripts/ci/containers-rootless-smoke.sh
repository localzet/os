#!/usr/bin/env bash
# Dedicated disposable runner only. Never fall back to the system daemon.
set -Eeuo pipefail
[[ ${LOCALZET_DISPOSABLE_VM:-} == 1 && $EUID != 0 ]]
export PYTHONPATH="$PWD/src"
export XDG_RUNTIME_DIR="/run/user/$(id -u)"
export DBUS_SESSION_BUS_ADDRESS="unix:path=$XDG_RUNTIME_DIR/bus"
out="$PWD/out/containers-rootless"
mkdir -p "$out"
socket="$XDG_RUNTIME_DIR/docker.sock"
[[ ! -e "$socket" && ! -L "$socket" ]]
work="$(mktemp -d)"
unit="localzet-rootless-ci-$$"
cleanup() {
    systemctl --user stop "$unit.service" || true
    systemctl --user reset-failed "$unit.service" || true
    rm -rf -- "$work"
}
trap cleanup EXIT
command -v dockerd-rootless.sh
systemd-run --user --unit="$unit" --property=Delegate=yes \
    --setenv="XDG_RUNTIME_DIR=$XDG_RUNTIME_DIR" \
    "$(command -v dockerd-rootless.sh)" --host="unix://$socket" \
    --data-root="$work/data" --exec-root="$work/exec" --pidfile="$work/docker.pid" \
    --storage-driver=vfs
for i in $(seq 1 60); do
    if /usr/bin/docker --host "unix://$socket" info > "$out/engine.txt" 2>&1; then break; fi
    sleep 2
done
/usr/bin/docker --host "unix://$socket" info --format '{{json .SecurityOptions}}' | grep -F 'name=rootless'
test "$(stat -c %u "$socket")" = "$(id -u)"
cp /usr/bin/busybox "$work/busybox"
cat > "$work/Dockerfile" <<'EOF'
FROM scratch
COPY busybox /busybox
COPY busybox /bin/sh
COPY busybox /bin/busybox
USER 65534:65534
CMD ["/busybox", "sh", "-c", "echo localzet-rootless-ready; exec /busybox sleep 600"]
EOF
python3 - "$work" <<'PY'
import sys
from pathlib import Path
from localzet.containers import Engine
engine = Engine()
assert not engine.rootful
assert "name=rootless" in engine._run("info", "--format", "{{json .SecurityOptions}}")
assert engine.inventory() == ()
context = Path(sys.argv[1])
tag = "localzet-rootless-ci:fixture"
# Keep daemon state outside the build context.
fixture = context / "fixture"
fixture.mkdir()
for name in ("busybox", "Dockerfile"):
    (context / name).rename(fixture / name)
rows = engine.build_image(tag, (fixture / "Dockerfile").read_text(), fixture)
image = next(row["ID"] for row in rows if row["Repository"] + ":" + row["Tag"] == tag)
engine.create_resource("volumes", "localzet-rootless-ci")
engine.create_resource("networks", "localzet-rootless-ci")
row = next(row for row in engine.create_container("localzet-rootless-ci", image) if row.name == "localzet-rootless-ci")
cid = row.id
def state(rows):
    return next(row.state for row in rows if row.id == cid)
assert state(engine.action("start", cid)) == "running"
assert "localzet-rootless-ready" in engine.logs(cid)[0]
assert engine.metrics(cid)["PIDs"]
assert state(engine.action("restart", cid)) == "running"
assert state(engine.action("stop", cid)) == "exited"
assert state(engine.inventory()) == "exited"
print("PASS: actual rootless Docker build, lifecycle, logs and metrics")
PY

# Exercise the same restricted Compose Studio lifecycle on the rootless socket.
# Only a locally built immutable image ID is accepted; no pull, build or host path.
python3 - "$work" "$out" <<'PY'
import json, sys, tempfile
from pathlib import Path
from localzet.containers import Engine, StudioStore

engine = Engine()
image = next(row for row in engine.resources("images")
             if row["Repository"] + ":" + row["Tag"] == "localzet-rootless-ci:fixture")
source = json.dumps({"services": {
    "app": {"image": image["ID"]},
    "worker": {"image": image["ID"]},
}})
document = engine.validate_compose(source)
assert set(json.loads(document)["services"]) == {"app", "worker"}
with tempfile.TemporaryDirectory() as directory:
    store = StudioStore(Path(directory) / "studio")
    identity = store.save(source)
    source = store.load(identity)
    assert store.identity(source) == identity
project = engine.managed_compose(source, "up")
try:
    rows = engine.studio_status(source)
    assert len(rows) == 2 and all(row.state == "running" for row in rows), rows
    stack = next(row for row in engine.stacks() if row.name == project)
    assert "running" in stack.status, stack
    engine.managed_compose(source, "stop")
    assert len(engine.studio_status(source)) == 2
    assert all(row.state == "exited" for row in engine.studio_status(source))
    engine.managed_compose(source, "start")
    assert all(row.state == "running" for row in engine.studio_status(source))
    engine.managed_compose(source, "restart")
    assert all(row.state == "running" for row in engine.studio_status(source))
finally:
    engine.managed_compose(source, "down")
assert engine.studio_status(source) == ()
assert {row.name for row in engine.inventory()} == {"localzet-rootless-ci"}
Path(sys.argv[2], "compose-result.json").write_text(json.dumps({
    "project": project,
    "services": 2,
    "lifecycle": ["up", "stop", "start", "restart", "down"],
    "image_id": image["ID"],
}, indent=2))
print("PASS: actual rootless Compose validation, saved Studio and complete lifecycle")
PY

# Back up and restore a real disposable rootless volume. The helper is an
# immutable local image; there is no registry, network or host bind mount.
python3 - "$work" "$out" <<'PY'
import hashlib, json, sys
from pathlib import Path
from localzet.containers import Engine, EngineError

engine = Engine()
volume = "localzet-rootless-ci"
restored = "localzet-rootless-restored"
image = next(row["ID"] for row in engine.resources("images")
             if row["Repository"] + ":" + row["Tag"] == "localzet-rootless-ci:fixture")
helper_probe = engine._run(
    "container", "run", "--rm", "--pull", "never", "--network", "none",
    "--entrypoint", "/bin/busybox", image, "echo", "rootless-volume-helper-ready",
).strip()
assert helper_probe == "rootless-volume-helper-ready", helper_probe
engine._run(
    "container", "run", "--rm", "--pull", "never", "--network", "none",
    "--read-only", "--cap-drop", "ALL", "--cap-add", "DAC_OVERRIDE",
    "--security-opt", "no-new-privileges", "--user", "0:0", "--pids-limit", "64",
    "--memory", "128m", "--mount",
    f"type=volume,source={volume},target=/data,volume-nocopy",
    "--entrypoint", "/bin/busybox", image, "sh", "-c",
    "printf localzet-rootless-volume-fixture > /data/fixture.txt",
)
archive = Path(sys.argv[1]) / "rootless-volume.tar"
engine.backup_volume(volume, image, archive)
assert archive.is_file() and archive.stat().st_mode & 0o777 == 0o600
try:
    engine.backup_volume(volume, image, archive)
except EngineError:
    pass
else:
    raise AssertionError("Existing rootless volume archive was overwritten")
engine.restore_volume(restored, image, archive)
content = engine._run(
    "container", "run", "--rm", "--pull", "never", "--network", "none",
    "--mount", f"type=volume,source={restored},target=/data,readonly,volume-nocopy",
    "--entrypoint", "/bin/busybox", image, "cat", "/data/fixture.txt",
).strip()
assert content == "localzet-rootless-volume-fixture", content
try:
    engine.restore_volume(restored, image, archive)
except EngineError:
    pass
else:
    raise AssertionError("Existing rootless volume was overwritten")
engine.remove_volume(restored)
engine.remove_volume(volume)
network = next(row for row in engine.resources("networks") if row["Name"] == volume)
engine.remove_resource("networks", network["ID"])
assert not any(row["Name"] in (volume, restored) for row in engine.resources("volumes"))
Path(sys.argv[2], "volume-backup.json").write_text(json.dumps({
    "archive_sha256": hashlib.sha256(archive.read_bytes()).hexdigest(),
    "archive_bytes": archive.stat().st_size,
    "mode": oct(archive.stat().st_mode & 0o777),
    "restored_content": content,
    "overwrite_refused": True,
}, indent=2))
print("PASS: actual rootless volume TAR backup/restore, content hash and no-overwrite")
PY

# Keep the stopped fixture for the real GTK lifecycle test. Preserve the
# user bus and runtime directory used by the rootless daemon.
ADW_DEBUG_COLOR_SCHEME=prefer-dark GDK_BACKEND=x11 GSK_RENDERER=cairo GTK_A11Y=none \
    xvfb-run -a -s '-screen 0 1440x900x24' \
    /usr/bin/python3 scripts/ci/containers-rootless-gtk.py "$out"
/usr/bin/docker --host "unix://$socket" container rm localzet-rootless-ci

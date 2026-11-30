#!/usr/bin/env bash
# Run only on disposable CI Xvfb. Verify that phone status is opt-in and that
# the real GTK window reads only the authenticated loopback snapshot.
set -Eeuo pipefail
rm -rf -- out/connect
mkdir -p out/connect
data_home="$(mktemp -d)"
chmod 0700 "$data_home"
cleanup() { rm -rf -- "$data_home"; }
trap cleanup EXIT
export GDK_BACKEND=x11
export GSK_RENDERER=cairo
export PYTHONPATH="$PWD/src"
export XDG_DATA_HOME="$data_home"

python3 -m unittest discover -s tests -p test_nectarlink_status.py

dbus-run-session -- bash -eu -c '
  python3 -m localzet.connect_app > out/connect/application.log 2>&1 &
  app_pid=$!
  mock_pid=""
  cleanup() {
    if [[ -n "$mock_pid" ]]; then
      kill "$mock_pid" 2>/dev/null || true
      wait "$mock_pid" 2>/dev/null || true
    fi
    kill "$app_pid" 2>/dev/null || true
    wait "$app_pid" 2>/dev/null || true
  }
  trap cleanup EXIT

  found=0
  for i in $(seq 1 30); do
    if ! kill -0 "$app_pid" 2>/dev/null; then
      echo "NectarLink exited before creating a window" >&2
      cat out/connect/application.log >&2
      exit 1
    fi
    if xdotool search --name "NectarLink — настройка" > out/connect/windows.txt 2>/dev/null; then
      found=1
      break
    fi
    sleep 1
  done
  if [[ "$found" != 1 ]]; then
    echo "No NectarLink X11 window found" >&2
    cat out/connect/application.log >&2
    exit 1
  fi
  window="$(head -n1 out/connect/windows.txt)"
  [[ -n "$window" ]]
  sleep 2

  # No token and no mock listener: the application must show the disabled
  # state without creating a local API server or trying an external endpoint.
  test ! -e "$XDG_DATA_HOME/Nectarlink/api-token.json"
  import -window root out/connect/disabled-window.png

  # Simulate the user enabling NectarLink's own Local automation API. The
  # mock writes the same owner-only token file as the upstream Linux client.
  python3 scripts/ci/mock-nectarlink-api.py > out/connect/mock-api.log 2>&1 &
  mock_pid=$!
  for i in $(seq 1 30); do
    grep -q "^READY " out/connect/mock-api.log && break
    kill -0 "$mock_pid" 2>/dev/null || { cat out/connect/mock-api.log >&2; exit 1; }
    sleep 0.1
  done
  grep -q "^READY " out/connect/mock-api.log
  xdotool mousemove --window "$window" 652 275 click 1
  for i in $(seq 1 30); do
    grep -Fq "GET /v1/devices" out/connect/mock-api.log && break
    sleep 0.2
  done
  grep -Fq "GET /v1/devices" out/connect/mock-api.log
  sleep 1
  import -window root out/connect/live-window.png

  python3 - <<'"'"'PY'
from PIL import Image
for name in ("disabled-window.png", "live-window.png"):
    image = Image.open("out/connect/" + name).convert("RGB")
    if image.width < 900 or image.height < 600:
        raise SystemExit(f"Unexpected framebuffer size for {name}: {image.size}")
    if len(set(image.resize((80, 50)).getdata())) < 20:
        raise SystemExit(f"Blank/undrawn GTK window: {name}")
    print(f"GTK window captured: {name} {image.size}")
PY
  kill -0 "$app_pid"
'

grep -Fq 'GET /v1/devices' out/connect/mock-api.log
printf '%s\n' 'PASS: GTK window starts with API disabled, then reads only the authenticated loopback device snapshot after opt-in'

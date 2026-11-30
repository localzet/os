#!/usr/bin/env bash
# Run only on disposable CI Xvfb. Verify the real GTK window and read-only
# NectarLink device status using a private mock API bound to loopback.
set -Eeuo pipefail
mkdir -p out/connect
export GDK_BACKEND=x11
export GSK_RENDERER=cairo
export PYTHONPATH="$PWD/src"
export XDG_DATA_HOME="$PWD/out/connect/xdg-data"
python3 -m unittest discover -s tests -p test_nectarlink_status.py
python3 scripts/ci/mock-nectarlink-api.py > out/connect/mock-api.log 2>&1 &
mock_pid=$!
cleanup() {
    kill "$mock_pid" 2>/dev/null || true
    wait "$mock_pid" 2>/dev/null || true
}
trap cleanup EXIT
for i in $(seq 1 30); do
    grep -q '^READY ' out/connect/mock-api.log && break
    kill -0 "$mock_pid" 2>/dev/null || { cat out/connect/mock-api.log >&2; exit 1; }
    sleep 0.1
done
grep -q '^READY ' out/connect/mock-api.log

dbus-run-session -- bash -eu -c '
  python3 -m localzet.connect_app > out/connect/application.log 2>&1 &
  app_pid=$!
  trap "kill \"$app_pid\" 2>/dev/null || true" EXIT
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
  if [ "$found" != 1 ]; then
    echo "No NectarLink X11 window found" >&2
    cat out/connect/application.log >&2
    exit 1
  fi
  sleep 3
  import -window root out/connect/live-window.png
  python3 - <<'"'"'PY'"'"'
from PIL import Image
im = Image.open("out/connect/live-window.png").convert("RGB")
if im.width < 900 or im.height < 600:
    raise SystemExit("Unexpected framebuffer size")
if len(set(im.resize((80, 50)).getdata())) < 20:
    raise SystemExit("Blank/undrawn GTK window")
print("GTK window captured", im.size)
PY
'
grep -Fq 'GET /v1/devices' out/connect/mock-api.log
printf '%s\n' 'PASS: GTK window requested the authenticated loopback device snapshot'

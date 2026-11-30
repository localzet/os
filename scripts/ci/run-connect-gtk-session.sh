#!/usr/bin/env bash
# Runs inside a disposable D-Bus/Xvfb session. No real phone or credentials.
set -Eeuo pipefail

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

# The API is disabled until the user enables it in NectarLink.
test ! -e "$XDG_DATA_HOME/Nectarlink/api-token.json"
import -window root out/connect/disabled-window.png

# Simulate explicit opt-in using the upstream-compatible owner-only token file.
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
python3 scripts/ci/check-connect-screens.py
kill -0 "$app_pid"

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
dbus-run-session -- bash scripts/ci/run-connect-gtk-session.sh
grep -Fq "GET /v1/devices" out/connect/mock-api.log
printf '%s\n' 'PASS: GTK window starts with API disabled, then reads only the authenticated loopback device snapshot after opt-in'

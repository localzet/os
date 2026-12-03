#!/usr/bin/env bash
# Run only on disposable CI Xvfb. Verify the real GTK window opens.
set -Eeuo pipefail
mkdir -p out/settings
SMOKE_ROOT="$(mktemp -d /tmp/localzet-settings-smoke.XXXXXX)"
export HOME="$SMOKE_ROOT/home"
export XDG_CONFIG_HOME="$SMOKE_ROOT/config"
export XDG_DATA_HOME="$SMOKE_ROOT/data"
export XDG_CACHE_HOME="$SMOKE_ROOT/cache"
export XDG_STATE_HOME="$SMOKE_ROOT/state"
export XDG_RUNTIME_DIR="$SMOKE_ROOT/runtime"
export DCONF_PROFILE="$SMOKE_ROOT/dconf-profile"
export GIO_USE_VFS=local
mkdir -p "$HOME" "$XDG_CONFIG_HOME/dconf" "$XDG_DATA_HOME" "$XDG_CACHE_HOME" \
    "$XDG_STATE_HOME" "$XDG_RUNTIME_DIR"
chmod 700 "$SMOKE_ROOT" "$XDG_RUNTIME_DIR"
printf 'user-db:user\n' > "$DCONF_PROFILE"
trap 'rm -rf -- "$SMOKE_ROOT"' EXIT
export GDK_BACKEND=x11
export GSK_RENDERER=cairo
export PYTHONPATH="$PWD/src"
dbus-run-session -- bash -eu -c '
  python3 -m localzet.settings.app > out/settings/application.log 2>&1 &
  app_pid=$!
  cleanup_app() {
    kill "$app_pid" 2>/dev/null || true
    wait "$app_pid" 2>/dev/null || true
  }
  trap cleanup_app EXIT
  found=0
  for i in $(seq 1 30); do
    if ! kill -0 "$app_pid" 2>/dev/null; then
      echo "Localzet Settings exited before creating a window" >&2
      cat out/settings/application.log >&2
      exit 1
    fi
    if xdotool search --name "Localzet Settings" > out/settings/windows.txt 2>/dev/null; then
      found=1
      break
    fi
    sleep 1
  done
  if [ "$found" != 1 ]; then
    echo "No Localzet Settings X11 window found" >&2
    cat out/settings/application.log >&2
    exit 1
  fi
  sleep 3
  import -window root out/settings/live-window.png
  python3 - <<'"'"'PY'"'"'
from pathlib import Path
from PIL import Image
im = Image.open("out/settings/live-window.png").convert("RGB")
if im.width < 900 or im.height < 600:
    raise SystemExit("Unexpected framebuffer size")
if len(set(im.resize((80, 50)).getdata())) < 20:
    raise SystemExit("Blank/undrawn GTK window")
print("GTK window captured", im.size)
PY
'

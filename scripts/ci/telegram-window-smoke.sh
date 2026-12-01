#!/usr/bin/env bash
# Launch only the checksum-verified upstream client in a disposable Xvfb
# session. No account is logged in and the upstream updater is disabled.
set -Eeuo pipefail
[[ $# == 2 ]]
binary="$(realpath -e -- "$1")"
out="$(realpath -m -- "$2")"
[[ -x "$binary" ]]
mkdir -p "$out"
home="$(mktemp -d)"
export HOME="$home"
export XDG_CONFIG_HOME="$HOME/.config"
export XDG_DATA_HOME="$HOME/.local/share"
export XDG_CACHE_HOME="$HOME/.cache"
export QT_QPA_PLATFORM=xcb
export QT_ENABLE_HIGHDPI_SCALING=1
mkdir -p "$XDG_CONFIG_HOME" "$XDG_DATA_HOME" "$XDG_CACHE_HOME"
log="$out/telegram.log"
"$binary" -noupdate >"$log" 2>&1 &
pid=$!
cleanup() {
  # Only terminate the window owner while it still executes this exact binary.
  if [[ -n "${window_pid:-}" && "$window_pid" =~ ^[1-9][0-9]*$ ]]; then
    owner_exe="$(readlink -f "/proc/$window_pid/exe" 2>/dev/null || true)"
    if [[ "$owner_exe" == "$binary" ]]; then kill "$window_pid" 2>/dev/null || true; fi
  fi
  kill "$pid" 2>/dev/null || true
  wait "$pid" 2>/dev/null || true
  rm -rf -- "$home"
}
trap cleanup EXIT
window=""
window_pid=""
for _ in $(seq 1 60); do
  if ! kill -0 "$pid" 2>/dev/null; then
    cat "$log" >&2
    echo "Telegram Desktop exited before showing its first-run window" >&2
    exit 1
  fi
  window="$(xdotool search --onlyvisible --name 'Telegram' 2>/dev/null | head -n1 || true)"
  if [[ -n "$window" ]]; then
    window_pid="$(xdotool getwindowpid "$window" 2>/dev/null || true)"
    if [[ "$window_pid" =~ ^[1-9][0-9]*$ ]] && kill -0 "$window_pid" 2>/dev/null; then break; fi
    window=""
  fi
  sleep 1
done
[[ -n "$window" ]] || {
  cat "$log" >&2
  echo "Telegram Desktop window did not appear" >&2
  exit 1
}
sleep 3
# Xvfb has no window manager; the window is already mapped and visible.
import -window "$window" "$out/telegram-first-run.png"
read -r width height colors < <(identify -format '%w %h %k' "$out/telegram-first-run.png")
(( width >= 640 && height >= 420 && colors >= 64 )) || {
  echo "Telegram first-run screenshot is blank or unexpectedly small" >&2
  exit 1
}
# The X window is the durable evidence: Qt may replace or re-parent its
# process after mapping it, so a stale _NET_WM_PID is not a valid liveness test.
visible_windows="$(xdotool search --onlyvisible --name 'Telegram' 2>/dev/null || true)"
grep -Fxq -- "$window" <<< "$visible_windows" || {
  echo "Telegram first-run window disappeared after capture" >&2
  exit 1
}
title="$(xdotool getwindowname "$window" 2>/dev/null || true)"
[[ "$title" == *Telegram* ]] || {
  echo "Telegram first-run window title changed unexpectedly: $title" >&2
  exit 1
}
printf 'PASS: Telegram Desktop first-run window %sx%s (%s colors, window %s, owner PID %s)\n' \
  "$width" "$height" "$colors" "$window" "$window_pid" | tee "$out/result.txt"

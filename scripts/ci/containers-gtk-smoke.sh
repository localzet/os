#!/usr/bin/env bash
set -Eeuo pipefail
export PYTHONPATH="$PWD/src" GDK_BACKEND=x11 GSK_RENDERER=cairo GTK_A11Y=none
export OUT="$PWD/out/containers-gtk"
mkdir -p "$OUT"
# Do not install/start an engine to make this test pass.
xvfb-run -a -s '-screen 0 1440x900x24' dbus-run-session -- bash -s <<'GTK_TEST'
set -Eeuo pipefail
gsettings set org.gnome.desktop.interface color-scheme prefer-dark
python3 -m localzet.containers_app > "$OUT/app.log" 2>&1 &
pid=$!
trap 'kill "$pid" 2>/dev/null || true' EXIT
window=""
for attempt in $(seq 1 30); do
    kill -0 "$pid" || { cat "$OUT/app.log"; exit 1; }
    window="$(xdotool search --onlyvisible --name 'Localzet Containers' | head -n1 || true)"
    [[ -n "$window" ]] && break
    sleep 1
done
test -n "$window"
sleep 3
import -window "$window" "$OUT/window.png"
python3 - "$OUT/window.png" <<'PY'
import sys
from PIL import Image

image = Image.open(sys.argv[1]).convert("RGB")
def near(actual, expected, tolerance=7):
    return max(abs(a - b) for a, b in zip(actual, expected)) <= tolerance

samples = {
    "header": (image.getpixel((200, 20)), (26, 16, 40)),
    "sidebar": (image.getpixel((100, 300)), (40, 24, 63)),
    "workspace": (image.getpixel((400, 300)), (16, 9, 30)),
    "primary": (image.getpixel((30, 572)), (255, 126, 0)),
}
for name, (actual, expected) in samples.items():
    if not near(actual, expected, 10 if name == "primary" else 7):
        raise SystemExit(f"{name} palette mismatch: {actual!r}, expected {expected!r}")
print("PASS: installed Aurora GTK palette and orange primary action", samples)
PY
# Exercise actual persistent navigation, even with no Docker daemon.
for page in 2 3 4 5 1; do
    xdotool windowfocus "$window" key "ctrl+$page"
    sleep 2
    case "$page" in
        1) title="Контейнеры";;
        2) title="Compose";;
        3) title="Образы";;
        4) title="Тома";;
        5) title="Сети";;
    esac
    xdotool getwindowname "$window" | grep -F "$title"
    import -window "$window" "$OUT/page-$page.png"
    kill -0 "$pid"
done
gsettings set org.gnome.desktop.interface color-scheme prefer-light
sleep 2
import -window "$window" "$OUT/window-light.png"
python3 - "$OUT/window-light.png" <<'PY'
import sys
from PIL import Image
pixel = Image.open(sys.argv[1]).convert("RGB").getpixel((100, 300))
assert min(pixel) >= 220, f"Light preference did not restore native surface: {pixel!r}"
print("PASS: native light appearance fallback", pixel)
PY
original_theme="$(gsettings get org.gnome.desktop.interface gtk-theme)"
gsettings set org.gnome.desktop.a11y.interface high-contrast true
gsettings set org.gnome.desktop.interface gtk-theme HighContrast
sleep 2
import -window "$window" "$OUT/window-high-contrast.png"
python3 - "$OUT/window-high-contrast.png" <<'PY'
import sys
from PIL import Image
image = Image.open(sys.argv[1]).convert("RGB")
sidebar = image.getpixel((100, 300))
workspace = image.getpixel((400, 300))
assert sidebar != (40, 24, 63) and workspace != (16, 9, 30), (
    "Aurora dark provider must be removed for system high contrast",
    sidebar, workspace,
)
print("PASS: high-contrast appearance fallback", sidebar, workspace)
PY
gsettings set org.gnome.desktop.a11y.interface high-contrast false
gsettings set org.gnome.desktop.interface gtk-theme "$original_theme"
kill -0 "$pid"
! grep -q 'Traceback (most recent call last)' "$OUT/app.log"
GTK_TEST

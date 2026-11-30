#!/usr/bin/env bash
# Install is tested separately; this script runs the signed Flathub app offline.
# No permission overrides, sandbox-disabling flags, host network or root GUI.
set -Eeuo pipefail
[[ $EUID != 0 && ${LOCALZET_DISPOSABLE_VM:-} == 1 ]]
: "${FLATPAK_USER_DIR:?a dedicated user Flatpak installation is required}"
app_id="org.onlyoffice.desktopeditors"
repo="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
out="$repo/out/office-flathub"
work="$(mktemp -d)"
pid=""
wm=""
cleanup() {
    flatpak kill --user "$app_id" >/dev/null 2>&1 || true
    if [[ -n "$pid" ]]; then kill -TERM -- "-$pid" 2>/dev/null || true; wait "$pid" 2>/dev/null || true; fi
    if [[ -n "$wm" ]]; then kill "$wm" 2>/dev/null || true; wait "$wm" 2>/dev/null || true; fi
    rm -rf -- "$work"
}
trap cleanup EXIT
mkdir -p "$out" "$work/home" "$work/config" "$work/data" "$work/cache" "$work/documents"
export HOME="$work/home"
export XDG_CONFIG_HOME="$work/config"
export XDG_DATA_HOME="$work/data"
export XDG_CACHE_HOME="$work/cache"
export QT_QPA_PLATFORM=xcb GDK_BACKEND=x11 LANG=C.UTF-8 LC_ALL=C.UTF-8
export FLATPAK_USER_DIR
flatpak list --user --app --columns=application > "$out/installed-apps.txt"
grep -Fx "$app_id" "$out/installed-apps.txt"
flatpak info --user --show-commit "$app_id" > "$out/installed-commit.txt"
flatpak info --user --show-permissions "$app_id" > "$out/permissions.txt"
flatpak remotes --user --show-details > "$out/remotes.txt"
app_location="$(flatpak info --user --show-location "$app_id")"
desktop_dir="$app_location/files/share/applications"
[[ -d "$desktop_dir" ]] || { echo "FAIL: ONLYOFFICE exported desktop entries are missing" >&2; exit 1; }
desktop_files="$(find "$desktop_dir" -maxdepth 1 -type f -name '*.desktop' -print)"
[[ -n "$desktop_files" ]] || { echo "FAIL: ONLYOFFICE desktop entry is missing" >&2; exit 1; }
mime_text="$(while IFS= read -r entry; do grep -h '^MimeType=' "$entry" || true; done <<< "$desktop_files")"
for mime in \
    application/vnd.openxmlformats-officedocument.wordprocessingml.document \
    application/vnd.openxmlformats-officedocument.spreadsheetml.sheet \
    application/vnd.openxmlformats-officedocument.presentationml.presentation; do
    grep -Fq "$mime" <<< "$mime_text" || { echo "FAIL: ONLYOFFICE desktop entry does not declare $mime" >&2; exit 1; }
done
printf '%s\n' "$desktop_files" > "$out/desktop-entry-paths.txt"
printf '%s\n' "$mime_text" > "$out/desktop-entry-mime-types.txt"
echo "PASS: ONLYOFFICE exports DOCX/XLSX/PPTX file handlers"
python3 - "$out/permissions.txt" <<'PY'
from pathlib import Path
import sys

lines = Path(sys.argv[1]).read_text(encoding="utf-8").splitlines()
values = {}
for line in lines:
    if "=" in line and not line.startswith("["):
        key, value = line.split("=", 1)
        values[key.strip()] = {part for part in value.split(";") if part}
if "network" not in values.get("shared", set()):
    raise SystemExit("FAIL: upstream network permission is not disclosed in installed metadata")
if "host" not in values.get("filesystems", set()):
    raise SystemExit("FAIL: upstream host-filesystem permission is not disclosed in installed metadata")
print("PASS: actual Flatpak permissions record network and host-filesystem access")
PY
openbox > "$out/openbox.log" 2>&1 &
wm=$!
sleep 2
python3 "$repo/scripts/ci/office-flatpak-docx-fixture.py" "$work/documents/Localzet-offline-review.docx"
python3 "$repo/scripts/ci/office-formats-fixture.py" "$work/documents"

normalize() {
    python3 - "$1" "$2" <<'PY'
from pathlib import Path
import re
import sys
text = Path(sys.argv[1]).read_text(encoding="utf-8", errors="replace")
normalize = lambda value: re.sub(r"[^A-Z0-9]", "", value.upper())
if normalize(sys.argv[2]) not in normalize(text):
    raise SystemExit(f"FAIL: rendered text not found: {sys.argv[2]}")
print(f"PASS: OCR found {sys.argv[2]}")
PY
}

ocr_has_marker() {
    python3 "$repo/scripts/ci/office_ocr.py" "$1" "$2"
}

wait_for_rendered_document() {
    local window="$1" marker="$2" stem="$3"
    local pending_png="$out/.${stem}.pending.png"
    local pending_ocr="$out/.${stem}.pending-ocr.txt"

    # A mapped ONLYOFFICE window can still contain only its loading skeleton.
    # Do not accept the window title or a nonblank screenshot as a render.
    # Poll the actual drawable until the document marker is visible or the
    # bounded two-minute deadline expires; preserve the final evidence either way.
    for attempt in $(seq 1 120); do
        if ! kill -0 "$pid" 2>/dev/null; then
            cat "$out/$stem.log"
            echo "FAIL: ONLYOFFICE exited before rendering $stem" >&2
            return 1
        fi
        if (( attempt == 1 || attempt % 3 == 0 )); then
            if import -window "$window" "$pending_png" 2>/dev/null && [[ -s "$pending_png" ]]; then
                tesseract "$pending_png" stdout -l eng+rus --psm 6 2>/dev/null > "$pending_ocr"
                if ocr_has_marker "$pending_ocr" "$marker"; then
                    mv "$pending_png" "$out/$stem.png"
                    mv "$pending_ocr" "$out/$stem-ocr.txt"
                    echo "PASS: actual ONLYOFFICE document content rendered: $marker"
                    return 0
                fi
            fi
        fi
        sleep 1
    done

    [[ ! -s "$pending_png" ]] || mv "$pending_png" "$out/$stem.png"
    [[ ! -s "$pending_ocr" ]] || mv "$pending_ocr" "$out/$stem-ocr.txt"
    xwininfo -root -tree > "$out/$stem-window-tree.txt" 2>&1 || true
    cat "$out/$stem.log"
    echo "FAIL: rendered text not found after 120 seconds: $marker" >&2
    return 1
}

wait_for_archive_marker() {
    local file="$1" format="$2" marker="$3"
    for attempt in $(seq 1 45); do
        if python3 "$repo/scripts/ci/office-roundtrip-check.py" "$file" "$format" "$marker" >/dev/null 2>&1; then
            python3 "$repo/scripts/ci/office-roundtrip-check.py" "$file" "$format" "$marker"
            return 0
        fi
        sleep 1
    done
    python3 "$repo/scripts/ci/office-roundtrip-check.py" "$file" "$format" "$marker" || true
    echo "FAIL: $format edit was not saved to the original archive" >&2
    return 1
}

wait_for_app_exit() {
    local context="${1:-the next document}"
    local running window
    for attempt in $(seq 1 60); do
        running="$(flatpak ps --user --columns=application 2>/dev/null || true)"
        window="$(xdotool search --onlyvisible --name 'Localzet-offline-review' 2>/dev/null | head -n1 || true)"
        if ! grep -Fxq "$app_id" <<< "$running" && [[ -z "$window" ]]; then
            return 0
        fi
        if (( attempt % 10 == 0 )); then
            echo "Waiting for ONLYOFFICE to exit before $context ($attempt/60)" >&2
        fi
        sleep 1
    done
    echo "FAIL: ONLYOFFICE remained alive before $context" >&2
    flatpak ps --user --columns=application >&2 || true
    xwininfo -root -tree >&2 || true
    return 1
}

open_document() {
    local file="$1" marker="$2" stem window=""
    stem="$(basename "$file")"
    flatpak kill --user "$app_id" >/dev/null 2>&1 || true
    wait_for_app_exit "opening $stem"
    setsid flatpak run --user "$app_id" "$file" > "$out/$stem.log" 2>&1 &
    pid=$!
    for attempt in $(seq 1 120); do
        window="$(xdotool search --onlyvisible --name "$stem" 2>/dev/null | tail -n1 || true)"
        [[ -n "$window" ]] && break
        if ! kill -0 "$pid" 2>/dev/null; then
            cat "$out/$stem.log"
            return 1
        fi
        sleep 1
    done
    if [[ -z "$window" ]]; then
        xwininfo -root -tree > "$out/$stem-window-tree.txt" || true
        import -window root "$out/$stem-root.png" || true
        cat "$out/$stem.log"
        return 1
    fi
    xdotool windowactivate --sync "$window"
    xdotool windowsize "$window" 1100 760
    xdotool windowmove "$window" 80 60
    xdotool getwindowname "$window" > "$out/$stem-window-title.txt"
    wait_for_rendered_document "$window" "$marker" "$stem"
    python3 - "$repo" "$out/$stem.png" <<'PY' | tee "$out/visual-$stem.txt"
import importlib.util
from pathlib import Path
import sys
spec = importlib.util.spec_from_file_location("evidence", Path(sys.argv[1]) / "scripts/visual-evidence.py")
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)
metrics = module.visual_metrics(Path(sys.argv[2]))
print(metrics)
raise SystemExit(0 if module.meaningful(metrics) else 1)
PY
    printf '%s\n' "$window" > "$out/$stem-window-id.txt"
}

close_document() {
    local window="$1"
    xdotool windowactivate --sync "$window" 2>/dev/null || true
    xdotool key --clearmodifiers ctrl+q 2>/dev/null || true
    sleep 3
    flatpak kill --user "$app_id" >/dev/null 2>&1 || true
    if [[ -n "$pid" ]]; then
        kill -TERM -- "-$pid" 2>/dev/null || true
        wait "$pid" 2>/dev/null || true
    fi
    pid=""
    wait_for_app_exit "the next document"
}

for item in \
    "Localzet-offline-review.docx|LOCALZET DOCX RENDER" \
    "Localzet-offline-review.xlsx|LOCALZET XLSX RENDER" \
    "Localzet-offline-review.pptx|LOCALZET PPTX RENDER" \
    "Localzet-offline-review.pdf|LOCALZET PDF RENDER"; do
    file="${item%%|*}"
    marker="${item#*|}"
    open_document "$work/documents/$file" "$marker"
    window="$(cat "$out/$file-window-id.txt")"
    if [[ "$file" == "Localzet-offline-review.docx" ]]; then
        roundtrip="LOCALZET OFFICE ROUNDTRIP"
        xdotool mousemove --window "$window" 520 520 click 1
        xdotool key --clearmodifiers ctrl+End
        xdotool key --clearmodifiers Return
        xdotool type --clearmodifiers --delay 35 "$roundtrip"
        xdotool key --clearmodifiers ctrl+s
        python3 - "$work/documents/$file" "$roundtrip" <<'PY'
from pathlib import Path
from zipfile import BadZipFile, ZipFile
import sys
import time

path = Path(sys.argv[1])
marker = sys.argv[2]
for _ in range(45):
    try:
        with ZipFile(path) as archive:
            document = archive.read("word/document.xml").decode("utf-8")
        if marker in document:
            print("PASS: Flathub ONLYOFFICE saved the edited DOCX payload")
            break
    except (BadZipFile, KeyError, OSError):
        pass
    time.sleep(1)
else:
    raise SystemExit("FAIL: edited DOCX marker was not persisted")
PY
        close_document "$window"
        open_document "$work/documents/$file" "$marker"
        window="$(cat "$out/$file-window-id.txt")"
        # open_document activates and captures the reopened drawable itself.
        # Check the saved edit in that exact post-reopen OCR, without racing a
        # second activation against a window that may already be closing.
        normalize "$out/$file-ocr.txt" "$roundtrip"
        echo "PASS: Flathub ONLYOFFICE DOCX edit/save/reopen round-trip"
    elif [[ "$file" == "Localzet-offline-review.xlsx" ]]; then
        roundtrip="LOCALZET XLSX ROUNDTRIP"
        # The fixture is a 1100x760 window; C5 is an empty, visible cell.
        xdotool mousemove --window "$window" 576 310 click 1
        xdotool type --clearmodifiers --delay 35 "$roundtrip"
        xdotool key --clearmodifiers Return
        xdotool key --clearmodifiers ctrl+s
        wait_for_archive_marker "$work/documents/$file" xlsx "$roundtrip"
        close_document "$window"
        open_document "$work/documents/$file" "$marker"
        window="$(cat "$out/$file-window-id.txt")"
        normalize "$out/$file-ocr.txt" "$roundtrip"
        echo "PASS: Flathub ONLYOFFICE XLSX edit/save/reopen round-trip"
    elif [[ "$file" == "Localzet-offline-review.pptx" ]]; then
        roundtrip="LOCALZET PPTX ROUNDTRIP"
        # Enter the body text box, append a new paragraph, and preserve the
        # original Cyrillic/render marker for the reopen assertion.
        xdotool mousemove --window "$window" 520 350 click --repeat 2 --delay 100 1
        xdotool key --clearmodifiers ctrl+End
        xdotool key --clearmodifiers Return
        xdotool type --clearmodifiers --delay 35 "$roundtrip"
        xdotool key --clearmodifiers ctrl+s
        wait_for_archive_marker "$work/documents/$file" pptx "$roundtrip"
        close_document "$window"
        open_document "$work/documents/$file" "$marker"
        window="$(cat "$out/$file-window-id.txt")"
        normalize "$out/$file-ocr.txt" "$roundtrip"
        echo "PASS: Flathub ONLYOFFICE PPTX edit/save/reopen round-trip"
    elif [[ "$file" == "Localzet-offline-review.pdf" ]]; then
        xdotool key --clearmodifiers ctrl+p
        sleep 3
        import -window root "$out/pdf-print-dialog.png" || exit 1
        tesseract "$out/pdf-print-dialog.png" stdout -l eng+rus --psm 6 2>/dev/null > "$out/pdf-print-dialog-ocr.txt"
        grep -Eiq 'print|печать' "$out/pdf-print-dialog-ocr.txt" || {
            xwininfo -root -tree > "$out/pdf-print-window-tree.txt" 2>&1 || true
            echo "FAIL: ONLYOFFICE PDF print interface did not appear" >&2
            cat "$out/pdf-print-dialog-ocr.txt" >&2
            exit 1
        }
        grep -Eiq 'cancel|отмена|save as pdf|save to pdf' "$out/pdf-print-dialog-ocr.txt" || {
            echo "FAIL: PDF print dialog has no visible cancel or PDF destination control" >&2
            cat "$out/pdf-print-dialog-ocr.txt" >&2
            exit 1
        }
        echo "PASS: PDF print dialog opened and exposed a safe cancel/PDF destination"
        xdotool key --clearmodifiers Escape
        sleep 1
    fi
    close_document "$window"
done

echo "PASS: signed Flathub ONLYOFFICE opened DOCX/XLSX/PPTX/PDF offline; DOCX round-trip verified"

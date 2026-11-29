#!/usr/bin/env python3
"""Exercise actual GTK confirmation dialogs against the rootless fixture."""
import subprocess
import sys
import time
import traceback
from pathlib import Path

import gi
gi.require_version("Gtk", "4.0")
from gi.repository import GLib, Gtk

from localzet.containers import Engine
from localzet.containers_app import create_application

out = Path(sys.argv[1])
engine = Engine()
assert not engine.rootful
assert "name=rootless" in engine._run("info", "--format", "{{json .SecurityOptions}}")
app = create_application()
errors = []
deadline = time.monotonic() + 90
phase = 0
pointer_click_sent = False
cid = next(row.id for row in engine.inventory() if row.name == "localzet-rootless-ci")


def state():
    return next(row.state for row in engine.inventory() if row.id == cid)


def select_fixture():
    app.search.set_text("localzet-rootless-ci")
    app.render()
    index = next(i for i in range(app.store.get_n_items())
                 if app.store.get_item(i).item.id == cid)
    app.selection.set_selected(index)
    assert app.selected().id == cid


def capture(label):
    windows = subprocess.check_output(
        ["xdotool", "search", "--onlyvisible", "--name", "Localzet Containers"],
        text=True).splitlines()
    subprocess.run(["import", "-window", windows[0], str(out / (label + ".png"))],
                   check=True, timeout=10)


def click_first_container_row():
    windows = subprocess.check_output(
        ["xdotool", "search", "--onlyvisible", "--name", "Localzet Containers"],
        text=True).splitlines()
    assert len(windows) == 1, f"Expected one Containers window, got {windows}"
    window = windows[0]
    geometry = subprocess.check_output(
        ["xdotool", "getwindowgeometry", "--shell", window], text=True)
    origin = dict(line.split("=", 1) for line in geometry.splitlines() if "=" in line)
    capture("rootless-before-pointer")

    def rect(widget):
        bounds = widget.compute_bounds(app.window)
        if isinstance(bounds, tuple):
            ok, bounds = bounds
            assert ok, f"Could not map {type(widget).__name__} to the application window"
        x = bounds.get_x() if hasattr(bounds, "get_x") else bounds.origin.x
        y = bounds.get_y() if hasattr(bounds, "get_y") else bounds.origin.y
        width = bounds.get_width() if hasattr(bounds, "get_width") else bounds.size.width
        height = bounds.get_height() if hasattr(bounds, "get_height") else bounds.size.height
        return float(x), float(y), float(width), float(height)

    table_rect = rect(app.table)
    print(f"GTK table pointer test: window={window} origin=({origin['X']},{origin['Y']}) "
          f"table={table_rect} allocated={app.table.get_allocated_width()}x{app.table.get_allocated_height()} "
          f"items={app.store.get_n_items()}", flush=True)

    def walk(widget):
        yield widget
        child = widget.get_first_child()
        while child is not None:
            yield from walk(child)
            child = child.get_next_sibling()

    row_rects = []
    for widget in walk(app.table):
        if widget.get_css_name() == "row" and widget.get_mapped():
            row_rects.append((type(widget).__name__, rect(widget)))
    print(f"GTK mapped row widgets: {row_rects}", flush=True)
    valid = [item for item in row_rects if item[1][2] >= 300 and item[1][3] >= 16]
    if valid:
        _, (x0, y0, width, height) = valid[0]
        x = int(origin["X"]) + round(x0 + width * 0.35)
        y = int(origin["Y"]) + round(y0 + height * 0.5)
    else:
        # Gtk.ColumnView's row widget may not expose an allocation on every
        # GTK build. Pick the first data-row surface from the real widget tree.
        x0, y0, width, height = table_rect
        local_x = max(80, min(width - 80, width * 0.35))
        row_y = None
        for candidate_y in range(max(1, int(height))):
            widget = app.table.pick(local_x, candidate_y, Gtk.PickFlags.DEFAULT)
            current = widget
            while current is not None and current is not app.table:
                if current.get_css_name() == "row":
                    row_y = candidate_y
                    break
                current = current.get_parent()
            if row_y is not None:
                break
        assert row_y is not None, f"No pickable data row in table; table={table_rect}"
        x = int(origin["X"]) + round(x0 + local_x)
        y = int(origin["Y"]) + round(y0 + row_y + 12)
    print(f"GTK row pointer click=({x},{y})", flush=True)
    subprocess.run(["xdotool", "windowfocus", "--sync", window], check=True, timeout=5)
    subprocess.run(["xdotool", "mousemove", "--sync", str(x), str(y),
                    "click", "--clearmodifiers", "1"], check=True, timeout=5)
    pointer = subprocess.check_output(["xdotool", "getmouselocation", "--shell"], text=True)
    (out / "rootless-pointer-location.txt").write_text(pointer)
    capture("rootless-after-pointer")


def click_response(dialog, label):
    # Activate the actual dialog button, not a synthetic response signal.
    def walk(widget):
        yield widget
        child = widget.get_first_child()
        while child is not None:
            yield from walk(child)
            child = child.get_next_sibling()

    buttons = [widget for widget in walk(dialog)
               if isinstance(widget, Gtk.Button)
               and widget.get_label() == label
               and widget.get_mapped() and widget.get_sensitive()]
    if not buttons:
        # Adwaita may still be mapping the new dialog during its transition.
        return False
    assert len(buttons) == 1, f"Expected one visible response button: {label}"
    buttons[0].emit("clicked")
    return True


def advance():
    global phase
    try:
        assert time.monotonic() < deadline, f"Rootless GTK timed out in phase {phase}"
        if app.busy:
            return GLib.SOURCE_CONTINUE
        if phase == 0:
            app.engine_chosen(None, "rootless")
        elif phase == 1:
            global pointer_click_sent
            assert not app.rootful and not app.last_error
            if not pointer_click_sent:
                app.search.set_text("localzet-rootless-ci")
                app.render()
                click_first_container_row()
                pointer_click_sent = True
                return GLib.SOURCE_CONTINUE
            assert app.selected() is not None and app.selected().id == cid, (
                "A real pointer click did not select the rootless container row"
            )
            assert app.detail.get_label().startswith("localzet-rootless-ci"), app.detail.get_label()
            assert state() == "exited" and app.start_button.get_sensitive()
            app.start_button.emit("clicked")
        elif phase == 2:
            dialog = app.window.get_visible_dialog()
            if dialog is None or not click_response(dialog, "Отмена"):
                return GLib.SOURCE_CONTINUE
            assert state() == "exited"
        elif phase == 3:
            assert state() == "exited"
            app.start_button.emit("clicked")
        elif phase == 4:
            dialog = app.window.get_visible_dialog()
            if dialog is None or not click_response(dialog, "Запустить"):
                return GLib.SOURCE_CONTINUE
        elif phase == 5:
            assert not app.last_error and state() == "running"
            select_fixture()
            assert app.stop_button.get_sensitive()
            capture("rootless-running")
            app.metrics_button.emit("clicked")
        elif phase == 6:
            buffer = app.detail_text.get_buffer()
            metrics = buffer.get_text(buffer.get_start_iter(), buffer.get_end_iter(), True)
            assert all(label in metrics for label in ("CPU:", "Память:", "Сеть:", "Диск:", "Процессы:")), metrics
            capture("rootless-metrics")
            app.logs_button.emit("clicked")
        elif phase == 7:
            buffer = app.detail_text.get_buffer()
            logs = buffer.get_text(buffer.get_start_iter(), buffer.get_end_iter(), True)
            assert "localzet-rootless-ready" in logs, logs
            capture("rootless-logs")
            app.stop_button.emit("clicked")
        elif phase == 8:
            dialog = app.window.get_visible_dialog()
            if dialog is None or not click_response(dialog, "Остановить"):
                return GLib.SOURCE_CONTINUE
        elif phase == 9:
            assert not app.last_error and state() == "exited"
            select_fixture()
            capture("rootless-stopped")
            print("PASS: rootless GTK cancel, confirmed start/stop, real metrics and logs", flush=True)
            phase += 1
            app.quit()
            return GLib.SOURCE_REMOVE
        phase += 1
        return GLib.SOURCE_CONTINUE
    except Exception:
        errors.append(traceback.format_exc())
        app.quit()
        return GLib.SOURCE_REMOVE


app.connect("activate", lambda *_: GLib.timeout_add(700, advance))
rc = app.run([sys.argv[0]])
if errors:
    raise SystemExit(errors[0])
if rc or phase != 10:
    raise SystemExit("Incomplete rootless GTK test")

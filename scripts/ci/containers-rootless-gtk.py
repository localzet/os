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
fixture = next(row for row in engine.inventory() if row.name == "localzet-rootless-ci")
cid = fixture.id
fixture_name = fixture.name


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

    def walk(widget):
        yield widget
        child = widget.get_first_child()
        while child is not None:
            yield from walk(child)
            child = child.get_next_sibling()

    # GtkColumnViewRowWidget can report a zero-width allocation under Xvfb
    # even while its actual cell label is visible. Locate the real mapped
    # fixture cell and click it; never synthesize selection through the model.
    context = GLib.MainContext.default()
    deadline = time.monotonic() + 8
    cell_rect = None
    labels = []
    while time.monotonic() < deadline:
        while context.pending():
            context.iteration(False)
        labels = []
        for widget in walk(app.table):
            if not isinstance(widget, Gtk.Label) or not widget.get_mapped():
                continue
            label = widget.get_label()
            bounds = rect(widget)
            labels.append((label, bounds))
            if label == fixture_name and bounds[2] >= 8 and bounds[3] >= 8:
                cell_rect = bounds
                break
        if cell_rect is not None:
            break
        app.table.queue_allocate()
        time.sleep(0.05)
    if cell_rect is None:
        raise AssertionError(
            f"Visible rootless fixture cell was not allocated; "
            f"table={rect(app.table)} labels={labels!r}"
        )
    x0, y0, width, height = cell_rect
    x = int(origin["X"]) + round(x0 + width / 2)
    y = int(origin["Y"]) + round(y0 + height / 2)
    print(f"GTK fixture-cell pointer click=({x},{y}) rect={cell_rect}", flush=True)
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
                # This disposable rootless daemon contains only the fixture.
                # Keep the filter empty: Gtk.SearchEntry's debounced search-changed
                # signal can re-render after the pointer click and clear selection.
                assert app.search.get_text() == ""
                assert app.store.get_n_items() == 1, app.store.get_n_items()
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

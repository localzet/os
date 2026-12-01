#!/usr/bin/env python3
"""Exercise actual GTK confirmation dialogs against the rootless fixture."""
import json
import os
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

# Preserve the production UI's sanitized error text while retaining the
# underlying Docker Compose stderr in this disposable CI-only acceptance run.
_subprocess_run = subprocess.run
def _trace_compose_failure(args, *positional, **kwargs):
    result = _subprocess_run(args, *positional, **kwargs)
    argv = list(args) if isinstance(args, (list, tuple)) else []
    if result.returncode and "compose" in argv:
        print("DOCKER COMPOSE STDOUT:", (result.stdout or "")[-4000:], flush=True)
        print("DOCKER COMPOSE STDERR:", (result.stderr or "")[-4000:], flush=True)
    return result
subprocess.run = _trace_compose_failure

out = Path(sys.argv[1])
engine = Engine()
assert not engine.rootful
assert "name=rootless" in engine._run("info", "--format", "{{json .SecurityOptions}}")
app = create_application()
errors = []
deadline = time.monotonic() + 180
phase = 0
pointer_click_sent = False
fixture_name = os.environ.get("LOCALZET_ROOTLESS_CI_CONTAINER", "localzet-rootless-ci")
image_tag = os.environ.get("LOCALZET_ROOTLESS_CI_IMAGE", "localzet-rootless-ci:fixture")
log_marker = os.environ.get("LOCALZET_ROOTLESS_CI_LOG", "localzet-rootless-ready")
fixture = next(row for row in engine.inventory() if row.name == fixture_name)
cid = fixture.id
image_id = next(row["ID"] for row in engine.resources("images")
                if row["Repository"] + ":" + row["Tag"] == image_tag)
compose_source = json.dumps({"services": {"studio": {"image": image_id}}})
networks_before = {row["ID"] for row in engine.resources("networks")}
volumes_before = {row["Name"] for row in engine.resources("volumes")}


def state():
    return next(row.state for row in engine.inventory() if row.id == cid)


def select_fixture():
    # Keep Gtk.SearchEntry empty throughout the smoke. Its debounced
    # search-changed callback can otherwise rebuild the model after selection
    # and silently discard the row before the next button action.
    assert app.search.get_text() == "", app.search.get_text()
    assert app.store.get_n_items() == 1, app.store.get_n_items()
    app.selection.set_selected(0)
    assert app.selected() is not None and app.selected().id == cid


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


def click_compose_response(label):
    state = getattr(app, "_compose_state", None)
    prompt = state.get("prompt") if state else None
    if prompt is None:
        return False
    return click_response(prompt, label)


def walk_widgets(widget):
    yield widget
    child = widget.get_first_child()
    while child is not None:
        yield from walk_widgets(child)
        child = child.get_next_sibling()


def widget_roots():
    roots = [app.window] if app.window is not None else []
    index = 0
    while index < len(roots):
        getter = getattr(roots[index], "get_visible_dialog", None)
        if callable(getter):
            try:
                child = getter()
            except Exception:
                child = None
            if child is not None and all(child is not root for root in roots):
                roots.append(child)
        index += 1
    return roots


def all_widgets():
    seen = set()
    for root in widget_roots():
        for widget in walk_widgets(root):
            identity = id(widget)
            if identity not in seen:
                seen.add(identity)
                yield widget


def find_button_in(root, label):
    matches = [widget for widget in walk_widgets(root)
               if isinstance(widget, Gtk.Button) and widget.get_label() == label
               and widget.get_mapped()]
    if len(matches) > 1:
        raise AssertionError(f"Expected one mapped button {label!r}, found {len(matches)}")
    return matches[0] if matches else None


def find_button(label):
    matches = [widget for widget in all_widgets()
               if isinstance(widget, Gtk.Button) and widget.get_label() == label
               and widget.get_mapped()]
    if len(matches) > 1:
        raise AssertionError(f"Expected one mapped button {label!r}, found {len(matches)}")
    return matches[0] if matches else None


def click_button(label):
    button = find_button(label)
    if button is None or not button.get_sensitive():
        return False
    button.emit("clicked")
    return True


def find_editor():
    matches = [widget for widget in all_widgets()
               if isinstance(widget, Gtk.TextView) and widget.get_editable()
               and widget.get_mapped()]
    if len(matches) > 1:
        raise AssertionError(f"Expected one Compose editor, found {len(matches)}")
    return matches[0] if matches else None


def find_label(prefix):
    return next((widget for widget in all_widgets()
                 if isinstance(widget, Gtk.Label) and widget.get_mapped()
                 and widget.get_label().startswith(prefix)), None)


def compose_rows():
    return engine.studio_status(compose_source)


last_wait_report = 0.0


def advance():
    global phase, last_wait_report
    try:
        if time.monotonic() >= deadline:
            try:
                capture("rootless-timeout")
            except Exception:
                pass
            visible = app.pages.get_visible_child_name() if app.pages else None
            raise AssertionError(
                f"Rootless GTK timed out in phase {phase}; busy={app.busy}; "
                f"active_page={app.active_page}; visible_page={visible}; "
                f"status={app.status.get_label()!r}"
            )
        if app.busy:
            if phase >= 10 and time.monotonic() - last_wait_report >= 10:
                last_wait_report = time.monotonic()
                print(f"WAIT rootless GTK phase={phase} busy=True page={app.active_page} "
                      f"visible={app.pages.get_visible_child_name()} "
                      f"status={app.status.get_label()!r}", flush=True)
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
            assert app.metrics_button.get_sensitive()
            capture("rootless-running")
            app.metrics_button.emit("clicked")
            assert app.busy and app.detail_id == cid, "Metrics action did not start for the selected container"
        elif phase == 6:
            assert app.detail_id == cid, "Metrics response lost its selected-container identity"
            buffer = app.detail_text.get_buffer()
            metrics = buffer.get_text(buffer.get_start_iter(), buffer.get_end_iter(), True)
            assert all(label in metrics for label in ("CPU:", "Память:", "Сеть:", "Диск:", "Процессы:")), metrics
            capture("rootless-metrics")
            assert app.logs_button.get_sensitive()
            app.logs_button.emit("clicked")
            assert app.busy and app.detail_id == cid, "Logs action did not start for the selected container"
        elif phase == 7:
            assert app.detail_id == cid, "Logs response lost its selected-container identity"
            buffer = app.detail_text.get_buffer()
            logs = buffer.get_text(buffer.get_start_iter(), buffer.get_end_iter(), True)
            assert log_marker in logs, logs
            capture("rootless-logs")
            app.stop_button.emit("clicked")
        elif phase == 8:
            dialog = app.window.get_visible_dialog()
            if dialog is None or not click_response(dialog, "Остановить"):
                return GLib.SOURCE_CONTINUE
        elif phase == 9:
            assert not app.last_error and state() == "exited"
            app.clear_detail()
            select_fixture()
            buffer = app.detail_text.get_buffer()
            overview = buffer.get_text(buffer.get_start_iter(), buffer.get_end_iter(), True)
            assert "Снимок не запрошен." in overview and "Метрики" in overview and "Логи" in overview, overview
            capture("rootless-container-overview")
            capture("rootless-stopped")
            print("PASS: selected container explains on-demand metrics/logs without background polling", flush=True)
            print("PASS: rootless GTK cancel, confirmed start/stop, real metrics and logs", flush=True)
            app.navigate("compose")
        elif phase == 10:
            # The Compose entrypoint belongs to the resource page. Traverse
            # that concrete GTK subtree instead of relying on Gtk.Window's
            # internal child traversal, which differs across GTK backends.
            button = find_button_in(app.resource_page, "Открыть Compose Studio")
            if button is None:
                if time.monotonic() - last_wait_report >= 10:
                    last_wait_report = time.monotonic()
                    labels = [widget.get_label() for widget in walk_widgets(app.resource_page)
                              if isinstance(widget, Gtk.Label) and widget.get_mapped()]
                    print(f"WAIT Compose Studio button not mapped; page={app.pages.get_visible_child_name()} "
                          f"labels={labels!r}", flush=True)
                    try:
                        capture("rootless-compose-navigation")
                    except Exception:
                        pass
                return GLib.SOURCE_CONTINUE
            button.emit("clicked")
        elif phase == 11:
            editor = find_editor()
            validate = find_button("Проверить")
            if editor is None or validate is None:
                return GLib.SOURCE_CONTINUE
            editor.get_buffer().set_text(compose_source)
            capture("rootless-compose-studio")
            validate.emit("clicked")
        elif phase == 12:
            if find_label("Конфигурация принята Docker Compose.") is None:
                return GLib.SOURCE_CONTINUE
            save = find_button("Сохранить")
            assert save is not None and save.get_sensitive()
            save.emit("clicked")
        elif phase == 13:
            if find_label("Сохранён проект:") is None:
                return GLib.SOURCE_CONTINUE
            opened = find_button("Открыть")
            assert opened is not None and opened.get_sensitive()
            opened.emit("clicked")
        elif phase == 14:
            if find_label("Проект открыт.") is None:
                return GLib.SOURCE_CONTINUE
            deploy = find_button("Развернуть")
            assert deploy is not None and not deploy.get_sensitive(), "Opening a saved project must invalidate prior validation"
            validate = find_button("Проверить")
            assert validate is not None and validate.get_sensitive()
            validate.emit("clicked")
        elif phase == 15:
            if find_label("Конфигурация принята Docker Compose.") is None:
                return GLib.SOURCE_CONTINUE
            deploy = find_button("Развернуть")
            assert deploy is not None and deploy.get_sensitive()
            deploy.emit("clicked")
        elif phase == 16:
            if not click_compose_response("Отмена"):
                if time.monotonic() - last_wait_report >= 10:
                    last_wait_report = time.monotonic()
                    compose_state = getattr(app, "_compose_state", None)
                    prompt = compose_state.get("prompt") if compose_state else None
                    print(f"WAIT Compose cancel prompt={type(prompt).__name__ if prompt else None}", flush=True)
                    capture("rootless-compose-confirm-cancel")
                return GLib.SOURCE_CONTINUE
            assert compose_rows() == (), "Cancel must not create Compose containers"
            assert click_button("Развернуть"), "Compose deploy was not restored after cancel"
        elif phase == 17:
            if not click_compose_response("Выполнить"):
                return GLib.SOURCE_CONTINUE
        elif phase == 18:
            rows = compose_rows()
            if len(rows) != 1 or rows[0].state != "running":
                compose_state = getattr(app, "_compose_state", None)
                status_widget = compose_state.get("status") if compose_state else None
                status_text = status_widget.get_label() if status_widget else "<missing status widget>"
                print(f"Compose deploy status: {status_text}", flush=True)
                print("Compose projects:", engine._run("compose", "ls", "--all", "--format", "json"), flush=True)
                print("All containers:", engine._run("container", "ls", "--all", "--no-trunc", "--format", "{{json .}}"), flush=True)
                capture("rootless-compose-deploy-failed")
                raise AssertionError(f"Compose up did not create exactly one running managed container: {rows}")
            capture("rootless-compose-running")
            assert click_button("Состояние сервисов")
        elif phase == 19:
            compose_state = getattr(app, "_compose_state", None)
            prompt = compose_state.get("prompt") if compose_state else None
            if prompt is None:
                return GLib.SOURCE_CONTINUE
            capture("rootless-compose-inspect")
            if not click_compose_response("Закрыть"):
                return GLib.SOURCE_CONTINUE
        elif phase == 20:
            assert click_button("Стоп")
        elif phase == 21:
            if not click_compose_response("Выполнить"):
                return GLib.SOURCE_CONTINUE
        elif phase == 22:
            rows = compose_rows()
            assert len(rows) == 1 and rows[0].state == "exited", rows
            assert click_button("Старт")
        elif phase == 23:
            if not click_compose_response("Выполнить"):
                return GLib.SOURCE_CONTINUE
        elif phase == 24:
            rows = compose_rows()
            assert len(rows) == 1 and rows[0].state == "running", rows
            assert click_button("Рестарт")
        elif phase == 25:
            if not click_compose_response("Выполнить"):
                return GLib.SOURCE_CONTINUE
        elif phase == 26:
            rows = compose_rows()
            assert len(rows) == 1 and rows[0].state == "running", rows
            assert click_button("Удалить")
        elif phase == 27:
            if not click_compose_response("Выполнить"):
                return GLib.SOURCE_CONTINUE
        elif phase == 28:
            assert compose_rows() == (), "Compose Down left managed containers behind"
            assert {row.name for row in engine.inventory()} == {fixture_name}
            assert {row["ID"] for row in engine.resources("networks")} == networks_before
            assert {row["Name"] for row in engine.resources("volumes")} == volumes_before
            capture("rootless-compose-down")
            print("PASS: actual rootless Compose Studio validate/save/open/up/inspect/stop/start/restart/down", flush=True)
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
if rc or phase != 29:
    raise SystemExit("Incomplete rootless GTK test")

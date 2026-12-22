"""Run one isolated Seru process. Invoked only by benchmark_pages.py."""
import json
import os
from pathlib import Path
import sqlite3
import sys
import time
import traceback

from fixture import PAGES, seed


def ready(window, name):
    page = window.stack.get_visible_child()
    if not page.get_mapped() or window.stack.get_transition_running():
        return False
    if name == "settings":
        return not page._history_loading
    if name == "home":
        if page._errors:
            raise RuntimeError(page._errors)
        return not page._pending
    if name == "watching":
        if page.retry_button.get_visible():
            raise RuntimeError("Watching failed")
        return not page._loading_timeout
    if name == "personal-favorites":
        if page._load_error:
            raise RuntimeError(page._load_error)
        return not page._loading
    if name == "statistics":
        if page._pending:
            return False
        labels = [page.header.subtitle.get_text()]
        child = page.overview.get_first_child()
        while child:
            if hasattr(child, "get_text"):
                labels.append(child.get_text())
            child = child.get_next_sibling()
        if any("Could not" in text for text in labels):
            raise RuntimeError(labels)
        return not any(text.startswith("Loading") for text in labels)
    if name in ("years", "collections", "wishlist", "people"):
        label = (page.status if name == "wishlist" else page.header.subtitle
                 if name == "people" else page.count_label)
        if label.get_text().startswith("Loading"):
            return False
        if ("Could not" in label.get_text() or
                (name in ("years", "collections") and page.content.get_visible_child_name() == "error") or
                (name == "people" and page.status.get_title().startswith("Could not"))):
            raise RuntimeError(name)
    if "." in name:
        kind, side = name.split(".")
        count = 6 if side == "watched" else 4
        if (window.library_type != kind or not page.poster_grid.get_child_at_index(count - 1)
                or page.poster_grid.get_child_at_index(count)):
            raise RuntimeError(f"Wrong fixture grid for {name}")
    return True


def measure(mode):
    statements = 0
    connect = sqlite3.connect

    def count(sql):
        nonlocal statements
        statements += 1

    def traced(*args, **kwargs):
        db = connect(*args, **kwargs)
        db.set_trace_callback(count)
        return db

    sqlite3.connect = traced
    if mode == "queries":
        from fixture import queries
        results = {}
        for name, query in queries():
            statements = 0
            query()
            results[name] = statements
        print(json.dumps(results))
        return

    started = time.perf_counter_ns()
    from seru.app import SeruApplication
    from seru.ui.library_gi import GLib, Gtk
    broadway = os.environ.get("GDK_BACKEND") == "broadway"

    app = SeruApplication()
    app.set_application_id(f"com.iroddyan.Seru.Bench{os.getpid()}")
    restored = "movies.watched"
    route = [("launch", restored)]
    for phase in ("first", "return"):
        route.extend((phase + "/" + name, name) for name in PAGES
                     if phase != "first" or name != restored)
    window = None
    waiting = False
    results = {}

    def advance():
        nonlocal started, statements, waiting
        if not route:
            window.close()
            app.quit()
            return False
        _, name = route[0]
        statements = 0
        if os.getenv("BENCH_VERBOSE"):
            print(route[0][0], file=sys.stderr, flush=True)
        started = time.perf_counter_ns()
        if "." in name:
            kind, side = name.split(".")
            window._select_library(kind, scan=False, navigation_group=side)
        else:
            row = window.navigation_rows["studio" if name == "studios" else name]
            row.get_parent().select_row(row)
        waiting = True
        window.queue_draw()
        return False

    def finish(elapsed):
        key, name = route.pop(0)
        if window._rescan_running or not ready(window, name):
            raise RuntimeError(f"Unexpected background work on {key}")
        results[key] = dict(us=elapsed, sql=statements)
        GLib.idle_add(advance)
        return False

    def painted(*args):
        nonlocal waiting
        if waiting:
            key, name = route[0]
            expected = name.split(".")[1] + "-library" if "." in name else name
            if window.stack.get_visible_child_name() != expected:
                raise RuntimeError((key, window.stack.get_visible_child_name()))
            if ready(window, name):
                waiting = False
                elapsed = (time.perf_counter_ns() - started) // 1000
                GLib.timeout_add(100, finish, elapsed)

    def tick():
        if waiting:
            if broadway:
                GLib.idle_add(painted)
            else:
                window.queue_draw()
        return True

    def activate(application):
        nonlocal window, waiting
        window = application.props.active_window
        # Unattended Broadway has no browser to acknowledge frames.
        if broadway:
            window.stack.set_transition_type(Gtk.StackTransitionType.NONE)
        else:
            window.get_frame_clock().connect("after-paint", painted)
        waiting = True
        GLib.timeout_add(20, tick)

    def fatal(*args):
        traceback.print_exception(*args)
        os._exit(2)

    sys.excepthook = fatal
    app.connect_after("activate", activate)
    if app.run(["seru"]) or route or not results["launch"]["sql"]:
        raise RuntimeError("Incomplete launch or SQL trace")
    print(json.dumps(results))


if __name__ == "__main__":
    source, profile, mode = sys.argv[1:]
    if Path(profile).resolve() == Path.home().resolve() or not Path(profile, ".isolated").is_file():
        raise RuntimeError("Expected a new benchmark directory")
    os.environ["HOME"] = profile
    for folder in ("CONFIG", "DATA", "CACHE", "STATE"):
        os.environ[f"XDG_{folder}_HOME"] = str(Path(profile, folder.lower()))
    sys.path.insert(0, source)
    if mode == "seed":
        seed()
    elif mode in ("run", "queries"):
        measure(mode)

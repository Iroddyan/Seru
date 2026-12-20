"""Whole-Theatre storage tree and daily history for the Statistics page."""
from __future__ import annotations

from concurrent.futures import Future, ThreadPoolExecutor
from datetime import datetime
from pathlib import Path
import threading
from typing import Any

from .library_gi import Adw, Gio, GLib, GObject, Gtk, Pango
from .library import format_size
from .library_data import open_repository
from ..library.storage_history import (deltas_for_top_level, last_scanned_label,
                                      snapshot_is_stale, sparkline_values)
from ..library.storage_tree import StorageWalkCancelled, walk_storage_tree


STORAGE_WORKERS = ThreadPoolExecutor(max_workers=1, thread_name_prefix="SeruStorage")
PERIOD_DAYS = (7, 30, 90)


class _StorageTreeItem(GObject.Object):
    __gtype_name__ = "SeruStatisticsStorageTreeItem"

    def __init__(self, record: dict[str, Any], parent_bytes: int, delta: str = "") -> None:
        super().__init__()
        self.name = str(record.get("name", ""))
        self.path = str(record.get("path", ""))
        self.apparent_bytes = max(0, int(record.get("bytes", 0)))
        self.files = max(0, int(record.get("files", 0)))
        self.parent_bytes = max(0, int(parent_bytes))
        self.delta = delta
        self.children = Gio.ListStore.new(_StorageTreeItem)


class _StorageTreeRow(Gtk.Box):
    def __init__(self) -> None:
        super().__init__(orientation=Gtk.Orientation.HORIZONTAL, spacing=12,
                         hexpand=True, valign=Gtk.Align.CENTER)
        self.name = Gtk.Label(xalign=0, ellipsize=Pango.EllipsizeMode.END,
                              hexpand=True, width_chars=16)
        self.name.set_size_request(170, -1)
        self.share = Gtk.ProgressBar(hexpand=False, valign=Gtk.Align.CENTER)
        self.share.set_size_request(92, -1)
        self.size = Gtk.Label(xalign=1, width_chars=11)
        self.files = Gtk.Label(xalign=1, width_chars=11)
        self.delta = Gtk.Label(xalign=1, width_chars=22, ellipsize=Pango.EllipsizeMode.END)
        self.delta.add_css_class("dim-label")
        for widget in (self.name, self.share, self.size, self.files, self.delta):
            self.append(widget)


def _create_children(item: _StorageTreeItem, *_args: object) -> Gio.ListModel | None:
    return item.children if item.children.get_n_items() else None


def _tree_store(records: list[dict[str, Any]], root: str) -> tuple[Gio.ListStore, list[_StorageTreeItem]]:
    root_item: _StorageTreeItem | None = None
    items: dict[str, _StorageTreeItem] = {}
    for record in records:
        path = str(record.get("path", ""))
        if not path:
            continue
        if path == root:
            item = _StorageTreeItem(record, int(record.get("bytes", 0)))
            root_item = item
            items[path] = item
            continue
        parent_path = str(Path(path).parent)
        parent = items.get(parent_path)
        if parent is None:
            continue
        delta = ""
        # Only direct children of the hidden Theatre root carry history deltas.
        item = _StorageTreeItem(record, parent.apparent_bytes, delta)
        parent.children.append(item)
        items[path] = item
    if root_item is None:
        return Gio.ListStore.new(_StorageTreeItem), []
    roots = [root_item.children.get_item(index)
             for index in range(root_item.children.get_n_items())]
    return root_item.children, roots


class StorageSection(Gtk.Box):
    """Loads cached history immediately, then scans only on page open when stale or requested."""

    def __init__(self, database_path: Path, settings) -> None:
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=10, hexpand=True)
        self.add_css_class("card")
        self.add_css_class("home-panel")
        self.database_path = Path(database_path)
        self.settings = settings
        self.root = settings.theatre_root()
        self._generation = 0
        self._cancel_event: threading.Event | None = None
        self._future: Future | None = None
        self._snapshots: list[dict[str, Any]] = []
        self._scanning = False

        header = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
        title = Gtk.Label(label="Storage", xalign=0, hexpand=True)
        title.add_css_class("home-panel-title")
        header.append(title)
        self.last_scanned = Gtk.Label(label="Not scanned yet", xalign=1)
        self.last_scanned.add_css_class("dim-label")
        header.append(self.last_scanned)
        self.spinner = Gtk.Spinner()
        header.append(self.spinner)
        self.refresh_button = Gtk.Button(label="Refresh")
        self.refresh_button.connect("clicked", lambda *_: self.load(force=True))
        header.append(self.refresh_button)
        self.cancel_button = Gtk.Button(label="Cancel")
        self.cancel_button.set_visible(False)
        self.cancel_button.connect("clicked", lambda *_: self.cancel())
        header.append(self.cancel_button)
        self.append(header)

        self.summary = Gtk.Label(xalign=0, wrap=True)
        self.summary.add_css_class("dim-label")
        self.append(self.summary)
        history_header = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        history_header.append(Gtk.Label(label="History", xalign=0, hexpand=True))
        self.period = Gtk.DropDown.new_from_strings(["7 days", "30 days", "90 days"])
        self.period.set_selected(1)
        self.period.connect("notify::selected", lambda *_: self._render_history())
        history_header.append(self.period)
        self.append(history_header)
        self.sparkline_label = Gtk.Label(label="Not enough history yet", xalign=0)
        self.sparkline_label.add_css_class("dim-label")
        self.append(self.sparkline_label)
        self.sparkline = Gtk.DrawingArea(content_width=420, content_height=76,
                                         hexpand=True, visible=False)
        self.sparkline.set_draw_func(self._draw_sparkline, ())
        self.append(self.sparkline)
        self.tree_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        self.append(self.tree_box)

    def load(self, *, force: bool = False) -> None:
        if self.root is None:
            self.summary.set_label(
                "Choose Theatre Root under Settings → Library → Storage Statistics, "
                "or set an Unwatched Folder to use its inferred root.")
            self.last_scanned.set_label("Not scanned yet")
            self._set_scanning(False)
            return
        if self._cancel_event is not None:
            self._cancel_event.set()
        self._generation += 1
        generation = self._generation
        cancel_event = threading.Event()
        self._cancel_event = cancel_event
        self._set_scanning(True)
        self.summary.set_label("Checking saved storage history…")

        def send(kind: str, value: Any = None) -> None:
            GLib.idle_add(self._receive, generation, kind, value)

        self._future = STORAGE_WORKERS.submit(
            _load_or_scan, self.database_path, self.root, force, cancel_event, send)

    def cancel(self) -> None:
        if self._cancel_event is not None and self._scanning:
            self._cancel_event.set()
            if self._future is not None:
                if self._future.cancel():
                    self._set_scanning(False)
                    self.summary.set_label("Storage scan cancelled; the last complete snapshot was kept.")
                    return
            self.cancel_button.set_sensitive(False)
            self.summary.set_label("Cancelling storage scan…")

    def stop(self) -> None:
        self._generation += 1
        if self._cancel_event is not None:
            self._cancel_event.set()
        if self._future is not None:
            self._future.cancel()
        self._set_scanning(False)

    def _set_scanning(self, active: bool) -> None:
        self._scanning = active
        if active:
            self.spinner.start()
        else:
            self.spinner.stop()
        self.cancel_button.set_visible(active)
        self.cancel_button.set_sensitive(active)
        self.refresh_button.set_sensitive(not active)

    def _receive(self, generation: int, kind: str, value: Any) -> bool:
        if generation != self._generation:
            return GLib.SOURCE_REMOVE
        if kind == "history":
            self._snapshots = value or []
            self._render_history()
            latest = _latest_for_root(self._snapshots, str(self.root))
            self.last_scanned.set_label(last_scanned_label(latest.get("taken_at") if latest else None))
        elif kind == "progress":
            files = int(value.get("files", 0))
            bytes_seen = int(value.get("bytes", 0))
            self.summary.set_label(f"Scanning Theatre · {files:,} files · {format_size(bytes_seen)}")
        elif kind == "done":
            self._set_scanning(False)
            self.summary.set_label(self._summary_text())
            latest = _latest_for_root(self._snapshots, str(self.root))
            self.last_scanned.set_label(last_scanned_label(latest.get("taken_at") if latest else None))
            self._render_history()
        elif kind == "cancelled":
            self._set_scanning(False)
            self.summary.set_label("Storage scan cancelled; the last complete snapshot was kept.")
        elif kind == "error":
            self._set_scanning(False)
            self.summary.set_label(str(value))
        return GLib.SOURCE_REMOVE

    def _summary_text(self) -> str:
        latest = _latest_for_root(self._snapshots, str(self.root))
        if latest is None:
            return "No complete storage snapshot yet. Refresh to try again."
        payload = latest.get("payload", {})
        return (f"{self.root} · {format_size(int(payload.get('apparent_bytes', 0)))} apparent · "
                f"{int(payload.get('files', 0)):,} files · "
                f"{format_size(int(payload.get('disk_free', 0)))} free of "
                f"{format_size(int(payload.get('disk_total', 0)))} on this drive")

    def _render_history(self) -> None:
        while child := self.tree_box.get_first_child():
            self.tree_box.remove(child)
        if self.root is None:
            return
        matching = [row for row in self._snapshots if str(row.get("root")) == str(self.root)]
        days = PERIOD_DAYS[min(int(self.period.get_selected()), len(PERIOD_DAYS) - 1)]
        values = sparkline_values(matching, days)
        if len(values) >= 2:
            self.sparkline.set_draw_func(self._draw_sparkline, tuple(values))
            self.sparkline.set_visible(True)
            self.sparkline_label.set_label(f"Theatre total · last {days} days")
            self.sparkline.queue_draw()
        else:
            self.sparkline.set_visible(False)
            self.sparkline_label.set_label("Not enough history yet")
            self.sparkline.set_draw_func(self._draw_sparkline, ())

        latest = _latest_for_root(self._snapshots, str(self.root))
        if latest is None:
            self.tree_box.append(Gtk.Label(label="No storage snapshot yet.", xalign=0))
            return
        records = latest.get("payload", {}).get("nodes", [])
        model, root_items = _tree_store(records, str(self.root))
        deltas = deltas_for_top_level(matching, str(self.root), days)
        # Attach delta text only to direct children of the hidden Theatre root.
        for item in root_items:
            item.delta = deltas.get(item.path, "Not enough history yet")
        columns = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
        column_specs = (("Folder", True, 170), ("Share", False, 92),
                        ("Size", False, 11), ("Files", False, 11),
                        (f"Change · {days} days", False, 22))
        for label, expand, width in column_specs:
            heading = Gtk.Label(label=label, xalign=0 if expand else 1,
                                hexpand=expand, width_chars=width)
            if label == "Folder":
                heading.set_size_request(170, -1)
            heading.add_css_class("dim-label")
            heading.add_css_class("caption")
            columns.append(heading)
        self.tree_box.append(columns)
        factory = Gtk.SignalListItemFactory()
        factory.connect("setup", self._setup_tree_row)
        factory.connect("bind", self._bind_tree_row)
        tree_model = Gtk.TreeListModel.new(model, False, False, _create_children)
        selection = Gtk.NoSelection.new(tree_model)
        view = Gtk.ListView.new(selection, factory)
        view.set_size_request(-1, min(360, max(96, 38 * len(root_items))))
        scroll = Gtk.ScrolledWindow(vscrollbar_policy=Gtk.PolicyType.AUTOMATIC,
                                    hscrollbar_policy=Gtk.PolicyType.NEVER)
        scroll.set_child(view)
        self.tree_box.append(scroll)

    @staticmethod
    def _setup_tree_row(_factory, list_item) -> None:
        row = _StorageTreeRow()
        expander = Gtk.TreeExpander()
        expander.set_child(row)
        list_item.set_child(expander)

    @staticmethod
    def _bind_tree_row(_factory, list_item) -> None:
        tree_row = list_item.get_item()
        item = tree_row.get_item()
        expander = list_item.get_child()
        row = expander.get_child()
        expander.set_list_row(tree_row)
        label = "Reclaimable" if item.name.casefold() == "trash(bin)" else item.name
        row.name.set_label(label)
        row.name.set_tooltip_text(item.path)
        row.size.set_label(format_size(item.apparent_bytes))
        row.files.set_label(f"{item.files:,} files")
        row.share.set_fraction(min(1.0, item.apparent_bytes / item.parent_bytes)
                               if item.parent_bytes else 0.0)
        row.share.set_tooltip_text(
            f"{item.apparent_bytes / item.parent_bytes:.1%} of parent"
            if item.parent_bytes else "Share of parent")
        row.delta.set_label(item.delta)

    @staticmethod
    def _draw_sparkline(_area, context, width: int, height: int, data=None) -> None:
        values = data or ()
        if len(values) < 2 or width < 2 or height < 2:
            return
        low, high = min(values), max(values)
        scale = high - low or 1
        color = _area.get_style_context().get_color()
        context.set_source_rgba(color.red, color.green, color.blue, 0.9)
        context.set_line_width(2.0)
        for index, value in enumerate(values):
            x = 1 + index * (width - 2) / (len(values) - 1)
            y = height - 3 - (value - low) * (height - 6) / scale
            if index:
                context.line_to(x, y)
            else:
                context.move_to(x, y)
        context.stroke()


def _latest_for_root(snapshots: list[dict[str, Any]], root: str) -> dict[str, Any] | None:
    matches = [row for row in snapshots if str(row.get("root")) == str(root)]
    return max(matches, key=lambda row: str(row.get("taken_at", ""))) if matches else None


def _load_or_scan(database_path: Path, root: Path, force: bool,
                  cancel_event: threading.Event, send) -> None:
    try:
        with open_repository(database_path) as repository:
            snapshots = repository.storage_snapshots()
            send("history", snapshots)
            if cancel_event.is_set():
                raise StorageWalkCancelled()
            if not force and not snapshot_is_stale(snapshots, str(root)):
                send("done")
                return
            result = walk_storage_tree(
                root, progress=lambda info: send("progress", info), cancel_event=cancel_event)
            if cancel_event.is_set():
                raise StorageWalkCancelled()
            payload = result.payload(repository.storage_library_counts())
            repository.save_storage_snapshot(str(root), payload)
            send("history", repository.storage_snapshots())
            send("done")
    except StorageWalkCancelled:
        send("cancelled")
    except Exception as error:
        send("error", f"Storage scan failed: {error}")

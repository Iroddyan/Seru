"""Whole-Theatre storage tree and daily history for the Statistics page."""
from __future__ import annotations

from concurrent.futures import Future, ThreadPoolExecutor
from datetime import datetime
from pathlib import Path
import threading
from typing import Any

from .library_gi import Gio, GLib, GObject, Gtk, Pango
from .library import format_size
from .statistics_widgets import Trend, column, grid, label, meter, section, switch, percent, storage_formatter
from .library_data import open_repository
from ..library.archive_watcher import archive_directories
from ..library.availability import path_available
from ..library.storage_history import (folder_changes, size_change, last_scanned_label,
                                      snapshot_is_stale, storage_samples, archive_nodes,
                                      reclaimable_bytes)
from ..library.storage_tree import StorageWalkCancelled, walk_storage_tree


STORAGE_WORKERS = ThreadPoolExecutor(max_workers=1, thread_name_prefix="SeruStorage")


def _title_count(count: int) -> str:
    return f"{count:,} title{'s' if count != 1 else ''}"


def _archive_summary(nodes):
    """Return the shared totals and a folder breakdown for the Archive shortcut."""
    size = sum(n["bytes"] for n in nodes)
    files = sum(n["files"] for n in nodes)
    detail = f"{format_size(size)}  ·  {files:,} file{'s' if files != 1 else ''}"
    if any("archive_titles" not in n for n in nodes):
        return detail, ""  # Cached snapshots from before v10 have no title measurement.
    groups = {}
    for node in nodes:
        for name, count in node["archive_titles"].items():
            groups[name] = groups.get(name, 0) + count
    detail += "  ·  " + _title_count(sum(groups.values()))
    if len(groups) == 1:
        name = next(iter(groups))
        return detail + (f" in {name}" if name else ""), ""
    breakdown = "    ·    ".join(f"{name or 'Archive root'} ({_title_count(groups[name])})"
                               for name in sorted(groups, key=str.casefold))
    return detail, breakdown


class _StorageTreeItem(GObject.Object):
    __gtype_name__ = "SeruStatisticsStorageTreeItem"

    def __init__(self, record: dict[str, Any], parent_bytes: int, delta: str = "") -> None:
        super().__init__()
        self.name = str(record.get("name", ""))
        self.path = str(record.get("path", ""))
        self.apparent_bytes = max(0, int(record.get("bytes", 0)))
        self.files = max(0, int(record.get("files", 0)))
        self.archive_titles = record.get("archive_titles")
        self.titles = sum(self.archive_titles.values()) if self.archive_titles is not None else None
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
        self.share.set_size_request(82, -1)
        self.percent = Gtk.Label(xalign=1, width_chars=6)
        self.add_css_class("stats-folder")
        self.size = Gtk.Label(xalign=1, width_chars=11)
        self.files = Gtk.Label(xalign=1, width_chars=9)
        self.delta = Gtk.Label(xalign=1, width_chars=21, ellipsize=Pango.EllipsizeMode.END)
        self.delta.add_css_class("dim-label")
        for widget in (self.name, self.share, self.percent, self.size, self.files, self.delta):
            self.append(widget)


def _create_children(item: _StorageTreeItem, *_args: object) -> Gio.ListModel | None:
    return item.children if item.children.get_n_items() else None


def _tree_store(records: list[dict[str, Any]], root: str, changes=None) -> tuple[Gio.ListStore, list[_StorageTreeItem]]:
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
        delta = (changes or {}).get(path, "—")
        item = _StorageTreeItem(record, parent.apparent_bytes, delta)
        if parent.archive_titles is not None:
            item.titles = parent.archive_titles.get(item.name)
        parent.children.append(item)
        items[path] = item
    if root_item is None:
        return Gio.ListStore.new(_StorageTreeItem), []
    roots = [root_item.children.get_item(index)
             for index in range(root_item.children.get_n_items())]
    return root_item.children, roots


class StorageSection(Gtk.Box):
    """Shows cached history while checking for stale data, Archive changes or a manual rescan."""

    def __init__(self, database_path: Path, settings, open_storage=None, on_scan_state=None) -> None:
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=16, hexpand=True)
        self.database_path = Path(database_path)
        self.settings = settings
        self._on_scan_state = on_scan_state
        self.root = settings.theatre_root()
        self._generation = 0
        self._cancel_event: threading.Event | None = None
        self._future: Future | None = None
        self._snapshots: list[dict[str, Any]] = []
        self._scanning = False
        self._rescan_pending = False
        self._toggling = False
        self._days = 30
        self._scope = "Theatre"
        self._expanded = set()
        self._tree = None
        self.archive_text = Gtk.Label(wrap=True, wrap_mode=Pango.WrapMode.WORD_CHAR,
                                      justify=Gtk.Justification.CENTER, xalign=.5)
        self.archive_link = Gtk.Button(child=self.archive_text, visible=False)
        self.archive_link.add_css_class("stats-panel")
        self.archive_link.set_tooltip_text("View Archive storage history")
        self.archive_link.connect("clicked", lambda *_: self._open_archive(open_storage))

        panels = grid()
        history = column(10, "stats-panel")
        self.scope = switch(("Theatre", "Archive"), self._scope, self._select_scope)
        self.scope.get_last_child().set_sensitive(False)
        self.period = switch(("7 d", "30 d", "90 d"), "30 d", self._select_period)
        history.append(section("Storage history", self.period))
        history.append(self.scope)
        self.scope.set_halign(Gtk.Align.START)
        self.coverage = label("", "stats-note")
        history.append(self.coverage)
        self.readout = label("Not enough history yet", "stats-note")
        self.trend = Trend(self.readout)
        self.trend.set_visible(False)
        history.append(self.trend)
        footer = Gtk.Box(spacing=12)
        self.readout.set_hexpand(True)
        footer.append(self.readout)
        self.net_change = label("", "heading")
        footer.append(self.net_change)
        history.append(footer)
        panels.append(history)
        self.capacity = column(12, "stats-panel")
        self.capacity.append(section("Drive capacity"))
        self.capacity.append(label("Waiting for a storage snapshot", "stats-note"))
        panels.append(self.capacity)
        self.append(panels)

        header = Gtk.Box(spacing=8)
        header.append(label("Theatre folders", "stats-heading", expand=True))
        self.spinner = Gtk.Spinner()
        header.append(self.spinner)
        self.cancel_button = Gtk.Button(label="Cancel", visible=False)
        self.cancel_button.connect("clicked", lambda *_: self.cancel())
        header.append(self.cancel_button)
        self.expand = Gtk.Button(label="Expand all", sensitive=False)
        self.expand.connect("clicked", self._toggle_all)
        header.append(self.expand)
        self.append(header)
        self.last_scanned = label("Not scanned yet", "stats-note")
        self.summary = label("", "stats-note")
        info = Gtk.Box(spacing=16)
        self.summary.set_hexpand(True)
        info.append(self.summary)
        info.append(self.last_scanned)
        self.append(info)
        self.tree_box = column(8, "stats-panel")
        # Wide columns stay aligned and reachable at high text scales.
        scroll = Gtk.ScrolledWindow(vscrollbar_policy=Gtk.PolicyType.NEVER,
                                    propagate_natural_height=True, child=self.tree_box)
        self.append(scroll)

    def _open_archive(self, navigate):
        if navigate:
            navigate()
        self.scope.get_last_child().set_active(True)

    def _select_period(self, period):
        self._days = int(period.split()[0])
        if self.root is not None:
            self._render_history()

    def _select_scope(self, scope):
        self._scope = scope
        self._render_chart()

    def load(self, *, force: bool = False) -> None:
        if self._scanning:
            self._rescan_pending |= force
            return
        if self.root is None:
            self.summary.set_label(
                "Choose Theatre Root under Settings → Library → Storage Statistics, "
                "or set an Unwatched Folder to use its inferred root.")
            self.last_scanned.set_label("Not scanned yet")
            self.tree_box.set_visible(False)
            self.period.set_sensitive(False)
            self.readout.set_label("Select a Theatre folder to start recording history.")
            self.capacity.get_last_child().set_label("No Theatre folder selected")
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
            _load_or_scan, self.database_path, self.root, force, cancel_event, send,
            bool(self.settings.data.get("watch_changes", True)))

    def cancel(self) -> None:
        self._rescan_pending = False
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
        self._rescan_pending = False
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
        if self._on_scan_state:
            self._on_scan_state()

    @property
    def can_rescan(self):
        return self.root is not None and not self._scanning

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
        elif kind == "cancelled":
            self._set_scanning(False)
            self.summary.set_label("Storage scan cancelled; the last complete snapshot was kept.")
        elif kind == "error":
            self._set_scanning(False)
            self.summary.set_label(str(value))
            if not self._snapshots:
                self.capacity.get_last_child().set_label("No storage snapshot available")
        if kind in {"done", "cancelled", "error"} and self._rescan_pending:
            self._rescan_pending = False
            self.load(force=True)
        return GLib.SOURCE_REMOVE

    def _summary_text(self) -> str:
        latest = _latest_for_root(self._snapshots, str(self.root))
        if latest is None:
            return "No complete snapshot yet. Use the header refresh button to rescan storage."
        payload = latest.get("payload", {})
        return (f"{self.root} · {format_size(int(payload.get('apparent_bytes', 0)))} apparent · "
                f"{int(payload.get('files', 0)):,} files · "
                f"{format_size(int(payload.get('disk_free', 0)))} free of "
                f"{format_size(int(payload.get('disk_total', 0)))} on this drive")

    def _render_chart(self):
        history = storage_samples(self._snapshots, str(self.root), self._days,
                                  archive=self._scope == "Archive")
        times = [when.timestamp() for when, _ in history]
        samples = [(when.astimezone().strftime("%-d %b %Y"), size) for when, size in history]
        self.coverage.set_label("")
        self.net_change.set_label("")
        if len(samples) > 1:
            delta = samples[-1][1] - samples[0][1]
            self.net_change.set_label(f"Net change  {size_change(delta)}")
        formatter = format_size
        if samples:
            low, high = min(n for _, n in samples), max(n for _, n in samples)
            formatter = storage_formatter(low, high)
            coverage = f"{self._scope} data from {samples[0][0]}"
            if len(samples) > 1:
                coverage += f" to {samples[-1][0]} · {len(samples)} scans"
            if formatter(low).startswith("+"):
                formatter = format_size
            self.coverage.set_label(coverage)
        self.trend.set_data(samples, formatter, times=times,
                            scan_times=[when.astimezone().strftime("%H:%M") for when, _ in history])
        if len(samples) == 1:
            date, size = samples[0]
            self.readout.set_label(f"{date} · {history[0][0].astimezone():%H:%M} · {format_size(size)}\nOne snapshot in this period.")
        elif not samples:
            self.readout.set_label(f"No {self._scope} snapshots in the last {self._days} days.")

    def _render_capacity(self, latest):
        while child := self.capacity.get_first_child():
            self.capacity.remove(child)
        payload = latest["payload"]
        total, free = payload.get("disk_total", 0), payload.get("disk_free", 0)
        stamp = last_scanned_label(latest.get("taken_at"))
        self.capacity.append(section("Drive capacity"))
        self.capacity.append(label(stamp, "stats-note"))
        if total:
            self.capacity.append(label(f"{format_size(free)} free", "stats-value"))
            used = total - free
            self.capacity.append(meter(used / total, 0, "Used drive space"))
            self.capacity.append(label(f"{format_size(used)} used of {format_size(total)}", "stats-note"))
        else:
            self.capacity.append(label("Drive capacity unavailable", "stats-note"))
        self.capacity.append(Gtk.Separator())
        self.capacity.append(label(f"Theatre  ·  {format_size(payload['apparent_bytes'])} apparent", "heading"))
        nodes = archive_nodes(payload)
        self.archive_link.set_visible(bool(nodes))
        has_archive = bool(nodes) or any(archive_nodes(row["payload"]) for row in self._snapshots
                                         if row["root"] == str(self.root))
        self.scope.get_last_child().set_sensitive(has_archive)
        if not has_archive and self._scope == "Archive":
            self.scope.get_first_child().set_active(True)
        if nodes:
            detail, breakdown = _archive_summary(nodes)
            caption = f"Archive  ·  {detail}  ·  {stamp}   ›"
            self.archive_text.set_label(caption + ("\n" + breakdown if breakdown else ""))
            self.capacity.append(label(f"Archive  ·  {detail}", "heading"))
            if breakdown:
                self.capacity.append(label(breakdown, "stats-note"))
            self.capacity.append(label("Archive is already included in the Theatre total.", "stats-note"))
            self.archive_link.set_tooltip_text("\n".join(n["path"] for n in nodes))
        trash = reclaimable_bytes(payload)
        if trash:
            self.capacity.append(label(f"Trash  ·  {format_size(trash)} reclaimable", "stats-note"))

    def _toggle_all(self, button):
        if self._tree is None:
            return
        self._toggling = True
        try:
            self._set_expanded(button.get_label() == "Expand all")
        finally:
            self._toggling = False
            self._sync_toggle(self._tree)

    def _sync_toggle(self, model, *_):
        if model is self._tree and not self._toggling:
            collapsed = any(row.is_expandable() and not row.get_expanded() for row in model)
            self.expand.set_label("Expand all" if collapsed or not self.expand.get_sensitive() else "Collapse all")

    def _set_expanded(self, expanded):
        if expanded:
            # Expanding a row adds children to the flattened model immediately.
            pos = 0
            while pos < self._tree.get_n_items():
                self._tree.get_item(pos).set_expanded(True)
                pos += 1
        else:
            for pos in reversed(range(self._tree.get_n_items())):
                self._tree.get_item(pos).set_expanded(False)

    def _render_history(self) -> None:
        if self._tree is not None:
            self._expanded = {row.get_item().path for row in self._tree if row.get_expanded()}
            self._tree = None
        while child := self.tree_box.get_first_child():
            self.tree_box.remove(child)
        self._render_chart()
        matching = [row for row in self._snapshots if str(row.get("root")) == str(self.root)]
        latest = _latest_for_root(matching, str(self.root))
        if latest is None:
            self.expand.set_sensitive(False)
            self.tree_box.append(label("No complete storage snapshot yet.", "stats-note"))
            return
        self._render_capacity(latest)
        records = latest["payload"].get("nodes", [])
        span, changes = folder_changes(matching, str(self.root), self._days)
        model, root_items = _tree_store(records, str(self.root), changes)
        change_title = "Change · no baseline" if not span else f"Change · {span} day{'s' if span != 1 else ''}"
        columns = Gtk.Box(spacing=12, margin_start=10, margin_end=10)
        for name, chars in (("Folder", 16), ("Share of parent", 0), ("Size", 11),
                            ("Files", 9), (change_title, 21)):
            title = Gtk.Label(label=name, xalign=0 if name == "Folder" else 1,
                              hexpand=name == "Folder", width_chars=chars)
            if not chars:
                title.set_size_request(152, -1)
            title.add_css_class("dim-label")
            columns.append(title)
        self.tree_box.append(columns)
        factory = Gtk.SignalListItemFactory()
        factory.connect("setup", self._setup_tree_row)
        factory.connect("bind", self._bind_tree_row)
        tree = Gtk.TreeListModel.new(model, False, False, _create_children)
        self._tree = tree
        pos = 0
        while pos < tree.get_n_items():
            row = tree.get_item(pos)
            if row.get_item().path in self._expanded:
                row.set_expanded(True)
            pos += 1
        self.expand.set_sensitive(any(item.children.get_n_items() for item in root_items))

        tree.connect("items-changed", self._sync_toggle)
        self._sync_toggle(tree)
        if not root_items:
            self.tree_box.append(label("No subfolders in this snapshot.", "stats-note"))
            return
        view = Gtk.ListView.new(Gtk.NoSelection.new(tree), factory)
        scroll = Gtk.ScrolledWindow(vscrollbar_policy=Gtk.PolicyType.AUTOMATIC,
                                    hscrollbar_policy=Gtk.PolicyType.NEVER,
                                    propagate_natural_height=True, max_content_height=410)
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
        label = "Trash (reclaimable)" if item.name.casefold() == "trash(bin)" else item.name
        if item.titles is not None:
            label += f"  ·  {_title_count(item.titles)}"
        row.name.set_label(label)
        row.name.set_tooltip_text(item.path if item.titles is None else f"{item.path}\n{_title_count(item.titles)}")
        row.size.set_label(format_size(item.apparent_bytes))
        row.files.set_label(f"{item.files:,}")
        row.percent.set_label(percent(item.apparent_bytes, item.parent_bytes))
        row.share.set_css_classes([f"stats-color-{tree_row.get_depth() % 4}"])
        row.share.set_fraction(min(1.0, item.apparent_bytes / item.parent_bytes)
                               if item.parent_bytes else 0.0)
        row.share.set_tooltip_text(
            f"{item.apparent_bytes / item.parent_bytes:.1%} of parent"
            if item.parent_bytes else "Share of parent")
        row.delta.set_label(item.delta)


def _latest_for_root(snapshots: list[dict[str, Any]], root: str) -> dict[str, Any] | None:
    matches = [row for row in snapshots if str(row.get("root")) == str(root)]
    return max(matches, key=lambda row: str(row.get("taken_at", ""))) if matches else None


def _archive_changed(latest, root, cancel_event):
    """Catch moves made while Seru was closed, without probing media files."""
    if not latest:
        return False
    _, paths, modified = archive_directories(root, cancel_event)
    saved = {node["path"] for node in archive_nodes(latest["payload"])}
    return paths != saved or int(modified) > datetime.fromisoformat(latest["taken_at"]).timestamp()


def _load_or_scan(database_path: Path, root: Path, force: bool,
                  cancel_event: threading.Event, send, watch_changes: bool = True) -> None:
    try:
        with open_repository(database_path) as repository:
            snapshots = repository.storage_snapshots(str(root))
            send("history", snapshots)
            if cancel_event.is_set():
                raise StorageWalkCancelled()
            if not path_available(root):
                raise OSError("Theatre drive unavailable. Keeping the last complete snapshot.")
            if not force and not snapshot_is_stale(snapshots, str(root)):
                latest = _latest_for_root(snapshots, str(root))
                needs_counts = any("archive_titles" not in node for node in archive_nodes(latest["payload"]))
                if not needs_counts and (not watch_changes or not _archive_changed(latest, root, cancel_event)):
                    send("done")
                    return
            result = walk_storage_tree(
                root, progress=lambda info: send("progress", info), cancel_event=cancel_event)
            if cancel_event.is_set():
                raise StorageWalkCancelled()
            payload = result.payload(repository.storage_library_counts())
            if cancel_event.is_set():
                raise StorageWalkCancelled()
            if not path_available(root):
                raise OSError("Theatre drive disconnected. Keeping the last complete snapshot.")
            repository.save_storage_snapshot(str(root), payload)
            send("history", repository.storage_snapshots(str(root)))
            send("done")
    except StorageWalkCancelled:
        send("cancelled")
    except Exception as error:
        send("error", f"Storage scan failed: {error}")

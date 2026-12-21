"""Observe Archive moves without indexing its contents or opening a page."""
from __future__ import annotations

import logging
import os
from pathlib import Path
import threading

from gi.repository import Gio, GLib

from .availability import path_available
from .storage_tree import MAX_VISIBLE_DEPTH

log = logging.getLogger(__name__)


def archive_directories(root: Path, cancelled: threading.Event):
    """Watch possible Archive parents and recurse only inside visible archives."""
    if root == root.parent or not path_available(root) or root.is_symlink():
        return {}, set(), 0
    directories, archives, modified = {}, set(), 0
    pending = [(root, 0, False)]
    while pending and not cancelled.is_set():
        path, depth, inside = pending.pop()
        if not inside and path.name.casefold() == "archive":
            inside = True
            archives.add(str(path))
        if not inside and depth >= MAX_VISIBLE_DEPTH:
            continue
        directories[path] = inside
        try:
            if inside:
                modified = max(modified, path.stat().st_mtime)
            with os.scandir(path) as entries:
                for item in entries:
                    if cancelled.is_set():
                        break
                    if item.is_dir(follow_symlinks=False):
                        pending.append((Path(item.path), depth + 1, inside))
        except OSError as exc:
            log.warning("Could not inspect %s for Archive changes: %s", path, exc)
    return directories, archives, modified


class ArchiveWatcher:
    """Coalesce bursts of moves and pick up newly created subdirectories."""

    def __init__(self, root: Path, on_change):
        self.root = root
        self.on_change = on_change
        self.monitors = {}
        self.timeout = 0
        self.cancelled = threading.Event()
        self.generation = 0
        self._discover()

    def _discover(self):
        self.generation += 1
        generation = self.generation

        def worker():
            try:
                paths, _, _ = archive_directories(self.root, self.cancelled)
            except OSError as exc:
                log.warning("Could not check Archive folders: %s", exc)
                return
            GLib.idle_add(self._install, generation, paths)

        threading.Thread(target=worker, name="SeruArchiveWatch", daemon=True).start()

    def _install(self, generation, paths):
        if self.cancelled.is_set() or generation != self.generation:
            return GLib.SOURCE_REMOVE
        for path in self.monitors.keys() - paths.keys():
            self.monitors.pop(path).cancel()
        for path, inside in paths.items():
            if path in self.monitors and not self.monitors[path].is_cancelled():
                continue
            try:
                monitor = Gio.File.new_for_path(str(path)).monitor_directory(Gio.FileMonitorFlags.WATCH_MOVES, None)
                monitor.connect("changed", self._changed, inside)
                self.monitors[path] = monitor
            except GLib.Error as exc:
                log.warning("Could not monitor %s: %s", path, exc)
        return GLib.SOURCE_REMOVE

    def _changed(self, monitor, file, other, event, inside):
        if self.cancelled.is_set() or event in (Gio.FileMonitorEvent.PRE_UNMOUNT, Gio.FileMonitorEvent.UNMOUNTED):
            return
        if not inside and not any((entry.get_basename() or "").casefold() == "archive"
                                  for entry in (file, other) if entry is not None):
            return
        if self.timeout:
            GLib.source_remove(self.timeout)
        self.timeout = GLib.timeout_add(2500, self._flush)

    def _flush(self):
        self.timeout = 0
        if not self.cancelled.is_set():
            self._discover()
            self.on_change()
        return GLib.SOURCE_REMOVE

    def close(self):
        self.cancelled.set()
        if self.timeout:
            GLib.source_remove(self.timeout)
            self.timeout = 0
        for monitor in self.monitors.values():
            monitor.cancel()
        self.monitors.clear()

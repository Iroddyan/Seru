"""Debounced Gio monitoring with directory traversal kept off the GTK thread."""
from __future__ import annotations

import os
from pathlib import Path
import threading

import gi
gi.require_version("Gio", "2.0")
from gi.repository import Gio, GLib

from .availability import path_available


_SKIP_DIRECTORIES = {"_Needs Manual Sorting", "_Duplicate Review"}


class LibraryWatcher:
    def __init__(self, root: Path, on_paths_changed: object, debounce_ms: int = 1800,
                 on_state_changed: object | None = None,
                 on_error: object | None = None) -> None:
        self.root = root.expanduser().absolute()
        self.on_paths_changed = on_paths_changed
        self.on_state_changed = on_state_changed
        self.on_error = on_error
        self.debounce_ms = debounce_ms
        self.monitors: dict[str, Gio.FileMonitor] = {}
        self.pending: set[Path] = set()
        self.timeout_id = 0
        self.available: bool | None = None
        self.healthy = False
        self.starting = False
        self._closed = False
        self._generation = 0
        self._failed_directories: set[str] = set()
        self.start()

    @staticmethod
    def _walk(root: Path) -> tuple[bool, list[Path], list[tuple[Path, str]]]:
        errors: list[tuple[Path, str]] = []
        if not path_available(root):
            return False, [], []

        def onerror(error: OSError) -> None:
            errors.append((Path(error.filename or root), str(error)))

        directories_found: list[Path] = []
        for current, directories, _files in os.walk(root, onerror=onerror):
            directories[:] = [name for name in directories
                              if not name.startswith(".") and name not in _SKIP_DIRECTORIES]
            directories_found.append(Path(current))
        return True, directories_found, errors

    def start(self) -> None:
        if self._closed or self.starting:
            return
        for monitor in self.monitors.values():
            monitor.cancel()
        self.monitors.clear()
        self._failed_directories.clear()
        self.starting = True
        self._generation += 1
        generation = self._generation

        def enumerate_tree() -> None:
            try:
                available, directories, errors = self._walk(self.root)
            except OSError as error:
                available, directories, errors = False, [], [(self.root, str(error))]
            GLib.idle_add(self._install_tree, generation, available, directories, errors)

        threading.Thread(target=enumerate_tree, name="SeruWatchSetup", daemon=True).start()

    def _install_tree(self, generation: int, available: bool, directories: list[Path],
                      errors: list[tuple[Path, str]]) -> bool:
        if self._closed or generation != self._generation:
            return GLib.SOURCE_REMOVE
        self.starting = False
        self.available = available
        for path, error in errors:
            self._failed_directories.add(str(path))
            self._report_error(path, error)
        self._install_directories(directories)
        self._report_state(available)
        return GLib.SOURCE_REMOVE

    def _install_directories(self, directories: list[Path]) -> None:
        for directory in directories:
            self._watch_directory(directory)
        self.healthy = bool(self.available and str(self.root) in self.monitors
                            and not self._failed_directories)

    def _watch_directory(self, directory: Path) -> None:
        key = str(directory)
        if self._closed or key in self.monitors:
            return
        try:
            monitor = Gio.File.new_for_path(key).monitor_directory(Gio.FileMonitorFlags.WATCH_MOVES, None)
            monitor.connect("changed", self._changed)
            self.monitors[key] = monitor
            self._failed_directories.discard(key)
        except (GLib.Error, OSError) as error:
            self._failed_directories.add(key)
            self._report_error(directory, str(error))

    def _changed(self, _monitor: Gio.FileMonitor, file: Gio.File, other: Gio.File | None,
                 event: Gio.FileMonitorEvent) -> None:
        paths = [Path(value) for item in (file, other) if item is not None
                 if (value := item.get_path())]
        if not paths or self._closed:
            return
        if event in (Gio.FileMonitorEvent.PRE_UNMOUNT, Gio.FileMonitorEvent.UNMOUNTED):
            self.available = False
            self.healthy = False
            self._report_state(False)
        generation = self._generation

        def inspect() -> None:
            directories: list[Path] = []
            failures: list[tuple[Path, str]] = []
            removed: list[Path] = []
            if not path_available(self.root):
                GLib.idle_add(self._mark_unavailable, generation)
                return
            for path in paths:
                try:
                    if not path.exists():
                        removed.append(path)
                    elif path.is_dir():
                        _available, found, errors = self._walk(path)
                        directories.extend(found)
                        failures.extend(errors)
                except OSError as error:
                    failures.append((path, str(error)))
            GLib.idle_add(self._apply_change, generation, paths, directories, failures, removed)

        threading.Thread(target=inspect, name="SeruWatchChange", daemon=True).start()

    def _mark_unavailable(self, generation: int) -> bool:
        if not self._closed and generation == self._generation:
            self.available = False
            self.healthy = False
            self._report_state(False)
        return GLib.SOURCE_REMOVE

    def _apply_change(self, generation: int, paths: list[Path], directories: list[Path],
                      failures: list[tuple[Path, str]], removed: list[Path]) -> bool:
        if self._closed or generation != self._generation:
            return GLib.SOURCE_REMOVE
        for path in removed:
            prefix = str(path).rstrip(os.sep) + os.sep
            for key in tuple(self.monitors):
                if key == str(path) or key.startswith(prefix):
                    self.monitors.pop(key).cancel()
            self._failed_directories = {key for key in self._failed_directories
                                        if key != str(path) and not key.startswith(prefix)}
        self._failed_directories.update(str(path) for path, _error in failures)
        self._install_directories(directories)
        for path, error in failures:
            self._report_error(path, error)
        self.pending.update(paths)
        if self.timeout_id:
            GLib.source_remove(self.timeout_id)
        self.timeout_id = GLib.timeout_add(self.debounce_ms, self._flush)
        return GLib.SOURCE_REMOVE

    def _report_state(self, available: bool) -> None:
        if self.on_state_changed is not None:
            self.on_state_changed(str(self.root), available, self.healthy)

    def _report_error(self, path: Path, error: str) -> None:
        if self.on_error is not None:
            self.on_error(str(path), error)

    def _flush(self) -> bool:
        self.timeout_id = 0
        paths, self.pending = self.pending, set()
        if paths and not self._closed:
            self.on_paths_changed(paths)
        return GLib.SOURCE_REMOVE

    def close(self) -> None:
        self._closed = True
        self._generation += 1
        if self.timeout_id:
            GLib.source_remove(self.timeout_id)
            self.timeout_id = 0
        for monitor in self.monitors.values():
            monitor.cancel()
        self.monitors.clear()

"""Read-only, depth-limited disk usage tree for Statistics (separate from media scanning)."""
from __future__ import annotations

from dataclasses import dataclass, field
import os
from pathlib import Path
import shutil
import stat
import threading
import time
from typing import Callable


MAX_VISIBLE_DEPTH = 3
PROGRESS_INTERVAL = 1.0


@dataclass
class StorageNode:
    name: str
    path: str
    apparent_bytes: int = 0
    files: int = 0
    children: list["StorageNode"] = field(default_factory=list)

    def records(self) -> list[dict[str, object]]:
        """Flatten visible nodes for durable JSON storage; deeper files aggregate at depth 3."""
        result = [{"name": self.name, "path": self.path,
                   "bytes": self.apparent_bytes, "files": self.files}]
        for child in sorted(self.children, key=lambda item: (item.name.casefold(), item.name)):
            result.extend(child.records())
        return result


@dataclass(frozen=True)
class StorageWalkResult:
    root: StorageNode
    disk_total: int
    disk_free: int
    directories: int
    files: int
    elapsed_seconds: float

    def payload(self, per_library: dict[str, dict[str, int]]) -> dict[str, object]:
        return {
            "nodes": self.root.records(),
            "apparent_bytes": self.root.apparent_bytes,
            "files": self.root.files,
            "disk_total": self.disk_total,
            "disk_free": self.disk_free,
            "per_library": per_library,
        }


class StorageWalkCancelled(Exception):
    """Raised when the Statistics storage walk is cancelled."""


class StorageWalkError(OSError):
    """A partial tree must not replace the last complete storage snapshot."""

    def __init__(self, error_count: int):
        self.error_count = error_count
        super().__init__(f"Could not read {error_count} path(s); the previous snapshot was kept.")


def walk_storage_tree(root: Path, *, progress: Callable[[dict[str, object]], None] | None = None,
                      cancel_event: threading.Event | None = None,
                      max_depth: int = MAX_VISIBLE_DEPTH) -> StorageWalkResult:
    """Walk all files without following symlinked directories or probing media.

    Nodes are materialized only through ``max_depth``. Files below that level roll up into
    their depth-limit ancestor. Hidden files and symlink file entries are included.
    """
    root = Path(root).expanduser()
    if max_depth < 0:
        raise ValueError("max_depth must be non-negative")
    try:
        root_mode = root.lstat().st_mode
    except OSError:
        raise
    if not stat.S_ISDIR(root_mode) or stat.S_ISLNK(root_mode):
        raise NotADirectoryError(str(root))

    started = time.monotonic()
    tree = StorageNode(root.name or str(root), str(root))
    # path, depth, visible node, visible ancestor chain
    pending: list[tuple[Path, int, StorageNode, tuple[StorageNode, ...]]] = [
        (root, 0, tree, (tree,))]
    directories = files = errors = 0
    last_report = 0.0

    def cancelled() -> None:
        if cancel_event is not None and cancel_event.is_set():
            raise StorageWalkCancelled()

    def report(current_path: str) -> None:
        nonlocal last_report
        if progress is None:
            return
        now = time.monotonic()
        if now - last_report < PROGRESS_INTERVAL and pending:
            return
        last_report = now
        try:
            progress({"directories": directories, "files": files, "bytes": tree.apparent_bytes,
                      "current_path": current_path, "errors": errors})
        except Exception:
            # A status callback must never turn a successful disk read into a failed snapshot.
            pass

    report(str(root))
    while pending:
        cancelled()
        directory, depth, node, ancestors = pending.pop()
        directories += 1
        try:
            with os.scandir(directory) as entries:
                for entry in entries:
                    cancelled()
                    try:
                        if entry.is_symlink():
                            # Symlinked directories are excluded without walking their targets;
                            # symlinked file entries are counted by their own apparent size.
                            if entry.is_dir(follow_symlinks=True):
                                continue
                            size = int(entry.stat(follow_symlinks=False).st_size)
                            files += 1
                            for ancestor in ancestors:
                                ancestor.apparent_bytes += size
                                ancestor.files += 1
                        elif entry.is_dir(follow_symlinks=False):
                            child_path = Path(entry.path)
                            child_depth = depth + 1
                            if child_depth <= max_depth:
                                child = StorageNode(entry.name, str(child_path))
                                node.children.append(child)
                                visible_node = child
                                visible_ancestors = ancestors + (child,)
                            else:
                                visible_node = node
                                visible_ancestors = ancestors
                            pending.append((child_path, child_depth, visible_node, visible_ancestors))
                        else:
                            size = int(entry.stat(follow_symlinks=False).st_size)
                            files += 1
                            for ancestor in ancestors:
                                ancestor.apparent_bytes += size
                                ancestor.files += 1
                    except OSError:
                        errors += 1
                    report(str(directory))
        except OSError:
            errors += 1
        report(str(directory))

    if errors:
        raise StorageWalkError(errors)
    try:
        usage = shutil.disk_usage(root)
    except OSError:
        raise
    elapsed = time.monotonic() - started
    if progress is not None:
        try:
            progress({"directories": directories, "files": files, "bytes": tree.apparent_bytes,
                      "current_path": str(root), "errors": 0, "complete": True})
        except Exception:
            pass
    return StorageWalkResult(tree, int(usage.total), int(usage.free), directories, files, elapsed)

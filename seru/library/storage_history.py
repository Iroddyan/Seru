"""Pure helpers for daily Theatre storage history and selected-window deltas."""
from __future__ import annotations

from datetime import datetime, timedelta
from pathlib import Path
from typing import Any


def _timestamp(snapshot: dict[str, Any]) -> datetime | None:
    try:
        value = datetime.fromisoformat(str(snapshot["taken_at"]))
    except (KeyError, TypeError, ValueError):
        return None
    return value.astimezone() if value.tzinfo is None else value


def snapshots_in_window(snapshots: list[dict[str, Any]], days: int,
                        now: datetime | None = None) -> list[dict[str, Any]]:
    """Return valid snapshots for the same-root history inside the selected time window."""
    now = now or datetime.now().astimezone()
    if now.tzinfo is None:
        now = now.astimezone()
    cutoff = now - timedelta(days=max(1, int(days)))
    valid = [(stamp, row) for row in snapshots if (stamp := _timestamp(row)) is not None
             and cutoff <= stamp <= now]
    valid.sort(key=lambda item: item[0])
    return [row for _stamp, row in valid]


def size_change(delta: int) -> str:
    from ..presentation.cards import format_size
    sign = "+" if delta > 0 else "−" if delta < 0 else ""
    return sign + format_size(abs(delta))


def folder_changes(snapshots: list[dict[str, Any]], root: str, days: int,
                   now: datetime | None = None) -> tuple[int, dict[str, str]]:
    """Compare complete snapshots of one root, using elapsed local calendar days."""
    history = snapshots_in_window([row for row in snapshots if row.get("root") == root], days, now)
    if len(history) < 2:
        return 0, {}
    first, latest = history[0], history[-1]
    span = (_timestamp(latest).astimezone().date() - _timestamp(first).astimezone().date()).days
    if span <= 0:
        return 0, {}
    prior = {node["path"]: node["bytes"] for node in first["payload"].get("nodes", [])}
    changes = {}
    for node in latest["payload"].get("nodes", []):
        path = node["path"]
        if path == root or Path(root) not in Path(path).parents:
            continue
        delta = int(node["bytes"]) - int(prior.get(path, 0))
        changes[path] = size_change(delta)
    return span, changes


def deltas_for_top_level(snapshots: list[dict[str, Any]], root: str, days: int,
                         now: datetime | None = None) -> dict[str, str]:
    """Retain the original one-line summary API for direct Theatre children."""
    span, changes = folder_changes(snapshots, root, days, now)
    unit = "day" if span == 1 else "days"
    return {path: f"{value} in {span} {unit}" for path, value in changes.items()
            if str(Path(path).parent) == root}


def sparkline_values(snapshots: list[dict[str, Any]], days: int,
                     now: datetime | None = None) -> list[int]:
    """Theatre apparent-byte totals for the selected interval."""
    return [int(row["payload"].get("apparent_bytes", 0))
            for row in snapshots_in_window(snapshots, days, now)]


def snapshot_is_stale(snapshots: list[dict[str, Any]], root: str,
                      now: datetime | None = None) -> bool:
    """Scan when this root has no snapshot or its last complete walk is over 24 hours old."""
    now = now or datetime.now().astimezone()
    if now.tzinfo is None:
        now = now.astimezone()
    matching = [row for row in snapshots if str(row.get("root")) == str(root)]
    if not matching:
        return True
    timestamped = [(stamp, row) for row in matching if (stamp := _timestamp(row)) is not None]
    if not timestamped:
        return True
    stamp, _row = max(timestamped, key=lambda item: item[0])
    return now - stamp > timedelta(hours=24)


def last_scanned_label(taken_at: str | None) -> str:
    if not taken_at:
        return "Not scanned yet"
    try:
        value = datetime.fromisoformat(taken_at)
        return value.astimezone().strftime("Storage scanned · %-d %b %Y · %H:%M")
    except (TypeError, ValueError):
        return "Storage scanned (time unavailable)"


def _outer_folders(payload: dict[str, Any], name: str) -> list[dict[str, Any]]:
    """Select each visible subtree once, even when a child precedes its parent."""
    matches = {}
    for node in payload.get("nodes", []):
        if not node.get("path"):
            continue
        path = Path(node["path"])
        if path.name.casefold() == name:
            matches[path] = node
    return [node for path, node in matches.items() if not any(p in matches for p in path.parents)]


def archive_nodes(payload: dict[str, Any]) -> list[dict[str, Any]]:
    """Archive is already part of Theatre. Its size must never be added again."""
    return _outer_folders(payload, "archive")


def reclaimable_bytes(payload: dict[str, Any]) -> int:
    return sum(int(node.get("bytes", 0)) for node in _outer_folders(payload, "trash(bin)"))


def storage_samples(snapshots: list[dict[str, Any]], root: str, days: int, *,
                    archive: bool = False, now: datetime | None = None) -> list[tuple[datetime, int]]:
    """Keep actual sample spacing. An absent Archive reading is not a zero-byte folder."""
    matching = [row for row in snapshots if row.get("root") == root]
    samples = []
    for row in snapshots_in_window(matching, days, now):
        stamp = _timestamp(row)
        payload = row["payload"]
        if archive:
            nodes = archive_nodes(payload)
            if not nodes:
                continue
            size = sum(int(node.get("bytes", 0)) for node in nodes)
        else:
            size = payload.get("apparent_bytes")
        if stamp is not None and size is not None:
            samples.append((stamp, int(size)))
    return samples

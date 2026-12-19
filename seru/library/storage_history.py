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


def format_storage_delta(current: int, previous: int, elapsed_seconds: float) -> str:
    """Human-readable signed apparent-size delta for a top-level Theatre directory."""
    from ..presentation.cards import format_size

    delta = int(current) - int(previous)
    sign = "+" if delta >= 0 else "−"
    days = max(1, round(max(0.0, elapsed_seconds) / 86400))
    unit = "day" if days == 1 else "days"
    return f"{sign}{format_size(abs(delta))} in {days} {unit}"


def deltas_for_top_level(snapshots: list[dict[str, Any]], root: str, days: int,
                         now: datetime | None = None) -> dict[str, str]:
    """Deltas for each current top-level directory, relative to the oldest selected sample."""
    history = snapshots_in_window(snapshots, days, now)
    if len(history) < 2:
        return {}
    first, latest = history[0], history[-1]
    first_nodes = {str(node.get("path")): node for node in first["payload"].get("nodes", [])}
    latest_nodes = {str(node.get("path")): node for node in latest["payload"].get("nodes", [])}
    root_path = str(root)
    latest_time, first_time = _timestamp(latest), _timestamp(first)
    if latest_time is None or first_time is None:
        return {}
    result: dict[str, str] = {}
    for path, node in latest_nodes.items():
        if str(Path(path).parent) != root_path:
            continue
        prior = first_nodes.get(path, {})
        result[path] = format_storage_delta(int(node.get("bytes", 0)),
                                            int(prior.get("bytes", 0)),
                                            (latest_time - first_time).total_seconds())
    return result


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
        return value.astimezone().strftime("Last scanned %b %-d, %Y · %H:%M")
    except (TypeError, ValueError):
        return "Last scanned (time unavailable)"

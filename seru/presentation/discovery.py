"""Home discovery labels. SQLite discovery times are UTC."""
from collections import defaultdict
from datetime import datetime, timezone

from .story_units import episode_unit_labels


def arrival_text(stamp, now):
    added = datetime.fromisoformat(stamp).replace(tzinfo=timezone.utc)
    days = (now.astimezone().date() - added.astimezone().date()).days
    if days > 0:
        return "Yesterday" if days == 1 else f"{days} days ago"
    minutes = int((now - added).total_seconds() // 60)
    if minutes < 1:
        return "Just now"
    value, unit = (minutes, "minute") if minutes < 60 else (minutes // 60, "hour")
    return f"{value} {unit}{'s' if value != 1 else ''} ago"


def episode_summary(arrivals):
    from ..library.summary import _ranges

    grouped = defaultdict(list)
    keys = sorted(arrivals)
    labels = episode_unit_labels([arrivals[key] for key in keys])
    for (season, number), label in zip(keys, labels):
        grouped[label if season or label != "Specials / Unsorted" else None].append(number)
    lines = []
    for unit, numbers in grouped.items():
        prefix = f"{unit} · " if unit else ""
        lines.append(f"{prefix}Episode{'s' if len(numbers) > 1 else ''} {_ranges(numbers)}")
    return "  •  ".join(lines)

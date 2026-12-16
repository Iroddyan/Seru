"""Presentation helpers for recorded playback, independent of launch history."""
from __future__ import annotations

from collections.abc import Mapping


def format_time(milliseconds: int) -> str:
    seconds = max(0, milliseconds) // 1000
    hours, remaining = divmod(seconds, 3600)
    minutes, seconds = divmod(remaining, 60)
    return f"{hours}:{minutes:02d}:{seconds:02d}" if hours else f"{minutes}:{seconds:02d}"


def progress_description(progress: Mapping[str, object] | None) -> str:
    if not progress:
        return "No saved progress"
    if progress.get("item_kind") == "movie":
        item = str(progress.get("movie_title") or "Movie")
    else:
        episode = progress.get("episode_number")
        season = progress.get("season_number")
        end = progress.get("episode_end_number")
        item = f"Episode {episode}" if episode else "Episode"
        if episode and end and end != episode:
            item += f"–{end}"
        if season:
            item = f"Season {season} · {item}"
    position = progress.get("position_ms")
    duration = progress.get("duration_ms")
    if progress.get("completed"):
        state = "Finished"
    elif position is None:
        state = "Position unknown"
    else:
        state = format_time(int(position))
        if duration:
            state += f" / {format_time(int(duration))}"
    if not progress.get("available"):
        state += " · File unavailable"
    return f"{item} · {state}"

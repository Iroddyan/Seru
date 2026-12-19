"""Presentation helpers for recorded playback, independent of launch history."""
from __future__ import annotations

from collections.abc import Mapping

from ..presentation.watch_state import COMPLETE_FRACTION, RESUME_MIN_SECONDS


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
        state += " · Files moved or archived"
    return f"{item} · {state}"


def progress_caption(progress: Mapping[str, object] | None, item_label: str | None = None) -> str:
    """Compact Watching caption without implying episode completion history."""
    if not progress:
        return "No saved progress"
    if item_label:
        item = item_label
    elif progress.get('item_kind') == 'movie':
        item = 'Movie'
    else:
        episode = progress.get('episode_number')
        item = f'Episode {episode}' if episode is not None else 'Episode'
        end = progress.get('episode_end_number')
        if end is not None and end != episode:
            item += f'–{end}'
    if progress.get('completed'):
        state = 'Finished'
    elif progress.get('position_ms') is None:
        state = 'Position unknown'
    else:
        state = format_time(int(progress['position_ms']))
        if progress.get('duration_ms'):
            state += ' of ' + format_time(int(progress['duration_ms']))
    if not progress.get('available'):
        state += ' · Files moved or archived'
    return f'{item} · {state}'


def in_progress(progress: Mapping[str, object] | None) -> bool:
    if not progress or progress.get('completed'):
        return False
    position, duration = progress.get('position_ms'), progress.get('duration_ms')
    if position is None or int(position) < RESUME_MIN_SECONDS * 1000:
        return False
    return not (duration and int(duration) > 0 and int(position) / int(duration) >= COMPLETE_FRACTION)

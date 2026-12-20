"""Presentation helpers for recorded playback, independent of launch history."""
from __future__ import annotations

from collections.abc import Mapping
from dataclasses import replace
from pathlib import Path

from ..presentation.watch_state import COMPLETE_FRACTION, RESUME_MIN_SECONDS


def display_playback_progress(progress, action, snapshot, identity):
    """Use the live position only for the exact active title and resolved file."""
    session_identity = getattr(snapshot, 'title_ref', None)
    if (action is None or action.kind not in {'playing', 'paused'} or action.current_file is None
            or getattr(snapshot, 'state', None) != action.kind
            or not isinstance(session_identity, (tuple, list))
            or tuple(session_identity) != tuple(identity)):
        return progress, action
    file = action.current_file
    media_path = getattr(snapshot, 'media_path', None)
    episode_ref = getattr(snapshot, 'episode_ref', None)
    same_path = (media_path is not None and file.get('root_path') is not None
                 and file.get('relative_path') is not None
                 and str(Path(str(file['root_path'])) / str(file['relative_path'])) == str(media_path))
    same_episode = (media_path is None and episode_ref is not None
                    and file.get('episode_id') == episode_ref)
    if not (same_path or same_episode):
        return progress, action
    current = {key: file.get(key) for key in
               ('item_kind', 'season_number', 'episode_number', 'episode_end_number', 'movie_title')}
    current.update(position_ms=getattr(snapshot, 'position_ms', None),
                   duration_ms=getattr(snapshot, 'duration_ms', None), completed=False, available=True)
    return current, replace(action, progress_matches_current=True)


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

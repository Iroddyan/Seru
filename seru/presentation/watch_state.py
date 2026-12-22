"""Pure playback and effective watched-state rules shared by title surfaces."""
from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
import re

from .story_units import episode_unit_labels
from ..metadata.episode_coverage import LIMIT, Policy, expectations, is_extra, number_ranges


RESUME_MIN_SECONDS = 30
COMPLETE_FRACTION = 0.95


@dataclass(frozen=True)
class Action:
    """A playback choice and the indexed file it targets, when applicable."""

    kind: str
    label: str
    file: Mapping[str, object] | None = None
    warning: str | None = None


@dataclass(frozen=True)
class NextAction:
    """The one playback and watch-state interpretation used across Seru."""

    kind: str
    watch_state: str
    watch_detail: str
    status: str | None
    primary: Action | None
    secondary: tuple[Action, ...]
    current_file: Mapping[str, object] | None = None
    next_file: Mapping[str, object] | None = None
    current_label: str | None = None
    progress_matches_current: bool = False
    next_label: str | None = None
    series_status: str | None = None


def _value(source: object, name: str, default=None):
    return source.get(name, default) if isinstance(source, Mapping) else getattr(source, name, default)


def _identity(title: Mapping[str, object]) -> tuple[object, object]:
    identity = title.get("identity")
    return tuple(identity) if identity is not None else (title.get("library_type"), title.get("title_key"))


def _token(source: Mapping[str, object], names: Sequence[str]) -> tuple[object, ...] | None:
    values = tuple(source.get(name) for name in names)
    return values if all(value is not None for value in values) else None


_FILE_TOKEN = ("device_id", "inode", "file_size", "modified_ns")
_PROGRESS_TOKEN = ("item_device_id", "item_inode", "item_file_size", "item_modified_ns")


def progress_file(files: Sequence[Mapping[str, object]], progress: Mapping[str, object] | None):
    """Resolve saved progress by the durable file fingerprint, never by path or row ID."""
    if not progress or progress.get("available") is False:
        return None
    wanted = _token(progress, _PROGRESS_TOKEN)
    if wanted is None:
        return None
    matches = [file for file in files if _token(file, _FILE_TOKEN) == wanted]
    return matches[0] if len(matches) == 1 else None


def effective_file_state(file: Mapping[str, object], progress: Mapping[str, object] | None) -> str:
    """Return watched, in_progress, or unwatched for a single indexed file."""
    location = str(file.get("location_id", ""))
    if not location.startswith("unwatched:"):
        return "watched"
    if progress_file((file,), progress) is None:
        return "unwatched"
    if bool(progress.get("completed")):
        return "watched"
    position, duration = progress.get("position_ms"), progress.get("duration_ms")
    if position is not None and duration and int(duration) > 0:
        if int(position) / int(duration) >= COMPLETE_FRACTION:
            return "watched"
    if position is not None and int(position) >= RESUME_MIN_SECONDS * 1000:
        return "in_progress"
    return "unwatched"


def _episode_label(file: Mapping[str, object] | None, unit: str | None = None) -> str:
    if file is None:
        return "Movie"
    if file.get("is_movie") or file.get("item_kind") == "movie":
        return str(file.get("movie_title") or "Movie")
    number = file.get("episode_number")
    if number is None:
        item = "Episode"
    else:
        item = f"Episode {int(number)}"
        end = file.get("episode_end_number")
        if end not in (None, number):
            item += f"–{int(end)}"
    return f"{item} of {unit}" if unit else item


def _sort_key(file: Mapping[str, object]):
    relative = str(file.get("relative_path", ""))
    natural_path = tuple((0, int(token)) if token.isdigit() else (1, token.casefold())
                         for token in re.split(r"(\d+)", relative))
    parent = str(Path(relative).parent)
    natural_parent = tuple((0, int(token)) if token.isdigit() else (1, token.casefold())
                           for token in re.split(r"(\d+)", parent))
    season = 1_000_000 if file.get("is_movie") or file.get("item_kind") == "movie" \
        else int(file.get("season_number") or 0)
    return (season, natural_parent, int(file.get("episode_number") or 0),
            int(file.get("episode_end_number") or 0), natural_path)


def _following_episode(files, current, units):
    """Prefer episode order within a story unit, even across folders or encodes."""
    unit = units[id(current)]
    index = next(i for i, file in enumerate(files) if file is current)
    following = files[index + 1:]
    number = current.get("episode_number")
    if unit is None or number is None:
        return next(iter(following), None)
    end = current.get("episode_end_number") or number
    same = [f for f in files if units[id(f)] == unit and (f.get("episode_number") or 0) > end]
    if same:
        return min(same, key=lambda f: f["episode_number"])
    return next((f for f in following if units[id(f)] != unit or f.get("episode_number") is None), None)


def _gap_warning(current, following, units, identity):
    """Never infer a missing episode across a change of season, cour or named arc."""
    first, second = units[id(current)], units[id(following)]
    if (not first or not second or is_extra(current) or is_extra(following)
            or current.get("needs_review") or following.get("needs_review")):
        return None
    policy = current.get("coverage_policy", Policy())
    library, key = identity
    mode = policy.effective(library, key)
    if first != second:
        if mode != "all":
            return None
        # A skipped numbered unit is knowable even without a season episode count.
        left = re.fullmatch(r"(Season|Cour) (\d+)", first)
        right = re.fullmatch(r"(Season|Cour) (\d+)", second)
        if left and right and left[1] == right[1] and int(right[2]) > int(left[2]) + 1:
            return f"Numbering jumps from {first} to {second}."
        return None
    end = current.get("episode_end_number") or current.get("episode_number")
    start = following.get("episode_number")
    if not end or not start or start <= end + 1:
        return None
    if not 0 < end < start <= LIMIT:
        return None
    missing = set(range(end + 1, start))
    if mode != "all":
        expected, _, _ = expectations(library, key, policy, {})
        season = current.get("season_number")
        if None in expected and season in (None, 1):
            season = None
        elif season is None and set(expected) == {1}:
            season = 1
        missing.intersection_update(expected.get(season, ()))
    if not missing:
        return None
    if len(missing) == 1:
        return f"Episode {min(missing)} is unavailable."
    return f"Episodes {number_ranges(missing)} are unavailable."


def _watch_state(files: Sequence[Mapping[str, object]], progress: Mapping[str, object] | None,
                 unit_labels: Mapping[int, str | None]):
    if not files:
        return "Unwatched", ""
    states = {id(file): effective_file_state(file, progress) for file in files}
    values = set(states.values())
    if values == {"watched"}:
        return "Watched", ""
    watched = [file for file in files if states[id(file)] == "watched"]
    if watched:
        watched_units = []
        by_unit: dict[str, list[Mapping[str, object]]] = {}
        for file in files:
            if unit := unit_labels[id(file)]:
                by_unit.setdefault(unit, []).append(file)
        for unit, unit_files in by_unit.items():
            unit_states = {states[id(file)] for file in unit_files}
            if unit_states == {"watched"}:
                watched_units.append(f"{unit} watched")
            elif "watched" in unit_states or "in_progress" in unit_states:
                watched_units.append(f"{unit} partially watched")
        detail = "; ".join(watched_units)
        return "Partially watched", detail or "Some files watched"
    if "in_progress" in values:
        return "In progress", ""
    return "Unwatched", ""


def _first_to_watch(files: Sequence[Mapping[str, object]],
                    progress: Mapping[str, object] | None) -> Mapping[str, object] | None:
    """The first file not yet watched, or the first file when everything is watched."""
    for file in files:
        if effective_file_state(file, progress) != "watched":
            return file
    return files[0] if files else None


def _play_action(first: Mapping[str, object], target: Mapping[str, object] | None,
                 units: Mapping[int, str]) -> Action:
    """Plain "Play" when it starts the title's first file, else name what it will play."""
    if target is None or target is first:
        return Action("play", "Play", first)
    return Action("play", f"Play {_episode_label(target, units.get(id(target)))}", target)


def format_time(milliseconds: int | None) -> str:
    seconds = max(0, int(milliseconds or 0)) // 1000
    hours, remaining = divmod(seconds, 3600)
    minutes, seconds = divmod(remaining, 60)
    return f"{hours}:{minutes:02d}:{seconds:02d}" if hours else f"{minutes}:{seconds:02d}"


def resume_position_ms(title: Mapping[str, object], file: Mapping[str, object],
                       progress: Mapping[str, object] | None, session_state: object | None) -> int:
    """Use a live paused position only for the same title and the same file."""
    session_title = _value(session_state, "title_ref")
    try:
        same_title = session_title is not None and tuple(session_title) == _identity(title)
    except TypeError:
        same_title = False
    path = _value(session_state, "media_path")
    if path is not None:
        same_file = str(path) == str(Path(str(file.get("root_path", ""))) /
                                     str(file.get("relative_path", "")))
    else:
        episode_ref = _value(session_state, "episode_ref")
        same_file = episode_ref is not None and episode_ref == file.get("episode_id")
    position = _value(session_state, "position_ms")
    if same_title and same_file and _value(session_state, "state") == "paused" and position is not None:
        return max(0, int(position))
    if progress_file((file,), progress) is not None:
        return max(0, int((progress or {}).get("position_ms") or 0))
    return 0


def next_action(title: Mapping[str, object], files: Sequence[Mapping[str, object]],
                progress: Mapping[str, object] | None, session_state: object | None,
                *, window_active: bool = True) -> NextAction:
    """Resolve a title's display state and playback actions without side effects."""
    files = tuple(file for file in files if file.get("available", True))
    units = {id(file): label for file, label in zip(files, episode_unit_labels(files))}
    files = tuple(sorted(files, key=_sort_key))
    watch_state, watch_detail = _watch_state(files, progress, units)
    identity = _identity(title)

    session_title = _value(session_state, "title_ref")
    state = str(_value(session_state, "state", "none"))
    session_matches = session_title is not None and tuple(session_title) == identity
    session_file = None
    if session_matches:
        media_path = _value(session_state, "media_path")
        if media_path is not None:
            wanted = str(media_path)
            session_file = next((file for file in files
                                 if str(Path(str(file.get("root_path", ""))) /
                                        str(file.get("relative_path", ""))) == wanted), None)
        if session_file is None:
            episode_ref = _value(session_state, "episode_ref")
            session_file = next((file for file in files if file.get("episode_id") == episode_ref), None)
        if state == "playing" and session_file is not None:
            current_label = _episode_label(session_file, units.get(id(session_file)))
            status = f"Playing {current_label}"
            return NextAction("playing", watch_state, watch_detail, status, None, (),
                              session_file, None, current_label,
                              progress_file(files, progress) is session_file)
        if state == "paused" and session_file is not None:
            position = _value(session_state, "position_ms")
            duration = _value(session_state, "duration_ms")
            current_label = _episode_label(session_file, units.get(id(session_file)))
            status = f"Paused, {current_label}, {format_time(position)}"
            if duration:
                status += f" / {format_time(duration)}"
            primary = Action("resume", "Resume", session_file) if window_active else None
            return NextAction("paused", watch_state, watch_detail, status, primary, (),
                              session_file, None, current_label,
                              progress_file(files, progress) is session_file)

    current = progress_file(files, progress)
    first = files[0] if files else None
    # Play starts the first file still to watch, so a title with watched seasons and a new
    # unwatched one starts at the new one instead of at Season 1 Episode 1.
    target = _first_to_watch(files, progress)
    if current is None or progress is None:
        primary = _play_action(first, target, units) if first else None
        return NextAction("unplayed", watch_state, watch_detail, None, primary, (), target, None,
                          _episode_label(target, units.get(id(target))) if target else None, False)

    position = progress.get("position_ms")
    duration = progress.get("duration_ms")
    complete = bool(progress.get("completed")) or bool(
        position is not None and duration and int(duration) > 0
        and int(position) / int(duration) >= COMPLETE_FRACTION)
    current_label = _episode_label(current, units.get(id(current)))
    following = _following_episode(files, current, units)
    following_label = _episode_label(following, units[id(following)]) if following is not None else None
    warning = _gap_warning(current, following, units, identity) if following is not None else None
    if complete:
        status = f"Finished {current_label}"
        if current.get("item_kind") == "movie" or current.get("is_movie"):
            return NextAction("finished", watch_state, watch_detail, status,
                              Action("replay", "Replay", current), (), current, None, current_label, True)
        series = title.get("series")
        if following is not None and not (series and series.status):
            status += f" · Next up: {following_label}"
            if warning:
                status += f" · {warning}"
            return NextAction("finished_next", watch_state, watch_detail, status,
                              Action("play_next", f"Play {following_label}", following, warning),
                              (Action("replay", f"Replay {current_label}", current),),
                              current, following, current_label, True, following_label)
        return NextAction("finished", watch_state, watch_detail, status,
                          Action("replay_start", "Replay from start", first), (), current,
                          None, current_label, True, series_status=series.status if series else None)

    if position is not None and int(position) >= RESUME_MIN_SECONDS * 1000:
        item = _episode_label(current, units.get(id(current)))
        status = f"Last played was {item}"
        secondary = [Action("start_over", "Start Over", current)]
        if following is not None and current.get("item_kind") != "movie" and not current.get("is_movie"):
            secondary.append(Action("play_next", "Jump to next episode", following, warning))
        movie = current.get("item_kind") == "movie" or current.get("is_movie")
        return NextAction("continue", watch_state, watch_detail, status,
                          Action("resume" if movie else "continue", "Resume" if movie else "Continue", current),
                          tuple(secondary), current, following, current_label, True, following_label)

    primary = _play_action(first, target, units) if first else None
    current_label = _episode_label(current, units.get(id(current))) if current is not None else None
    return NextAction("unplayed", watch_state, watch_detail, None, primary, (), current,
                      None, current_label, current is not None)


def season_totals(payload):
    """Use known provider totals as a check against incomplete local seasons."""
    rows = (payload or {}).get("seasons")
    if not isinstance(rows, list):
        return {}
    return {s["season_number"]: s["episode_count"] for s in rows
            if isinstance(s, dict) and isinstance(s.get("season_number"), int)
            and isinstance(s.get("episode_count"), int) and s["episode_count"] > 0}


def _compact_item(label):
    episode, _, unit = (label or "").partition(" of ")
    number = episode.removeprefix("Episode ")
    if number == episode:
        return label or ""
    if re.fullmatch(r"Season \d+", unit):
        return f"S{unit[7:]}E{number}"
    return f"{unit} E{number}".strip()


def _completed_season(action, files, totals):
    """Describe a season boundary, never write inferred history for individual files."""
    # An all-Watched group followed by the first Unwatched episode can also
    # establish a boundary without any saved playback checkpoint.
    from_folders = action.kind == "unplayed"
    following = action.current_file if from_folders else action.next_file
    if from_folders:
        if not following or following.get("episode_number") != 1:
            return ""
        season = (following.get("season_number") or 0) - 1
        end = None
    else:
        file = action.current_file
        season = file.get("season_number")
        end = file.get("episode_end_number") or file.get("episode_number")
        if not end or end <= 0 or not (action.current_label or "").endswith(f" of Season {season}"):
            return ""
    if not season or season < 1:
        return ""
    unit = f"Season {season}"
    # With only a current-item checkpoint, a local run must be continuous
    # from E1 through the finale. Collapse alternate encodes and double episodes.
    intervals = []
    for entry, label in zip(files, episode_unit_labels(files)):
        if label != unit:
            continue
        start = entry.get("episode_number")
        if not start or entry.get("available") is False:
            return ""
        if from_folders and effective_file_state(entry, None) != "watched":
            return ""
        intervals.append((start, entry.get("episode_end_number") or start))
    through = 0
    for start, stop in sorted(intervals):
        if start > through + 1 or stop < start:
            return ""
        through = max(through, stop)
    if from_folders:
        end = through
    if not through or through != end or totals.get(season, end) != end:
        return ""
    # Reaching the last available file of an ongoing show is only "caught up"
    # unless a known season total or an actual transition supports completion.
    if season not in totals and not (
            following and following.get("season_number") == season + 1
            and following.get("episode_number") == 1) and action.watch_state != "Watched":
        return ""
    return f"S{season} complete ({end}/{end})"


def detail_watch_line(action, files, totals):
    """Return non-repeating tag, secondary text and status for the detail hero."""
    if action.kind in {"playing", "paused"}:
        return "", "", action.status or ""
    if action.kind == "continue":
        return "In progress", "", action.status or ""
    if action.kind not in {"finished_next", "finished"}:
        if action.watch_state == "Partially watched":
            summary = _completed_season(action, files, totals)
            if summary:
                summary += f" · Next: {_compact_item(action.current_label)}"
            return "In progress", "", summary
        return action.watch_state, "", action.status or ""
    if action.current_file.get("is_movie") or action.current_file.get("item_kind") == "movie":
        return "Finished", "", ""
    summary = _completed_season(action, files, totals) or f"Finished {_compact_item(action.current_label)}"
    if action.kind == "finished_next" and action.next_file and action.next_file.get("available", True):
        items = [summary, (action.primary.warning or "").rstrip("."), f"Next: {_compact_item(action.next_label)}"]
        return "In progress", "", " · ".join(filter(None, items))
    return "Episode finished", "", _compact_item(action.current_label)

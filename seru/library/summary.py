"""The line under a title's name on the Downloads & Unwatched cards.

Pure functions over file rows, so they can be checked without GTK. Each row describes
one indexed file of a title, from either side of the library: `unwatched`,
`relative_path`, `episode_id`, `season_number`, `episode_number`,
`episode_end_number`, `movie_id`, `width` and `height`.
"""
from __future__ import annotations

import re
from collections import defaultdict
from collections.abc import Iterable, Mapping
from functools import lru_cache
from posixpath import dirname
from pathlib import PurePosixPath

from .parser import cour_episode_range

_COUR = re.compile(r"\bcour\s*0*(\d+)\b", re.I)
_ARC = re.compile(r"\b(arc|saga)\b", re.I)

# (kind, number): ("season", 2), ("cour", 3), or ("flat", 0) for episodes that have
# neither, such as arc folders with absolute numbering.
_Group = tuple[str, int]


def _plural(count: int, word: str) -> str:
    return f"{count} {word}{'' if count == 1 else 's'}"


def _ranges(numbers: Iterable[int]) -> str:
    """{1, 2, 3, 5} -> "1–3, 5"."""
    runs: list[list[int]] = []
    for number in sorted(numbers):
        if runs and number == runs[-1][1] + 1:
            runs[-1][1] = number
        else:
            runs.append([number, number])
    return ", ".join(str(first) if first == last else f"{first}–{last}" for first, last in runs)


def _classify(row: Mapping[str, object]) -> tuple[_Group, str | None, tuple[int, int] | None]:
    """The group an episode file belongs to, its arc folder, and a cour's stated range."""
    return _classify_folder(dirname(str(row["relative_path"])), row["season_number"])


@lru_cache(maxsize=256)
def _classify_folder(parent: str, season: int | None) -> tuple[_Group, str | None, tuple[int, int] | None]:
    # The first folder is the show itself ("Vinland Saga" is not a saga folder).
    folders = PurePosixPath(parent).parts[1:]
    for folder in folders:
        match = _COUR.search(folder)
        if match and (season is None or int(match.group(1)) == season):
            return ("cour", int(match.group(1))), None, cour_episode_range(folder)
    if season is not None:
        return ("season", int(season)), None, None
    arc = next((folder for folder in folders if _ARC.search(folder)), None)
    return ("flat", 0), arc, None


def show_line(rows: Iterable[Mapping[str, object]], *, displayed_count: int | None = None) -> str:
    """Describe the unwatched part of a show, e.g. "S2–S3 · 25 episodes".

    Seasons and cours are named by number, arcs and sagas are counted. A season (or
    cour) that is only partly here also lists its episode numbers, so a gap filler or
    a mid-season continuation shows without opening the title. Without a reliable
    episode total, missing episodes after the last file cannot be detected.
    """
    unwatched: dict[object, _Group] = {}
    mine: defaultdict[_Group, set[int]] = defaultdict(set)
    known: defaultdict[_Group, set[int]] = defaultdict(set)
    limits: dict[_Group, tuple[int, int]] = {}
    unnumbered: set[object] = set()
    arcs: set[str] = set()
    movies: set[object] = set()
    for row in rows:
        if row["episode_id"] is None:
            if row["unwatched"] and row["movie_id"] is not None:
                movies.add(row["movie_id"])
            continue
        group, arc, stated = _classify(row)
        if stated:
            limits[group] = stated
        numbers: range = range(0)
        first = row["episode_number"]
        if first is not None:
            last = row["episode_end_number"] or first
            numbers = range(int(first), max(int(first), int(last)) + 1)
        known[group].update(numbers)
        if not row["unwatched"]:
            continue
        unwatched[row["episode_id"]] = group
        mine[group].update(numbers)
        if not numbers:
            unnumbered.add(row["episode_id"])
        if arc:
            arcs.add(arc)

    def is_whole(group: _Group) -> bool:
        numbers = sorted(mine[group])
        if not numbers:
            return True
        if numbers[-1] - numbers[0] + 1 != len(numbers):
            return False
        if group in limits:
            first, last = limits[group]
            return numbers[0] <= first and numbers[-1] >= last
        # A season may start at 0 or 1, or carry on the previous season's numbering.
        previous = known.get((group[0], group[1] - 1))
        starts = numbers[0] <= 1 or bool(previous) and numbers[0] == max(previous) + 1
        return starts and numbers[-1] == max(known[group])

    # Season 0 holds specials: they count as episodes but are not listed as a season.
    present = set(unwatched.values())
    numbered = sorted(group for group in present if group[0] != "flat" and group[1] > 0)
    arc_text = ""
    if arcs:
        word = "Saga" if all(_ARC.findall(name)[-1].casefold() == "saga" for name in arcs) else "Arc"
        arc_text = _plural(len(arcs), word)

    parts: list[str] = []
    only = next(iter(present)) if len(present) == 1 else None
    alone = only is not None and not unnumbered and (only in numbered or only[0] == "flat")
    if alone and not arcs:
        # One season, cour or plain list: its episode numbers fit on the line.
        if only in numbered:
            parts.append(f"S{only[1]}" if only[0] == "season" else f"Cour {only[1]}")
        parts.append(f"Episode{'' if len(mine[only]) == 1 else 's'} {_ranges(mine[only])}")
    else:
        for kind, prefix, joined in (("season", "S", "S"), ("cour", "Cour ", "")):
            tokens: list[str] = []
            run: list[int] = []

            def close_run() -> None:
                if run:
                    tokens.append(f"{prefix}{run[0]}" if len(run) == 1
                                  else f"{prefix}{run[0]}–{joined}{run[-1]}")
                    run.clear()

            for group in (group for group in numbered if group[0] == kind):
                number = group[1]
                if not is_whole(group):
                    close_run()
                    tokens.append(f"{prefix}{number} E{_ranges(mine[group])}")
                    continue
                if run and number != run[-1] + 1:
                    close_run()
                run.append(number)
            close_run()
            if tokens:
                parts.append(", ".join(tokens))
        flat = ("flat", 0)
        flat_partial = flat in present and not is_whole(flat)
        if arc_text:
            parts.append(arc_text)
        if flat_partial:
            parts.append(f"Episodes {_ranges(mine[flat])}" if present == {flat} and not unnumbered
                         else f"E{_ranges(mine[flat])}")
        if unwatched and len(unwatched) != displayed_count and not (flat_partial and present == {flat} and not unnumbered):
            parts.append(_plural(len(unwatched), "episode"))
    if movies:
        parts.append(_plural(len(movies), "Movie"))
    return " · ".join(parts)


def resolution_label(width: int | None, height: int | None) -> str | None:
    """The usual name for a video size: a cropped 1920×800 film is still "1080p"."""
    if not width or not height:
        return None
    for label, min_width, min_height in (("2160p", 3200, 1800), ("1440p", 2200, 1260),
                                         ("1080p", 1700, 960), ("720p", 1100, 650)):
        if width >= min_width or height >= min_height:
            return label
    if height >= 560:
        return "576p"
    if width >= 700 or height >= 440:
        return "480p"
    return f"{height}p"


def movie_line(year: int | None, rows: Iterable[Mapping[str, object]]) -> str:
    """"2026 · 1080p" for an unwatched movie; resolution only if the file has been read."""
    sizes = [(row["width"], row["height"]) for row in rows
             if row["unwatched"] and row["width"] and row["height"]]
    best = max(sizes, key=lambda size: size[0] * size[1], default=(None, None))
    return " · ".join(str(part) for part in (year, resolution_label(*best)) if part)

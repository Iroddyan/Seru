"""Shared episode and story-unit grouping rules for title presentation."""
from __future__ import annotations

import re
from functools import lru_cache
from os.path import dirname
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path


GroupKey = int | str  # a season number, a "story:..." key, or "movies"
MOVIES_KEY = "movies"
_STORY_WORD = re.compile(r"(?<![A-Za-z]-)\b(?:arc|cour|part)\b(?!-[A-Za-z])", re.IGNORECASE)


@dataclass(frozen=True)
class EpisodeLayout:
    """Drop-down choices, plus the choice each episode belongs to (same order as input)."""

    choices: list[tuple[GroupKey, str]]
    groups: list[GroupKey]

    @property
    def keys(self) -> list[GroupKey]:
        return [key for key, _label in self.choices]

    @property
    def needs_selector(self) -> bool:
        return len(self.choices) > 1

    def default_index(self, previous: GroupKey | None = None) -> int:
        for wanted in (previous, 1):
            if wanted in self.keys:
                return self.keys.index(wanted)
        return 0


def season_number(episode: Mapping[str, object]) -> int:
    return int(episode["season_number"] or 0)


def _find_story_folder(relative_path: str) -> tuple[str, tuple[str, ...]] | None:
    """The deepest arc/cour/part folder as (label, path of its parent folder)."""
    return _story_for_parent(dirname(relative_path))


# Only the folder names affect grouping. Bound the cache and never retain
# episode rows, provider data or GTK objects across library refreshes.
@lru_cache(maxsize=256)
def _story_for_parent(parent: str) -> tuple[str, tuple[str, ...]] | None:
    folders = Path(parent).parts
    for index in range(len(folders) - 1, -1, -1):
        label = re.sub(r"^\d+\s*[-_.]+\s*", "", folders[index]).strip()
        label = re.sub(r"\s*\(?S\d+\)?\s*$", "", label, flags=re.IGNORECASE).strip()
        if _STORY_WORD.search(label):
            return label, folders[:index]
    return None


def episode_story_group(relative_path: str) -> tuple[str, str] | None:
    """Return a named arc, cour, or part folder when the path includes one."""
    found = _find_story_folder(relative_path)
    if found is None:
        return None
    label = found[0]
    return f"story:{label.casefold()}", label


@lru_cache(maxsize=256)
def _season_kind(parent: str, season: int) -> str | None:
    for component in Path(parent).parts:
        match = re.search(r"\b(season|cours?)\s*0*(\d+)\b", component, flags=re.IGNORECASE)
        if match and int(match.group(2)) == season:
            return "Cour" if match.group(1).casefold().startswith("cour") else "Season"
    return None


def season_kinds(episodes: Sequence[Mapping[str, object]]) -> dict[int, str]:
    """Name each numbered group the way its folder does (Season or Cour)."""
    kinds: dict[int, str] = {}
    for episode in episodes:
        season = season_number(episode)
        if episode.get("is_movie") or season <= 0 or season in kinds:
            continue
        kind = _season_kind(dirname(str(episode["relative_path"])), season)
        if kind:
            kinds[season] = kind
    return kinds


def _repeated_story_keys(episodes: Sequence[Mapping[str, object]]) -> set[str]:
    """Story names reused by different seasons, e.g. a Part 1 under each season."""
    seasons_by_parent: dict[str, dict[tuple[str, ...], set[int]]] = {}
    for episode in episodes:
        if episode.get("is_movie"):
            continue
        found = _find_story_folder(str(episode["relative_path"]))
        if found is None:
            continue
        label, parent = found
        parents = seasons_by_parent.setdefault(f"story:{label.casefold()}", {})
        parents.setdefault(parent, set()).add(season_number(episode))
    return {key for key, parents in seasons_by_parent.items()
            if len({frozenset(seasons) for seasons in parents.values()}) > 1}


def build_episode_layout(episodes: Sequence[Mapping[str, object]]) -> EpisodeLayout:
    """Group files by the same Season/Cour/Arc/Part units shown on detail pages."""
    kinds = season_kinds(episodes)
    repeated = _repeated_story_keys(episodes)
    plain_seasons: set[int] = set()
    stories: dict[str, str] = {}
    groups: list[GroupKey] = []
    has_movies = False

    for episode in episodes:
        if episode.get("is_movie") or episode.get("item_kind") == "movie":
            has_movies = True
            groups.append(MOVIES_KEY)
            continue
        season = season_number(episode)
        story = episode_story_group(str(episode["relative_path"]))
        if story is None:
            plain_seasons.add(season)
            groups.append(season)
            continue
        key, label = story
        if key in repeated:
            prefix = f"{kinds.get(season, 'Season')} {season}" if season else "Specials / Unsorted"
            key, label = f"{key}:{season}", f"{prefix} · {label}"
        stories[key] = label
        groups.append(key)

    choices: list[tuple[GroupKey, str]] = [
        (season, f"{kinds.get(season, 'Season')} {season}" if season else "Specials / Unsorted")
        for season in sorted(plain_seasons)
    ]
    choices.extend(stories.items())
    if has_movies:
        choices.append((MOVIES_KEY, "Movies"))
    return EpisodeLayout(choices, groups)


def episode_unit_labels(episodes: Sequence[Mapping[str, object]]) -> list[str | None]:
    """Return each file's title-specific unit label using the shared detail layout."""
    layout = build_episode_layout(episodes)
    labels = dict(layout.choices)
    return [None if group == MOVIES_KEY else labels.get(group) for group in layout.groups]

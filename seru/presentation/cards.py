"""Offline title-card data and artwork contracts, independent of any renderer.

Counts are distinct indexed episodes/films, never media-file counts. Callers
resolve the correct title/provider match before passing cached metadata here.
"""
from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, replace
from datetime import date
import json
import math
from pathlib import PurePath
import re
from types import MappingProxyType
from typing import Literal

from .wording import UNKNOWN_YEAR

TitleKind = Literal["series", "movie"]
YearSource = Literal["override", "provider", "index", "filename", "unknown"]


def _valid_year(value: object) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, str) and re.fullmatch(r"[0-9]{4}", value.strip()):
        value = int(value.strip())
    return value if isinstance(value, int) and 1800 <= value <= 2199 else None


def _date_year(value: object) -> int | None:
    if isinstance(value, Mapping):  # AniList's possibly partial startDate
        return _valid_year(value.get("year"))
    if not isinstance(value, str):
        return None
    try:
        return _valid_year(date.fromisoformat(value).year)
    except ValueError:
        return None


@dataclass(frozen=True)
class ReleaseYear:
    value: int | None = None
    source: YearSource = "unknown"

    def __post_init__(self) -> None:
        if self.source not in {"override", "provider", "index", "filename", "unknown"}:
            raise ValueError(f"Unsupported year source: {self.source}")
        if self.value is not None and (not isinstance(self.value, int)
                                       or _valid_year(self.value) is None):
            raise ValueError("Release year must be a valid integer or None")
        if (self.value is None) != (self.source == "unknown"):
            raise ValueError("Only a missing year can have an unknown source")

    @property
    def label(self) -> str:
        return str(self.value) if self.value is not None else UNKNOWN_YEAR


def resolve_release_year(*, kind: TitleKind, override: object = None,
                         payload: object = None, indexed: object = None,
                         filename: str | None = None) -> ReleaseYear:
    """Correction > cached provider > index > explicit filename year > unknown.

    Provider payloads may be a decoded raw record or cached JSON. Movie dates
    and series dates are deliberately separate. Filename fallback accepts one
    unambiguous parenthesized year in the basename, never arbitrary digits,
    resolution tags, parent directories, discovery dates, or file timestamps.
    """
    if kind not in {"series", "movie"}:
        raise ValueError(f"Unsupported title kind: {kind}")
    year = _valid_year(override)
    if year is not None:
        return ReleaseYear(year, "override")
    if isinstance(payload, str):
        try:
            payload = json.loads(payload)
        except (ValueError, TypeError):
            payload = None
    if isinstance(payload, Mapping):
        # TMDB, AniList, and the AniList-shaped Kitsu detail cache.
        date_key = "release_date" if kind == "movie" else "first_air_date"
        for candidate in (_date_year(payload.get(date_key)),
                          _date_year(payload.get("startDate")),
                          _valid_year(payload.get("seasonYear"))):
            if candidate is not None:
                return ReleaseYear(candidate, "provider")
    year = _valid_year(indexed)
    if year is not None:
        return ReleaseYear(year, "index")
    if filename:
        years = {_valid_year(match) for match in
                 re.findall(r"\(([0-9]{4})\)", PurePath(filename).name)} - {None}
        if len(years) == 1:
            return ReleaseYear(years.pop(), "filename")
    return ReleaseYear()


def _nonnegative(value: object, name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise ValueError(f"{name} must be a nonnegative integer")
    return value


def content_label(episodes: int, movies: int) -> str:
    """Factual count fragment; a single-film title reads Movie."""
    _nonnegative(episodes, "episodes")
    _nonnegative(movies, "movies")
    parts = []
    if episodes:
        parts.append(f"{episodes} episode{'s' if episodes != 1 else ''}")
        if movies:
            parts.append(f"{movies} movie{'s' if movies != 1 else ''}")
    elif movies:
        parts.append("Movie" if movies == 1 else f"{movies} Movies")
    return " · ".join(parts)


def format_size(value: int | None) -> str:
    """Binary storage units, retaining the existing interface's size format."""
    if not value:
        return "0 B"
    size = float(value)
    units = ("B", "KiB", "MiB", "GiB", "TiB")
    for unit in units[:-1]:
        if size < 1024:
            return f"{int(size)} B" if unit == "B" else f"{size:.1f} {unit}"
        size /= 1024
    return f"{size:.1f} {units[-1]}"


@dataclass(frozen=True)
class TitleCardData:
    title_id: int
    library_type: str
    title_key: str
    title: str
    kind: TitleKind
    release_year: ReleaseYear
    episode_count: int = 0
    movie_count: int = 0
    canon_episode_count: int | None = None
    canon_episodes_present: int | None = None
    total_size: int = 0
    artwork_path: str | None = None
    backdrop_path: str | None = None
    rating: float | None = None
    favorite: bool = False
    personal_rank: int | None = None
    collection: Literal["watched", "downloads"] | None = None

    def __post_init__(self) -> None:
        if _nonnegative(self.title_id, "title_id") == 0:
            raise ValueError("title_id must be positive")
        if self.library_type not in {"anime", "tv", "movies", "cartoons"}:
            raise ValueError(f"Unsupported library: {self.library_type}")
        if (not isinstance(self.title_key, str) or not self.title_key.strip()
                or not isinstance(self.title, str) or not self.title.strip()):
            raise ValueError("A title card needs a stable key and display title")
        if self.kind not in {"series", "movie"}:
            raise ValueError(f"Unsupported title kind: {self.kind}")
        for name in ("episode_count", "movie_count", "total_size"):
            _nonnegative(getattr(self, name), name)
        if (self.canon_episode_count is None) != (self.canon_episodes_present is None):
            raise ValueError("Canon totals and present counts must be supplied together")
        if self.canon_episode_count is not None:
            _nonnegative(self.canon_episode_count, "canon_episode_count")
            _nonnegative(self.canon_episodes_present, "canon_episodes_present")
            if self.canon_episodes_present > self.canon_episode_count:
                raise ValueError("Present canon episodes cannot exceed the known canon total")
        if self.rating is not None and (isinstance(self.rating, bool)
                or not isinstance(self.rating, (int, float))
                or not math.isfinite(self.rating) or not 0 <= self.rating <= 10):
            raise ValueError("rating must be a finite score from 0 to 10")
        if not isinstance(self.favorite, bool):
            raise ValueError("favorite must be a boolean")
        if self.personal_rank is not None and _nonnegative(self.personal_rank, "personal_rank") == 0:
            raise ValueError("personal_rank must be positive")
        if self.collection not in {None, "watched", "downloads"}:
            raise ValueError(f"Unsupported collection: {self.collection}")

    @property
    def identity(self) -> tuple[str, str]:
        return self.library_type, self.title_key

    @property
    def content_summary(self) -> str:
        """Show curated canon coverage where known, otherwise indexed content counts."""
        if self.canon_episode_count is not None:
            if self.canon_episodes_present == self.canon_episode_count:
                return f"{self.canon_episode_count} episodes | Complete canon run"
            return (f"{self.canon_episodes_present} of {self.canon_episode_count} "
                    "canon episodes")
        return content_label(self.episode_count, self.movie_count)

    @property
    def facts(self) -> str:
        return " · ".join(filter(None, (
            self.release_year.label, self.content_summary)))

    @property
    def details(self) -> str:
        return f"{self.facts} · {format_size(self.total_size)}"

    @classmethod
    def from_record(cls, record: Mapping[str, object], *, payload: object = None,
                    year_override: object = None, filename: str | None = None) -> TitleCardData:
        """Adapt current repository dictionaries without inferring type or counts.

        anime_id is a compatibility alias only. Stable identity never uses a
        display title or a transient database ID. file_count is not a film count.
        """
        favorite = record.get("favorite", False)
        if not isinstance(favorite, (int, bool)) or favorite not in (0, 1):
            raise ValueError("favorite must be a boolean or SQLite 0/1 flag")
        release_year = record.get("release_year")
        if (not isinstance(release_year, ReleaseYear) or payload is not None
                or year_override is not None or filename is not None):
            release_year = resolve_release_year(
                kind=record["kind"], override=year_override, payload=payload,
                indexed=record.get("year"), filename=filename)
        return cls(
            title_id=record.get("title_id", record.get("anime_id")),
            library_type=record["library_type"], title_key=record["title_key"],
            title=record["title"], kind=record["kind"],
            release_year=release_year,
            episode_count=record.get("episode_count", 0),
            movie_count=record.get("movie_count", 0), total_size=record.get("total_size", 0),
            canon_episode_count=record.get("canon_episode_count"),
            canon_episodes_present=record.get("canon_episodes_present"),
            artwork_path=record.get("artwork_path"), backdrop_path=record.get("backdrop_path"),
            rating=record.get("rating"), favorite=bool(favorite),
            personal_rank=record.get("personal_rank"), collection=record.get("collection"),
        )


@dataclass(frozen=True)
class ArtworkVariant:
    key: str
    aspect_width: int
    aspect_height: int
    inset: int = 0
    corner_radius: int = 12
    crop: Literal["cover"] = "cover"

    def __post_init__(self) -> None:
        for name in ("aspect_width", "aspect_height"):
            if _nonnegative(getattr(self, name), name) == 0:
                raise ValueError("Artwork aspect dimensions must be positive")
        _nonnegative(self.inset, "inset")
        _nonnegative(self.corner_radius, "corner_radius")
        if self.crop != "cover":
            raise ValueError("Title-card artwork must use cover cropping")

    @property
    def margins(self) -> tuple[int, int, int, int]:
        """Top, right, bottom, left: text spacing is outside this image well."""
        return (self.inset,) * 4

    def with_inset(self, inset: int) -> ArtworkVariant:
        return replace(self, inset=inset)


ARTWORK_VARIANTS = MappingProxyType({
    "poster": ArtworkVariant("poster", 2, 3),
    "backdrop": ArtworkVariant("backdrop", 16, 9),
})

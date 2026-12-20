"""Typed title identities and series, season and movie records.

These values describe the index; user state and playback progress remain in
their own durable stores.
"""
from __future__ import annotations

from dataclasses import dataclass

from .episode import Episode


@dataclass(frozen=True)
class TitleIdentity:
    """Stable library identity, independent of a title's display name."""

    library_type: str
    title_key: str


@dataclass(frozen=True)
class Season:
    number: int | None
    episodes: tuple[Episode, ...] = ()
    name: str | None = None


@dataclass(frozen=True)
class Series:
    identity: TitleIdentity
    title: str
    seasons: tuple[Season, ...] = ()
    year: int | None = None


@dataclass(frozen=True)
class Movie:
    identity: TitleIdentity
    title: str
    movie_key: str
    year: int | None = None

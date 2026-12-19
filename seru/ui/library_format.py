"""Plain-text formatting helpers (no GTK)."""
from __future__ import annotations

from ..presentation.cards import content_label, format_size


def count_line(episodes: int, movies: int, size: str, *, summary: str | None = None) -> str:
    """"12 episodes · 1 movie · size"; movie-only titles read "Movie" or "2 Movies"."""
    return " · ".join(filter(None, (summary if summary is not None
                                    else content_label(episodes, movies), size)))


def title_count(count: int) -> str:
    return f"{count} title{'s' if count != 1 else ''}"

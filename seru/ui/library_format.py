"""Plain-text formatting helpers (no GTK)."""
from __future__ import annotations


def format_size(value: int | None) -> str:
    if not value:
        return "0 B"
    size = float(value)
    units = ("B", "KiB", "MiB", "GiB", "TiB")
    for unit in units[:-1]:
        if size < 1024:
            return f"{int(size)} B" if unit == "B" else f"{size:.1f} {unit}"
        size /= 1024
    return f"{size:.1f} {units[-1]}"


def count_line(episodes: int, movies: int, size: str) -> str:
    """"12 episodes · 1 movie · size"; movie-only titles read "Movie" or "2 Movies"."""
    parts: list[str] = []
    if episodes:
        parts.append(f"{episodes} episode{'s' if episodes != 1 else ''}")
        if movies:
            parts.append(f"{movies} movie{'s' if movies != 1 else ''}")
    elif movies:
        parts.append("Movie" if movies == 1 else f"{movies} Movies")
    parts.append(size)
    return " · ".join(part for part in parts if part)


def title_count(count: int) -> str:
    return f"{count} title{'s' if count != 1 else ''}"

"""Shared badge text for titles with files in Downloads & Unwatched."""
from __future__ import annotations

from collections.abc import Mapping, Sequence

from ..library.summary import show_line


def waiting_for_files(rows: Sequence[Mapping[str, object]]) -> dict[str, str] | None:
    """Return the badge and description for unwatched files, if any."""
    unwatched = [row for row in rows if row["unwatched"]]
    if not unwatched:
        return None
    if any(row["episode_id"] is not None for row in unwatched):
        badge = "New episodes"
    else:
        badge = "New movie" if len({row["movie_id"] for row in unwatched}) == 1 else "New movies"
    return {"badge": badge, "line": show_line(rows)}


def home_favorites_with_waiting(repository):
    """Load the Home favorites and their file summaries in one batch."""
    cards = repository.home_personal_favorites()[:8]
    files = repository.card_files([int(card['anime_id']) for card in cards])
    return cards, {title_id: waiting_for_files(rows) for title_id, rows in files.items()}

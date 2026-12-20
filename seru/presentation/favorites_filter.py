"""Pure library filtering for Personal Favorites and its Share panel."""
from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from ..config.settings import LIBRARY_TYPES


def filter_honorable_mentions(cards: Sequence[dict[str, Any]], query: str = "",
                              sort: str = "title") -> list[dict[str, Any]]:
    """Filter only starred cards, keeping their saved identity and ranking intact."""
    if sort not in {"title", "year", "recent"}:
        raise ValueError(f"Unknown Honorable Mentions sort: {sort}")
    needle = query.strip().casefold()
    selected = [card for card in cards if needle in str(card.get("title", "")).casefold()
                or needle in str(card.get("title_key", "")).casefold()]
    selected.sort(key=lambda card: (str(card.get("title", "")).casefold(),
                                    str(card.get("library_type", "")), str(card.get("title_key", ""))))
    if sort == "year":
        selected.sort(key=lambda card: (getattr(card.get("release_year"), "value", None) is None,
                                         -(getattr(card.get("release_year"), "value", None) or 0)))
    elif sort == "recent":
        selected.sort(key=lambda card: str(card.get("latest_added") or ""), reverse=True)
    return selected


def filter_favorites(entries: Sequence[dict[str, Any]],
                     cards: Sequence[dict[str, Any]],
                     starred: Sequence[dict[str, Any]],
                     library: str | None) -> tuple[list[dict[str, Any]],
                                                   list[dict[str, Any]],
                                                   list[dict[str, Any]]]:
    """Select a library without changing ranks, identity, or ambiguity metadata.

    Unmatched name-only entries have no known library, so they appear only in All.
    A rank matching titles in more than one library appears under each such library.
    """
    if library is None:
        return list(entries), list(cards), list(starred)
    if library not in LIBRARY_TYPES:
        raise ValueError(f"Unknown library: {library}")
    selected_cards = [card for card in cards if card.get("library_type") == library]
    visible_ranks = {card.get("personal_rank") for card in selected_cards}
    return ([entry for entry in entries if entry.get("rank") in visible_ranks],
            selected_cards,
            [card for card in starred if card.get("library_type") == library])


def watched_library_summary(available: Sequence[Mapping[str, Any]], library: str
                            ) -> dict[str, int]:
    """Compute Share's watched denominator from preferred-side title cards.

    The preferred-side query supplies watched files when present and only falls back
    to Downloads when there are no watched files. Downloads-only cards are excluded.
    """
    if library not in LIBRARY_TYPES:
        raise ValueError(f"Unknown library: {library}")
    watched = [card for card in available if card.get("library_type") == library
               and card.get("collection") == "watched"]
    return {"titles": len(watched),
            "episodes": sum(int(card.get("episode_count") or 0) for card in watched),
            "size": sum(int(card.get("total_size") or 0) for card in watched)}

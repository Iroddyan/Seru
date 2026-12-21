"""Data and display rules for the manually selected Home feature."""
from __future__ import annotations

from dataclasses import dataclass
import json

from ..config.settings import LIBRARY_LABELS
from ..presentation.cards import resolve_release_year
from .library_metadata import parse_show_metadata

FEATURE_HEIGHT = 376


@dataclass(frozen=True)
class FeatureInfo:
    facts: str = ""
    synopsis: str = ""
    tmdb: tuple[str, int] | None = None


def feature_info(repo, card) -> FeatureInfo:
    """Use the same local match and year correction as the title page."""
    identity = (card["library_type"], card["title_key"])
    source = repo.metadata_override(*identity) or repo.metadata_match(*identity)
    backdrop = repo.metadata_backdrop(*identity)
    tmdb = None
    if source and source["provider"] == "tmdb" and str(source["provider_id"]).isdigit():
        kind = "movie" if card.get("kind") == "movie" else "tv"
        tmdb = (kind, int(source["provider_id"]))
    elif backdrop and backdrop["tmdb_kind"] in {"tv", "movie"} and backdrop["tmdb_id"]:
        tmdb = (backdrop["tmdb_kind"], int(backdrop["tmdb_id"]))
        if not source:
            source = {"provider": "tmdb", "provider_id": str(tmdb[1])}
    cached = repo.cached_metadata(source["provider"], source["provider_id"]) if source else None
    try:
        payload = json.loads(cached["payload_json"]) if cached else None
    except (ValueError, TypeError):
        payload = None
    show = parse_show_metadata(payload if isinstance(payload, dict) else None, card["title"])
    year = getattr(card.get("release_year"), "value", None)
    if year is None:
        year = resolve_release_year(kind=card["kind"], payload=payload, indexed=card.get("year")).value
    score = card.get("_sort_rating") or show.score
    genres = card.get("_filter_genres") or show.genres
    facts = [LIBRARY_LABELS.get(card["library_type"]), str(year) if year else None, *genres[:2]]
    if score and 0 < score <= 10:
        facts.append(f"★ {score:.1f}")
    return FeatureInfo("  ·  ".join(filter(None, facts)), show.description, tmdb)


def home_continue(repo, snapshot, active):
    """Read local metadata with the shelf query. Network requests are feature-only."""
    cards = repo.continue_titles(7, session_state=snapshot, window_active=active)
    for card in cards:
        card["feature_info"] = feature_info(repo, card)
    return cards


def episode_key(action):
    """Only label single numbered episodes. Next targets the following file."""
    if not action:
        return None
    file = action.next_file if action.kind == "finished_next" else action.current_file
    if not file or file.get("is_movie") or file.get("item_kind") == "movie":
        return None
    number = file.get("episode_number")
    if number is None or file.get("episode_end_number") not in (None, number):
        return None
    season = file.get("season_number")
    return (season if season is not None else 1, number)


def remaining_time(position, duration):
    if position is None or not duration or duration <= 0 or position >= duration:
        return ""
    left = duration - max(0, position)
    if left < 60_000:
        return "Less than a minute remaining"
    minutes = (left + 30_000) // 60_000
    return f"{minutes} minute{'s' if minutes != 1 else ''} remaining"

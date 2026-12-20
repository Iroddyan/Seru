"""Cached provider features and deterministic, offline Favorites recommendations."""
from __future__ import annotations

import json
from collections.abc import Iterable, Mapping
from typing import Any

from ..metadata.genre_aliases import canonical_genre, genre_key, normalize_genres


def _payload(repository, library_type: str, title_key: str) -> dict | None:
    """Return a cached provider record, giving manual matches precedence."""
    source = (repository.metadata_override(library_type, title_key)
              or repository.metadata_match(library_type, title_key))
    if source is None:
        return None
    cached = repository.cached_metadata(str(source["provider"]), str(source["provider_id"]))
    if cached is None or not cached["payload_json"]:
        return None
    try:
        payload = json.loads(cached["payload_json"])
    except (TypeError, ValueError):
        return None
    return payload if isinstance(payload, dict) else None


def _genres(payload: dict | None) -> list[str]:
    raw = payload.get("genres") if payload else None
    return normalize_genres(raw)


def _studios(payload: dict | None) -> list[str]:
    """Extract studios and production organizations as Favorites has historically done."""
    if not payload:
        return []
    studios = payload.get("studios")
    raw = studios.get("nodes", []) if isinstance(studios, dict) else []
    production = payload.get("production_companies") or payload.get("networks") or []
    if isinstance(production, list):
        raw = [*(raw if isinstance(raw, list) else []), *production]
    names = ([str(item.get("name", "")).strip() for item in raw if isinstance(item, dict)]
             if isinstance(raw, list) else [])
    return list(dict.fromkeys(name for name in names if name))


def _feature_keys(card: Mapping[str, Any]) -> tuple[set[str], set[str]]:
    """Read the cached feature lists, normalizing equivalent names for matching."""
    genres = card.get("_taste_genres") or ()
    studios = card.get("_taste_studios") or ()
    if not isinstance(genres, (list, tuple, set, frozenset)):
        genres = ()
    if not isinstance(studios, (list, tuple, set, frozenset)):
        studios = ()
    return ({key for value in genres if isinstance(value, str)
             if (key := genre_key(canonical_genre(value)))},
            {key for value in studios if isinstance(value, str)
             if (key := genre_key(value))})


def ranked_recommendations(seeds: Iterable[Mapping[str, Any]],
                           candidates: Iterable[Mapping[str, Any]], *,
                           excluded: Iterable[tuple[str, str]] = (),
                           limit: int = 12) -> list[dict[str, Any]]:
    """Rank eligible cards by overlap with one favorite's cached metadata.

    Inputs are title cards enriched with ``_taste_genres`` and ``_taste_studios``.
    Each result contains ``card``, ``matched_favorite``, ``matched_rank`` and
    ``score``. ``excluded`` contains library/title identities with active progress.
    Ranked candidates are also excluded. With no overlap,
    no recommendation is produced. Equal scores favor the higher-ranked seed and
    then alphabetical candidate order; the same input always yields the same row.
    """
    if limit <= 0:
        return []
    favorite_features = []
    for seed in seeds:
        rank = seed.get("personal_rank")
        title = seed.get("title")
        if not isinstance(rank, int) or isinstance(rank, bool) or rank <= 0 or not isinstance(title, str) or not title:
            continue
        genres, studios = _feature_keys(seed)
        if genres or studios:
            favorite_features.append((rank, title, genres, studios))
    blocked = set(excluded)
    result = []
    seen = set()
    for card in candidates:
        identity = (str(card.get("library_type") or ""), str(card.get("title_key") or ""))
        if (not all(identity) or identity in seen or identity in blocked
                or card.get("personal_rank") is not None):
            continue
        seen.add(identity)
        genres, studios = _feature_keys(card)
        matches = [(len(genres & seed_genres) + len(studios & seed_studios), rank, title)
                   for rank, title, seed_genres, seed_studios in favorite_features]
        matches = [match for match in matches if match[0] > 0]
        if not matches:
            continue
        score, rank, title = min(matches, key=lambda item: (-item[0], item[1], item[2].casefold(), item[2]))
        result.append({"card": card, "matched_favorite": title, "matched_rank": rank, "score": score})
    result.sort(key=lambda item: (-item["score"], item["matched_rank"],
                                  str(item["card"].get("title") or "").casefold(),
                                  str(item["card"].get("library_type") or ""),
                                  str(item["card"].get("title_key") or "")))
    return result[:min(limit, 12)]

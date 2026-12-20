"""Offline all-library title search across cached title metadata."""
from __future__ import annotations

import json

from .repository import LibraryRepository, _metadata_genres, _metadata_studios
from ..metadata.genre_aliases import genre_search_names
from ..presentation.cards import resolve_release_year
from ..presentation.wording import UNKNOWN_YEAR


def _matches_card(card: dict[str, object], needle: str) -> bool:
    values = [str(card.get("title") or ""), str(card.get("title_key") or "")]
    for genre in card.get("_filter_genres", []):
        values.extend(genre_search_names(genre))
    values.extend(card.get("_filter_studios", []))
    year = card.get("release_year")
    if year is not None:
        values.append(year.label)
    return any(needle in value.casefold() for value in values)


def search_title_cards(repository: LibraryRepository, query: str) -> list[dict[str, object]]:
    """Search title, genre, studio and resolved year without any network access.

    Text queries first inspect light indexed rows and cached provider data, then
    decorate matching cards only. Year queries use the shared card resolver so
    overrides and filename fallbacks always match the Years directory.
    """
    needle = query.strip().casefold()
    if not needle:
        return []
    search_year = any(char.isdigit() for char in needle) or needle in UNKNOWN_YEAR.casefold()

    rows = repository.connection.execute(
        f"{repository._CARD_SELECT} WHERE 1=1 GROUP BY t.title_id "
        "ORDER BY t.display_title COLLATE NOCASE"
    )
    matching_ids = []
    for row in rows:
        identity = (str(row["library_type"]), str(row["title_key"]))
        source = repository.metadata_override(*identity) or repository.metadata_match(*identity)
        cached = (repository.cached_metadata(str(source["provider"]), str(source["provider_id"]))
                  if source is not None else None)
        payload = None
        if cached and cached["payload_json"]:
            try:
                payload = json.loads(cached["payload_json"])
            except (TypeError, ValueError):
                pass
        display = repository._external_display_title(cached, str(row["title"]))
        genres = _metadata_genres(payload)
        studios = [str(studio.get("name", "")) for studio in _metadata_studios(payload)]
        candidate = {"title": display, "title_key": row["title_key"],
                     "_filter_genres": genres, "_filter_studios": studios}
        if search_year:
            year = resolve_release_year(kind=str(row["kind"]),
                                        override=repository.year_correction(*identity),
                                        payload=payload, indexed=row["year"])
            if year.value is None:
                files = repository.connection.execute(
                    """SELECT m.relative_path FROM media_files m
                       LEFT JOIN episodes e ON e.episode_id=m.episode_id
                       LEFT JOIN movies mv ON mv.movie_id=m.movie_id
                       WHERE COALESCE(e.title_id,mv.title_id)=?""", (row["title_id"],))
                years = {resolve_release_year(kind=str(row["kind"]), filename=file[0]).value
                         for file in files} - {None}
                if len(years) == 1:
                    year = resolve_release_year(kind=str(row["kind"]), filename=f"({years.pop()})")
            candidate["release_year"] = year
        if _matches_card(candidate, needle):
            matching_ids.append(int(row["title_id"]))

    # SQLite installations can have low limits on bind variables. Preserve the
    # original index order when combining batches of decorated results.
    cards_by_id = {}
    for offset in range(0, len(matching_ids), 500):
        ids = matching_ids[offset:offset + 500]
        placeholders = ",".join("?" for _ in ids)
        cards = repository._title_cards(where=f"WHERE t.title_id IN ({placeholders})",
                                        args=tuple(ids), side=None)
        cards_by_id.update((int(card["title_id"]), card) for card in cards)
    return [cards_by_id[title_id] for title_id in matching_ids if title_id in cards_by_id]

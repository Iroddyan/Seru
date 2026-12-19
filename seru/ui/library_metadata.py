"""Turns a cached AniList or TMDB payload into what the hero shows (no GTK)."""
from __future__ import annotations

import html
import re
from collections.abc import Mapping
from dataclasses import dataclass

from ..metadata.titles import preferred_display_title


@dataclass(frozen=True)
class ShowMetadata:
    english_title: str
    original_title: str  # "Japanese (Romaji)", either half alone, or ""
    year: str | None
    score: float | None  # out of 10
    genres: list[str]
    studios: list[str]
    description: str = ""  # plain, single-line synopsis, or ""


def _named_entries(value: object) -> list[dict]:
    if not isinstance(value, list):
        return []
    return [entry for entry in value if isinstance(entry, dict) and entry.get("name")]


def _titles(payload: Mapping[str, object], fallback: str) -> tuple[str, str]:
    title_value = payload.get("title")
    title_data = title_value if isinstance(title_value, dict) else {}
    english = preferred_display_title(
        title_data.get("english") or title_data.get("romaji")
        or (title_value if isinstance(title_value, str) else "") or payload.get("name"),
        fallback,
    )
    native = str(title_data.get("native") or payload.get("original_title")
                 or payload.get("original_name") or "").strip()
    romaji = str(title_data.get("romaji") or "").strip()
    if romaji.casefold() == english.casefold():
        romaji = ""
    original = f"{native} ({romaji})" if native and romaji else native or romaji
    return english, original


def _genres(payload: Mapping[str, object]) -> list[str]:
    raw = payload.get("genres")
    if not isinstance(raw, list):
        return []
    names = (genre.get("name") if isinstance(genre, dict) else genre for genre in raw)
    return [str(name) for name in names if name]


def _studios(payload: Mapping[str, object]) -> list[str]:
    """Animation studios when the payload marks them, otherwise every studio or network."""
    studios = payload.get("studios")
    nodes = _named_entries(studios.get("nodes")) if isinstance(studios, dict) else []
    animation = [node for node in nodes if node.get("isAnimationStudio")]
    production = payload.get("production_companies") or payload.get("networks")
    everyone = nodes + _named_entries(production)
    return list(dict.fromkeys(str(node["name"]) for node in (animation or everyone)))


def _score(payload: Mapping[str, object]) -> float | None:
    average = payload.get("averageScore")  # AniList, out of 100
    if isinstance(average, (int, float)):
        return float(average) / 10
    vote = payload.get("vote_average")  # TMDB, out of 10
    return float(vote) if isinstance(vote, (int, float)) else None


def _description(payload: Mapping[str, object]) -> str:
    """The synopsis as one plain line: AniList `description`, or TMDB `overview`."""
    raw = payload.get("description") or payload.get("overview")
    if not isinstance(raw, str):
        return ""
    text = re.sub(r"~!.*?!~", " ", raw, flags=re.DOTALL)  # AniList spoiler spans
    text = re.sub(r"<br\s*/?>", " ", text, flags=re.IGNORECASE)
    text = html.unescape(re.sub(r"<[^>]+>", "", text))
    text = " ".join(text.split())
    # AniList often ends with a credit such as "(Source: MAL Rewrite)" or "[Written by ...]".
    return re.sub(r"\s*[(\[](?:Source|Written by)[^)\]]*[)\]]$", "", text).strip()


def parse_show_metadata(payload: Mapping[str, object] | None, fallback_title: str,
                        fallback_year: object = None) -> ShowMetadata:
    payload = payload or {}
    english, original = _titles(payload, fallback_title)
    date = payload.get("first_air_date") or payload.get("release_date") or ""
    year = payload.get("seasonYear") or (str(date)[:4] if date else None) or fallback_year
    return ShowMetadata(english, original, str(year) if year else None, _score(payload),
                        _genres(payload), _studios(payload), _description(payload))

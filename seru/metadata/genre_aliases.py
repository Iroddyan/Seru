"""Read-time normalization for provider genre labels."""
from __future__ import annotations

from collections.abc import Mapping


# Keep the shorter labels already used by the genre directory as the display names.
GENRE_ALIAS_GROUPS = {
    "Action": ("Action", "Action & Adventure"),
    "Sci-Fi": ("Sci-Fi", "Science Fiction", "Sci-Fi & Fantasy"),
    "War": ("War", "War & Politics"),
}


def genre_key(value: object) -> str:
    """Return a case- and whitespace-insensitive key for a display genre."""
    return " ".join(str(value).strip().casefold().split())


_ALIASES_TO_CANONICAL = {
    genre_key(alias): canonical
    for canonical, aliases in GENRE_ALIAS_GROUPS.items()
    for alias in aliases
}
_CANONICAL_TO_ALIASES = {
    genre_key(canonical): aliases for canonical, aliases in GENRE_ALIAS_GROUPS.items()
}


def canonical_genre(value: object) -> str:
    """Resolve one metadata label to its display name; leave unknown names alone."""
    name = str(value).strip()
    return _ALIASES_TO_CANONICAL.get(genre_key(name), name)


def genre_search_names(value: object) -> tuple[str, ...]:
    """Return the display label and known aliases for directory search."""
    canonical = canonical_genre(value)
    return _CANONICAL_TO_ALIASES.get(genre_key(canonical), (canonical,))


def normalize_genres(values: object) -> list[str]:
    """Canonicalize and de-duplicate a provider's list of string/object genre values."""
    if not isinstance(values, list):
        return []
    result: list[str] = []
    seen: set[str] = set()
    for value in values:
        if isinstance(value, Mapping):
            value = value.get("name", "")
        if value is None:
            continue
        name = canonical_genre(value)
        key = genre_key(name)
        if name and key not in seen:
            result.append(name)
            seen.add(key)
    return result

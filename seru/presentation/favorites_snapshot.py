"""Immutable Personal Favorites matching for one independent data load."""
from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Any

from ..favorites import name_key


@dataclass(frozen=True)
class FavoriteSnapshot:
    """Only the rank and normalized names needed to match a ranking snapshot."""

    _ranked_names: tuple[tuple[int, frozenset[str]], ...]

    @classmethod
    def from_entries(cls, entries: Iterable[Mapping[str, Any]]) -> "FavoriteSnapshot":
        ranked = []
        for entry in entries:
            rank, title = entry.get("rank"), entry.get("title")
            if not isinstance(rank, int) or not title:
                continue
            aliases = entry.get("aliases", [])
            names = [title, *(aliases if isinstance(aliases, list) else [])]
            keys = frozenset(name_key(name) for name in names) - {""}
            ranked.append((rank, keys))
        return cls(tuple(sorted(ranked, key=lambda item: item[0])))

    def ranks_for(self, title: object, title_key: object = "") -> tuple[int, ...]:
        """Return every distinct matching rank, including overlapping aliases."""
        candidates = {name_key(title), name_key(title_key)} - {""}
        matches = (rank for rank, names in self._ranked_names if candidates & names)
        return tuple(dict.fromkeys(matches))

    def rank_for(self, title: object, title_key: object = "") -> int | None:
        """Retain the existing first-match behavior for ordinary library cards."""
        return next(iter(self.ranks_for(title, title_key)), None)

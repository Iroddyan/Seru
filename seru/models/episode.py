"""Typed identities for indexed episodes, including multi-episode files."""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Episode:
    """An indexed episode or inclusive episode range within a season.

    Numbering may be unknown while an indexed file awaits review. Season
    numbers are optional because some collections use absolute numbering.
    """

    number: int | None
    end_number: int | None = None
    season_number: int | None = None

    def numbers(self) -> range:
        """Return the numbered episodes represented by this index entry."""
        if self.number is None:
            return range(0)
        end = max(self.number, self.end_number if self.end_number is not None else self.number)
        return range(self.number, end + 1)

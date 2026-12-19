"""Curated episode sets for canon runs explicitly maintained by the owner.

Episode numbers are absolute, matching the Naruto and Naruto: Shippuden files in
the owner's library. This catalog never changes the index or removes filler files;
it only reports canon coverage on title cards.
"""
from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
import re


def _numbers(*ranges: tuple[int, int] | int) -> frozenset[int]:
    result: set[int] = set()
    for value in ranges:
        if isinstance(value, int):
            result.add(value)
        else:
            first, last = value
            result.update(range(first, last + 1))
    return frozenset(result)


@dataclass(frozen=True)
class CanonRun:
    episodes: frozenset[int]

    @property
    def total(self) -> int:
        return len(self.episodes)

    def present(self, episode_ranges: Iterable[tuple[int | None, int | None]]) -> int:
        found: set[int] = set()
        for first, last in episode_ranges:
            if first is None:
                continue
            end = max(first, last if last is not None else first)
            found.update(range(first, end + 1))
        return len(found & self.episodes)

    def complete(self, episode_ranges: Iterable[tuple[int | None, int | None]]) -> bool:
        found: set[int] = set()
        for first, last in episode_ranges:
            if first is None:
                continue
            end = max(first, last if last is not None else first)
            found.update(range(first, end + 1))
        return self.episodes <= found


_NARUTO = _numbers((1, 25), (27, 96), (98, 100), (107, 135), (141, 142), 220)
_SHIPPUDEN_FILLERS = _numbers(
    (57, 71), (91, 112), (144, 151), (170, 171), (176, 196), (223, 242),
    (257, 260), 271, (279, 281), (284, 295), (303, 320), (347, 361),
    (376, 377), (388, 390), (394, 413), (416, 417), (422, 423), (427, 450),
    (464, 468), (480, 483),
)
_SHIPPUDEN = frozenset(set(range(1, 501)) - _SHIPPUDEN_FILLERS)

_RUNS = {
    ("anime", "naruto"): CanonRun(_NARUTO),
    ("anime", "narutoshippuden"): CanonRun(_SHIPPUDEN),
}


def _identity_key(value: str) -> str:
    return re.sub(r"[^a-z0-9]", "", value.casefold())


def canon_run(library_type: str, title_key: str) -> CanonRun | None:
    """Return a known canon run for a stable library identity, if curated."""
    return _RUNS.get((library_type, _identity_key(title_key)))

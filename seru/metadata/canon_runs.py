"""Curated absolute episode sets, including mixed canon/filler episodes.

Episode numbers are absolute, matching the Naruto and Naruto: Shippuden files in
the owner's library. This catalog never changes the index or removes filler files;
it supplies coverage expectations and playback gap checks.
"""
from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
import re

from ..models.episode import Episode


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
    mixed: frozenset[int] = frozenset()
    final: bool = True

    @property
    def total(self) -> int:
        return len(self.episodes)

    def present(self, episode_ranges: Iterable[tuple[int | None, int | None]]) -> int:
        return len(self.indexed(episode_ranges) & self.episodes)

    def complete(self, episode_ranges: Iterable[tuple[int | None, int | None]]) -> bool:
        return self.episodes <= self.indexed(episode_ranges)

    @staticmethod
    def indexed(episode_ranges: Iterable[tuple[int | None, int | None]]) -> set[int]:
        """Expand indexed episode entries without counting duplicate files twice."""
        found: set[int] = set()
        for first, last in episode_ranges:
            found.update(Episode(first, last).numbers())
        return found


_NARUTO = _numbers((1, 25), (27, 96), (98, 100), (107, 135), (141, 142), 220)
_SHIPPUDEN_FILLERS = _numbers(
    (57, 71), (91, 112), (144, 151), (170, 171), (176, 196), (223, 242),
    (257, 260), 271, (279, 281), (284, 295), (303, 320), (347, 361),
    (376, 377), (388, 390), (394, 413), (416, 417), (422, 423), (427, 450),
    (464, 468), (480, 483),
)
_SHIPPUDEN = frozenset(set(range(1, 501)) - _SHIPPUDEN_FILLERS)

# Episode classifications from https://www.animefillerlist.com/shows/{slug}.
# Mixed episodes stay in the required set. The default for Bleach and One Piece
# uses the regular TV run instead. These two canon lists are opt-in.
_BLEACH_FILLER = _numbers(33, 50, (64, 108), (128, 137), (147, 149), (168, 189),
                          (204, 205), (213, 214), (228, 266), 287, (298, 299),
                          (303, 305), (311, 341), 355)
_ONE_PIECE_FILLER = _numbers((54, 60), (98, 99), 102, (131, 143), (196, 206),
                             (220, 225), (279, 283), (291, 292), 303, (317, 319),
                             (326, 336), (382, 384), (406, 407), (426, 429),
                             (457, 458), 492, 542, (575, 578), 590, (626, 627),
                             (747, 750), (780, 782), (895, 896), 907, (1029, 1030))
_BLACK_CLOVER_FILLER = _numbers(29, 66, 68, 82, (123, 125), 131, (134, 135), (142, 149))

_RUNS = {
    ("anime", "deathnote"): CanonRun(_numbers((1, 37)), _numbers(1, (25, 26), 37)),
    ("anime", "blackclover"): CanonRun(_numbers((1, 176)) - _BLACK_CLOVER_FILLER,
                                        _numbers(2, (8, 9), 12, 30, 69, 102), final=False),
    ("anime", "bleach"): CanonRun(_numbers((1, 366)) - _BLEACH_FILLER),
    ("anime", "onepiece"): CanonRun(_numbers((1, 1168)) - _ONE_PIECE_FILLER, final=False),
    ("anime", "naruto"): CanonRun(_NARUTO),
    ("anime", "narutoshippuden"): CanonRun(_SHIPPUDEN),
}


def _identity_key(value: str) -> str:
    return re.sub(r"[^a-z0-9]", "", value.casefold())


def canon_run(library_type: str, title_key: str) -> CanonRun | None:
    """Return a known canon run for a stable library identity, if curated."""
    return _RUNS.get((library_type, _identity_key(title_key)))

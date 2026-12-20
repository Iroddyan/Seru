"""Read-only coverage of explicitly curated absolute-numbered anime files."""
from __future__ import annotations

from dataclasses import dataclass
from .repository import LibraryRepository
from ..metadata.canon_runs import canon_run
from ..models import Episode, TitleIdentity


def number_ranges(numbers: set[int] | frozenset[int]) -> str:
    ordered = sorted(numbers)
    if not ordered:
        return "None"
    ranges = []
    start = last = ordered[0]
    for number in ordered[1:]:
        if number == last + 1:
            last = number
            continue
        ranges.append(str(start) if start == last else f"{start}–{last}")
        start = last = number
    ranges.append(str(start) if start == last else f"{start}–{last}")
    return ", ".join(ranges)


@dataclass(frozen=True)
class FileCoverage:
    identity: TitleIdentity
    present: frozenset[int]
    missing: frozenset[int]
    uncertain_files: int


def library_file_coverage(repository: LibraryRepository, title_id: int) -> FileCoverage | None:
    """Use only curated absolute runs and indexed files, never viewing progress.

    Season 2+ can represent season-relative numbering. Review items, missing
    episode numbers, and such seasons remain unclassified instead of being
    guessed as absolute numbers.
    """
    title = repository.connection.execute(
        "SELECT library_type,title_key FROM titles WHERE title_id=?", (title_id,)).fetchone()
    if title is None:
        return None
    identity = TitleIdentity(str(title["library_type"]), str(title["title_key"]))
    run = canon_run(identity.library_type, identity.title_key)
    if run is None:
        return None
    rows = repository.connection.execute(
        """SELECT e.season_number,e.episode_number,e.episode_end_number,e.needs_review
           FROM episodes e JOIN media_files m ON m.episode_id=e.episode_id
           WHERE e.title_id=?""", (title_id,)).fetchall()
    indexed: set[int] = set()
    uncertain = 0
    for row in rows:
        first, last, season = row["episode_number"], row["episode_end_number"], row["season_number"]
        if (row["needs_review"] or first is None or first < 1
                or season not in (None, 1) or (last is not None and last < first)):
            uncertain += 1
            continue
        # Only curated numbers matter; avoid expanding a corrupt, enormous range.
        if first <= max(run.episodes, default=0):
            end = min(last if last is not None else first, max(run.episodes))
            indexed.update(Episode(first, end, season).numbers())
    present = frozenset(indexed & run.episodes)
    return FileCoverage(identity, present, run.episodes - present, uncertain)

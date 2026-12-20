#!/usr/bin/env python3
"""Measure real Home/Favorites data paths on disposable SQLite snapshots.

Sources are opened with mode=ro; SQLite backup includes committed WAL data.
Only temporary copies reach LibraryRepository (including its schema setup).
Queries are read-only except normal Watching reconciliation on the disposable
user snapshot during the Up Next measurement.
Snapshots are individually consistent, not atomic across the two databases;
close Seru first when a quiet, matching pair is required. No media is modified,
but Continue retains its normal filesystem availability checks.

Requires Seru's GTK Python dependencies, but no display or network. Timings
include repository open/close and exclude snapshots, imports, widget rendering,
image loading and background-task scheduling. First is not a cold-disk test.
"""
from __future__ import annotations

import argparse
from contextlib import closing, contextmanager
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import platform
import sqlite3
import statistics
import sys
import tempfile
from time import perf_counter_ns
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import seru.favorites as ranking
from seru.database.repository import LibraryRepository
from seru.presentation.favorites_snapshot import FavoriteSnapshot


def snapshot_database(source: Path, destination: Path) -> None:
    """Never fall back to a writable source connection or create a missing source."""
    uri = source.resolve().as_uri() + "?mode=ro"
    with closing(sqlite3.connect(uri, uri=True)) as original:
        original.execute("PRAGMA query_only=ON")
        with closing(sqlite3.connect(destination)) as copy:
            original.backup(copy)


def signatures(paths: list[Path]) -> dict:
    """Check source bytes and modification times, including committed WAL files."""
    result = {}
    for path in paths:
        if path.exists():
            result[str(path)] = (path.stat().st_mtime_ns,
                                 hashlib.sha256(path.read_bytes()).hexdigest())
        else:
            result[str(path)] = None
    return result


@contextmanager
def open_snapshot(database: Path, *, writable_user: bool = False):
    """Called only with the private snapshot path, never an input database path."""
    repository = LibraryRepository(database)
    try:
        repository.connection.execute("PRAGMA query_only=ON")
        if not writable_user:
            repository.user_connection.execute("PRAGMA query_only=ON")
        yield repository
    finally:
        repository.close()


def result_counts(value) -> dict[str, int]:
    if isinstance(value, list):
        return {"items": len(value)}
    if "available" in value:
        return {key: len(value[key]) for key in ("cards", "starred", "available")}
    return {"titles": int(value["titles"])}


def measure(name, work, repeats: int) -> dict:
    ranking.favorites.cache_clear()
    samples = []
    counts = None
    for _ in range(repeats + 1):
        start = perf_counter_ns()
        result = work()
        samples.append((perf_counter_ns() - start) / 1_000_000)
        current = result_counts(result)
        if counts is not None and current != counts:
            raise RuntimeError(f"Result counts changed while measuring {name}")
        counts = current
    return {"name": name, "first_ms": samples[0],
            "median_ms": statistics.median(samples[1:]),
            "min_ms": min(samples[1:]), "max_ms": max(samples[1:]),
            "result_counts": counts}


def benchmark(index: Path, user: Path, favorites: Path, repeats: int = 10) -> dict:
    if repeats < 1:
        raise ValueError("repeats must be at least 1")
    # Import the actual page data methods; never construct a GTK widget.
    from seru.ui import personal_favorites as page_module

    sources = [index, user, favorites,
               Path(str(index) + "-wal"), Path(str(user) + "-wal")]
    before = signatures(sources)
    with tempfile.TemporaryDirectory(prefix="seru-dashboard-benchmark-") as temporary:
        root = Path(temporary)
        database = root / "index.db"
        snapshot_database(index, database)
        snapshot_database(user, root / "user.db")
        # An explicit ranking input avoids migration/fallback writes to live data.
        copied_favorites = root / "personal_favorites.json"
        copied_favorites.write_bytes(favorites.read_bytes())
        with patch.object(ranking, "_readable_favorites_path", return_value=copied_favorites), \
                patch.object(page_module, "open_repository", open_snapshot):
            ranking.favorites.cache_clear()
            try:
                with open_snapshot(database) as repository:
                    dataset = {
                        "titles": repository.connection.execute("SELECT COUNT(*) FROM titles").fetchone()[0],
                        "media_files": repository.connection.execute("SELECT COUNT(*) FROM media_files").fetchone()[0],
                        "progress_rows": repository.user_connection.execute("SELECT COUNT(*) FROM title_progress").fetchone()[0],
                        "watching_rows": repository.user_connection.execute("SELECT COUNT(*) FROM watching").fetchone()[0],
                        "metadata_cache_rows": repository.user_connection.execute("SELECT COUNT(*) FROM metadata_cache").fetchone()[0],
                        "ranked_entries": len(ranking.favorites()),
                        "index_schema": repository.connection.execute("PRAGMA user_version").fetchone()[0],
                        "user_schema": repository.user_connection.execute("PRAGMA user_version").fetchone()[0],
                    }

                def query(name, **kwargs):
                    with open_snapshot(database) as repository:
                        return getattr(repository, name)(**kwargs)

                # Watching's normal identity reconciliation may update the disposable
                # user snapshot. Sources are still opened read-only and never written.
                per_title_samples = []
                exclusion_samples = []
                def up_next_query():
                    with open_snapshot(database, writable_user=True) as repository:
                        watch_state_data = repository.watch_state_data
                        continue_titles = repository.continue_titles
                        in_exclusion = False
                        def timed_exclusion(*args, **kwargs):
                            nonlocal in_exclusion
                            in_exclusion = True
                            try:
                                return continue_titles(*args, **kwargs)
                            finally:
                                in_exclusion = False
                        def timed_state(*args, **kwargs):
                            start = perf_counter_ns()
                            try:
                                return watch_state_data(*args, **kwargs)
                            finally:
                                (exclusion_samples if in_exclusion else per_title_samples).append(
                                    (perf_counter_ns() - start) / 1_000_000)
                        repository.continue_titles = timed_exclusion
                        repository.watch_state_data = timed_state
                        return repository.up_next_titles()

                page = SimpleNamespace(database_path=database)
                favorite_snapshot = FavoriteSnapshot.from_entries(ranking.favorites.__wrapped__())
                work = [
                    ("home_overview", lambda: query("home_overview")),
                    ("continue_titles", lambda: query("continue_titles", limit=7)),
                    ("up_next_titles", up_next_query),
                    ("home_recent_titles", lambda: query("home_recent_titles", limit=15, side=None)),
                    ("home_personal_favorites", lambda: query("home_personal_favorites")),
                    ("home_top_rated", lambda: query("home_top_rated", limit=12)),
                    ("favorites_page_load", lambda: page_module.PersonalFavoritesPage._load(page, favorite_snapshot)),
                    ("add_title_picker_scan", lambda: page_module.PersonalFavoritesPage._unranked_titles(page, favorite_snapshot)),
                ]
                timings = [measure(name, operation, repeats) for name, operation in work]
            finally:
                ranking.favorites.cache_clear()
    return {
        "measured_at_utc": datetime.now(timezone.utc).isoformat(),
        "python": platform.python_version(), "platform": platform.platform(),
        "repeats_after_first": repeats, "dataset": dataset,
        "sources_unchanged": signatures(sources) == before,
        "timings": timings,
        "up_next_watch_state_per_title": {
            "samples": len(per_title_samples),
            "median_ms": statistics.median(per_title_samples) if per_title_samples else None,
            "min_ms": min(per_title_samples) if per_title_samples else None,
            "max_ms": max(per_title_samples) if per_title_samples else None,
        },
        "up_next_continue_exclusion_per_title": {
            "samples": len(exclusion_samples),
            "median_ms": statistics.median(exclusion_samples) if exclusion_samples else None,
            "min_ms": min(exclusion_samples) if exclusion_samples else None,
            "max_ms": max(exclusion_samples) if exclusion_samples else None,
        },
        "scope": "Repository open/query/close; sequential; no GTK rendering or live player session. "
                 "Recent: all libraries and sides, limit 15; Continue: 7; Top Rated: 12. "
                 "First sample clears ranking cache; subsequent samples reuse it. "
                 "OS caches are not flushed. Continue and Up Next perform real read-only file checks. "
                 "Per-title samples separate Watching candidates from Continue exclusion checks.",
    }


def main() -> None:
    default_data = Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local/share")) / "seru"
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--index", type=Path, default=default_data / "index.db")
    parser.add_argument("--user", type=Path, help="Default: user.db beside --index")
    parser.add_argument("--favorites", type=Path, help="Existing ranking JSON; default: beside --index")
    parser.add_argument("--repeats", type=int, default=10)
    args = parser.parse_args()
    try:
        result = benchmark(args.index, args.user or args.index.with_name("user.db"),
                           args.favorites or args.index.with_name("personal_favorites.json"), args.repeats)
    except (OSError, ValueError, sqlite3.Error) as error:
        parser.exit(1, f"Benchmark failed: {error}\n")
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()

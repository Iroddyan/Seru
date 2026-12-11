"""Match Seru's titles to AniList/TMDB, download posters, and store the results.

Rules (decided with the user):
  * AniList then TMDB for the "anime" library; TMDB only for every other library.
  * A confident match is stored with its poster.
  * An ambiguous, low-confidence or unmatched title is NOT stored as a match. It
    gets a row in `metadata_pending` (with the candidates) for a future
    "confirm match" screen, and keeps its folder title and placeholder art.
  * A provider outage or a failed poster download stores nothing, so the title is
    retried on the next run.
  * Titles that already have a match, a manual override, or a pending row are
    skipped.

Command line (dry run unless --apply):
    python3 sync.py --db <the path Seru passes to LibraryRepository> --limit 5
    python3 sync.py --db <...> --apply

Assumptions about Seru that this module could not verify (see the checks in the
hand-off notes): LibraryRepository(path), `.connection`, `.user_connection`,
`.set_metadata_match(...)` and `.close()` behave as in library.py and the schemas
that were pasted.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sqlite3
import sys
import tempfile
import threading
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

try:  # inside the seru package
    from .matcher import AniListProvider, Candidate, MatchResult, TMDBProvider, match_title
except ImportError:  # flat layout: tests and the command line
    from matcher import AniListProvider, Candidate, MatchResult, TMDBProvider, match_title

MAX_POSTER_BYTES = 10 * 1024 * 1024
MAX_OPTIONS = 8
ACTIVE_PROVIDERS = ("anilist", "tmdb")


@dataclass(frozen=True)
class TitleInfo:
    library_type: str
    title_key: str
    title: str          # the folder-derived title (titles.display_title)
    kind: str           # 'series' or 'movie'
    episodes: int       # logical episodes (multi-episode files expanded, duplicates merged)
    year: int | None = None


@dataclass
class SyncReport:
    matched: int = 0
    pending: int = 0    # held back for confirmation
    deferred: int = 0   # provider or poster error; retried next run
    skipped: int = 0    # already matched, overridden or pending
    stopped: bool = False
    dry_run: bool = False

    def summary(self) -> str:
        prefix = "Dry run: " if self.dry_run else ""
        return (f"{prefix}{self.matched} matched, {self.pending} need confirmation, "
                f"{self.deferred} deferred (will retry), {self.skipped} skipped"
                + (", stopped early" if self.stopped else ""))


# --- reading titles ---------------------------------------------------------

def _logical_count(ranges) -> int:
    seen = set()
    for season, start, end in ranges:
        if start is None:
            continue
        season = 1 if season is None else season
        if end is None or end < start or end - start > 200:
            end = start
        seen.update((season, n) for n in range(start, end + 1))
    return len(seen)


def load_titles(index_connection) -> list[TitleInfo]:
    """Read titles backed by files under currently available library roots."""
    locations = [row[0] for row in index_connection.execute(
        "SELECT location_id, root_path FROM library_locations"
    ) if Path(row[1]).is_dir()]
    if not locations:
        return []
    location_sql = ",".join("?" for _ in locations)
    ranges: dict[int, list] = {}
    for row in index_connection.execute(
            f"""SELECT DISTINCT e.title_id, e.season_number, e.episode_number,
                       e.episode_end_number
                FROM episodes e JOIN media_files m ON m.episode_id=e.episode_id
                WHERE e.needs_review=0 AND m.location_id IN ({location_sql})""",
            locations):
        ranges.setdefault(row[0], []).append((row[1], row[2], row[3]))
    titles = []
    for row in index_connection.execute(
            f"""SELECT DISTINCT t.title_id, t.library_type, t.title_key,
                       t.display_title, t.kind, t.year
                FROM titles t
                WHERE t.needs_review=0 AND (
                    EXISTS (
                        SELECT 1 FROM episodes e JOIN media_files m ON m.episode_id=e.episode_id
                        WHERE e.title_id=t.title_id AND e.needs_review=0
                          AND m.location_id IN ({location_sql})
                    ) OR EXISTS (
                        SELECT 1 FROM movies v JOIN media_files m ON m.movie_id=v.movie_id
                        WHERE v.title_id=t.title_id AND v.needs_review=0
                          AND m.location_id IN ({location_sql})
                    )
                )
                ORDER BY t.display_title COLLATE NOCASE""",
            (*locations, *locations)):
        titles.append(TitleInfo(row[1], row[2], row[3], row[4],
                                _logical_count(ranges.get(row[0], [])), row[5]))
    return titles


# --- posters ----------------------------------------------------------------

def default_fetch(url: str) -> bytes:
    request = urllib.request.Request(url, headers={"User-Agent": "Seru/0.1"})
    with urllib.request.urlopen(request, timeout=20) as response:
        return response.read(MAX_POSTER_BYTES + 1)


def _image_extension(data: bytes) -> str | None:
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return ".png"
    if data.startswith(b"\xff\xd8\xff"):
        return ".jpg"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return ".webp"
    return None


def download_poster(url: str, artwork_dir: Path, provider: str, provider_id: str,
                    fetch: Callable[[str], bytes] = default_fetch) -> Path:
    """Save a poster as <artwork_dir>/<provider>/<id>.<ext> and return the path.

    An existing non-empty file for the same provider and id is reused, so two
    titles that match the same show download one poster. A response that is not
    an image (an error page, say) is rejected instead of saved.
    """
    safe_id = re.sub(r"[^\w.-]", "_", str(provider_id))
    folder = Path(artwork_dir) / provider
    for existing in sorted(folder.glob(f"{safe_id}.*")):
        if existing.is_file() and existing.stat().st_size > 0:
            return existing
    data = fetch(url)
    if not data or len(data) > MAX_POSTER_BYTES:
        raise ValueError("poster download was empty or too large")
    extension = _image_extension(data)
    if extension is None:
        raise ValueError("poster download was not an image")
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / f"{safe_id}{extension}"
    descriptor, temporary = tempfile.mkstemp(prefix=".dl-", dir=folder)
    try:
        with os.fdopen(descriptor, "wb") as handle:
            handle.write(data)
        os.replace(temporary, target)
    except BaseException:
        try:
            os.unlink(temporary)
        except OSError:
            pass
        raise
    return target


def _poster_for(candidate: Candidate, artwork_dir: Path, fetch) -> Path | None:
    if not candidate.cover_url:
        return None
    return download_poster(candidate.cover_url, artwork_dir, candidate.provider,
                           candidate.provider_id, fetch)


# --- candidates <-> JSON ----------------------------------------------------

def candidate_to_json(c: Candidate) -> dict:
    return {"provider": c.provider, "provider_id": c.provider_id, "titles": list(c.titles),
            "format": c.format, "episodes": c.episodes, "episodes_is_total": c.episodes_is_total,
            "year": c.year, "cover_url": c.cover_url, "raw": c.raw}


def candidate_from_json(d: dict) -> Candidate:
    return Candidate(d["provider"], str(d["provider_id"]), tuple(d.get("titles") or ()),
                     d.get("format") or "UNKNOWN", d.get("episodes"),
                     bool(d.get("episodes_is_total")), d.get("year"), d.get("cover_url"),
                     d.get("raw"))


# --- storage (user.db) ------------------------------------------------------

class RepositoryStore:
    """Reads and writes through a LibraryRepository.

    The match itself goes through repository.set_metadata_match so any side
    effects Seru attaches to it still happen. The cache and pending rows are
    written to user.db directly, using the schemas Seru defines.
    """

    def __init__(self, repository) -> None:
        self.repo = repository
        self.db = repository.user_connection

    def _exists(self, sql: str, args: tuple) -> bool:
        try:
            return self.db.execute(sql, args).fetchone() is not None
        except sqlite3.OperationalError:   # table not created yet (dry run)
            return False

    def is_matched(self, library_type: str, title_key: str) -> bool:
        placeholders = ",".join("?" for _ in ACTIVE_PROVIDERS)
        return self._exists(
            f"SELECT 1 FROM metadata_matches WHERE library_type=? AND title_key=? "
            f"AND provider IN ({placeholders})",
            (library_type, title_key, *ACTIVE_PROVIDERS))

    def existing_match(self, library_type: str, title_key: str):
        try:
            return self.db.execute(
                "SELECT provider,provider_id,artwork_path FROM metadata_matches "
                "WHERE library_type=? AND title_key=?",
                (library_type, title_key),
            ).fetchone()
        except sqlite3.OperationalError:
            return None

    def has_override(self, library_type: str, title_key: str) -> bool:
        return self._exists("SELECT 1 FROM metadata_overrides WHERE library_type=? AND title_key=?",
                            (library_type, title_key))

    def is_pending(self, library_type: str, title_key: str) -> bool:
        return self._exists("SELECT 1 FROM metadata_pending WHERE library_type=? AND title_key=?",
                            (library_type, title_key))

    def save_match(self, library_type: str, title_key: str, candidate: Candidate,
                   artwork_path: str | None) -> None:
        payload = json.dumps(candidate.raw if candidate.raw is not None else {}, ensure_ascii=False)
        self.db.execute(
            """INSERT INTO metadata_cache(provider, provider_id, payload_json, artwork_path)
               VALUES (?,?,?,?)
               ON CONFLICT(provider, provider_id) DO UPDATE SET
                 payload_json=excluded.payload_json,
                 artwork_path=COALESCE(excluded.artwork_path, metadata_cache.artwork_path),
                 fetched_at=CURRENT_TIMESTAMP""",
            (candidate.provider, candidate.provider_id, payload, artwork_path))
        self.repo.set_metadata_match(library_type, title_key, candidate.provider,
                                     candidate.provider_id, artwork_path)
        self.db.execute("DELETE FROM metadata_pending WHERE library_type=? AND title_key=?",
                        (library_type, title_key))
        self.db.commit()

    def save_pending(self, library_type: str, title_key: str, reason: str,
                     options: list[dict]) -> None:
        self.db.execute(
            """INSERT INTO metadata_pending(library_type, title_key, reason, options_json)
               VALUES (?,?,?,?)
               ON CONFLICT(library_type, title_key) DO UPDATE SET
                 reason=excluded.reason, options_json=excluded.options_json,
                 noted_at=CURRENT_TIMESTAMP""",
            (library_type, title_key, reason, json.dumps(options, ensure_ascii=False)))
        self.db.commit()


# --- the sync loop ----------------------------------------------------------

def _options(result: MatchResult) -> list[dict]:
    ordered = ([result.chosen] if result.chosen else []) + list(result.options)
    seen, out = set(), []
    for scored in ordered:
        key = (scored.candidate.provider, scored.candidate.provider_id)
        if key not in seen:
            seen.add(key)
            out.append(candidate_to_json(scored.candidate))
    return out[:MAX_OPTIONS]


def _sync_one(title: TitleInfo, store, providers_for, artwork_dir: Path, fetch,
              retry_pending: bool, dry_run: bool) -> tuple[str, str]:
    lt, key = title.library_type, title.title_key
    if store.is_matched(lt, key):
        return "skipped", "already matched"
    old_match = store.existing_match(lt, key)

    def transition(detail: str) -> str:
        if old_match is None:
            return detail
        return (f"{old_match['provider']}:{old_match['provider_id']} -> {detail}")

    if store.has_override(lt, key):
        return "skipped", "manual override"
    if store.is_pending(lt, key) and not retry_pending:
        return "skipped", "waiting for confirmation"
    providers = providers_for(lt)
    if not providers:
        return "skipped", "no provider configured for this library"
    result = match_title(title.title, providers, kind=title.kind,
                         episodes=title.episodes, year=title.year)
    if result.errors:
        failed = "; ".join(n for n in result.notes if "lookup failed" in n)
        return "deferred", transition(failed or "provider error")
    # Only a high-confidence match is stored. Everything else is held for confirmation.
    if result.chosen and result.confidence == "high" and not result.ambiguous:
        c = result.chosen.candidate
        label = f"{c.provider}:{c.provider_id} {c.titles[0]}" + (f" [{result.decided_by}]" if result.decided_by else "")
        if not dry_run:
            path = _poster_for(c, artwork_dir, fetch)   # raises on failure -> deferred
            store.save_match(lt, key, c, str(path) if path else None)
        return "matched", transition(label)
    reason = "low_confidence" if result.chosen else ("ambiguous" if result.ambiguous else "no_match")
    if not dry_run:
        store.save_pending(lt, key, reason, _options(result))
    detail = reason + (": " + "; ".join(result.notes) if result.notes else "")
    return "pending", transition(detail)


def sync_titles(titles: list[TitleInfo], store, providers_for, artwork_dir: Path, *,
                fetch=default_fetch, retry_pending: bool = False, dry_run: bool = False,
                should_stop: Callable[[], bool] | None = None,
                on_result: Callable[[TitleInfo, str, str], None] | None = None) -> SyncReport:
    report = SyncReport(dry_run=dry_run)
    for title in titles:
        if should_stop and should_stop():
            report.stopped = True
            break
        try:
            outcome, detail = _sync_one(title, store, providers_for, Path(artwork_dir), fetch,
                                        retry_pending, dry_run)
        except Exception as error:   # one bad title must not stop the run
            outcome, detail = "deferred", f"{type(error).__name__}: {error}"
        setattr(report, outcome, getattr(report, outcome) + 1)
        if on_result:
            on_result(title, outcome, detail)
    return report


def confirm_match(store, artwork_dir: Path, library_type: str, title_key: str, option: dict,
                  fetch=default_fetch) -> None:
    """Save a candidate the user picked from a pending title's options."""
    candidate = candidate_from_json(option)
    path = _poster_for(candidate, Path(artwork_dir), fetch)
    store.save_match(library_type, title_key, candidate, str(path) if path else None)


# --- wiring -----------------------------------------------------------------

def default_artwork_dir() -> Path:
    base = Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local" / "share"))
    return base / "seru" / "artwork"


def load_tmdb_credential() -> str:
    key = os.environ.get("TMDB_API_KEY", "").strip()
    if key:
        return key
    base = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config"))
    try:
        return (base / "seru" / "tmdb_key").read_text().strip()
    except OSError:
        return ""


def build_providers(tmdb_credential: str) -> Callable[[str], list]:
    anilist = AniListProvider()
    tmdb = TMDBProvider(tmdb_credential) if tmdb_credential else None

    def providers_for(library_type: str) -> list:
        if library_type == "anime":
            return [anilist] + ([tmdb] if tmdb else [])
        return [tmdb] if tmdb else []

    return providers_for


def sync_library(database_path: Path, providers_for, artwork_dir: Path, *, limit: int | None = None,
                 **options) -> SyncReport:
    from seru.database.repository import LibraryRepository   # imported late: needs Seru
    dry_run = bool(options.get("dry_run"))
    repository = (_ReadOnlyRepository(database_path) if dry_run
                  else LibraryRepository(database_path))
    try:
        titles = load_titles(repository.connection)
        if limit:
            titles = titles[:limit]
        store = RepositoryStore(repository)
        return sync_titles(titles, store, providers_for, artwork_dir, **options)
    finally:
        repository.close()


class _ReadOnlyRepository:
    """Read-only database handles for a dry run; opening won't migrate schemas."""

    def __init__(self, database_path: Path) -> None:
        database_path = Path(database_path).resolve()
        user_database_path = database_path.with_name("user.db")
        self.connection = sqlite3.connect(database_path.as_uri() + "?mode=ro", uri=True)
        try:
            self.user_connection = sqlite3.connect(
                user_database_path.as_uri() + "?mode=ro", uri=True)
        except Exception:
            self.connection.close()
            raise
        self.connection.row_factory = sqlite3.Row
        self.user_connection.row_factory = sqlite3.Row

    def close(self) -> None:
        self.connection.close()
        self.user_connection.close()


class BackgroundSync:
    """Runs sync_library on a worker thread.

    The worker opens its own LibraryRepository (SQLite connections are per-thread).
    Callbacks go through `dispatch`: pass GLib.idle_add in the app so they run on
    the UI thread. The default calls them directly on the worker thread.

        sync = BackgroundSync(db_path, providers_for, artwork_dir,
                              dispatch=GLib.idle_add, on_result=..., on_done=...)
        sync.start()      # returns False if a run is already in progress
        sync.cancel()     # stops after the title being processed

    on_result(title, outcome, detail) fires per title. on_done(report, error) fires
    once: report is None and error is set if the run crashed.
    """

    def __init__(self, database_path: Path, providers_for, artwork_dir: Path, *,
                 dispatch=None, on_result=None, on_done=None, runner=None, **options) -> None:
        self._args = (database_path, providers_for, artwork_dir)
        self._options = options
        self._dispatch = dispatch or (lambda function, *args: function(*args))
        self._on_result, self._on_done = on_result, on_done
        self._runner = runner or sync_library
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    @property
    def running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def start(self) -> bool:
        if self.running:
            return False
        self._stop.clear()
        self._thread = threading.Thread(target=self._work, name="seru-metadata-sync", daemon=True)
        self._thread.start()
        return True

    def cancel(self) -> None:
        self._stop.set()

    def join(self, timeout: float | None = None) -> None:
        if self._thread is not None:
            self._thread.join(timeout)

    def _work(self) -> None:
        def on_result(title: TitleInfo, outcome: str, detail: str) -> None:
            if self._on_result:
                self._dispatch(self._on_result, title, outcome, detail)

        try:
            report = self._runner(*self._args, should_stop=self._stop.is_set,
                                  on_result=on_result, **self._options)
        except Exception as error:
            if self._on_done:
                self._dispatch(self._on_done, None, error)
            return
        if self._on_done:
            self._dispatch(self._on_done, report, None)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--db", required=True, type=Path,
                        help="the path Seru passes to LibraryRepository")
    parser.add_argument("--artwork-dir", type=Path, default=default_artwork_dir())
    parser.add_argument("--apply", action="store_true", help="write matches and posters (default: dry run)")
    parser.add_argument("--retry-pending", action="store_true", help="re-run titles awaiting confirmation")
    parser.add_argument("--limit", type=int, help="only the first N titles (alphabetical)")
    args = parser.parse_args(argv)
    credential = load_tmdb_credential()
    if not credential:
        print("No TMDB credential found; anime goes through AniList only.", file=sys.stderr)

    def show(title: TitleInfo, outcome: str, detail: str) -> None:
        print(f"{outcome:9} {title.title}  ->  {detail}", flush=True)

    report = sync_library(args.db, build_providers(credential), args.artwork_dir,
                          limit=args.limit, dry_run=not args.apply,
                          retry_pending=args.retry_pending, on_result=show)
    print("\n" + report.summary())
    return 0


if __name__ == "__main__":
    sys.exit(main())

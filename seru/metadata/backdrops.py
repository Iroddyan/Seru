"""Hero backdrops for Seru's detail page.

For every title, find its TMDB id, download the best backdrop once, and record the result in
user.db (`metadata_backdrops`) next to, not inside, `metadata_matches`: that table holds one
provider per title, and an AniList match must stay an AniList match.

Rules (same spirit as sync.py):
  * A manual TMDB override or an existing TMDB match supplies the id directly.
  * Otherwise the existing matcher runs against TMDB only; the id is used only when the result
    is high confidence and unambiguous. Anything else is recorded as 'unmatched' and the title
    simply has no hero image. It never writes a metadata_pending row, so the "need confirmation"
    count is not inflated by art-only questions.
  * A provider outage or a failed download stores nothing, so the title is retried next run.
  * 'ok', 'none' (TMDB has no backdrop) and 'unmatched' are skipped on later runs;
    pass retry_unmatched=True to look again.

Nothing here touches the UI. Use it through BackgroundSync(runner=sync_backdrops_library).
"""
from __future__ import annotations

import json
import os
import shutil
import sqlite3
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

try:  # inside the seru package
    from .matcher import match_title
    from .sync import TitleInfo, _ReadOnlyRepository, load_titles
except ImportError:  # flat layout: tests
    from matcher import match_title
    from sync import TitleInfo, _ReadOnlyRepository, load_titles

API = "https://api.themoviedb.org/3"
IMG = "https://image.tmdb.org/t/p"
HERO_WIDTH = 1920
# TMDB serves backdrops only at w300, w780, w1280 and original (there is no w1920).
# "original" is sharp enough for a 1920 hero but is a 4K download; "w1280" is a fraction of the
# data and looks soft stretched across a full-width hero.
BACKDROP_SIZE = "original"


class TmdbError(Exception):
    """Network, HTTP, JSON or image failure; the title is retried on the next run."""

    def __init__(self, message: str, *, status_code: int | None = None) -> None:
        super().__init__(message)
        self.status_code = status_code


# --- TMDB images ------------------------------------------------------------

def _get_json(path: str, credential: str, params: dict[str, str] | None = None, timeout: int = 15) -> dict:
    query = dict(params or {})
    headers = {"accept": "application/json", "User-Agent": "Seru/0.1"}
    if len(credential) > 40:   # v4 read token (JWT); v3 keys are 32 chars (same rule as matcher.py)
        headers["Authorization"] = f"Bearer {credential}"
    else:
        query["api_key"] = credential
    url = f"{API}{path}" + (f"?{urllib.parse.urlencode(query)}" if query else "")
    try:
        with urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=timeout) as response:
            data = json.load(response)
        if not isinstance(data, dict):
            raise TmdbError("Invalid TMDB JSON response")
        return data
    except urllib.error.HTTPError as error:
        raise TmdbError(f"HTTP {error.code}", status_code=error.code) from error
    except (OSError, ValueError) as error:  # URLError/HTTPError are OSError subclasses
        raise TmdbError(str(error)) from error


def best_backdrop(credential: str, tmdb_id: int, kind: str = "tv") -> dict | None:
    """Pick the best no-language backdrop; fall back to any language if there is none."""
    for languages in ("null", "null,ja,en"):
        data = _get_json(f"/{kind}/{tmdb_id}/images", credential, {"include_image_language": languages})
        backdrops = data.get("backdrops", [])
        if languages == "null":
            backdrops = [b for b in backdrops if b.get("iso_639_1") is None]
        if backdrops:
            return max(backdrops, key=lambda b: (b.get("width", 0) >= HERO_WIDTH,
                                                 b.get("vote_average", 0),
                                                 b.get("vote_count", 0),
                                                 b.get("width", 0)))
    return None


def backdrop_path(artwork_dir: Path, kind: str, tmdb_id: int) -> Path:
    """artwork/tmdb/<kind>-<id>-backdrop.jpg (posters use artwork/tmdb/<id>.<ext>, no clash)."""
    return Path(artwork_dir) / "tmdb" / f"{kind}-{tmdb_id}-backdrop.jpg"


def fetch_backdrop(credential: str, tmdb_id: int, kind: str, dest: Path, size: str = BACKDROP_SIZE) -> bool:
    """Download the best backdrop at `size`, downscale to HERO_WIDTH, save a JPEG at `dest`.

    Returns False when TMDB has no usable backdrop. Raises TmdbError on network/image failure.
    """
    import gi
    gi.require_version("GdkPixbuf", "2.0")
    from gi.repository import GdkPixbuf, GLib

    pick = best_backdrop(credential, tmdb_id, kind)
    if pick is None:
        return False
    dest.parent.mkdir(parents=True, exist_ok=True)
    raw, out = dest.with_name(dest.name + ".part"), dest.with_name(dest.name + ".new")
    try:
        try:
            with urllib.request.urlopen(f"{IMG}/{size}{pick['file_path']}", timeout=30) as response, \
                    open(raw, "wb") as handle:
                shutil.copyfileobj(response, handle)
        except OSError as error:
            raise TmdbError(str(error)) from error
        try:
            pixbuf = GdkPixbuf.Pixbuf.new_from_file(str(raw))
            if pixbuf.get_width() > HERO_WIDTH:
                height = round(pixbuf.get_height() * HERO_WIDTH / pixbuf.get_width())
                pixbuf = pixbuf.scale_simple(HERO_WIDTH, height, GdkPixbuf.InterpType.HYPER)
            pixbuf.savev(str(out), "jpeg", ["quality"], ["88"])
        except GLib.Error as error:
            raise TmdbError(str(error)) from error
        os.replace(out, dest)
        return True
    finally:
        raw.unlink(missing_ok=True)
        out.unlink(missing_ok=True)


# --- storage (user.db) ------------------------------------------------------

class BackdropStore:
    """Reads matches and reads/writes metadata_backdrops through a LibraryRepository."""

    def __init__(self, repository) -> None:
        self.db = repository.user_connection

    def _one(self, sql: str, args: tuple):
        try:
            return self.db.execute(sql, args).fetchone()
        except sqlite3.OperationalError:   # table not created yet (dry run on an old user.db)
            return None

    def row(self, library_type: str, title_key: str):
        return self._one("SELECT * FROM metadata_backdrops WHERE library_type=? AND title_key=?",
                         (library_type, title_key))

    def known_tmdb_id(self, library_type: str, title_key: str) -> int | None:
        """A manual TMDB override wins, then an existing TMDB match. AniList/Kitsu ids don't count."""
        for table in ("metadata_overrides", "metadata_matches"):
            found = self._one(f"SELECT provider, provider_id FROM {table} WHERE library_type=? AND title_key=?",
                              (library_type, title_key))
            if found is not None and found[0] == "tmdb" and str(found[1]).isdigit():
                return int(found[1])
        return None

    def save(self, library_type: str, title_key: str, kind: str | None, tmdb_id: int | None,
             artwork_path: str | None, status: str) -> None:
        self.db.execute(
            """INSERT INTO metadata_backdrops(library_type,title_key,tmdb_kind,tmdb_id,artwork_path,status)
               VALUES(?,?,?,?,?,?) ON CONFLICT(library_type,title_key) DO UPDATE SET
               tmdb_kind=excluded.tmdb_kind,tmdb_id=excluded.tmdb_id,
               artwork_path=excluded.artwork_path,status=excluded.status,checked_at=CURRENT_TIMESTAMP""",
            (library_type, title_key, kind, tmdb_id, artwork_path, status))
        self.db.commit()


# --- the pass ---------------------------------------------------------------

@dataclass
class BackdropReport:
    fetched: int = 0     # a backdrop is now cached for the title
    none: int = 0        # matched, but TMDB has no backdrop
    unmatched: int = 0   # no confident TMDB match; the title keeps the no-image hero
    deferred: int = 0    # provider or download error; retried next run
    skipped: int = 0     # already done
    stopped: bool = False
    dry_run: bool = False

    def summary(self) -> str:
        prefix = "Dry run: " if self.dry_run else ""
        return (f"{prefix}{self.fetched} backdrops, {self.none} without one on TMDB, "
                f"{self.unmatched} unmatched, {self.deferred} deferred (will retry), {self.skipped} skipped"
                + (", stopped early" if self.stopped else ""))


def _one(title: TitleInfo, store, tmdb, credential: str, artwork_dir: Path, fetch,
         retry_unmatched: bool, dry_run: bool) -> tuple[str, str]:
    lt, key = title.library_type, title.title_key
    kind = "movie" if title.kind == "movie" else "tv"
    row = store.row(lt, key)
    if row is not None:
        if row["status"] == "none":
            return "skipped", "TMDB has no backdrop"
        if row["status"] == "ok" and row["artwork_path"] and Path(row["artwork_path"]).is_file():
            return "skipped", "already cached"
        if row["status"] == "unmatched" and not retry_unmatched:
            return "skipped", "no confident TMDB match"
    tmdb_id = (int(row["tmdb_id"]) if row is not None and row["tmdb_id"] is not None
               else store.known_tmdb_id(lt, key))
    if tmdb_id is None:
        if tmdb is None:
            return "skipped", "no TMDB credential"
        result = match_title(title.title, [tmdb], kind=title.kind, episodes=title.episodes, year=title.year)
        if result.errors:
            return "deferred", "; ".join(n for n in result.notes if "failed" in n) or "provider error"
        if not (result.chosen and result.confidence == "high" and not result.ambiguous):
            if not dry_run:
                store.save(lt, key, None, None, None, "unmatched")
            return "unmatched", "; ".join(result.notes) or "no confident TMDB match"
        tmdb_id = int(result.chosen.candidate.provider_id)
    dest = backdrop_path(artwork_dir, kind, tmdb_id)
    have = dest.is_file() and dest.stat().st_size > 0      # shared by another title, or cached before
    if not have:
        if dry_run:
            return "fetched", f"tmdb {kind}/{tmdb_id} (dry run)"
        try:
            have = fetch(credential, tmdb_id, kind, dest)
        except TmdbError as error:
            return "deferred", str(error)
    if not dry_run:
        store.save(lt, key, kind, tmdb_id, str(dest) if have else None, "ok" if have else "none")
    return ("fetched" if have else "none"), f"tmdb {kind}/{tmdb_id}"


def sync_backdrops(titles: list[TitleInfo], store, tmdb, credential: str, artwork_dir: Path, *,
                   fetch=fetch_backdrop, retry_unmatched: bool = False, dry_run: bool = False,
                   should_stop: Callable[[], bool] | None = None,
                   on_result: Callable[[TitleInfo, str, str], None] | None = None) -> BackdropReport:
    report = BackdropReport(dry_run=dry_run)
    for title in titles:
        if should_stop and should_stop():
            report.stopped = True
            break
        try:
            outcome, detail = _one(title, store, tmdb, credential, Path(artwork_dir), fetch,
                                   retry_unmatched, dry_run)
        except Exception as error:   # one bad title must not stop the run
            outcome, detail = "deferred", f"{type(error).__name__}: {error}"
        setattr(report, outcome, getattr(report, outcome) + 1)
        if on_result:
            on_result(title, outcome, detail)
    return report


def sync_backdrops_library(database_path: Path, providers_for, artwork_dir: Path, *, credential: str = "",
                           limit: int | None = None, **options) -> BackdropReport:
    """BackgroundSync-compatible runner: BackgroundSync(..., credential=..., runner=sync_backdrops_library)."""
    if not credential:
        return BackdropReport(dry_run=bool(options.get("dry_run")))
    from seru.database.repository import LibraryRepository   # imported late: needs Seru
    dry_run = bool(options.get("dry_run"))
    repository = _ReadOnlyRepository(database_path) if dry_run else LibraryRepository(database_path)
    try:
        titles = load_titles(repository.connection)
        if limit:
            titles = titles[:limit]
        tmdb = next((p for p in providers_for("anime") if getattr(p, "name", "") == "tmdb"), None)
        return sync_backdrops(titles, BackdropStore(repository), tmdb, credential, Path(artwork_dir), **options)
    finally:
        repository.close()

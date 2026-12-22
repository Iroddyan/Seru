"""SQLite access to the rebuildable index and durable Seru-owned data."""
from __future__ import annotations

from collections import Counter
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime, timezone
import hashlib
import json
import math
import os
from pathlib import Path
import re
import shutil
import sqlite3
import uuid

from .coverage import attach_coverage, coverage_statistics
from .credits import CreditsRepositoryMixin
from .discovery import DiscoveryRepositoryMixin
from .watching import WatchingRepositoryMixin
from .wishlist import WishlistRepositoryMixin
from .recommendations import RankedTasteRepositoryMixin
from .collections import CollectionsRepositoryMixin
from .progress import ProgressRepositoryMixin
from .title_transfer import TitleTransferRepositoryMixin
from .migrations import (
    backup_database,
    initialize_user_database,
    migrate_index,
    schema_version,
    transfer_legacy_user_data,
)
from .schema import INDEX_FILE_DATES_SCHEMA_SQL, INDEX_SCHEMA_VERSION, USER_SCHEMA_VERSION
from ..media.ffprobe import MediaMetadata
from ..metadata.titles import preferred_display_title
from ..metadata.genre_aliases import canonical_genre, genre_key, normalize_genres
from ..metadata.canon_runs import canon_run
from ..favorites import rank_for
from ..presentation.favorites_snapshot import FavoriteSnapshot
from ..presentation.cards import resolve_release_year


LIBRARY_TYPES = ("anime", "tv", "movies", "cartoons")
# AniList indexes some sequels separately while TMDB numbers them as seasons.
# Match both provider IDs so a rematch or a similarly named title is unaffected.
_TMDB_ANIME_SEASONS = {
    105248: {"195539": 2},  # Cyberpunk: Edgerunners 2
}
YEAR_SUFFIX = re.compile(r"\s*\(((?:19|20|21)\d{2})\)\s*$")
TECHNICAL_TAG = re.compile(r"\s*\[[^]]*\]\s*$")
# Index locations under the "Unwatched folder" carry this prefix; every other one is watched.
UNWATCHED_PREFIX = "unwatched:"
_UNWATCHED_SQL = f"m.location_id GLOB '{UNWATCHED_PREFIX}*'"
# Legacy titles.kind follows the library. Card kind follows the complete title's
# indexed contents, so an Anime film uses film dates even on a filtered side.
_CARD_KIND_SQL = """CASE WHEN EXISTS(SELECT 1 FROM episodes ce WHERE ce.title_id=t.title_id)
    THEN 'series' WHEN EXISTS(SELECT 1 FROM movies cm WHERE cm.title_id=t.title_id)
    THEN 'movie' ELSE t.kind END"""

# Choose overrides before joining the cache. An uncached override must
# suppress the automatic match, including its artwork.
_METADATA_SOURCES_SQL = """WITH sources AS (
    SELECT library_type,title_key,provider,provider_id,NULL AS artwork_path
    FROM metadata_overrides
    UNION ALL
    SELECT m.library_type,m.title_key,m.provider,m.provider_id,m.artwork_path
    FROM metadata_matches m
    WHERE NOT EXISTS (SELECT 1 FROM metadata_overrides o
                      WHERE o.library_type=m.library_type AND o.title_key=m.title_key)
)"""


def unwatched_location_id(library_type: str, folder_name: str) -> str:
    return f"{UNWATCHED_PREFIX}{library_type}:{folder_name.casefold()}"


def is_unwatched_location(location_id: str) -> bool:
    return location_id.startswith(UNWATCHED_PREFIX)


def _title_key(title: str) -> str:
    return re.sub(r"\s+", " ", title).strip().casefold()


def _movie_display(title: str, library_type: str) -> tuple[str, int | None]:
    match = YEAR_SUFFIX.search(title)
    year = int(match.group(1)) if match else None
    if library_type in {"movies", "cartoons"} and match:
        return title[:match.start()].strip() or title, year
    return title, year


_CODEC_NAMES = {
    "h264": "AVC", "avc": "AVC", "avc1": "AVC", "x264": "AVC",
    "hevc": "HEVC", "h265": "HEVC", "x265": "HEVC", "hvc1": "HEVC",
    "av1": "AV1", "vp9": "VP9", "mpeg4": "MPEG-4", "mpeg2video": "MPEG-2", "vc1": "VC-1",
}

# Width-based so a cropped 1920x800 film still counts as 1080p. A file with only a height is
# treated as 16:9. Anything with neither is "Unknown" (not probed yet).
_WIDTH_SQL = "COALESCE(m.width,m.height*16/9)"
_RESOLUTION_SQL = f"""CASE WHEN m.width IS NULL AND m.height IS NULL THEN 'Unknown'
    WHEN {_WIDTH_SQL}>=3200 THEN '4K' WHEN {_WIDTH_SQL}>=1800 THEN '1080p'
    WHEN {_WIDTH_SQL}>=1200 THEN '720p' WHEN {_WIDTH_SQL}>=600 THEN '480p' ELSE 'SD' END"""
_RESOLUTION_ORDER = ("4K", "1080p", "720p", "480p", "SD", "Unknown")


def _codec_label(raw: str) -> str:
    """Friendly codec name for a probed ``video_codec`` value ('' when never probed)."""
    key = raw.strip().casefold()
    if not key:
        return "Unknown"
    return _CODEC_NAMES.get(key, key.upper())


def _metadata_genres(payload: object) -> list[str]:
    """Names resolved with the same rules as the Genres directory."""
    raw = payload.get("genres") if isinstance(payload, dict) else None
    return normalize_genres(raw)


def _metadata_studios(payload: object) -> list[dict[str, object]]:
    """Resolve organizations using the Production Studios directory's precedence."""
    if not isinstance(payload, dict):
        return []
    studios_data = payload.get("studios")
    nodes = studios_data.get("nodes", []) if isinstance(studios_data, dict) else []
    animation = [node for node in nodes if isinstance(node, dict)
                 and node.get("isAnimationStudio") and node.get("name")]
    if animation:
        organizations = animation
    else:
        organizations = [node for node in nodes if isinstance(node, dict) and node.get("name")]
        production = payload.get("production_companies") or payload.get("networks") or []
        if isinstance(production, list):
            organizations.extend(company for company in production
                                 if isinstance(company, dict) and company.get("name"))
    result, seen = [], set()
    for organization in organizations:
        name = str(organization.get("name", "")).strip()
        if name and name.casefold() not in seen:
            result.append(organization)
            seen.add(name.casefold())
    return result


class LibraryRepository(DiscoveryRepositoryMixin, CreditsRepositoryMixin, TitleTransferRepositoryMixin,
                        ProgressRepositoryMixin, WatchingRepositoryMixin, CollectionsRepositoryMixin,
                        WishlistRepositoryMixin, RankedTasteRepositoryMixin):
    """Repository façade preserving the old anime-named UI methods.

    ``database_path`` is the rebuildable index. The adjacent ``user.db`` owns
    favorites, launches, playback positions, metadata overrides, and cache.
    """

    def __init__(self, database_path: Path, user_database_path: Path | None = None) -> None:
        self.database_path = Path(database_path)
        self._favorites_snapshot: FavoriteSnapshot | None = None
        self.database_path.parent.mkdir(parents=True, exist_ok=True)
        self.user_database_path = Path(user_database_path or self.database_path.with_name("user.db"))
        self.user_database_path.parent.mkdir(parents=True, exist_ok=True)

        # Adopt the old default filename without losing the pre-migration file.
        legacy_default = self.database_path.with_name("library.sqlite3")
        if (self.database_path.name == "index.db" and not self.database_path.exists()
                and legacy_default.exists()):
            backup_database(legacy_default)
            legacy_default.replace(self.database_path)

        had_index = self.database_path.exists() and self.database_path.stat().st_size > 0
        had_user = self.user_database_path.exists() and self.user_database_path.stat().st_size > 0
        self.connection = sqlite3.connect(self.database_path)
        self.connection.row_factory = sqlite3.Row
        self.connection.execute("PRAGMA foreign_keys=ON")
        self.user_connection = sqlite3.connect(self.user_database_path)
        self.user_connection.row_factory = sqlite3.Row
        self.user_connection.execute("PRAGMA foreign_keys=ON")

        # Back up both files before the first schema or ownership change.
        if had_index and schema_version(self.connection) < INDEX_SCHEMA_VERSION:
            backup_database(self.database_path)
        if had_user and (schema_version(self.user_connection) < USER_SCHEMA_VERSION
                         or not self._table_exists(self.user_connection, "credit_fetch_state")
                         or not self._table_exists(self.user_connection, "discovery_episodes")):
            backup_database(self.user_database_path)

        initialize_user_database(self.user_connection)
        if schema_version(self.connection) == 0 and self._table_exists(self.connection, "anime"):
            self.user_connection.execute("BEGIN IMMEDIATE")
            try:
                transfer_legacy_user_data(self.connection, self.user_connection, self.database_path)
                self.user_connection.commit()
            except Exception:
                self.user_connection.rollback()
                self.close()
                raise
        migrate_index(self.connection)
        if self.connection.execute(
                "SELECT 1 FROM sqlite_master WHERE type='trigger' AND name='media_files_keep_date'"
        ).fetchone() is None:
            self.connection.executescript(INDEX_FILE_DATES_SCHEMA_SQL)
        self._scanning = False
        self._pending_discovery = set()
        self.discovery_batch = None
        if not self.user_connection.execute("SELECT 1 FROM discovery_titles LIMIT 1").fetchone():
            self._record_discovery("baseline")

    @staticmethod
    def _table_exists(connection: sqlite3.Connection, name: str) -> bool:
        return connection.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)
        ).fetchone() is not None

    def close(self) -> None:
        try:
            self.connection.close()
        finally:
            self.user_connection.close()

    def set_favorites_snapshot(self, snapshot: FavoriteSnapshot | None) -> None:
        """Use a fixed ranking for this repository only; None restores live matching."""
        self._favorites_snapshot = snapshot

    def _personal_rank_for(self, title: object, title_key: object = "") -> int | None:
        if self._favorites_snapshot is not None:
            return self._favorites_snapshot.rank_for(title, title_key)
        return rank_for(title, title_key)

    def begin_scan(self, location_id: str, root_path: Path, library_type: str = "anime") -> None:
        self.connection.execute(
            """INSERT INTO library_locations(location_id,root_path,library_type)
               VALUES(?,?,?) ON CONFLICT(location_id) DO UPDATE SET
               root_path=excluded.root_path,library_type=excluded.library_type,
               updated_at=CURRENT_TIMESTAMP""",
            (location_id, str(root_path.resolve()), library_type),
        )

    @contextmanager
    def scan_batch(self, location_id: str, root: Path, library_type: str) -> Iterator[None]:
        """Finalize one root or watcher batch before publishing its discoveries."""
        if self._scanning:
            raise RuntimeError("Nested scanner batches are not supported")
        pending = self._pending_discovery.copy()
        self._scanning = True
        try:
            with self.connection:
                self.begin_scan(location_id, root, library_type)
                # Install on the scanner's writer, including for existing v2 indexes.
                # Opening a repository for an ordinary read never needs this DDL.
                self.connection.execute(
                    "CREATE INDEX IF NOT EXISTS media_files_relocation_idx "
                    "ON media_files(location_id, device_id, inode)"
                )
                yield
                self._remove_orphan_items()
        except BaseException:
            self._pending_discovery = pending
            raise
        finally:
            self._scanning = False
        self._commit_discovery()

    def prune_unconfigured_locations(self, configured: dict[str, tuple[str, str]]) -> int:
        """Drop stale index entries for roots no longer configured in Settings.

        The index is rebuildable. A root that remains configured is retained even
        while its drive is unavailable; only missing or changed location records
        are pruned. User-owned metadata and playback data live in user.db and are
        intentionally left alone.
        """
        locations = self.connection.execute(
            "SELECT location_id,root_path,library_type FROM library_locations"
        ).fetchall()
        stale = [str(row["location_id"]) for row in locations
                 if configured.get(str(row["location_id"])) !=
                 (str(row["root_path"]), str(row["library_type"]))]
        if not stale:
            return 0
        self.connection.execute("BEGIN IMMEDIATE")
        try:
            self.connection.executemany(
                "DELETE FROM media_files WHERE location_id=?", ((location_id,) for location_id in stale)
            )
            self.connection.executemany(
                "DELETE FROM library_locations WHERE location_id=?", ((location_id,) for location_id in stale)
            )
            self._remove_orphan_items()
            self.connection.commit()
        except Exception:
            self.connection.rollback()
            raise
        return len(stale)

    def remove_location_files(self, location_id: str) -> int:
        """Drop everything indexed under a folder that has been removed from disk."""
        removed = self.connection.execute(
            "DELETE FROM media_files WHERE location_id=?", (location_id,)
        ).rowcount
        self._remove_orphan_items()
        self.connection.commit()
        return removed

    def _first_seen(self, file_size: int, modified_ns: int) -> str | None:
        """When this same file was first indexed, under any folder or path.

        Moving a file keeps its size and modification time, which is what identifies it.
        """
        row = self.connection.execute(
            """SELECT MIN(discovered_at) FROM (
                 SELECT discovered_at FROM media_files WHERE file_size=? AND modified_ns=?
                 UNION ALL
                 SELECT discovered_at FROM removed_files WHERE file_size=? AND modified_ns=?)""",
            (file_size, modified_ns, file_size, modified_ns),
        ).fetchone()
        return row[0]

    def existing_file(self, location_id: str, relative_path: str) -> sqlite3.Row | None:
        return self.connection.execute(
            "SELECT * FROM media_files WHERE location_id=? AND relative_path=?",
            (location_id, relative_path),
        ).fetchone()

    def relocate_by_identity(self, location_id: str, relative_path: str,
                             device_id: int, inode: int, *, root: Path) -> bool:
        matches = self.connection.execute(
            "SELECT media_file_id,relative_path FROM media_files "
            "WHERE location_id=? AND device_id=? AND inode=? LIMIT 2",
            (location_id, device_id, inode),
        ).fetchall()
        if len(matches) != 1 or matches[0]["relative_path"] == relative_path:
            return False
        # A symlink or another still-present path is not a move. An unreadable
        # parent is not proof of removal either.
        try:
            (root / matches[0]["relative_path"]).lstat()
        except FileNotFoundError:
            pass
        except OSError:
            return False
        else:
            return False
        if self.existing_file(location_id, relative_path) is not None:
            return False
        self.connection.execute(
            "UPDATE media_files SET relative_path=? WHERE media_file_id=?",
            (relative_path, matches[0]["media_file_id"]),
        )
        return True

    def _ensure_title(self, title: str, title_key: str, library_type: str,
                      needs_review: bool) -> sqlite3.Row:
        display, year = _movie_display(title, library_type)
        kind = "movie" if library_type == "movies" else "series"
        self.connection.execute(
            """INSERT INTO titles(library_type,title_key,title,display_title,kind,year,needs_review)
               VALUES(?,?,?,?,?,?,?) ON CONFLICT(library_type,title_key) DO UPDATE SET
               title=excluded.title,display_title=excluded.display_title,
               year=COALESCE(excluded.year,titles.year),
               needs_review=MAX(titles.needs_review,excluded.needs_review)
               WHERE titles.title IS NOT excluded.title OR titles.display_title IS NOT excluded.display_title
                  OR (excluded.year IS NOT NULL AND titles.year IS NOT excluded.year)
                  OR titles.needs_review < excluded.needs_review""",
            (library_type, title_key, title, display, kind, year, int(needs_review)),
        )
        return self.connection.execute(
            "SELECT * FROM titles WHERE library_type=? AND title_key=?", (library_type, title_key)
        ).fetchone()

    def _movie_info(self, title: str, title_key: str, relative_path: str,
                    library_type: str) -> tuple[str, str, int | None]:
        display, year = _movie_display(title, library_type)
        candidate = display
        if library_type not in {"movies", "cartoons"}:
            parts = Path(relative_path).parts
            parent = parts[-2] if len(parts) > 1 else ""
            if parent and parent.casefold() not in {"movies", "series", "anime", "tv shows", "cartoons"}:
                if not re.match(r"^(?:season|s|cour)\s*\d+\b", parent, re.I):
                    candidate = re.sub(r"^\d+\s*[-.]\s*", "", parent).strip()
            if candidate == display or not candidate:
                candidate = Path(relative_path).stem
                candidate = TECHNICAL_TAG.sub("", candidate).strip()
                candidate = re.sub(rf"^{re.escape(title)}\s*[-–—:]?\s*", "", candidate, flags=re.I)
                candidate = re.sub(r"\s*[-–—:]\s*movie\s*#?\s*\d+\s*$", "", candidate, flags=re.I)
                candidate = candidate.strip(" -–—:") or display
        movie_year = YEAR_SUFFIX.search(candidate)
        if movie_year:
            year = year or int(movie_year.group(1))
            candidate = candidate[:movie_year.start()].strip() or candidate
        key = _title_key(candidate) or title_key
        return key, candidate or display, year

    def save_file(self, location_id: str, relative_path: str, *, title: str, title_key: str,
                  season_number: int | None, episode_number: int | None,
                  episode_end_number: int | None, is_movie: bool, needs_review: bool,
                  review_reason: str | None, file_size: int, modified_ns: int,
                  device_id: int | None, inode: int | None, metadata: object | None,
                  probe_status: str, probe_error: str | None,
                  library_type: str = "anime") -> None:
        title_row = self._ensure_title(title, title_key, library_type, needs_review)
        title_id = int(title_row["title_id"])
        previous = self.existing_file(location_id, relative_path)
        discovered_at = previous["discovered_at"] if previous is not None else None

        episode_id: int | None = None
        movie_id: int | None = None
        if is_movie:
            movie_key, movie_title, year = self._movie_info(title, title_key, relative_path, library_type)
            self.connection.execute(
                """INSERT INTO movies(title_id,movie_key,title,year,needs_review)
                   VALUES(?,?,?,?,?) ON CONFLICT(title_id,movie_key) DO UPDATE SET
                   title=excluded.title,year=COALESCE(excluded.year,movies.year),
                   needs_review=excluded.needs_review
                   WHERE movies.title IS NOT excluded.title OR movies.needs_review IS NOT excluded.needs_review
                      OR (excluded.year IS NOT NULL AND movies.year IS NOT excluded.year)""",
                (title_id, movie_key, movie_title, year, int(needs_review)),
            )
            movie_id = int(self.connection.execute(
                "SELECT movie_id FROM movies WHERE title_id=? AND movie_key=?", (title_id, movie_key)
            ).fetchone()[0])
        else:
            season_id = None
            if season_number is not None:
                self.connection.execute(
                    "INSERT OR IGNORE INTO seasons(title_id,season_number) VALUES(?,?)",
                    (title_id, season_number),
                )
                season_id = int(self.connection.execute(
                    "SELECT season_id FROM seasons WHERE title_id=? AND season_number=?",
                    (title_id, season_number),
                ).fetchone()[0])
            if previous is not None and previous["episode_id"] is not None:
                episode_id = int(previous["episode_id"])
                episode = (title_id, season_id, season_number, episode_number,
                           episode_end_number, int(needs_review), review_reason)
                self.connection.execute(
                    """UPDATE episodes SET title_id=?,season_id=?,season_number=?,episode_number=?,
                       episode_end_number=?,needs_review=?,review_reason=? WHERE episode_id=?
                       AND (title_id,season_id,season_number,episode_number,episode_end_number,
                            needs_review,review_reason) IS NOT (?,?,?,?,?,?,?)""",
                    (*episode, episode_id, *episode),
                )
            else:
                cursor = self.connection.execute(
                    """INSERT INTO episodes(title_id,season_id,season_number,episode_number,
                       episode_end_number,needs_review,review_reason) VALUES(?,?,?,?,?,?,?)""",
                    (title_id, season_id, season_number, episode_number, episode_end_number,
                     int(needs_review), review_reason),
                )
                episode_id = int(cursor.lastrowid)

        if previous is not None and ((previous["episode_id"] is not None) != (episode_id is not None)):
            self.connection.execute("DELETE FROM media_files WHERE media_file_id=?", (previous["media_file_id"],))
            previous = None
            discovered_at = None
        if previous is None or (previous["file_size"], previous["modified_ns"]) != (file_size, modified_ns):
            # A new or changed file. If this exact file has been seen before (it was moved,
            # or it is a copy that has now finished), the earlier date wins.
            seen = self._first_seen(file_size, modified_ns)
            discovered_at = min(filter(None, (discovered_at, seen)), default=None)

        if metadata is None and previous is not None:
            values = tuple(previous[key] for key in
                           ("video_codec", "audio_codec", "width", "height", "duration_seconds"))
        elif metadata is None:
            values = (None, None, None, None, None)
        else:
            values = (metadata.video_codec, metadata.audio_codec, metadata.width,
                      metadata.height, metadata.duration_seconds)
        item = (episode_id, movie_id, file_size, modified_ns, device_id, inode,
                *values, probe_status, probe_error)
        if previous is None:
            self.connection.execute(
                """INSERT INTO media_files(location_id,relative_path,episode_id,movie_id,file_size,
                   modified_ns,device_id,inode,video_codec,audio_codec,width,height,duration_seconds,
                   probe_status,probe_error,discovered_at)
                   VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,COALESCE(?,CURRENT_TIMESTAMP))""",
                (location_id, relative_path, *item, discovered_at),
            )
        elif (previous["discovered_at"] is None or discovered_at != previous["discovered_at"] or
              item != tuple(previous[key] for key in (
                  "episode_id", "movie_id", "file_size", "modified_ns", "device_id", "inode",
                  "video_codec", "audio_codec", "width", "height", "duration_seconds",
                  "probe_status", "probe_error"))):
            self.connection.execute(
                """UPDATE media_files SET episode_id=?,movie_id=?,file_size=?,modified_ns=?,device_id=?,
                   inode=?,video_codec=?,audio_codec=?,width=?,height=?,duration_seconds=?,probe_status=?,
                   probe_error=?,discovered_at=COALESCE(?,discovered_at,CURRENT_TIMESTAMP)
                   WHERE media_file_id=?""",
                (*item, discovered_at, previous["media_file_id"]),
            )
        media = self.connection.execute(
            "SELECT media_file_id FROM media_files WHERE location_id=? AND relative_path=?",
            (location_id, relative_path),
        ).fetchone()
        if needs_review and media is not None:
            issue_kind = "title" if title == "Unknown / Needs Review" else ("movie" if is_movie else "episode")
            self.connection.execute(
                """INSERT INTO scan_issues(media_file_id,library_type,issue_kind,candidate_title,
                   season_number,episode_number,episode_end_number,reason)
                   VALUES(?,?,?,?,?,?,?,?) ON CONFLICT(media_file_id) DO UPDATE SET
                   library_type=excluded.library_type,issue_kind=excluded.issue_kind,
                   candidate_title=excluded.candidate_title,season_number=excluded.season_number,
                   episode_number=excluded.episode_number,episode_end_number=excluded.episode_end_number,
                   reason=excluded.reason,detected_at=CURRENT_TIMESTAMP
                   WHERE (library_type,issue_kind,candidate_title,season_number,episode_number,
                          episode_end_number,reason) IS NOT
                         (excluded.library_type,excluded.issue_kind,excluded.candidate_title,
                          excluded.season_number,excluded.episode_number,excluded.episode_end_number,
                          excluded.reason)""",
                (media["media_file_id"], library_type, issue_kind, title, season_number,
                 episode_number, episode_end_number, review_reason or "Needs manual review"),
            )
        elif media is not None:
            self.connection.execute("DELETE FROM scan_issues WHERE media_file_id=?", (media["media_file_id"],))
        if not self._scanning:
            self._remove_orphan_items()
        self._pending_discovery.add(title_id)

    def list_scan_issues(self, library_type: str | None = None) -> list[dict[str, object]]:
        """Return unresolved scan files across libraries, with their owning roots."""
        where = "WHERE i.library_type=?" if library_type else ""
        args = (library_type,) if library_type else ()
        rows = self.connection.execute(
            f"""SELECT i.media_file_id,i.library_type,i.issue_kind,i.candidate_title,
                      i.season_number,i.episode_number,i.episode_end_number,i.reason,i.detected_at,
                      m.relative_path,m.file_size,m.probe_status,l.root_path
               FROM scan_issues i JOIN media_files m ON m.media_file_id=i.media_file_id
               JOIN library_locations l ON l.location_id=m.location_id {where}
               ORDER BY i.library_type COLLATE NOCASE,i.candidate_title COLLATE NOCASE,m.relative_path COLLATE NOCASE""",
            args,
        ).fetchall()
        return [dict(row) for row in rows]

    def scan_issue_count(self) -> int:
        row = self.connection.execute("SELECT COUNT(*) FROM scan_issues").fetchone()
        return int(row[0])

    def remove_stale_files(self, location_id: str, seen_paths: set[str]) -> int:
        rows = self.connection.execute(
            "SELECT media_file_id,relative_path FROM media_files WHERE location_id=?", (location_id,)
        ).fetchall()
        stale = [row["media_file_id"] for row in rows if row["relative_path"] not in seen_paths]
        self.connection.executemany("DELETE FROM media_files WHERE media_file_id=?", ((item,) for item in stale))
        if not self._scanning:
            self._remove_orphan_items()
        return len(stale)

    def _titles_outside(self, location_id: str) -> set[tuple[str, str]]:
        """Identities of titles that have files in any folder other than this one."""
        return {(row[0], row[1]) for row in self.connection.execute(
            """SELECT DISTINCT t.library_type,t.title_key
               FROM media_files m LEFT JOIN episodes e ON e.episode_id=m.episode_id
               LEFT JOIN movies mv ON mv.movie_id=m.movie_id
               JOIN titles t ON t.title_id=COALESCE(e.title_id,mv.title_id)
               WHERE m.location_id<>?""", (location_id,))}

    def stale_title_names(self, location_id: str, seen_paths: set[str]) -> list[str]:
        """List titles that would lose their last indexed file in this scan.

        A title that still has files in another folder, for example one just moved into
        the library, is not listed.
        """
        elsewhere = self._titles_outside(location_id)
        rows = self.connection.execute(
            """SELECT t.library_type,t.title_key,t.display_title,m.relative_path
               FROM media_files m LEFT JOIN episodes e ON e.episode_id=m.episode_id
               LEFT JOIN movies mv ON mv.movie_id=m.movie_id
               JOIN titles t ON t.title_id=COALESCE(e.title_id,mv.title_id)
               WHERE m.location_id=?""",
            (location_id,),
        ).fetchall()
        totals: dict[tuple[str, str], list[object]] = {}
        for row in rows:
            counts = totals.setdefault((row["library_type"], row["title_key"]), [str(row["display_title"]), 0, 0])
            counts[1] = int(counts[1]) + 1
            counts[2] = int(counts[2]) + int(row["relative_path"] not in seen_paths)
        return sorted(
            (str(name) for identity, (name, total, stale) in totals.items()
             if total == stale and int(total) > 0 and identity not in elsewhere),
            key=str.casefold,
        )

    def title_names_removed_by_path(self, location_id: str, relative_path: str) -> list[str]:
        """List titles whose entire indexed footprint is under a removed path."""
        prefix = relative_path.rstrip("/") + "/"
        elsewhere = self._titles_outside(location_id)
        rows = self.connection.execute(
            """SELECT t.library_type,t.title_key,t.display_title,m.relative_path
               FROM media_files m LEFT JOIN episodes e ON e.episode_id=m.episode_id
               LEFT JOIN movies mv ON mv.movie_id=m.movie_id
               JOIN titles t ON t.title_id=COALESCE(e.title_id,mv.title_id)
               WHERE m.location_id=?""",
            (location_id,),
        ).fetchall()
        totals: dict[tuple[str, str], list[object]] = {}
        for row in rows:
            counts = totals.setdefault((row["library_type"], row["title_key"]), [str(row["display_title"]), 0, 0])
            counts[1] = int(counts[1]) + 1
            path = str(row["relative_path"])
            counts[2] = int(counts[2]) + int(path == relative_path or path.startswith(prefix))
        return sorted(
            (str(name) for identity, (name, total, removed) in totals.items()
             if total == removed and int(total) > 0 and identity not in elsewhere),
            key=str.casefold,
        )

    def remove_path(self, location_id: str, relative_path: str) -> int:
        rows = self.connection.execute(
            "SELECT media_file_id,relative_path FROM media_files WHERE location_id=?", (location_id,)
        ).fetchall()
        prefix = relative_path.rstrip("/") + "/"
        stale = [row["media_file_id"] for row in rows
                 if row["relative_path"] == relative_path or row["relative_path"].startswith(prefix)]
        self.connection.executemany("DELETE FROM media_files WHERE media_file_id=?", ((item,) for item in stale))
        if not self._scanning:
            self._remove_orphan_items()
        return len(stale)

    def _remove_orphan_items(self) -> None:
        self.connection.execute(
            "DELETE FROM episodes WHERE episode_id NOT IN (SELECT episode_id FROM media_files WHERE episode_id IS NOT NULL)"
        )
        self.connection.execute(
            "DELETE FROM movies WHERE movie_id NOT IN (SELECT movie_id FROM media_files WHERE movie_id IS NOT NULL)"
        )
        self.connection.execute(
            "DELETE FROM seasons WHERE season_id NOT IN (SELECT season_id FROM episodes WHERE season_id IS NOT NULL)"
        )
        self.connection.execute(
            "DELETE FROM titles WHERE title_id NOT IN (SELECT title_id FROM episodes) "
            "AND title_id NOT IN (SELECT title_id FROM movies)"
        )
        # Recompute once after stale files and replaced items are gone. This also
        # fixes the old title when a correction moves its last flagged episode.
        self.connection.execute("""
            WITH current AS (
                SELECT t.title_id,
                       CASE WHEN t.library_type <> 'cartoons' THEN t.kind
                            WHEN EXISTS(SELECT 1 FROM episodes e WHERE e.title_id=t.title_id)
                            THEN 'series' ELSE 'movie' END AS kind,
                       (EXISTS(SELECT 1 FROM episodes e WHERE e.title_id=t.title_id AND e.needs_review=1)
                        OR EXISTS(SELECT 1 FROM movies m WHERE m.title_id=t.title_id AND m.needs_review=1))
                       AS needs_review
                FROM titles t
            )
            UPDATE titles SET kind=c.kind, needs_review=c.needs_review
            FROM current c WHERE titles.title_id=c.title_id
                AND (titles.kind, titles.needs_review) IS NOT (c.kind, c.needs_review)
        """)

    def commit(self) -> None:
        self.connection.commit()
        self._commit_discovery()

    def _commit_discovery(self) -> None:
        if self._pending_discovery:
            self._record_discovery(self.discovery_batch or uuid.uuid4().hex, self._pending_discovery)
            self._pending_discovery.clear()

    def _locations(self, location_id: str) -> tuple[str, tuple[object, ...]]:
        if location_id == "default":
            # Anime's watched root keeps the legacy ``default`` id, while its
            # unwatched root has a separate id. Treat the Anime library view as
            # all Anime locations so the downloads filter can see both sides.
            return ("(m.location_id=? OR m.location_id IN "
                    "(SELECT location_id FROM library_locations WHERE library_type=?))",
                    (location_id, "anime"))
        if location_id in LIBRARY_TYPES:
            return "m.location_id IN (SELECT location_id FROM library_locations WHERE library_type=?)", (location_id,)
        return "m.location_id=?", (location_id,)

    @staticmethod
    def _collection_filter(folder_filter: str | None) -> tuple[str, tuple[str, ...]]:
        """SQL limiting files to one side of the library.

        "watched" and "downloads" (unwatched) pick a side. "preferred" gives each title
        its watched files, or its unwatched ones if it has nothing watched; it needs the
        titles table joined as `t`. None means every file.
        """
        if folder_filter is None:
            return "", ()
        if folder_filter == "downloads":
            return f" AND {_UNWATCHED_SQL}", ()
        if folder_filter == "watched":
            return f" AND NOT {_UNWATCHED_SQL}", ()
        if folder_filter == "preferred":
            return (f""" AND (NOT {_UNWATCHED_SQL} OR t.title_id NOT IN (
                        SELECT COALESCE(we.title_id,wv.title_id) FROM media_files w
                        LEFT JOIN episodes we ON we.episode_id=w.episode_id
                        LEFT JOIN movies wv ON wv.movie_id=w.movie_id
                        WHERE NOT w.location_id GLOB '{UNWATCHED_PREFIX}*'))"""), ()
        raise ValueError(f"Unknown collection: {folder_filter}")

    def title_side(self, title_id: int, wanted: str | None = None) -> str:
        """`wanted` if the title has files on that side, otherwise watched before unwatched."""
        sides = {"downloads" if row[0] else "watched" for row in self.connection.execute(
            f"""SELECT DISTINCT {_UNWATCHED_SQL} FROM media_files m
                LEFT JOIN episodes e ON e.episode_id=m.episode_id
                LEFT JOIN movies mv ON mv.movie_id=m.movie_id
                WHERE COALESCE(e.title_id,mv.title_id)=?""", (title_id,))}
        if wanted in sides:
            return str(wanted)
        return "downloads" if sides == {"downloads"} else "watched"

    def title_side_counts(self, title_id: int) -> dict[str, int]:
        """File counts on each side of a title: "watched" and "downloads" (unwatched)."""
        counts = {"watched": 0, "downloads": 0}
        for unwatched, total in self.connection.execute(
                f"""SELECT {_UNWATCHED_SQL} AS unwatched, COUNT(*) FROM media_files m
                    LEFT JOIN episodes e ON e.episode_id=m.episode_id
                    LEFT JOIN movies mv ON mv.movie_id=m.movie_id
                    WHERE COALESCE(e.title_id,mv.title_id)=? GROUP BY unwatched""", (title_id,)):
            counts["downloads" if unwatched else "watched"] = int(total)
        return counts

    def _favorite_keys(self, library_type: str, keys: list[str]) -> set[str]:
        if not keys:
            return set()
        placeholders = ",".join("?" for _ in keys)
        return {row["title_key"] for row in self.user_connection.execute(
            f"SELECT title_key FROM favorites WHERE library_type=? AND title_key IN ({placeholders})",
            (library_type, *keys),
        )}

    def set_favorite(self, anime_id: int, favorite: bool) -> None:
        row = self.connection.execute(
            "SELECT library_type,title_key FROM titles WHERE title_id=?", (anime_id,)
        ).fetchone()
        if row is None:
            raise ValueError("This title is no longer in the library index.")
        self.set_favorite_key(row["library_type"], row["title_key"], favorite)

    def set_favorite_key(self, library_type: str, title_key: str, favorite: bool) -> None:
        if favorite:
            self.user_connection.execute(
                "INSERT OR IGNORE INTO favorites(library_type,title_key) VALUES(?,?)",
                (library_type, title_key),
            )
        else:
            self.user_connection.execute(
                "DELETE FROM favorites WHERE library_type=? AND title_key=?", (library_type, title_key)
            )
        self.user_connection.commit()

    def is_favorite(self, library_type: str, title_key: str) -> bool:
        return self.user_connection.execute(
            "SELECT 1 FROM favorites WHERE library_type=? AND title_key=?", (library_type, title_key)
        ).fetchone() is not None

    def set_playback_position(self, library_type: str, title_key: str, *, item_kind: str,
                              position_ms: int, season_number: int | None = None,
                              episode_number: int | None = None,
                              episode_end_number: int | None = None,
                              duration_ms: int | None = None) -> None:
        if item_kind not in {"episode", "movie"}:
            raise ValueError("item_kind must be 'episode' or 'movie'")
        self.user_connection.execute(
            """INSERT INTO playback_positions(library_type,title_key,item_kind,season_number,
               episode_number,episode_end_number,position_ms,duration_ms)
               VALUES(?,?,?,?,?,?,?,?) ON CONFLICT(library_type,title_key,item_kind,season_number,
               episode_number,episode_end_number) DO UPDATE SET position_ms=excluded.position_ms,
               duration_ms=excluded.duration_ms,updated_at=CURRENT_TIMESTAMP""",
            (library_type, title_key, item_kind, season_number or 0, episode_number or 0,
             episode_end_number or 0, max(0, int(position_ms)), duration_ms),
        )
        self.user_connection.commit()

    def playback_position(self, library_type: str, title_key: str, *, item_kind: str,
                          season_number: int | None = None, episode_number: int | None = None,
                          episode_end_number: int | None = None) -> sqlite3.Row | None:
        return self.user_connection.execute(
            """SELECT * FROM playback_positions WHERE library_type=? AND title_key=? AND item_kind=?
               AND season_number=? AND episode_number=? AND episode_end_number=?""",
            (library_type, title_key, item_kind, season_number or 0, episode_number or 0,
             episode_end_number or 0),
        ).fetchone()

    def set_metadata_override(self, library_type: str, title_key: str,
                              provider: str, provider_id: str) -> None:
        self.user_connection.execute(
            """INSERT INTO metadata_overrides(library_type,title_key,provider,provider_id)
               VALUES(?,?,?,?) ON CONFLICT(library_type,title_key) DO UPDATE SET
               provider=excluded.provider,provider_id=excluded.provider_id,updated_at=CURRENT_TIMESTAMP""",
            (library_type, title_key, provider, str(provider_id)),
        )
        self.user_connection.commit()

    def metadata_override(self, library_type: str, title_key: str) -> sqlite3.Row | None:
        return self.user_connection.execute(
            "SELECT * FROM metadata_overrides WHERE library_type=? AND title_key=?",
            (library_type, title_key),
        ).fetchone()

    def year_correction(self, library_type: str, title_key: str) -> int | None:
        row = self.user_connection.execute(
            "SELECT year FROM year_corrections WHERE library_type=? AND title_key=?",
            (library_type, title_key)).fetchone()
        return int(row[0]) if row else None

    def set_year_correction(self, library_type: str, title_key: str, year: int | None) -> None:
        if library_type not in LIBRARY_TYPES or not isinstance(title_key, str) or not title_key.strip():
            raise ValueError("A library and title are required")
        if year is not None and (isinstance(year, bool) or not isinstance(year, int) or not 1800 <= year <= 2199):
            raise ValueError("Enter a year between 1800 and 2199")
        with self.user_connection:
            if year is None:
                self.user_connection.execute("DELETE FROM year_corrections WHERE library_type=? AND title_key=?",
                                             (library_type, title_key))
            else:
                self.user_connection.execute(
                    """INSERT INTO year_corrections(library_type,title_key,year) VALUES(?,?,?)
                       ON CONFLICT(library_type,title_key) DO UPDATE SET
                       year=excluded.year,updated_at=CURRENT_TIMESTAMP""",
                    (library_type, title_key, year))

    def cache_metadata(self, provider: str, provider_id: str, payload_json: str,
                       artwork_path: str | None = None) -> None:
        self.user_connection.execute(
            """INSERT INTO metadata_cache(provider,provider_id,payload_json,artwork_path)
               VALUES(?,?,?,?) ON CONFLICT(provider,provider_id) DO UPDATE SET
               payload_json=excluded.payload_json,artwork_path=COALESCE(excluded.artwork_path,metadata_cache.artwork_path),
               fetched_at=CURRENT_TIMESTAMP""",
            (provider, str(provider_id), payload_json, artwork_path),
        )
        self.user_connection.commit()

    def cached_metadata(self, provider: str, provider_id: str) -> sqlite3.Row | None:
        return self.user_connection.execute(
            "SELECT * FROM metadata_cache WHERE provider=? AND provider_id=?",
            (provider, str(provider_id)),
        ).fetchone()

    def set_metadata_match(self, library_type: str, title_key: str, provider: str,
                           provider_id: str, artwork_path: str | None = None) -> None:
        """Persist an automatic provider match independently from manual overrides."""
        self.user_connection.execute(
            """INSERT INTO metadata_matches(library_type,title_key,provider,provider_id,artwork_path)
               VALUES(?,?,?,?,?) ON CONFLICT(library_type,title_key) DO UPDATE SET
               provider=excluded.provider,provider_id=excluded.provider_id,
               artwork_path=excluded.artwork_path,matched_at=CURRENT_TIMESTAMP""",
            (library_type, title_key, provider, str(provider_id), artwork_path),
        )
        self.user_connection.commit()

    def metadata_match(self, library_type: str, title_key: str) -> sqlite3.Row | None:
        return self.user_connection.execute(
            "SELECT * FROM metadata_matches WHERE library_type=? AND title_key=?",
            (library_type, title_key),
        ).fetchone()

    def metadata_backdrop(self, library_type: str, title_key: str) -> dict | None:
        row = self.user_connection.execute(
            "SELECT * FROM metadata_backdrops WHERE library_type=? AND title_key=?",
            (library_type, title_key),
        ).fetchone()
        if row is None:
            return None
        result = dict(row)
        seasons = _TMDB_ANIME_SEASONS.get(row["tmdb_id"])
        if library_type != "anime" or row["tmdb_kind"] != "tv" or not seasons:
            return result
        match = (self.metadata_override(library_type, title_key)
                 or self.metadata_match(library_type, title_key))
        if not match or match["provider"] != "anilist":
            return result
        season = seasons.get(match["provider_id"])
        if season is None:
            return result
        result.update(tmdb_season=season, status="none", artwork_path=None)

        # Resolve this at read time so old caches work immediately. Keep the shared
        # artwork and match untouched in case the user changes a match later.
        episode = self.connection.execute(
            """SELECT l.root_path,m.relative_path,m.duration_seconds,m.device_id,m.inode,
                      m.file_size,m.modified_ns
               FROM titles t JOIN episodes e USING(title_id) JOIN media_files m USING(episode_id)
               JOIN library_locations l ON l.location_id=m.location_id
               WHERE t.library_type='anime' AND t.title_key=? AND e.needs_review=0
                 AND COALESCE(e.season_number,1)>0 AND e.episode_number>0
               ORDER BY e.season_number,e.episode_number,m.media_file_id LIMIT 1""",
            (title_key,)).fetchone()
        if not episode:
            return result
        token = (title_key, episode["device_id"], episode["inode"],
                 episode["file_size"], episode["modified_ns"])
        key = hashlib.sha256(repr(token).encode()).hexdigest()
        cache = Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache")
        path = cache / "seru" / "episode-backdrops" / f"hero-1-{key}.jpg"
        result.update(status="ok", artwork_path=str(path), local_frame=dict(episode))
        return result

    def set_metadata_match_status(self, library_type: str, title_key: str, status: str) -> None:
        self.connection.execute(
            "UPDATE titles SET metadata_match_status=? WHERE library_type=? AND title_key=?",
            (status, library_type, title_key),
        )
        self.connection.commit()

    def counts(self, location_id: str) -> dict[str, int]:
        location_sql, args = self._locations(location_id)
        row = self.connection.execute(
            f"""SELECT COUNT(*) files,COUNT(DISTINCT t.title_id) titles,
                COUNT(DISTINCT CASE WHEN m.episode_id IS NOT NULL AND e.needs_review=0 THEN e.episode_id END) episodes,
                COUNT(DISTINCT m.movie_id) movies,
                COUNT(DISTINCT CASE WHEN COALESCE(e.needs_review,mv.needs_review,0)=1 THEN m.media_file_id END) needs_review
                FROM media_files m LEFT JOIN episodes e ON e.episode_id=m.episode_id
                LEFT JOIN movies mv ON mv.movie_id=m.movie_id
                JOIN titles t ON t.title_id=COALESCE(e.title_id,mv.title_id)
                WHERE {location_sql}""", args
        ).fetchone()
        return dict(row)

    def library_statistics(self, location_id: str, folder_filter: str | None = None
                           ) -> tuple[sqlite3.Row, list[sqlite3.Row], list[sqlite3.Row]]:
        location_sql, args = self._locations(location_id)
        filter_sql, filter_args = self._collection_filter(folder_filter)
        location_sql, args = location_sql + filter_sql, (*args, *filter_args)
        summary = self.connection.execute(
            f"""SELECT COUNT(DISTINCT t.title_id) AS titles,
                 COUNT(DISTINCT CASE WHEN m.episode_id IS NOT NULL AND e.needs_review=0 THEN e.episode_id END) AS episodes,
                 COUNT(DISTINCT m.movie_id) AS movies,COALESCE(SUM(m.file_size),0) AS total_size
                 FROM media_files m LEFT JOIN episodes e ON e.episode_id=m.episode_id
                 LEFT JOIN movies mv ON mv.movie_id=m.movie_id
                 JOIN titles t ON t.title_id=COALESCE(e.title_id,mv.title_id)
                 WHERE {location_sql}""", args
        ).fetchone()
        codecs = self.connection.execute(
            f"""SELECT COALESCE(m.video_codec,'unknown') AS label,COUNT(*) AS file_count,
                 COALESCE(SUM(m.file_size),0) AS total_size FROM media_files m WHERE {location_sql}
                 GROUP BY COALESCE(m.video_codec,'unknown') ORDER BY file_count DESC,label COLLATE NOCASE""",
            args,
        ).fetchall()
        resolutions = self.connection.execute(
            f"""SELECT CASE WHEN m.height IS NULL THEN 'unknown' ELSE CAST(m.height AS TEXT)||'p' END AS label,
                 COUNT(*) AS file_count,COALESCE(SUM(m.file_size),0) AS total_size FROM media_files m
                 WHERE {location_sql} GROUP BY m.height ORDER BY m.height DESC,label""", args
        ).fetchall()
        return summary, codecs, resolutions

    def list_anime(self, location_id: str, search: str = "", folder_filter: str | None = None,
                   favorites_only: bool = False, sort_by: str = "title",
                   sort_direction: str | None = None) -> list[dict[str, object]]:
        location_sql, location_args = self._locations(location_id)
        filter_sql, filter_args = self._collection_filter(folder_filter)
        rows = self.connection.execute(
            f"""SELECT t.title_id AS anime_id,t.title_id,t.library_type,t.title_key,
                 t.display_title AS title,t.year,{_CARD_KIND_SQL} AS kind,COUNT(m.media_file_id) AS file_count,
                 COUNT(DISTINCT m.episode_id) AS episode_count,COUNT(DISTINCT m.movie_id) AS movie_count,
                 COALESCE(SUM(m.file_size),0) AS total_size,MAX(m.discovered_at) AS latest_added,
                 MIN({_UNWATCHED_SQL}) AS unwatched_only,
                 SUM(m.duration_seconds) AS runtime_seconds,COUNT(m.duration_seconds) AS runtime_files,
                 GROUP_CONCAT(DISTINCT {_RESOLUTION_SQL}) AS resolution_values
                 FROM media_files m LEFT JOIN episodes e ON e.episode_id=m.episode_id
                 LEFT JOIN movies mv ON mv.movie_id=m.movie_id
                 JOIN titles t ON t.title_id=COALESCE(e.title_id,mv.title_id)
                 WHERE {location_sql} {filter_sql}
                 GROUP BY t.title_id""",
            (*location_args, *filter_args),
        ).fetchall()
        result = self._decorate_titles(rows, library=True, search=search, favorites_only=favorites_only)
        for item in result:
            item["runtime_seconds"] = (float(item["runtime_seconds"])
                                       if item["runtime_files"] and item["runtime_seconds"] is not None
                                       else None)
            item["_filter_resolutions"] = sorted(
                (str(value) for value in str(item.pop("resolution_values") or "").split(",") if value),
                key=lambda value: (_RESOLUTION_ORDER.index(value)
                                   if value in _RESOLUTION_ORDER else len(_RESOLUTION_ORDER)),
            )
        if sort_by == "recently_watched":
            progress_library = "anime" if location_id == "default" else location_id
            timestamps = {str(row["title_key"]): str(row["last_watched"])
                          for row in self.user_connection.execute(
                              """SELECT alias.title_key,MAX(progress.updated_at) AS last_watched
                                 FROM title_progress_aliases AS alias
                                 JOIN title_progress AS progress USING(progress_id)
                                 WHERE alias.library_type=? GROUP BY alias.title_key""",
                              (progress_library,))}
            for item in result:
                item["_last_watched"] = timestamps.get(str(item["title_key"]))
        direction = sort_direction or ("asc" if sort_by == "title" else "desc")
        self._sort_library_rows(result, sort_by, direction)
        return result

    @staticmethod
    def _sort_library_rows(rows: list[dict[str, object]], sort_by: str,
                           direction: str = "asc") -> None:
        """Sort known values in either direction, always leaving unknowns at the end."""
        descending = direction == "desc"
        key_getters = {
            "title": lambda row: str(row.get("title", "")).casefold(),
            "recent": lambda row: row.get("latest_added"),
            "episodes": lambda row: int(row.get("episode_count") or 0),
            "size": lambda row: int(row.get("total_size") or 0),
            "year": lambda row: getattr(row.get("release_year"), "value", None),
            "rating": lambda row: row.get("_sort_rating"),
            "runtime": lambda row: row.get("runtime_seconds"),
            "recently_watched": lambda row: row.get("_last_watched"),
        }
        getter = key_getters.get(sort_by, key_getters["title"])
        def title_order(row):
            return (str(row.get("title", "")).casefold(),
                    str(row.get("title_key", "")).casefold())
        if sort_by == "title":
            rows.sort(key=title_order)
            rows.sort(key=getter, reverse=descending)
            return
        known, unknown = [], []
        for row in rows:
            (known if getter(row) is not None else unknown).append(row)
        known.sort(key=title_order)
        known.sort(key=lambda row: getter(row), reverse=descending)
        unknown.sort(key=title_order)
        rows[:] = [*known, *unknown]

    def card_files(self, title_ids: list[int]) -> dict[int, list[dict[str, object]]]:
        """Return every watched and unwatched file row needed by a title card."""
        result: dict[int, list[dict[str, object]]] = {title_id: [] for title_id in title_ids}
        if not result:
            return result
        placeholders = ",".join("?" for _ in result)
        rows = self.connection.execute(
            f"""SELECT COALESCE(e.title_id,mv.title_id) AS title_id,
                 {_UNWATCHED_SQL} AS unwatched,m.relative_path,m.episode_id,
                 e.season_number,e.episode_number,e.episode_end_number,m.movie_id,
                 mv.year AS movie_year,m.width,m.height
                 FROM media_files m LEFT JOIN episodes e ON e.episode_id=m.episode_id
                 LEFT JOIN movies mv ON mv.movie_id=m.movie_id
                 WHERE COALESCE(e.title_id,mv.title_id) IN ({placeholders})""",
            tuple(result),
        )
        for row in rows:
            result[int(row["title_id"])].append(dict(row))
        return result

    def titles_with_metadata_tag(self, tag_type: str, tag_value: str) -> list[dict[str, object]]:
        """Return indexed titles whose cached metadata contains this genre or studio."""
        if tag_type not in {"genre", "studio", "year", "rating"}:
            return []
        needle = (genre_key(canonical_genre(tag_value)) if tag_type == "genre"
                  else tag_value.strip().casefold())
        if not needle:
            return []

        result: list[dict[str, object]] = []
        for library_type in LIBRARY_TYPES:
            # Passing the library type includes every configured root for that library.
            for item in self.list_anime(library_type, folder_filter="preferred", sort_by="title"):
                identity = (library_type, str(item["title_key"]))
                if tag_type == "year":
                    if item["release_year"].label.casefold() == needle:
                        result.append(item)
                    continue
                source = self.metadata_override(*identity) or self.metadata_match(*identity)
                if source is None:
                    continue
                cached = self.cached_metadata(str(source["provider"]), str(source["provider_id"]))
                if cached is None or not cached["payload_json"]:
                    continue
                try:
                    payload = json.loads(cached["payload_json"])
                except (TypeError, ValueError):
                    continue
                if not isinstance(payload, dict):
                    continue

                if tag_type == "genre":
                    values = _metadata_genres(payload)
                elif tag_type == "studio":
                    studios = payload.get("studios")
                    raw = studios.get("nodes", []) if isinstance(studios, dict) else []
                    production = payload.get("production_companies") or payload.get("networks") or []
                    if isinstance(production, list):
                        raw = [*(raw if isinstance(raw, list) else []), *production]
                    values = [str(value.get("name", "")) for value in raw
                              if isinstance(value, dict)] if isinstance(raw, list) else []
                else:
                    score = self._payload_rating(payload)
                    if score is None:
                        continue
                    item["rating"] = score

                if tag_type in {"genre", "studio"} and not any(
                        (genre_key(canonical_genre(value)) if tag_type == "genre"
                         else value.strip().casefold()) == needle
                        for value in values if value.strip()):
                    continue
                if not item.get("artwork_path") and cached["artwork_path"]:
                    item["artwork_path"] = cached["artwork_path"]
                result.append(item)
        if tag_type == "rating":
            result.sort(key=lambda item: (-float(item.get("rating", 0)),
                                          str(item["title"]).casefold()))
        return result

    def directory_titles(self) -> Iterator[tuple[sqlite3.Row, str, dict]]:
        """One lightweight row per indexed title, including unmatched titles.

        Keep the small index rows in memory and stream the larger provider
        payloads. Both Watched and Unwatched contribute to the same identity.
        """
        placeholders = ",".join("?" for _ in LIBRARY_TYPES)
        rows = self.connection.execute(f"""
            SELECT t.library_type,t.title_key,t.title_id,t.display_title,t.year,
                   {_CARD_KIND_SQL} AS kind
            {self._FILE_TITLE_JOIN} JOIN library_locations l USING(location_id)
            WHERE l.library_type IN ({placeholders})
            GROUP BY t.title_id
        """, LIBRARY_TYPES)
        titles = {(row["library_type"], row["title_key"]): row for row in rows}
        for library, key, provider, raw in self.user_connection.execute(f"""
                {_METADATA_SOURCES_SQL}
                SELECT s.library_type,s.title_key,s.provider,c.payload_json
                FROM sources s JOIN metadata_cache c USING(provider,provider_id)
                """):
            title = titles.pop((library, key), None)
            if title is None:
                continue
            try:
                payload = json.loads(raw)
            except (TypeError, ValueError):
                payload = None
            yield title, provider, payload if isinstance(payload, dict) else {}
        for title in titles.values():
            yield title, "", {}

    def year_counts(self) -> Counter[str]:
        """Resolve years as on cards, even for titles without a provider match."""
        corrections = {(library, key): year for library, key, year in self.user_connection.execute(
            "SELECT library_type,title_key,year FROM year_corrections")}
        counts: Counter[str] = Counter()
        unresolved = []
        for title, _, payload in self.directory_titles():
            identity = (title["library_type"], title["title_key"])
            year = resolve_release_year(kind=title["kind"], override=corrections.get(identity),
                                        payload=payload, indexed=title["year"])
            if year.value is None:
                unresolved.append(dict(title_id=title["title_id"], kind=title["kind"], release_year=year))
            else:
                counts[year.label] += 1
        self._fill_filename_years(unresolved)
        counts.update(item["release_year"].label for item in unresolved)
        return counts

    def production_studios(self) -> list[dict[str, object]]:
        """Count each studio once per title, preserving first-logo selection."""
        ordered = []
        for title, provider, payload in self.directory_titles():
            organizations = _metadata_studios(payload)
            if organizations:
                display = self._provider_title(provider, payload, title["display_title"])
                order = (LIBRARY_TYPES.index(title["library_type"]), display.casefold(),
                         title["title_key"].casefold(), title["title_id"])
                ordered.append((order, organizations))

        studios: dict[str, dict[str, object]] = {}
        for _, organizations in sorted(ordered):
            for organization in organizations:
                name = str(organization["name"]).strip()
                entry = studios.setdefault(name.casefold(), {
                    "name": name, "title_count": 0, "logo_path": None, "company_id": None,
                })
                entry["title_count"] = int(entry["title_count"]) + 1
                if organization.get("logo_path") and not entry["logo_path"]:
                    entry["logo_path"] = str(organization["logo_path"])
                    if organization.get("id") is not None:
                        entry["company_id"] = int(organization["id"])
        return sorted(studios.values(), key=lambda entry: str(entry["name"]).casefold())

    @staticmethod
    def _external_display_title(match: sqlite3.Row | None, fallback: str) -> str:
        if match is None or not match["payload_json"]:
            return fallback
        try:
            payload = json.loads(match["payload_json"])
        except (TypeError, ValueError):
            return fallback
        return LibraryRepository._provider_title(str(match["provider"]), payload, fallback)

    @staticmethod
    def _provider_title(provider: str, payload: object, fallback: str) -> str:
        if not isinstance(payload, dict):
            return fallback
        display_title = payload.get("seru_display_title")
        if isinstance(display_title, str) and display_title.strip():
            return preferred_display_title(display_title, fallback)
        if provider == "anilist":
            titles = payload.get("title")
            titles = titles if isinstance(titles, dict) else {}
            candidate = titles.get("english") or titles.get("romaji")
        elif provider == "kitsu":
            titles = payload.get("titles")
            titles = titles if isinstance(titles, dict) else {}
            candidate = titles.get("en") or payload.get("canonicalTitle")
        else:
            candidate = payload.get("title") or payload.get("name")
        if not candidate or not str(candidate).strip():
            return fallback
        candidate = preferred_display_title(candidate, fallback)
        if candidate.casefold().startswith("asobi asobase - workshop of fun"):
            return "Asobi Asobase"
        return candidate

    def anime_detail(self, anime_id: int, location_id: str,
                     folder_filter: str | None = None) -> dict[str, object] | None:
        location_sql, location_args = self._locations(location_id)
        filter_sql, filter_args = self._collection_filter(folder_filter)
        row = self.connection.execute(
            f"""SELECT t.title_id AS anime_id,t.title_id,t.library_type,t.title_key,
                 t.display_title AS title,t.year,{_CARD_KIND_SQL} AS kind,COUNT(m.media_file_id) AS file_count,
                 COUNT(DISTINCT m.episode_id) AS episode_count,COUNT(DISTINCT m.movie_id) AS movie_count,
                 COALESCE(SUM(m.file_size),0) AS total_size
                 FROM titles t JOIN media_files m
                   ON m.episode_id IN (SELECT episode_id FROM episodes WHERE title_id=t.title_id)
                   OR m.movie_id IN (SELECT movie_id FROM movies WHERE title_id=t.title_id)
                 WHERE t.title_id=? AND {location_sql} {filter_sql} GROUP BY t.title_id""",
            (anime_id, *location_args, *filter_args),
        ).fetchone()
        if row is None:
            return None
        result = dict(row)
        attach_coverage(self, [result])
        result["favorite"] = int(self.is_favorite(row["library_type"], row["title_key"]))
        result["watching"] = self.is_watching(row["library_type"], row["title_key"])
        rank = self._personal_rank_for(row["title"], row["title_key"])
        if rank is not None:
            result["personal_rank"] = rank
        match = self.user_connection.execute(
            "SELECT artwork_path FROM metadata_matches WHERE library_type=? AND title_key=?",
            (row["library_type"], row["title_key"]),
        ).fetchone()
        result["artwork_path"] = match["artwork_path"] if match else None
        return result

    def anime_episodes(self, anime_id: int, location_id: str,
                       folder_filter: str | None = None) -> list[dict[str, object]]:
        location_sql, location_args = self._locations(location_id)
        filter_sql, filter_args = self._collection_filter(folder_filter)
        episodes = self.connection.execute(
            f"""SELECT e.episode_id,e.season_number,e.episode_number,e.episode_end_number,
                 0 AS is_movie,e.needs_review,e.review_reason,m.relative_path,m.duration_seconds,m.width,m.height,
                 m.video_codec,m.audio_codec,m.media_file_id,m.movie_id,m.location_id,l.root_path
                 FROM episodes e JOIN media_files m ON m.episode_id=e.episode_id
                 JOIN library_locations l ON l.location_id=m.location_id
                 WHERE e.title_id=? AND {location_sql} {filter_sql}""",
            (anime_id, *location_args, *filter_args),
        ).fetchall()
        movies = self.connection.execute(
            f"""SELECT mv.movie_id AS episode_id,NULL AS season_number,NULL AS episode_number,
                 NULL AS episode_end_number,1 AS is_movie,mv.needs_review,
                 CASE WHEN mv.needs_review=1 THEN 'Needs review' ELSE NULL END AS review_reason,
                 m.relative_path,m.duration_seconds,m.width,m.height,m.video_codec,m.audio_codec,
                 m.media_file_id,m.movie_id,m.location_id,l.root_path
                 FROM movies mv JOIN media_files m ON m.movie_id=mv.movie_id
                 JOIN library_locations l ON l.location_id=m.location_id
                 WHERE mv.title_id=? AND {location_sql} {filter_sql}""",
            (anime_id, *location_args, *filter_args),
        ).fetchall()
        result = [dict(row) for row in [*episodes, *movies]]
        identity = self.connection.execute(
            "SELECT library_type,title_key FROM titles WHERE title_id=?", (anime_id,)
        ).fetchone()
        if identity is None:
            return result
        library_type, title_key = identity["library_type"], identity["title_key"]
        launched = {
            (int(row["season_number"] or 0), int(row["episode_number"] or 0),
             int(row["episode_end_number"] or 0), row["item_kind"])
            for row in self.user_connection.execute(
                """SELECT item_kind,season_number,episode_number,episode_end_number FROM launch_history
                   WHERE library_type=? AND title_key=?""",
                (library_type, title_key),
            )
        }
        positions = {
            (int(row["season_number"] or 0), int(row["episode_number"] or 0),
             int(row["episode_end_number"] or 0), row["item_kind"]): row
            for row in self.user_connection.execute(
                """SELECT item_kind,season_number,episode_number,episode_end_number,
                          position_ms,duration_ms FROM playback_positions
                   WHERE library_type=? AND title_key=?""",
                (library_type, title_key),
            )
        }
        for episode in result:
            key = (int(episode["season_number"] or 0), int(episode["episode_number"] or 0),
                   int(episode["episode_end_number"] or 0))
            position = positions.get((*key, "movie" if episode["is_movie"] else "episode"))
            item_kind = "movie" if episode["is_movie"] else "episode"
            episode["has_launched"] = (*key, item_kind) in launched
            episode["playback_position_ms"] = int(position["position_ms"]) if position else 0
            episode["playback_duration_ms"] = int(position["duration_ms"] or 0) if position else 0
        return result

    def record_launch(self, anime_id: int, episode_id: int, location_id: str = "default", *,
                      media_file_id: int | None = None,
                      expected_identity: tuple[str, str] | None = None) -> None:
        location_sql, location_args = self._locations(location_id)
        media_sql = "AND m.media_file_id=?" if media_file_id is not None else ""
        media_args = (media_file_id,) if media_file_id is not None else ()
        row = self.connection.execute(
            f"""SELECT t.library_type,t.title_key,t.title,e.season_number,e.episode_number,
                 e.episode_end_number,mv.title AS movie_title,m.relative_path,m.location_id
                 FROM media_files m LEFT JOIN episodes e ON e.episode_id=m.episode_id
                 LEFT JOIN movies mv ON mv.movie_id=m.movie_id
                 JOIN titles t ON t.title_id=COALESCE(e.title_id,mv.title_id)
                 WHERE t.title_id=? AND (e.episode_id=? OR mv.movie_id=?)
                   AND {location_sql} {media_sql} LIMIT 1""",
            (anime_id, episode_id, episode_id, *location_args, *media_args),
        ).fetchone()
        if row is None or (expected_identity is not None and
                           (row["library_type"], row["title_key"]) != expected_identity):
            raise ValueError("This media item is no longer in the selected library.")
        item_kind = "movie" if row["movie_title"] is not None else "episode"
        self.user_connection.execute(
            """INSERT INTO launch_history(event_id,library_type,title_key,title,item_kind,
               season_number,episode_number,episode_end_number,location_id,relative_path)
               VALUES(?,?,?,?,?,?,?,?,?,?)""",
            (str(uuid.uuid4()), row["library_type"], row["title_key"],
             row["movie_title"] or row["title"], item_kind, row["season_number"] or 0,
             row["episode_number"] or 0, row["episode_end_number"] or 0,
             row["location_id"], row["relative_path"]),
        )
        self.user_connection.commit()

    def home_dashboard(self, location_id: str) -> tuple[list[sqlite3.Row], list[sqlite3.Row]]:
        library_type = "anime" if location_id == "default" else location_id
        continue_watching = self.user_connection.execute(
            """SELECT title,season_number,episode_number,episode_end_number,
                 CASE WHEN item_kind='movie' THEN 1 ELSE 0 END AS is_movie,relative_path,timestamp
                 FROM launch_history AS l WHERE library_type=? AND event_id=(
                   SELECT newer.event_id FROM launch_history newer WHERE newer.library_type=l.library_type
                   AND newer.title_key=l.title_key ORDER BY newer.timestamp DESC,newer.event_id DESC LIMIT 1)
                 ORDER BY timestamp DESC,event_id DESC LIMIT 10""",
            (library_type,),
        ).fetchall()
        location_sql, args = self._locations(location_id)
        recently_added = self.connection.execute(
            f"""SELECT t.display_title AS title,e.season_number,e.episode_number,e.episode_end_number,
                 CASE WHEN mv.movie_id IS NOT NULL THEN 1 ELSE 0 END AS is_movie,m.relative_path,m.discovered_at
                 FROM media_files m LEFT JOIN episodes e ON e.episode_id=m.episode_id
                 LEFT JOIN movies mv ON mv.movie_id=m.movie_id
                 JOIN titles t ON t.title_id=COALESCE(e.title_id,mv.title_id)
                 WHERE {location_sql} ORDER BY m.discovered_at DESC,m.media_file_id DESC LIMIT 10""", args
        ).fetchall()
        return continue_watching, recently_added

    # ------------------------------------------------------------------
    # Home dashboard. Everything here reads across all libraries at once.
    # ------------------------------------------------------------------

    _CARD_SELECT = f"""SELECT t.title_id AS anime_id,t.title_id,t.library_type,t.title_key,
                 t.display_title AS title,t.year,{_CARD_KIND_SQL} AS kind,COUNT(m.media_file_id) AS file_count,
                 COUNT(DISTINCT m.episode_id) AS episode_count,COUNT(DISTINCT m.movie_id) AS movie_count,
                 COALESCE(SUM(m.file_size),0) AS total_size,MAX(m.discovered_at) AS latest_added,
                 MIN({_UNWATCHED_SQL}) AS unwatched_only
                 FROM media_files m LEFT JOIN episodes e ON e.episode_id=m.episode_id
                 LEFT JOIN movies mv ON mv.movie_id=m.movie_id
                 JOIN titles t ON t.title_id=COALESCE(e.title_id,mv.title_id)"""

    @staticmethod
    def _payload_rating(payload: object) -> float | None:
        """Score out of 10 from a cached provider record (AniList/Kitsu 0-100, TMDB 0-10)."""
        if not isinstance(payload, dict):
            return None
        score = payload.get("averageScore")
        if isinstance(score, (int, float)) and not isinstance(score, bool):
            value = float(score) / 10
        else:
            score = payload.get("vote_average")
            if not isinstance(score, (int, float)) or isinstance(score, bool):
                return None
            value = float(score)
        return value if math.isfinite(value) and 0 < value <= 10 else None

    def _decorate_titles(self, rows: list[sqlite3.Row], *, library: bool = False,
                         search: str = "", favorites_only: bool = False) -> list[dict[str, object]]:
        """Join only requested identities to user data, retaining the index order."""
        result = []
        needle = search.strip().casefold()
        # Each requested identity needs two parameters. Respect older SQLite limits.
        batch_size = 500
        if hasattr(self.user_connection, "getlimit"):
            batch_size = min(batch_size, self.user_connection.getlimit(sqlite3.SQLITE_LIMIT_VARIABLE_NUMBER) // 2)
        for start in range(0, len(rows), batch_size):
            batch = rows[start:start + batch_size]
            values = ",".join(f"({i},?,?)" for i in range(len(batch)))
            args = [value for row in batch for value in (row["library_type"], row["title_key"])]
            # Suppress the automatic match even if a manual choice is uncached.
            # A title with neither source still has its own flags and correction.
            matches = self.user_connection.execute(f"""
                WITH requested(pos,library_type,title_key) AS (VALUES {values})
                SELECT r.pos, COALESCE(o.provider,m.provider) AS provider,c.payload_json,
                       COALESCE(NULLIF(c.artwork_path,''),m.artwork_path) AS artwork_path,
                       y.year,w.watching_id IS NOT NULL AS watching,f.title_key IS NOT NULL AS favorite
                FROM requested r
                LEFT JOIN metadata_overrides o USING(library_type,title_key)
                LEFT JOIN metadata_matches m ON o.provider IS NULL
                    AND m.library_type=r.library_type AND m.title_key=r.title_key
                LEFT JOIN metadata_cache c ON c.provider=COALESCE(o.provider,m.provider)
                    AND c.provider_id=COALESCE(o.provider_id,m.provider_id)
                LEFT JOIN year_corrections y ON y.library_type=r.library_type AND y.title_key=r.title_key
                LEFT JOIN watching_aliases w ON w.library_type=r.library_type AND w.title_key=r.title_key
                LEFT JOIN favorites f ON f.library_type=r.library_type AND f.title_key=r.title_key
            """, args)
            ordered = [None] * len(batch)
            coverage = []
            for match in matches:
                if favorites_only and not match["favorite"]:
                    continue
                row = batch[match["pos"]]
                item = dict(row)
                # Libraries show all series reports. Compact cards only show curated runs.
                needs_coverage = item["kind"] == "series" and (
                    library or canon_run(item["library_type"], item["title_key"]) is not None)
                self._decorate_title(item, match, include_coverage_payload=needs_coverage)
                if needle and needle not in item["title"].casefold() and needle not in row["title"].casefold():
                    continue
                ordered[match["pos"]] = item
                if needs_coverage:
                    coverage.append(item)
            attach_coverage(self, coverage)
            for item in coverage:
                item.pop("_coverage_payload", None)
            result.extend(item for item in ordered if item is not None)
        self._fill_filename_years(result)
        return result

    def _fill_filename_years(self, cards: list[dict[str, object]]) -> None:
        """Use filename years only when all explicit years across both sides agree."""
        unknown = {card["title_id"]: card for card in cards if card["release_year"].value is None}
        if not unknown:
            return
        years = {title_id: set() for title_id in unknown}
        # The coalesced title ID requires a file scan. For large directories,
        # scan once and filter here instead of repeating it for each SQL batch.
        sql = """SELECT COALESCE(e.title_id,mv.title_id),m.relative_path FROM media_files m
                 LEFT JOIN episodes e ON e.episode_id=m.episode_id
                 LEFT JOIN movies mv ON mv.movie_id=m.movie_id"""
        args = ()
        if len(unknown) <= 500:
            placeholders = ",".join("?" for _ in unknown)
            sql += f" WHERE COALESCE(e.title_id,mv.title_id) IN ({placeholders})"
            args = tuple(unknown)
        for title_id, path in self.connection.execute(sql, args):
            if title_id not in unknown:
                continue
            year = resolve_release_year(kind=str(unknown[title_id]["kind"]), filename=path)
            if year.value is not None:
                years[title_id].add(year)
        for title_id, values in years.items():
            if len(values) == 1:
                unknown[title_id]["release_year"] = values.pop()

    def _decorate_title(self, item: dict[str, object], match: sqlite3.Row, *,
                        include_coverage_payload: bool) -> None:
        """Decode the provider record once for all card fields."""
        payload = None
        if match["payload_json"]:
            try:
                decoded = json.loads(match["payload_json"])
                payload = decoded if isinstance(decoded, dict) else None
            except (TypeError, ValueError):
                payload = None
        item["release_year"] = resolve_release_year(
            kind=str(item["kind"]), override=match["year"], payload=payload, indexed=item.get("year"))
        item["artwork_path"] = match["artwork_path"]
        if include_coverage_payload and item.get("kind") == "series":
            item["_coverage_payload"] = payload
        item["_filter_genres"] = _metadata_genres(payload)
        item["_filter_studios"] = [str(value.get("name", "")).strip()
                                   for value in _metadata_studios(payload)]
        item["_sort_rating"] = self._payload_rating(payload)
        item["title"] = self._provider_title(match["provider"], payload, str(item["title"]))
        item["watching"] = bool(match["watching"])
        item["favorite"] = int(match["favorite"])
        rank = self._personal_rank_for(item["title"], item["title_key"])
        if rank is not None:
            item["personal_rank"] = rank
        item["collection"] = "downloads" if item.pop("unwatched_only", False) else "watched"

    def _title_cards(self, where: str = "", args: tuple[object, ...] = (),
                     order: str = "t.display_title COLLATE NOCASE", limit: int | None = None,
                     side: str | None = "preferred") -> list[dict[str, object]]:
        filter_sql, filter_args = self._collection_filter(side)
        sql = (f"{self._CARD_SELECT} {where or 'WHERE 1=1'} {filter_sql} "
               f"GROUP BY t.title_id ORDER BY {order}")
        if limit is not None:
            sql += f" LIMIT {int(limit)}"
        return self._decorate_titles(self.connection.execute(sql, (*args, *filter_args)).fetchall())

    def home_overview(self) -> dict[str, object]:
        """Per-library title/movie counts and total size, for the one-line summary."""
        rows = self.connection.execute(
            """SELECT t.library_type,COUNT(DISTINCT t.title_id) AS titles,
                 COUNT(DISTINCT m.movie_id) AS movies,COALESCE(SUM(m.file_size),0) AS size
                 FROM media_files m LEFT JOIN episodes e ON e.episode_id=m.episode_id
                 LEFT JOIN movies mv ON mv.movie_id=m.movie_id
                 JOIN titles t ON t.title_id=COALESCE(e.title_id,mv.title_id)
                 GROUP BY t.library_type"""
        ).fetchall()
        libraries = {row["library_type"]: {"titles": int(row["titles"]), "movies": int(row["movies"])}
                     for row in rows}
        return {
            "libraries": libraries,
            "titles": sum(entry["titles"] for entry in libraries.values()),
            "total_size": sum(int(row["size"]) for row in rows),
        }

    def home_personal_favorites(self) -> list[dict[str, object]]:
        """Indexed titles from the ordered Personal Favorites file, in rank order."""
        cards = self._title_cards(side="preferred")
        if self._favorites_snapshot is None:
            favorites = [card for card in cards if card.get("personal_rank") is not None]
        else:
            # One indexed title may answer to more than one ranking entry's names.
            # Keep each matching rank visible; callers aggregating titles should
            # deduplicate these cards by title_id before calculating totals.
            favorites = [{**card, "personal_rank": rank}
                         for card in cards
                         for rank in self._favorites_snapshot.ranks_for(
                             card["title"], card["title_key"])]
        # A legacy ranking entry can match multiple indexed titles (including through
        # aliases). Keep all matches visible and identify them on each tile instead of
        # silently implying that the ranking chose one particular library title.
        by_rank: dict[int, list[dict[str, object]]] = {}
        for card in favorites:
            by_rank.setdefault(int(card["personal_rank"]), []).append(card)
        for matches in by_rank.values():
            if len(matches) > 1:
                identities = tuple({"title": str(match["title"]),
                                    "library_type": str(match["library_type"]),
                                    "title_id": int(match["title_id"])}
                                   for match in matches)
                for card in matches:
                    card["personal_rank_matches"] = identities
        self._add_card_backdrops(favorites)
        favorites.sort(key=lambda card: int(card["personal_rank"]))
        return favorites

    def _add_card_backdrops(self, cards: list[dict[str, object]]) -> None:
        for card in cards:
            backdrop = self.metadata_backdrop(str(card["library_type"]),
                                              str(card["title_key"]))
            card["backdrop_path"] = (
                backdrop["artwork_path"]
                if backdrop is not None and backdrop["status"] == "ok"
                else None
            )

    def home_to_watch(self, limit: int = 30) -> tuple[list[dict[str, object]], int]:
        """Titles that have unwatched files, plus the uncapped total.

        This uses the same rule as the sidebar's Downloads & Unwatched pages, so the
        counts on the cards match what those pages show.
        """
        filter_sql, filter_args = self._collection_filter("downloads")
        where = f"WHERE 1=1 {filter_sql}"
        cards = self._title_cards(order="MAX(m.discovered_at) DESC,MAX(m.media_file_id) DESC",
                                  limit=limit, side="downloads")
        total = int(self.connection.execute(
            f"""SELECT COUNT(DISTINCT t.title_id)
                FROM media_files m LEFT JOIN episodes e ON e.episode_id=m.episode_id
                LEFT JOIN movies mv ON mv.movie_id=m.movie_id
                JOIN titles t ON t.title_id=COALESCE(e.title_id,mv.title_id) {where}""",
            filter_args,
        ).fetchone()[0])
        return cards, total

    def home_status_counts(self, location_id: str) -> tuple[int, int]:
        """Count the current Unwatched page's titles and the global review queue."""
        location_sql, args = self._locations(location_id)
        side_sql, side_args = self._collection_filter('downloads')
        row = self.connection.execute(
            f"""SELECT COUNT(DISTINCT t.title_id) FROM media_files m
                LEFT JOIN episodes e ON e.episode_id=m.episode_id
                LEFT JOIN movies mv ON mv.movie_id=m.movie_id
                JOIN titles t ON t.title_id=COALESCE(e.title_id,mv.title_id)
                WHERE {location_sql} {side_sql}""", (*args, *side_args)).fetchone()
        return int(row[0]), self.scan_issue_count()

    def _ranking_metadata(self) -> dict[tuple[str, str], sqlite3.Row]:
        """Load each effective provider record and its user flags in one query."""
        rows = self.user_connection.execute(f"""
            {_METADATA_SOURCES_SQL}
            SELECT s.library_type,s.title_key,s.provider,c.payload_json,
                   COALESCE(NULLIF(c.artwork_path,''),s.artwork_path) AS artwork_path,
                   y.year, w.watching_id IS NOT NULL AS watching, f.title_key IS NOT NULL AS favorite
            FROM sources s JOIN metadata_cache c USING(provider,provider_id)
            LEFT JOIN year_corrections y USING(library_type,title_key)
            LEFT JOIN watching_aliases w USING(library_type,title_key)
            LEFT JOIN favorites f USING(library_type,title_key)
        """)
        return {(row["library_type"], row["title_key"]): row for row in rows}

    def ranked_titles(self, library_type: str | None = None,
                      limit: int | None = None) -> list[dict[str, object]]:
        """Titles with cached provider ratings, sorted highest first."""
        if library_type is not None and library_type not in LIBRARY_TYPES:
            return []
        if limit is not None and limit <= 0:
            return []
        if library_type is None:
            titles = self.connection.execute(
                "SELECT title_id,library_type,title_key FROM titles").fetchall()
        else:
            titles = self.connection.execute(
                "SELECT title_id,library_type,title_key FROM titles WHERE library_type=?",
                (library_type,),
            ).fetchall()
        matches = self._ranking_metadata()
        rated: list[tuple[float, str, int]] = []
        for title in titles:
            match = matches.get((title["library_type"], title["title_key"]))
            if match is None:
                continue
            try:
                rating = self._payload_rating(json.loads(match["payload_json"]))
            except (TypeError, ValueError):
                continue
            if rating is not None:
                rated.append((rating, str(title["title_key"]), int(title["title_id"])))
        rated.sort(key=lambda entry: (-entry[0], entry[1]))

        # Keep the stable ranking order, including equal keys in different
        # libraries. Only count titles that still have files toward Home's limit.
        cards = []
        filter_sql, filter_args = self._collection_filter("preferred")
        for start in range(0, len(rated), 500):
            batch = rated[start:start + 500]
            ids = [title_id for _, _, title_id in batch]
            placeholders = ",".join("?" for _ in ids)
            rows = {row["title_id"]: dict(row) for row in self.connection.execute(
                f"""{self._CARD_SELECT} WHERE t.title_id IN ({placeholders})
                    {filter_sql} GROUP BY t.title_id""", (*ids, *filter_args))}
            selected = []
            curated = []
            for rating, _, title_id in batch:
                card = rows.get(title_id)
                if card is None:
                    continue
                identity = card["library_type"], card["title_key"]
                match = matches.get(identity)
                if match is None:  # The index can change between the two reads.
                    continue
                # Individual title cards only include coverage for curated runs.
                needs_coverage = bool(canon_run(*identity)) and card["kind"] == "series"
                self._decorate_title(card, match, include_coverage_payload=needs_coverage)
                if needs_coverage:
                    curated.append(card)
                card["rating"] = rating
                selected.append(card)
                if limit is not None and len(cards) + len(selected) >= limit:
                    break
            self._fill_filename_years(selected)
            attach_coverage(self, curated)
            for card in curated:
                card.pop("_coverage_payload", None)
            cards.extend(selected)
            if limit is not None and len(cards) >= limit:
                break
        return cards

    def home_top_rated(self, limit: int = 12) -> list[dict[str, object]]:
        """Best-scoring titles for Home, from ratings Seru has already cached."""
        return self.ranked_titles(limit=limit)

    def home_title_rating(self, title_id: int) -> float | None:
        """Cached provider rating for one title, using any manual metadata override."""
        title = self.connection.execute(
            "SELECT library_type,title_key FROM titles WHERE title_id=?", (title_id,)
        ).fetchone()
        if title is None:
            return None
        source = self.user_connection.execute(
            """SELECT provider,provider_id FROM metadata_overrides
               WHERE library_type=? AND title_key=?
               UNION ALL
               SELECT provider,provider_id FROM metadata_matches
               WHERE library_type=? AND title_key=?
               LIMIT 1""",
            (title["library_type"], title["title_key"],
             title["library_type"], title["title_key"]),
        ).fetchone()
        if source is None:
            return None
        cached = self.user_connection.execute(
            "SELECT payload_json FROM metadata_cache WHERE provider=? AND provider_id=?",
            (source["provider"], source["provider_id"]),
        ).fetchone()
        if cached is None:
            return None
        try:
            return self._payload_rating(json.loads(cached["payload_json"]))
        except (TypeError, ValueError):
            return None

    def home_random_title(self, library_type: str | None = None,
                          exclude_title_id: int | None = None,
                          side: str = "preferred") -> dict[str, object] | None:
        """One random title, avoiding the previous pick unless it is the only choice."""
        clauses: list[str] = []
        args: list[object] = []
        if library_type:
            clauses.append("t.library_type=?")
            args.append(library_type)
        base = ("WHERE " + " AND ".join(clauses)) if clauses else ""
        if exclude_title_id is not None:
            clauses.append("t.title_id<>?")
            found = self._title_cards("WHERE " + " AND ".join(clauses),
                                      (*args, exclude_title_id), "RANDOM()", 1, side=side)
            if found:
                return found[0]
        found = self._title_cards(base, tuple(args), "RANDOM()", 1, side=side)
        return found[0] if found else None

    def home_title_card(self, title_id: int, side: str = "preferred") -> dict[str, object] | None:
        """Fetch one title card from the requested watched/downloads side."""
        found = self._title_cards("WHERE t.title_id=?", (title_id,), limit=1, side=side)
        return found[0] if found else None

    def home_pick_action(self, card, *, session_state=None, window_active=True):
        """Resolve a pick's available playback action and Watching membership."""
        from ..presentation.watch_state import next_action
        identity = (str(card['library_type']), str(card['title_key']))
        files, progress = self.watch_state_data(*identity)
        card['watch_files'], card['progress'] = files, progress
        return (next_action(card, files, progress, session_state, window_active=window_active),
                self.is_watching(*identity))

    def home_title_facts(self, title_id: int, side: str = "preferred") -> dict[str, object]:
        """Summarize a title's seasons, episode runtimes, codecs and resolutions."""
        filter_sql, filter_args = self._collection_filter(side)
        rows = self.connection.execute(
            f"""SELECT e.season_number,s.name AS season_name,m.duration_seconds,
                      m.video_codec,m.width,m.height
               FROM media_files m LEFT JOIN episodes e ON e.episode_id=m.episode_id
               LEFT JOIN seasons s ON s.season_id=e.season_id
               LEFT JOIN movies mv ON mv.movie_id=m.movie_id
               JOIN titles t ON t.title_id=COALESCE(e.title_id,mv.title_id)
               WHERE t.title_id=? {filter_sql}""",
            (title_id, *filter_args),
        ).fetchall()
        seasons: set[int] = set()
        season_names: dict[int, str] = {}
        runtimes: list[float] = []
        codecs: dict[str, int] = {}
        resolutions: dict[str, int] = {}
        for row in rows:
            season = row["season_number"]
            if season is not None:
                seasons.add(int(season))
                if row["season_name"]:
                    season_names[int(season)] = str(row["season_name"])
            if row["duration_seconds"] is not None and season is not None:
                runtimes.append(float(row["duration_seconds"]))
            codec = _codec_label(str(row["video_codec"] or ""))
            codecs[codec] = codecs.get(codec, 0) + 1
            if row["width"] is None and row["height"] is None:
                resolution = "Unknown"
            else:
                width = row["width"] or round(int(row["height"]) * 16 / 9)
                resolution = ("2160p" if width >= 3200 else "1440p" if width >= 2400
                              else "1080p" if width >= 1800 else "720p" if width >= 1200
                              else "480p" if width >= 600 else "360p")
            resolutions[resolution] = resolutions.get(resolution, 0) + 1
        return {
            "seasons": sorted(seasons),
            "season_names": season_names,
            "average_runtime": (sum(runtimes) / len(runtimes)) if runtimes else None,
            "codecs": codecs,
            "resolutions": resolutions,
        }

    def home_attention(self) -> dict[str, int]:
        """Counts for the Home "needs attention" strip.

        Failed detail fetches are not recorded anywhere (a failure just stores nothing and is
        retried), so the third count is "matched but no full detail record cached yet".
        """
        titles = [(row["library_type"], row["title_key"])
                  for row in self.connection.execute("SELECT library_type,title_key FROM titles")]
        sources: dict[tuple[str, str], tuple[str, str]] = {}
        for table in ("metadata_matches", "metadata_overrides"):    # overrides are read last
            for row in self.user_connection.execute(
                    f"SELECT library_type,title_key,provider,provider_id FROM {table}"):
                sources[(row["library_type"], row["title_key"])] = (row["provider"], row["provider_id"])
        has_details = {(row["provider"], row["provider_id"]): bool(row["has_details"])
                       for row in self.user_connection.execute(
                           """SELECT provider,provider_id,
                                     instr(payload_json,'seru_details_cached')>0 AS has_details
                              FROM metadata_cache""")}
        no_metadata = 0
        missing_details = 0
        for identity in titles:
            source = sources.get(identity)
            if source is None:
                no_metadata += 1
            elif source[0] in {"anilist", "tmdb", "kitsu"} and not has_details.get(source, False):
                missing_details += 1
        return {"review_files": self.scan_issue_count(), "no_metadata": no_metadata,
                "missing_details": missing_details}

    # -- Home insights: totals, trends and quality across every library ----------------

    _FILE_TITLE_JOIN = """FROM media_files m LEFT JOIN episodes e ON e.episode_id=m.episode_id
                 LEFT JOIN movies mv ON mv.movie_id=m.movie_id
                 JOIN titles t ON t.title_id=COALESCE(e.title_id,mv.title_id)"""

    def _side_summary(self, side_sql: str) -> dict[str, int]:
        """Totals for the watched or the unwatched side of the index."""
        row = self.connection.execute(
            f"""SELECT COUNT(DISTINCT t.title_id) AS titles,
                 COUNT(DISTINCT CASE WHEN ({_CARD_KIND_SQL})='series' THEN t.title_id END) AS series,
                 COUNT(DISTINCT CASE WHEN ({_CARD_KIND_SQL})='movie' THEN t.title_id END) AS movie_titles,
                 COUNT(DISTINCT m.episode_id) AS episodes,COUNT(DISTINCT m.movie_id) AS movies,
                 COALESCE(SUM(m.file_size),0) AS size,
                 COALESCE(SUM(CASE WHEN ({_CARD_KIND_SQL})='series' THEN m.file_size END),0) AS series_size,
                 COALESCE(SUM(CASE WHEN ({_CARD_KIND_SQL})='movie' THEN m.file_size END),0) AS movie_size,
                 COALESCE(SUM(m.duration_seconds) FILTER (WHERE m.duration_seconds>0),0) AS seconds,
                 COUNT(*) FILTER (WHERE m.duration_seconds>0) AS timed_files,COUNT(m.media_file_id) AS files
                 {self._FILE_TITLE_JOIN} WHERE {side_sql}"""
        ).fetchone()
        return {key: int(row[key] or 0) for key in row.keys()}

    def home_insights(self) -> dict[str, object]:
        """All-library aggregates shared by Statistics and Favorites.

        ``library`` is the watched side and ``downloads`` the unwatched side.
        ``all`` deduplicates title identities. Codec and resolution counts cover both sides;
        files that were never probed land under "Unknown".
        """
        library = self._side_summary(f"NOT {_UNWATCHED_SQL}")
        downloads = self._side_summary(_UNWATCHED_SQL)

        # The label is "Titles added": use first indexed date, not a release/file mtime.
        months = [(str(row["month"]), int(row["titles"])) for row in self.connection.execute(
            f"""SELECT strftime('%Y-%m',first_seen) AS month,COUNT(*) AS titles FROM (
                  SELECT t.title_id,MIN(m.discovered_at) AS first_seen
                  {self._FILE_TITLE_JOIN} GROUP BY t.title_id)
                WHERE first_seen IS NOT NULL GROUP BY month ORDER BY month""") if row["month"]]

        codec_counts: dict[str, int] = {}
        for row in self.connection.execute(
                "SELECT LOWER(COALESCE(video_codec,'')) AS codec,COUNT(*) AS files "
                "FROM media_files GROUP BY codec"):
            label = _codec_label(str(row["codec"]))
            codec_counts[label] = codec_counts.get(label, 0) + int(row["files"])
        codecs = sorted(codec_counts.items(), key=lambda item: (item[0] == "Unknown", -item[1], item[0]))

        resolution_counts = {str(row["label"]): int(row["files"]) for row in self.connection.execute(
            f"SELECT {_RESOLUTION_SQL} AS label,COUNT(*) AS files FROM media_files m GROUP BY label")}
        resolutions = [(label, resolution_counts[label])
                       for label in _RESOLUTION_ORDER if resolution_counts.get(label)]

        library_sizes: dict[str, int] = {}
        downloads_by_library: dict[str, int] = {}
        for row in self.connection.execute(
                f"""SELECT t.library_type AS library_type,{_UNWATCHED_SQL} AS unwatched,
                     COALESCE(SUM(m.file_size),0) AS size
                     {self._FILE_TITLE_JOIN} GROUP BY t.library_type,unwatched"""):
            if row["unwatched"]:
                downloads_by_library[str(row["library_type"])] = int(row["size"])
            else:
                library_sizes[str(row["library_type"])] = int(row["size"])

        # The drive holding the first library root; a missing or unmounted root just means
        # Statistics shows no free-space figure.
        disk_total = disk_free = disk_path = None
        for row in self.connection.execute("SELECT root_path FROM library_locations"):
            try:
                usage = shutil.disk_usage(row["root_path"])
            except OSError:
                continue
            disk_total, disk_free, disk_path = int(usage.total), int(usage.free), str(row["root_path"])
            break

        return {
            "all": self._side_summary("1=1"), "library": library, "downloads": downloads, "months": months,
            "codecs": codecs, "resolutions": resolutions,
            "storage": {"libraries": library_sizes, "downloads": sum(downloads_by_library.values()),
                        "downloads_by_library": downloads_by_library,
                        "disk_total": disk_total, "disk_free": disk_free,
                        "disk_path": disk_path},
        }

    def missing_duration_files(self, offset: int = 0, limit: int = 20) -> list[dict]:
        """Page through unmeasured files without checking drives or probing media."""
        return [dict(row) for row in self.connection.execute(
            f"""SELECT t.title_id,t.title_key,t.library_type,t.display_title,l.root_path,
                       m.location_id,m.relative_path,m.media_file_id,m.device_id,m.inode,
                       m.file_size,m.modified_ns,COALESCE(m.episode_id,m.movie_id) AS episode_id,
                       {_UNWATCHED_SQL} AS unwatched
                {self._FILE_TITLE_JOIN} JOIN library_locations l ON l.location_id=m.location_id
                WHERE m.duration_seconds IS NULL OR m.duration_seconds<=0
                ORDER BY t.display_title COLLATE NOCASE,m.location_id,m.relative_path
                LIMIT ? OFFSET ?""", (limit, offset))]

    def resolve_statistics_file(self, entry: dict) -> dict | None:
        """Never play a different file if the index changed while the page was open."""
        identity = (entry["library_type"], entry["title_key"])
        keys = ("location_id", "root_path", "relative_path", "device_id", "inode", "file_size", "modified_ns")
        for file in self._progress_index_files(identity):
            if all(file[key] == entry[key] for key in keys):
                return file
        return None

    def statistics_file_path(self, entry: dict) -> Path:
        return self.verified_file_path(entry, "Statistics")

    def verified_file_path(self, entry: dict, page: str) -> Path:
        """Validate the listed file against both the current index and the disk."""
        current = self.resolve_statistics_file(entry)
        if current is None or current["media_file_id"] != entry["media_file_id"]:
            raise ValueError(f"The index changed. Refresh {page} and try again.")
        expected = tuple(entry[k] for k in ("device_id", "inode", "file_size", "modified_ns"))
        root = Path(entry["root_path"])
        path = root / entry["relative_path"]
        if not path.resolve().is_relative_to(root.resolve()) or self._watching_token(current) != expected:
            raise ValueError("File unavailable or changed. Check the drive and rescan the library.")
        return path

    def save_statistics_probe(self, entry: dict, metadata: MediaMetadata) -> None:
        """Write one fresh measurement without replacing a concurrent scan or progress."""
        seconds = metadata.duration_seconds
        if seconds is None or not math.isfinite(seconds) or seconds <= 0:
            raise ValueError("No usable duration found. The file is still listed.")
        self.statistics_file_path(entry)
        with self.connection:
            updated = self.connection.execute(
                """UPDATE media_files SET duration_seconds=?, video_codec=COALESCE(?,video_codec),
                          audio_codec=COALESCE(?,audio_codec), width=COALESCE(?,width),
                          height=COALESCE(?,height), probe_status='ok', probe_error=NULL
                   WHERE media_file_id=? AND location_id=? AND relative_path=?
                     AND device_id=? AND inode=? AND file_size=? AND modified_ns=?
                     AND (duration_seconds IS NULL OR duration_seconds<=0)
                     AND EXISTS (SELECT 1 FROM library_locations l
                                 WHERE l.location_id=media_files.location_id AND l.root_path=?)""",
                (seconds, metadata.video_codec, metadata.audio_codec, metadata.width, metadata.height,
                 entry["media_file_id"], entry["location_id"], entry["relative_path"], entry["device_id"],
                 entry["inode"], entry["file_size"], entry["modified_ns"], entry["root_path"]))
            if updated.rowcount != 1:
                raise ValueError("The index changed. Refresh Statistics and try again.")

    def statistics_dashboard(self) -> dict[str, object]:
        """All-library statistics, independent of the last sidebar selection."""
        insights = self.home_insights()
        insights["coverage"] = coverage_statistics(self)
        insights["storage"]["indexed_at"] = self.connection.execute(
            "SELECT datetime(MAX(updated_at), 'localtime') FROM library_locations"
        ).fetchone()[0]
        insights['watching'] = {
            'members': self.user_connection.execute('SELECT COUNT(*) FROM watching').fetchone()[0],
            'in_progress': self.user_connection.execute(
                'SELECT COUNT(*) FROM title_progress WHERE completed=0 AND position_ms>0').fetchone()[0],
            'completed_items': self.user_connection.execute(
                'SELECT COUNT(*) FROM title_progress WHERE completed=1').fetchone()[0],
        }
        return insights

    def storage_library_counts(self) -> dict[str, dict[str, int]]:
        """Current indexed title and episode counts by library for a storage snapshot."""
        counts = {kind: {"titles": 0, "episodes": 0} for kind in LIBRARY_TYPES}
        for row in self.connection.execute(
                f"""SELECT t.library_type,COUNT(DISTINCT t.title_id) AS titles,
                           COUNT(DISTINCT m.episode_id) AS episodes
                    {self._FILE_TITLE_JOIN} GROUP BY t.library_type"""):
            kind = str(row["library_type"])
            if kind in counts:
                counts[kind] = {"titles": int(row["titles"]),
                                "episodes": int(row["episodes"])}
        return counts

    def storage_snapshots(self, root: str | None = None) -> list[dict[str, object]]:
        """Read durable storage history from user.db, optionally for one Theatre root."""
        if root is None:
            rows = self.user_connection.execute(
                "SELECT taken_at,root,payload_json FROM storage_snapshots ORDER BY taken_at")
        else:
            rows = self.user_connection.execute(
                "SELECT taken_at,root,payload_json FROM storage_snapshots WHERE root=? ORDER BY taken_at",
                (str(root),))
        result = []
        for row in rows:
            try:
                payload = json.loads(str(row["payload_json"]))
            except (TypeError, json.JSONDecodeError):
                continue
            if isinstance(payload, dict):
                result.append({"taken_at": str(row["taken_at"]), "root": str(row["root"]),
                               "payload": payload})
        return result

    def save_storage_snapshot(self, root: str, payload: dict[str, object],
                              taken_at: str | None = None) -> None:
        """Replace today's snapshot atomically; snapshots remain independent of index rebuilds."""
        timestamp = taken_at or datetime.now().astimezone().isoformat(timespec="seconds")
        datetime.fromisoformat(timestamp)  # Reject invalid timestamps before opening a write txn.
        snapshot_day = timestamp[:10]
        encoded = json.dumps(payload, ensure_ascii=False, separators=(",", ":"), sort_keys=True)
        self.user_connection.execute("BEGIN IMMEDIATE")
        try:
            self.user_connection.execute(
                "DELETE FROM storage_snapshots WHERE substr(taken_at,1,10)=?", (snapshot_day,))
            self.user_connection.execute(
                "INSERT INTO storage_snapshots(taken_at,root,payload_json) VALUES(?,?,?)",
                (timestamp, str(root), encoded))
            self.user_connection.commit()
        except Exception:
            self.user_connection.rollback()
            raise

    def home_largest_titles(self, limit: int = 12) -> list[dict[str, object]]:
        """Titles taking the most space, biggest first."""
        cards = self._title_cards(order="total_size DESC,t.title_id", limit=limit, side=None)
        self._add_card_backdrops(cards)
        return cards

    def close_index_for_rebuild(self) -> None:
        """Close just the disposable index; user-owned records stay untouched."""
        self.connection.close()

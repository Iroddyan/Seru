"""Versioned SQLite migrations and the one-time legacy data transfer."""
from __future__ import annotations

from datetime import datetime, timezone
import hashlib
from pathlib import Path
import re
import sqlite3
import uuid

from .episode_history import record_episode_history
from .schema import (
    CREDIT_SCHEMA_SQL,
    DISCOVERY_SCHEMA_SQL,
    INDEX_BASE_SCHEMA_SQL,
    INDEX_REVIEW_SCHEMA_SQL,
    INDEX_SCHEMA_VERSION,
    USER_SCHEMA_SQL,
    USER_SCHEMA_VERSION,
)


def _execute_script_in_transaction(connection: sqlite3.Connection, script: str) -> None:
    for statement in script.split(";"):
        statement = statement.strip()
        if statement:
            connection.execute(statement)


def _table_exists(connection: sqlite3.Connection, name: str) -> bool:
    return connection.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)
    ).fetchone() is not None


def schema_version(connection: sqlite3.Connection) -> int:
    return int(connection.execute("PRAGMA user_version").fetchone()[0])


def backup_database(path: Path) -> Path | None:
    """Make a consistent SQLite backup before modifying an existing database."""
    if not path.exists() or path.stat().st_size == 0:
        return None
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    backup = path.with_name(f"{path.name}.backup-{stamp}-{uuid.uuid4().hex[:6]}")
    source = sqlite3.connect(path)
    target = sqlite3.connect(backup)
    try:
        source.backup(target)
    finally:
        target.close()
        source.close()
    return backup


def initialize_user_database(connection: sqlite3.Connection) -> bool:
    """Create/upgrade user-owned storage; return whether a migration is needed."""
    version = schema_version(connection)
    if version > USER_SCHEMA_VERSION:
        raise RuntimeError(f"user.db schema version {version} is newer than this Seru build")
    if (version == USER_SCHEMA_VERSION and _table_exists(connection, "credit_fetch_state")
            and _table_exists(connection, "discovery_episodes")):
        return False
    connection.execute("BEGIN IMMEDIATE")
    try:
        schema = CREDIT_SCHEMA_SQL + DISCOVERY_SCHEMA_SQL if version == USER_SCHEMA_VERSION else USER_SCHEMA_SQL
        _execute_script_in_transaction(connection, schema)
        if version < 13:
            # Only the last verified checkpoint per title survived earlier builds.
            record_episode_history(connection)
        if version < 2:
            connection.execute(
                """CREATE TABLE IF NOT EXISTS metadata_matches (
                    library_type TEXT NOT NULL,
                    title_key TEXT NOT NULL,
                    provider TEXT NOT NULL,
                    provider_id TEXT NOT NULL,
                    artwork_path TEXT,
                    matched_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                    PRIMARY KEY(library_type, title_key)
                )"""
            )
        connection.execute(f"PRAGMA user_version = {USER_SCHEMA_VERSION}")
        connection.commit()
    except Exception:
        connection.rollback()
        raise
    return True


def _legacy_title_key(library_type: str, key: str) -> str:
    prefix = f"{library_type}:"
    return key[len(prefix):] if library_type != "anime" and key.startswith(prefix) else key


def _fallback_title_key(title: str) -> str:
    return re.sub(r"\s+", " ", title).strip().casefold()


def _title_maps(connection: sqlite3.Connection) -> tuple[dict[int, tuple[str, str, str]], dict[str, tuple[str, str, str]]]:
    by_id: dict[int, tuple[str, str, str]] = {}
    by_old_id: dict[str, tuple[str, str, str]] = {}
    if not _table_exists(connection, "anime"):
        return by_id, by_old_id
    columns = {row[1] for row in connection.execute("PRAGMA table_info(anime)")}
    type_expr = "library_type" if "library_type" in columns else "'anime'"
    rows = connection.execute(f"SELECT anime_id, title, title_key, {type_expr} FROM anime").fetchall()
    for row in rows:
        old_id, title, old_key, library_type = row
        identity = (str(library_type), _legacy_title_key(str(library_type), str(old_key)), str(title))
        by_id[int(old_id)] = identity
        by_old_id[str(old_id)] = identity
    return by_id, by_old_id


def _history_signature(event: tuple[object, ...]) -> tuple[object, ...]:
    return tuple(event)


def transfer_legacy_user_data(index: sqlite3.Connection, user: sqlite3.Connection, source_path: Path) -> None:
    """Idempotently move favorites and playback events out of the old index."""
    if not _table_exists(index, "anime"):
        return
    by_id, _ = _title_maps(index)
    anime_columns = {row[1] for row in index.execute("PRAGMA table_info(anime)")}
    if "favorite" in anime_columns:
        for row in index.execute("SELECT anime_id, title, title_key, library_type, favorite FROM anime"):
            anime_id, title, old_key, library_type, favorite = row
            if not library_type:
                library_type = "anime"
            if favorite:
                key = _legacy_title_key(str(library_type), str(old_key))
                user.execute(
                    "INSERT OR IGNORE INTO favorites(library_type,title_key) VALUES(?,?)",
                    (str(library_type), key),
                )

    def legacy_identity(anime_id: object, title: object) -> tuple[str, str, str]:
        identity = by_id.get(int(anime_id)) if anime_id is not None else None
        if identity:
            return identity
        return "anime", _fallback_title_key(str(title or "Unknown")), str(title or "Unknown")

    has_history = _table_exists(index, "launch_history")
    native_signatures: set[tuple[object, ...]] = set()
    history_rows: list[tuple[object, ...]] = []
    if has_history:
        history_columns = {row[1] for row in index.execute("PRAGMA table_info(launch_history)")}
        legacy_id_expr = "legacy_launch_id" if "legacy_launch_id" in history_columns else "NULL"
        for row in index.execute(
            f"SELECT history_id, {legacy_id_expr}, location_id, anime_id, title, season_number, "
            "episode_number, episode_end_number, is_movie, relative_path, timestamp "
            "FROM launch_history ORDER BY history_id"
        ):
            history_rows.append(tuple(row))
        for row in history_rows:
            (history_id, legacy_launch_id, location_id, anime_id, title, season, episode,
             episode_end, is_movie, relative_path, timestamp) = row
            if legacy_launch_id is None:
                library_type, key, _display_title = legacy_identity(anime_id, title)
                native_signatures.add(_history_signature((library_type, key, int(is_movie or 0),
                    int(season or 0), int(episode or 0), int(episode_end or 0), str(location_id),
                    str(relative_path), str(timestamp))))

    source_key = hashlib.sha256(str(source_path.resolve()).encode("utf-8")).hexdigest()[:20]
    represented_signatures: set[tuple[object, ...]] = set()
    for row in history_rows:
        (history_id, legacy_launch_id, location_id, anime_id, title, season, episode,
         episode_end, is_movie, relative_path, timestamp) = row
        library_type, key, display_title = legacy_identity(anime_id, title)
        item_kind = "movie" if bool(is_movie) else "episode"
        signature = _history_signature((library_type, key, int(bool(is_movie)), int(season or 0),
            int(episode or 0), int(episode_end or 0), str(location_id), str(relative_path), str(timestamp)))
        # Startup backfill rows duplicated a native row when both launch tables
        # contained the same event. Keep the original native event only.
        if legacy_launch_id is not None and signature in native_signatures:
            continue
        user.execute(
            """INSERT OR IGNORE INTO launch_history
               (event_id, legacy_source_key, library_type, title_key, title, item_kind,
                season_number, episode_number, episode_end_number, location_id, relative_path, timestamp)
               VALUES(?,?,?,?,?,?,?,?,?,?,?,?)""",
            (f"legacy:{source_key}:history:{history_id}", f"legacy:{source_key}:history:{history_id}",
             library_type, key, display_title, item_kind, int(season or 0), int(episode or 0),
             int(episode_end or 0), str(location_id), str(relative_path), str(timestamp)),
        )
        represented_signatures.add(signature)

    # Some older databases may have launch rows without a launch_history row.
    if _table_exists(index, "launches") and _table_exists(index, "episodes") and _table_exists(index, "media_files"):
        launch_columns = {row[1] for row in index.execute("PRAGMA table_info(launches)")}
        if {"launch_id", "anime_id", "episode_id", "timestamp"} <= launch_columns:
            query = """SELECT l.launch_id, l.anime_id, l.timestamp, e.season_number,
                       e.episode_number, e.episode_end_number, e.is_movie, m.location_id,
                       m.relative_path, a.title
                FROM launches l LEFT JOIN episodes e ON e.episode_id=l.episode_id
                LEFT JOIN media_files m ON m.episode_id=e.episode_id
                LEFT JOIN anime a ON a.anime_id=l.anime_id ORDER BY l.launch_id"""
            for row in index.execute(query):
                (launch_id, anime_id, timestamp, season, episode, episode_end, is_movie,
                 location_id, relative_path, title) = row
                if location_id is None:
                    continue
                library_type, key, display_title = legacy_identity(anime_id, title)
                signature = _history_signature((library_type, key, int(bool(is_movie)), int(season or 0),
                    int(episode or 0), int(episode_end or 0), str(location_id), str(relative_path), str(timestamp)))
                if signature in represented_signatures:
                    continue
                source_event = f"legacy:{source_key}:launch:{launch_id}"
                user.execute(
                    """INSERT OR IGNORE INTO launch_history
                       (event_id, legacy_source_key, library_type, title_key, title, item_kind,
                        season_number, episode_number, episode_end_number, location_id, relative_path, timestamp)
                       VALUES(?,?,?,?,?,?,?,?,?,?,?,?)""",
                    (source_event, source_event, library_type, key, display_title,
                     "movie" if bool(is_movie) else "episode", int(season or 0), int(episode or 0),
                     int(episode_end or 0), str(location_id), str(relative_path), str(timestamp)),
                )
                represented_signatures.add(signature)


def _movie_title(title: str, library_type: str) -> tuple[str, int | None]:
    match = re.search(r"\s*\((19\d{2}|20\d{2}|21\d{2})\)\s*$", title)
    year = int(match.group(1)) if match else None
    display = title[:match.start()].strip() if match and library_type == "movies" else title
    return display or title, year


def _legacy_movie_identity(title: str, library_type: str, title_key: str) -> tuple[str, str, int | None]:
    display, year = _movie_title(title, library_type)
    movie_key = title_key if library_type == "movies" else _fallback_title_key(title)
    return movie_key, display, year


def migrate_legacy_index(connection: sqlite3.Connection) -> None:
    """Convert the current anime/episode schema into the v1 shared index."""
    if not _table_exists(connection, "anime"):
        connection.execute("BEGIN IMMEDIATE")
        try:
            _execute_script_in_transaction(connection, INDEX_BASE_SCHEMA_SQL)
            location_columns = {
                row[1] for row in connection.execute("PRAGMA table_info(library_locations)")
            }
            if "library_type" not in location_columns:
                connection.execute(
                    "ALTER TABLE library_locations ADD COLUMN library_type TEXT NOT NULL DEFAULT 'anime'"
                )
            connection.execute("PRAGMA user_version = 1")
            connection.commit()
        except Exception:
            connection.rollback()
            raise
        return

    connection.execute("PRAGMA foreign_keys = OFF")
    connection.execute("BEGIN IMMEDIATE")
    try:
        # Rename the old graph in dependency order; SQLite updates old FK
        # targets automatically, leaving a readable source for the copy.
        for table in ("launch_history", "media_files", "launches", "episodes", "anime"):
            if _table_exists(connection, table):
                connection.execute(f"ALTER TABLE {table} RENAME TO legacy_{table}")
        _execute_script_in_transaction(connection, INDEX_BASE_SCHEMA_SQL)

        location_columns = {row[1] for row in connection.execute("PRAGMA table_info(library_locations)")}
        if "library_type" not in location_columns:
            connection.execute("ALTER TABLE library_locations ADD COLUMN library_type TEXT NOT NULL DEFAULT 'anime'")

        old_titles: dict[int, tuple[str, str, str, int | None, int]] = {}
        for old_id, title, old_key, library_type, needs_review in connection.execute(
            "SELECT anime_id, title, title_key, library_type, needs_review FROM legacy_anime"
        ):
            kind = "movie" if library_type == "movies" else "series"
            display, year = _movie_title(str(title), str(library_type))
            key = _legacy_title_key(str(library_type), str(old_key))
            cursor = connection.execute(
                """INSERT INTO titles(library_type,title_key,title,display_title,kind,year,needs_review)
                   VALUES(?,?,?,?,?,?,?)""",
                (library_type, key, title, display, kind, year, int(needs_review or 0)),
            )
            old_titles[int(old_id)] = (str(library_type), key, str(title), year, int(cursor.lastrowid))

        old_episode_to_new: dict[int, tuple[str, int]] = {}
        old_episode_rows = connection.execute(
            """SELECT episode_id, anime_id, season_number, episode_number,
                      episode_end_number, is_movie, needs_review, review_reason
               FROM legacy_episodes ORDER BY episode_id"""
        ).fetchall() if _table_exists(connection, "legacy_episodes") else []
        for row in old_episode_rows:
            (old_episode, old_title, season, episode, episode_end, is_movie,
             needs_review, review_reason) = row
            if int(old_title) not in old_titles:
                continue
            library_type, key, old_title_name, year, title_id = old_titles[int(old_title)]
            if bool(is_movie):
                movie_key, movie_title, movie_year = _legacy_movie_identity(old_title_name, library_type, key)
                existing = connection.execute(
                    "SELECT movie_id FROM movies WHERE title_id=? AND movie_key=?", (title_id, movie_key)
                ).fetchone()
                if existing:
                    movie_id = int(existing[0])
                else:
                    movie_id = int(connection.execute(
                        """INSERT INTO movies(title_id,movie_key,title,year,needs_review)
                           VALUES(?,?,?,?,?)""",
                        (title_id, movie_key, movie_title, movie_year, int(needs_review or 0)),
                    ).lastrowid)
                old_episode_to_new[int(old_episode)] = ("movie", movie_id)
                continue

            season_id = None
            if season is not None:
                connection.execute(
                    "INSERT OR IGNORE INTO seasons(title_id,season_number) VALUES(?,?)",
                    (title_id, int(season)),
                )
                season_id = connection.execute(
                    "SELECT season_id FROM seasons WHERE title_id=? AND season_number=?",
                    (title_id, int(season)),
                ).fetchone()[0]
            episode_id = int(connection.execute(
                """INSERT INTO episodes(title_id,season_id,season_number,episode_number,
                   episode_end_number,needs_review,review_reason) VALUES(?,?,?,?,?,?,?)""",
                (title_id, season_id, season, episode, episode_end, int(needs_review or 0), review_reason),
            ).lastrowid)
            old_episode_to_new[int(old_episode)] = ("episode", episode_id)

        if _table_exists(connection, "legacy_media_files"):
            old_media_rows = connection.execute(
                """SELECT media_file_id,location_id,relative_path,episode_id,file_size,modified_ns,
                          device_id,inode,video_codec,audio_codec,width,height,duration_seconds,
                          probe_status,probe_error,discovered_at FROM legacy_media_files"""
            ).fetchall()
            for row in old_media_rows:
                (media_id, location_id, relative_path, old_episode, *rest) = row
                mapped = old_episode_to_new.get(int(old_episode))
                if mapped is None:
                    continue
                item_kind, item_id = mapped
                episode_id = item_id if item_kind == "episode" else None
                movie_id = item_id if item_kind == "movie" else None
                connection.execute(
                    """INSERT INTO media_files(media_file_id,location_id,relative_path,episode_id,movie_id,
                       file_size,modified_ns,device_id,inode,video_codec,audio_codec,width,height,
                       duration_seconds,probe_status,probe_error,discovered_at)
                       VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                    (media_id, location_id, relative_path, episode_id, movie_id, *rest),
                )

        for table in ("legacy_media_files", "legacy_launches", "legacy_episodes",
                      "legacy_anime", "legacy_launch_history"):
            if _table_exists(connection, table):
                connection.execute(f"DROP TABLE {table}")
        # Old index names survived their table renames until the source tables
        # were dropped. Recreate the indexes now that those names are free.
        _execute_script_in_transaction(connection, INDEX_BASE_SCHEMA_SQL)
        connection.execute("PRAGMA user_version = 1")
        connection.commit()
    except Exception:
        connection.rollback()
        raise
    finally:
        connection.execute("PRAGMA foreign_keys = ON")


def migrate_index(connection: sqlite3.Connection) -> bool:
    """Apply ordered index migrations; return whether the index was upgraded."""
    version = schema_version(connection)
    if version > INDEX_SCHEMA_VERSION:
        raise RuntimeError(f"index.db schema version {version} is newer than this Seru build")
    if version == INDEX_SCHEMA_VERSION:
        return False
    original_version = version
    if version == 0:
        migrate_legacy_index(connection)
        version = schema_version(connection)
    if version == 1:
        connection.execute("BEGIN IMMEDIATE")
        try:
            _execute_script_in_transaction(connection, INDEX_REVIEW_SCHEMA_SQL)
            connection.execute(
                """INSERT OR IGNORE INTO scan_issues
                   (media_file_id,library_type,issue_kind,candidate_title,season_number,
                    episode_number,episode_end_number,reason)
                   SELECT m.media_file_id,t.library_type,
                          CASE WHEN mv.movie_id IS NOT NULL THEN 'movie' ELSE 'episode' END,
                          t.display_title,e.season_number,e.episode_number,e.episode_end_number,
                          COALESCE(e.review_reason,'Needs manual review')
                   FROM media_files m
                   LEFT JOIN episodes e ON e.episode_id=m.episode_id
                   LEFT JOIN movies mv ON mv.movie_id=m.movie_id
                   JOIN titles t ON t.title_id=COALESCE(e.title_id,mv.title_id)
                   WHERE COALESCE(e.needs_review,mv.needs_review,0)=1"""
            )
            connection.execute("PRAGMA user_version = 2")
            connection.commit()
        except Exception:
            connection.rollback()
            raise
    return schema_version(connection) != original_version

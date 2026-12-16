"""Explicit, durable corrections for individual files that need review.

The index is disposable. Corrections live in user.db and apply only to the
file identity the user reviewed, never to another file with a similar name.
"""
from __future__ import annotations

import os
from pathlib import Path
import sqlite3

from ..library.parser import ABSOLUTE_NUMBERING_SHOWS, ParsedMedia
from .schema import USER_FILE_CORRECTIONS_SCHEMA_SQL


_TABLE = USER_FILE_CORRECTIONS_SCHEMA_SQL


def _identity(st: os.stat_result) -> tuple[int, int, int, int]:
    return int(st.st_dev), int(st.st_ino), int(st.st_size), int(st.st_mtime_ns)


def correction_for_file(connection: sqlite3.Connection, location_id: str, root: Path,
                        relative_path: str, st: os.stat_result,
                        library_type: str | None = None) -> ParsedMedia | None:
    if connection.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='file_corrections'").fetchone() is None:
        return None
    identity = _identity(st)
    row = connection.execute(
        """SELECT * FROM file_corrections WHERE location_id=? AND root_path=? AND relative_path=?
           AND device_id=? AND inode=? AND file_size=? AND modified_ns=?""",
        (location_id, str(root.resolve()), relative_path, *identity),
    ).fetchone()
    if row is None and st.st_nlink == 1:
        candidates = connection.execute(
            """SELECT * FROM file_corrections WHERE device_id=? AND inode=? AND file_size=? AND modified_ns=?""",
            identity,
        ).fetchall()
        # A unique inode, with its old path gone, is a relocation. Never infer
        # a correction for a copy, hardlink, or competing identity.
        if len(candidates) == 1:
            old_root = Path(candidates[0]["root_path"])
            if old_root.is_dir() and not (old_root / candidates[0]["relative_path"]).exists():
                row = candidates[0]
    if row is None:
        return None
    return ParsedMedia(str(row["title"]), row["season_number"], row["episode_number"],
                       row["episode_end_number"], row["item_kind"] == "movie", False, None,
                       library_type == "anime" and row["title"] in ABSOLUTE_NUMBERING_SHOWS)


def saved_file_corrections(repository) -> list[dict[str, object]]:
    """Find saved decisions that still identify exactly one indexed file."""
    connection = repository.user_connection
    if connection.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='file_corrections'").fetchone() is None:
        return []
    result = []
    added = set()
    for correction in connection.execute("SELECT * FROM file_corrections ORDER BY title COLLATE NOCASE"):
        matches = repository.connection.execute(
            """SELECT m.media_file_id,m.location_id,m.relative_path,l.root_path,l.library_type
               FROM media_files m JOIN library_locations l ON l.location_id=m.location_id
               WHERE m.device_id=? AND m.inode=? AND m.file_size=? AND m.modified_ns=?""",
            tuple(correction[key] for key in ("device_id", "inode", "file_size", "modified_ns")),
        ).fetchall()
        for match in matches:
            if match["media_file_id"] in added:
                continue
            root = Path(match["root_path"])
            path = root / match["relative_path"]
            try:
                st = path.stat()
                resolved = correction_for_file(connection, match["location_id"], root, match["relative_path"], st)
            except OSError:
                continue
            if resolved is None:
                continue
            added.add(match["media_file_id"])
            result.append({**dict(match), "candidate_title": resolved.title,
                           "issue_kind": "movie" if resolved.is_movie else "episode",
                           "season_number": resolved.season_number,
                           "episode_number": resolved.episode_number,
                           "episode_end_number": resolved.episode_end_number,
                           "reason": "Saved correction", "expected_identity": _identity(st)})
    return result


def save_file_correction(repository, media_file_id: int, *, title: str, item_kind: str,
                         season_number: int | None = None, episode_number: int | None = None,
                         episode_end_number: int | None = None,
                         expected_file: tuple[str, str, tuple[int, int, int, int]] | None = None) -> tuple[Path, str, str]:
    """Save an explicit review decision, rejecting a stale or changed file.

    Returns the root, location id and library type for a targeted refresh.
    The caller should report a failed refresh separately: the decision is durable.
    """
    title = title.strip()
    if not title or title == "Unknown / Needs Review" or "\x00" in title:
        raise ValueError("Enter the title of this file.")
    if item_kind not in {"movie", "episode"}:
        raise ValueError("Choose a movie or episode.")
    if item_kind == "episode":
        if episode_number is None or not 0 <= episode_number <= 9999:
            raise ValueError("Enter an episode number from 0 to 9999.")
        if season_number is not None and not 0 <= season_number <= 999:
            raise ValueError("Enter a season number from 0 to 999.")
        if episode_end_number is not None and not episode_number < episode_end_number <= 9999:
            raise ValueError("The last episode must be greater than the first.")
    else:
        season_number = episode_number = episode_end_number = None
    row = repository.connection.execute(
        """SELECT m.location_id,m.relative_path,m.device_id,m.inode,m.file_size,m.modified_ns,
                  l.root_path,l.library_type,
                  EXISTS(SELECT 1 FROM scan_issues i WHERE i.media_file_id=m.media_file_id) AS needs_review
           FROM media_files m
           JOIN library_locations l ON l.location_id=m.location_id WHERE m.media_file_id=?""",
        (media_file_id,),
    ).fetchone()
    if row is None:
        raise ValueError("This file no longer needs review. Refresh the review page.")
    if row["library_type"] == "movies" and item_kind != "movie":
        raise ValueError("Files in the Movies library must be classified as movies.")
    root = Path(row["root_path"]).resolve()
    path = root / row["relative_path"]
    if not path.resolve().is_relative_to(root):
        raise ValueError("The file is outside its library root.")
    try:
        st = path.stat()
    except OSError as error:
        raise ValueError(f"The file is no longer available: {error}") from error
    if _identity(st) != tuple(row[key] for key in ("device_id", "inode", "file_size", "modified_ns")):
        raise ValueError("The file changed since the scan. Scan again before correcting it.")
    if expected_file is not None and (str(root), str(row["relative_path"]), _identity(st)) != expected_file:
        raise ValueError("The file changed since this review was opened. Refresh the review page.")
    connection = repository.user_connection
    if not row["needs_review"] and correction_for_file(connection, row["location_id"], root,
                                                        row["relative_path"], st) is None:
        raise ValueError("This file no longer needs review. Refresh the review page.")
    if st.st_nlink == 1:
        existing = connection.execute(
            "SELECT * FROM file_corrections WHERE device_id=? AND inode=? AND file_size=? AND modified_ns=?",
            _identity(st),
        ).fetchall()
        if len(existing) == 1:
            previous = existing[0]
            old_root = Path(previous["root_path"])
            if (previous["location_id"], previous["relative_path"]) != (row["location_id"], row["relative_path"]) and old_root.is_dir() and not (old_root / previous["relative_path"]).exists():
                connection.execute("DELETE FROM file_corrections WHERE location_id=? AND relative_path=?",
                                   (previous["location_id"], previous["relative_path"]))
    connection.execute(
        """INSERT INTO file_corrections(location_id,root_path,relative_path,device_id,inode,file_size,
           modified_ns,title,item_kind,season_number,episode_number,episode_end_number)
           VALUES(?,?,?,?,?,?,?,?,?,?,?,?) ON CONFLICT(location_id,relative_path) DO UPDATE SET
           root_path=excluded.root_path,device_id=excluded.device_id,inode=excluded.inode,
           file_size=excluded.file_size,modified_ns=excluded.modified_ns,title=excluded.title,
           item_kind=excluded.item_kind,season_number=excluded.season_number,
           episode_number=excluded.episode_number,episode_end_number=excluded.episode_end_number,
           updated_at=CURRENT_TIMESTAMP""",
        (row["location_id"], str(root), row["relative_path"], *_identity(st), title,
         item_kind, season_number, episode_number, episode_end_number),
    )
    connection.commit()
    return root, str(row["location_id"]), str(row["library_type"])

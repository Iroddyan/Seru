"""Conservative, explicit association transfer for a reviewed whole-title move.

This does not move files or make classifications. The caller must persist the
captured proof before moving, rescan, and only then request the transfer.
"""
from __future__ import annotations

from pathlib import Path


_KEYED_TABLES = ("favorites", "playback_positions", "metadata_overrides", "year_corrections",
                 "episode_coverage_policies", "metadata_matches", "metadata_pending", "metadata_backdrops",
                 "media_credits", "credit_fetch_state")
_ITEM_FIELDS = ("item_kind", "season_number", "episode_number", "episode_end_number")


def _identity(value):
    if not isinstance(value, (tuple, list)) or len(value) != 2 or not all(
            isinstance(part, str) and part for part in value):
        raise ValueError("A library and title key are required.")
    return tuple(value)


def _item_key(file):
    return tuple(file[name] or 0 if name != "item_kind" else file[name] for name in _ITEM_FIELDS)


class TitleTransferRepositoryMixin:
    def _transfer_files(self, identity):
        result = []
        for file in self._progress_index_files(identity):
            path = Path(file["root_path"]) / file["relative_path"]
            try:
                stat = path.stat()
            except OSError:
                raise ValueError("Every indexed file must be available before transferring a title.") from None
            token = (stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns)
            indexed = tuple(file[name] for name in ("device_id", "inode", "file_size", "modified_ns"))
            if not path.is_file() or path.is_symlink() or stat.st_nlink != 1 or token != indexed:
                raise ValueError("A title file changed or has an ambiguous identity. Rescan and review it.")
            result.append({**{name: file[name] for name in
                              ("root_path", "location_id", "relative_path", "discovered_at",
                               *_ITEM_FIELDS, "movie_key", "movie_title")},
                           "token": list(token)})
        tokens = [tuple(file["token"]) for file in result]
        if not result or len(set(tokens)) != len(tokens):
            raise ValueError("The title must have uniquely identifiable available files.")
        for file in self._progress_index_files():
            token = tuple(file[name] for name in ("device_id", "inode", "file_size", "modified_ns"))
            if (token in tokens and (file["library_type"], file["title_key"]) != identity
                    and self._watching_token(file) == token):
                raise ValueError("The same file is indexed under another title; review it first.")
        return result

    def capture_title_transfer(self, identity):
        """Capture JSON-serializable proof before moving every file of a title.

        All indexed files must be available, unchanged regular files with no
        hard links. Retain this proof in the operation manifest for recovery.
        """
        identity = _identity(identity)
        return {"version": 1, "source": list(identity), "files": self._transfer_files(identity)}

    def transfer_title_associations(self, proof, destination):
        """Atomically re-key user data after a verified whole-title rename/rescan.

        File identity must survive the move; cross-device copies, splits,
        hardlinks, changed files and user-data conflicts require review. Calling
        capture again at the destination permits a verified reverse transfer.
        """
        destination = _identity(destination)
        if not isinstance(proof, dict) or proof.get("version") != 1:
            raise ValueError("Invalid title-transfer proof.")
        source = _identity(proof.get("source"))
        if source == destination:
            raise ValueError("The source and destination titles must differ.")
        original = proof.get("files")
        if not isinstance(original, list) or not original:
            raise ValueError("Invalid title-transfer file proof.")
        try:
            old_by_token = {tuple(file["token"]): file for file in original}
            if (len(old_by_token) != len(original) or any(len(token) != 4 or
                    any(not isinstance(value, int) or isinstance(value, bool) for value in token)
                    for token in old_by_token)):
                raise ValueError
            for file in original:
                for name in ("root_path", "location_id", "relative_path", "discovered_at",
                             *_ITEM_FIELDS, "movie_key", "movie_title"):
                    file[name]
        except (KeyError, TypeError, ValueError):
            raise ValueError("Invalid title-transfer file proof.") from None
        # Stale index rows are expected after a move; any still-live source
        # file means this is a split title or the source was replaced.
        for file in self._progress_index_files(source):
            if (Path(file["root_path"]) / file["relative_path"]).exists():
                raise ValueError("Source files remain available; move the whole title first.")
        current = self._transfer_files(destination)
        new_by_token = {tuple(file["token"]): file for file in current}
        if set(old_by_token) != set(new_by_token):
            raise ValueError("Destination files do not match the complete original title.")

        # Legacy per-item positions have no file token. Only move them when
        # the old item key uniquely maps to one new key, without merging keys.
        item_map = {}
        history_map = {}
        for token, old in old_by_token.items():
            old_key, new_key = _item_key(old), _item_key(new_by_token[token])
            if old_key in item_map and item_map[old_key] != new_key:
                raise ValueError("Ambiguous item classification requires manual review.")
            item_map[old_key] = new_key
            old_path = (old["location_id"], old["relative_path"])
            if old_path in history_map:
                raise ValueError("Ambiguous original file paths require manual review.")
            history_map[old_path] = new_by_token[token]
        if len(set(item_map.values())) != len(item_map):
            raise ValueError("The new classification would merge separate items.")

        connection = self.user_connection
        with connection:
            connection.execute("BEGIN IMMEDIATE")
            for table in (*_KEYED_TABLES, "launch_history"):
                if connection.execute(f"SELECT 1 FROM {table} WHERE library_type=? AND title_key=? LIMIT 1", destination).fetchone():
                    raise ValueError(f"The destination already has {table.replace('_', ' ')}; review the conflict.")
            owners = {}
            for table, key in (("watching_aliases", "watching_id"),
                               ("title_progress_aliases", "progress_id")):
                old_owner = connection.execute(f"SELECT {key} FROM {table} WHERE library_type=? AND title_key=?", source).fetchone()
                new_owner = connection.execute(f"SELECT {key} FROM {table} WHERE library_type=? AND title_key=?", destination).fetchone()
                if new_owner and (not old_owner or old_owner[0] != new_owner[0]):
                    raise ValueError("The destination already has separate Watching or progress data.")
                owners[table] = old_owner[0] if old_owner else None
                if old_owner:
                    main = "watching" if table == "watching_aliases" else "title_progress"
                    current_owner = connection.execute(
                        f"SELECT library_type,title_key FROM {main} WHERE {key}=?", (old_owner[0],)).fetchone()
                    if current_owner is None or tuple(current_owner) not in (source, destination):
                        raise ValueError("The original title is an alias for another active association; review it first.")

            positions = connection.execute("SELECT * FROM playback_positions WHERE library_type=? AND title_key=?", source).fetchall()
            for row in positions:
                if tuple(row[name] for name in _ITEM_FIELDS) not in item_map:
                    raise ValueError("A saved playback item is not in this transfer; review it first.")

            # File corrections are keyed to a concrete location and path. Move
            # them only when their saved fingerprint still matches the proof.
            corrections = []
            for token, old in old_by_token.items():
                row = connection.execute(
                    "SELECT * FROM file_corrections WHERE location_id=? AND relative_path=?",
                    (old["location_id"], old["relative_path"]),
                ).fetchone()
                if row is None:
                    continue
                if tuple(row[name] for name in ("device_id", "inode", "file_size", "modified_ns")) != token:
                    raise ValueError("A saved file correction no longer matches its original file.")
                new = new_by_token[token]
                if connection.execute(
                        "SELECT 1 FROM file_corrections WHERE location_id=? AND relative_path=?",
                        (new["location_id"], new["relative_path"]),
                ).fetchone():
                    raise ValueError("The destination already has a file correction; review the conflict.")
                corrections.append((dict(row), new))
            for old, new in corrections:
                connection.execute(
                    """INSERT INTO file_corrections(location_id,root_path,relative_path,device_id,inode,
                       file_size,modified_ns,title,item_kind,season_number,episode_number,
                       episode_end_number,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                    (new["location_id"], new["root_path"], new["relative_path"],
                     old["device_id"], old["inode"], old["file_size"], old["modified_ns"],
                     old["title"], old["item_kind"], old["season_number"], old["episode_number"],
                     old["episode_end_number"], old["updated_at"]),
                )
                connection.execute(
                    "DELETE FROM file_corrections WHERE location_id=? AND relative_path=?",
                    (old["location_id"], old["relative_path"]),
                )
            # The destination scan has already created provisional discovery rows.
            # Carry the original batch across the verified move so it cannot become
            # a new title or turn existing episodes into arrivals. Retain source
            # history for later re-imports, just like the removed-files ledger.
            connection.execute("""
                INSERT INTO discovery_titles
                SELECT ?,?,first_seen,batch FROM discovery_titles WHERE library_type=? AND title_key=?
                ON CONFLICT(library_type,title_key) DO UPDATE SET
                    first_seen=MIN(first_seen,excluded.first_seen), batch=excluded.batch""",
                (*destination, *source))
            connection.execute("""
                INSERT INTO discovery_episodes
                SELECT ?,?,season,episode,first_seen,batch FROM discovery_episodes
                WHERE library_type=? AND title_key=?
                ON CONFLICT(library_type,title_key,season,episode) DO UPDATE SET
                    first_seen=MIN(first_seen,excluded.first_seen), batch=excluded.batch""",
                (*destination, *source))
            for table in _KEYED_TABLES:
                if table != "playback_positions":
                    connection.execute(f"UPDATE {table} SET library_type=?,title_key=? WHERE library_type=? AND title_key=?", (*destination, *source))
            for row in positions:
                old = tuple(row[name] for name in _ITEM_FIELDS)
                new = item_map[old]
                connection.execute("""UPDATE playback_positions SET library_type=?,title_key=?,item_kind=?,
                    season_number=?,episode_number=?,episode_end_number=? WHERE library_type=? AND title_key=?
                    AND item_kind=? AND season_number=? AND episode_number=? AND episode_end_number=?""",
                    (*destination, *new, *source, *old))
            history = connection.execute("SELECT event_id,location_id,relative_path FROM launch_history WHERE library_type=? AND title_key=?", source).fetchall()
            for row in history:
                new = history_map.get((row["location_id"], row["relative_path"]))
                if new is not None:
                    connection.execute("""UPDATE launch_history SET location_id=?,relative_path=?,item_kind=?,
                        season_number=?,episode_number=?,episode_end_number=? WHERE event_id=?""",
                        (new["location_id"], new["relative_path"], *_item_key(new), row["event_id"]))
            connection.execute("UPDATE launch_history SET library_type=?,title_key=? WHERE library_type=? AND title_key=?", (*destination, *source))
            for table, key, main in (("watching_aliases", "watching_id", "watching"),
                                     ("title_progress_aliases", "progress_id", "title_progress")):
                owner = owners[table]
                if owner:
                    connection.execute(f"INSERT OR IGNORE INTO {table}(library_type,title_key,{key}) VALUES(?,?,?)", (*destination, owner))
                    connection.execute(f"UPDATE {main} SET library_type=?,title_key=? WHERE {key}=?", (*destination, owner))
                    if main == "title_progress":
                        row = connection.execute("SELECT * FROM title_progress WHERE progress_id=?", (owner,)).fetchone()
                        token = tuple(row[name] for name in ("item_device_id", "item_inode", "item_file_size", "item_modified_ns"))
                        if token not in new_by_token:
                            raise ValueError("The selected progress item is not in this transfer.")
                        item = new_by_token[token]
                        connection.execute("""UPDATE title_progress SET item_kind=?,season_number=?,episode_number=?,
                            episode_end_number=?,movie_key=?,movie_title=? WHERE progress_id=?""",
                            (*(item[name] for name in (*_ITEM_FIELDS, "movie_key", "movie_title")), owner))

    def preserve_title_added_dates(self, proof, destination):
        """Restore original first-indexed dates by verified file identity."""
        destination = _identity(destination)
        if not isinstance(proof, dict) or proof.get("version") != 1:
            raise ValueError("Invalid title-transfer proof.")
        original = proof.get("files")
        if not isinstance(original, list) or not original:
            raise ValueError("Invalid title-transfer file proof.")
        by_token = {}
        for file in original:
            try:
                token = tuple(file["token"])
                discovered_at = file["discovered_at"]
            except (KeyError, TypeError):
                raise ValueError("The transfer proof does not include original added dates.") from None
            if (len(token) != 4 or any(not isinstance(value, int) or isinstance(value, bool)
                                       for value in token)
                    or not isinstance(discovered_at, str) or not discovered_at):
                raise ValueError("The transfer proof contains an invalid added date or file identity.")
            if token in by_token:
                raise ValueError("Duplicate file identity in transfer proof.")
            by_token[token] = discovered_at
        current = self._transfer_files(destination)
        new_by_token = {tuple(file["token"]): file for file in current}
        if set(by_token) != set(new_by_token):
            raise ValueError("Destination files do not match the complete original title.")
        with self.connection:
            self.connection.execute("BEGIN IMMEDIATE")
            for token, discovered_at in by_token.items():
                file = new_by_token[token]
                changed = self.connection.execute(
                    """UPDATE media_files SET discovered_at=? WHERE location_id=? AND relative_path=?
                       AND device_id=? AND inode=? AND file_size=? AND modified_ns=?""",
                    (discovered_at, file["location_id"], file["relative_path"], *token),
                ).rowcount
                if changed != 1:
                    raise ValueError("A destination file changed while restoring its added date.")

    def reconcile_title_file_paths(self, proof, identity):
        """Update path-bound title history after files change folders in-place."""
        identity = _identity(identity)
        if not isinstance(proof, dict) or proof.get("version") != 1:
            raise ValueError("Invalid title-transfer proof.")
        if _identity(proof.get("source")) != identity:
            raise ValueError("The path-reconciliation proof belongs to another title.")
        original = proof.get("files")
        if not isinstance(original, list) or not original:
            raise ValueError("Invalid title-transfer file proof.")
        old_by_token = {tuple(file["token"]): file for file in original}
        current = self._transfer_files(identity)
        new_by_token = {tuple(file["token"]): file for file in current}
        if len(old_by_token) != len(original) or set(old_by_token) != set(new_by_token):
            raise ValueError("The title files no longer match the reviewed path changes.")

        connection = self.user_connection
        with connection:
            connection.execute("BEGIN IMMEDIATE")
            for token, old in old_by_token.items():
                new = new_by_token[token]
                old_path = (old["location_id"], old["relative_path"])
                new_path = (new["location_id"], new["relative_path"])
                if old_path != new_path:
                    connection.execute(
                        """UPDATE launch_history SET location_id=?,relative_path=?,item_kind=?,season_number=?,
                           episode_number=?,episode_end_number=? WHERE library_type=? AND title_key=?
                           AND location_id=? AND relative_path=?""",
                        (*new_path, *_item_key(new), *identity, *old_path),
                    )
                correction = connection.execute(
                    "SELECT * FROM file_corrections WHERE location_id=? AND relative_path=?", old_path
                ).fetchone()
                if correction is None:
                    continue
                if tuple(correction[name] for name in ("device_id", "inode", "file_size", "modified_ns")) != token:
                    raise ValueError("A saved file correction no longer matches its file.")
                if old_path != new_path and connection.execute(
                        "SELECT 1 FROM file_corrections WHERE location_id=? AND relative_path=?", new_path
                ).fetchone():
                    raise ValueError("The destination already has a different file correction.")
                connection.execute(
                    """UPDATE file_corrections SET location_id=?,root_path=?,relative_path=?
                       WHERE location_id=? AND relative_path=?""",
                    (new["location_id"], new["root_path"], new["relative_path"], *old_path),
                )

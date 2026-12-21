"""Explicit, durable current-item and verified playback progress."""
from __future__ import annotations

import uuid

from .coverage import coverage_policy
from ..presentation.watch_state import next_action
from ..presentation.taste import _payload


class ProgressRepositoryMixin:
    def _progress_index_files(self, identity: tuple[str, str] | None = None) -> list[dict]:
        where = 'WHERE t.library_type=? AND t.title_key=?' if identity else ''
        return [dict(row) for row in self.connection.execute(
            f"""SELECT t.library_type,t.title_key,t.title_id,l.root_path,m.location_id,
                      m.relative_path,m.media_file_id,COALESCE(m.episode_id,m.movie_id) AS episode_id,
                      e.season_number,e.episode_number,
                      e.episode_end_number,e.needs_review,mv.movie_key,mv.title AS movie_title,
                      m.device_id,m.inode,m.file_size,m.modified_ns,m.discovered_at,
                      t.needs_review AS title_needs_review,
                      CASE WHEN m.movie_id IS NULL THEN 'episode' ELSE 'movie' END AS item_kind
               FROM media_files m JOIN library_locations l ON l.location_id=m.location_id
               LEFT JOIN episodes e ON e.episode_id=m.episode_id
               LEFT JOIN movies mv ON mv.movie_id=m.movie_id
               JOIN titles t ON t.title_id=COALESCE(e.title_id,mv.title_id) {where}""", identity or ())]

    def _progress_resolve(self, identity: tuple[str, str], files: list[dict]) -> str | None:
        """Resolve aliases or reconnect a uniquely matching moved title conservatively."""
        owner = self.user_connection.execute(
            "SELECT progress_id FROM title_progress_aliases WHERE library_type=? AND title_key=?",
            identity).fetchone()
        if owner:
            return owner[0]
        target_tokens = {token for file in files if (token := self._watching_token(file)) is not None}
        if not target_tokens:
            return None
        matches: dict[str, tuple[tuple[str, str], set[tuple]]] = {}
        for row in self.user_connection.execute(
                """SELECT f.*,p.library_type,p.title_key FROM title_progress_files f
                   JOIN title_progress p ON p.progress_id=f.progress_id"""):
            token = (row['device_id'], row['inode'], row['file_size'], row['modified_ns'])
            if token not in target_tokens:
                continue
            original = (row['library_type'], row['title_key'])
            matches.setdefault(row['progress_id'], (original, set()))[1].add(token)
        matches = {progress_id: value for progress_id, value in matches.items()
                   if not any(self._watching_token(file) is not None
                              for file in self._progress_index_files(value[0]))}
        if len(matches) != 1:
            return None
        progress_id, (_, matching_tokens) = next(iter(matches.items()))
        candidates = set()
        # The index prefilters plausible matches before touching any other files.
        for file in self._progress_index_files():
            indexed_token = tuple(file[name] for name in ('device_id', 'inode', 'file_size', 'modified_ns'))
            if indexed_token in matching_tokens and self._watching_token(file) == indexed_token:
                candidates.add((file['library_type'], file['title_key']))
        if candidates != {identity}:
            return None
        with self.user_connection:
            self.user_connection.execute(
                "INSERT OR IGNORE INTO title_progress_aliases(library_type,title_key,progress_id) VALUES(?,?,?)",
                (*identity, progress_id))
            owner = self.user_connection.execute(
                "SELECT progress_id FROM title_progress_aliases WHERE library_type=? AND title_key=?",
                identity).fetchone()
            if owner[0] != progress_id:
                return None
            self.user_connection.execute(
                "UPDATE title_progress SET library_type=?,title_key=? WHERE progress_id=?",
                (*identity, progress_id))
        return progress_id

    def set_title_progress(self, title_id: int, media_file_id: int, *,
                           position_ms: int | None = None, duration_ms: int | None = None,
                           completed: bool = False,
                           expected_identity: tuple[str, str] | None = None,
                           expected_file: tuple[str, str] | None = None,
                           expected_token: tuple[int, int, int, int] | None = None,
                           expected_progress: dict | None = None) -> None:
        """Record a chosen item, and optionally an observed playback position.

        Selection alone supplies neither a position nor an assertion of completion.
        expected_identity and expected_file guard against reused rebuildable index IDs.
        """
        if position_ms is not None and (isinstance(position_ms, bool) or not isinstance(position_ms, int) or position_ms < 0):
            raise ValueError('position_ms must be a non-negative integer or None')
        if duration_ms is not None and (isinstance(duration_ms, bool) or not isinstance(duration_ms, int) or duration_ms <= 0):
            raise ValueError('duration_ms must be a positive integer or None')
        if position_ms is not None and duration_ms is not None and position_ms > duration_ms:
            raise ValueError('position_ms cannot exceed duration_ms')
        if not isinstance(completed, bool):
            raise ValueError('completed must be a boolean')
        row = self.connection.execute('SELECT library_type,title_key FROM titles WHERE title_id=?',
                                      (title_id,)).fetchone()
        if row is None:
            raise ValueError('This title is no longer indexed. Refresh the library and try again.')
        identity = (row['library_type'], row['title_key'])
        if expected_identity is not None and expected_identity != identity:
            raise ValueError('The library changed. Refresh the titles and try again.')
        files = self._progress_index_files(identity)
        file = next((file for file in files if file['media_file_id'] == media_file_id), None)
        if file is None:
            raise ValueError('This item is no longer indexed. Refresh the library and try again.')
        if expected_file is not None and expected_file != (file['location_id'], file['relative_path']):
            raise ValueError('The library changed. Refresh the titles and try again.')
        item_token = self._watching_token(file)
        if item_token is None:
            raise ValueError('This item is unavailable. Reconnect the library and try again.')
        if expected_token is not None and item_token != expected_token:
            raise ValueError('This file has changed. Refresh the library and try again.')
        resolved_id = self._progress_resolve(identity, files)
        if resolved_id is None:
            tokens = {token for item in files if (token := self._watching_token(item)) is not None}
        else:
            # Frequent playback updates should touch only the item being played.
            tokens = {item_token}
        with self.user_connection:
            # Serialize first writes and recheck after acquiring the write lock.
            # Two player sessions can both have observed no prior progress.
            self.user_connection.execute('BEGIN IMMEDIATE')
            owner = self.user_connection.execute(
                'SELECT progress_id FROM title_progress_aliases WHERE library_type=? AND title_key=?',
                identity).fetchone()
            progress_id = owner[0] if owner else uuid.uuid4().hex
            if expected_progress is not None:
                # A delayed menu confirmation must never overwrite a newer player save.
                previous = self.user_connection.execute(
                    "SELECT * FROM title_progress WHERE progress_id=?", (progress_id,)).fetchone()
                if previous is None or any(previous[k] != expected_progress.get(k) for k in previous.keys()):
                    raise ValueError("Playback progress changed. Check Continue and try again.")
            self.user_connection.execute(
                """INSERT INTO title_progress(progress_id,library_type,title_key,item_kind,season_number,
                   episode_number,episode_end_number,movie_key,movie_title,position_ms,duration_ms,
                   completed,item_device_id,item_inode,item_file_size,item_modified_ns)
                   VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?) ON CONFLICT(progress_id) DO UPDATE SET
                   library_type=excluded.library_type,title_key=excluded.title_key,item_kind=excluded.item_kind,
                   season_number=excluded.season_number,episode_number=excluded.episode_number,
                   episode_end_number=excluded.episode_end_number,movie_key=excluded.movie_key,
                   movie_title=excluded.movie_title,position_ms=excluded.position_ms,duration_ms=excluded.duration_ms,
                   completed=excluded.completed,item_device_id=excluded.item_device_id,item_inode=excluded.item_inode,
                   item_file_size=excluded.item_file_size,item_modified_ns=excluded.item_modified_ns,
                   updated_at=CURRENT_TIMESTAMP""",
                (progress_id, *identity, file['item_kind'], file['season_number'], file['episode_number'],
                 file['episode_end_number'], file['movie_key'], file['movie_title'], position_ms,
                 duration_ms, int(completed), *item_token))
            self.user_connection.execute(
                "INSERT OR IGNORE INTO title_progress_aliases(library_type,title_key,progress_id) VALUES(?,?,?)",
                (*identity, progress_id))
            owner = self.user_connection.execute(
                "SELECT progress_id FROM title_progress_aliases WHERE library_type=? AND title_key=?", identity).fetchone()
            if owner[0] != progress_id:
                raise ValueError('This title already has progress. Refresh the library and try again.')
            self.user_connection.executemany(
                "INSERT OR IGNORE INTO title_progress_files(progress_id,device_id,inode,file_size,modified_ns) VALUES(?,?,?,?,?)",
                [(progress_id, *token) for token in tokens])

    def title_progress(self, library_type: str, title_key: str) -> dict | None:
        files = self._progress_index_files((library_type, title_key))
        progress_id = self._progress_resolve((library_type, title_key), files)
        if progress_id is None:
            return None
        row = self.user_connection.execute('SELECT * FROM title_progress WHERE progress_id=?', (progress_id,)).fetchone()
        if row is None:
            return None
        result = dict(row)
        token = tuple(row[name] for name in ('item_device_id', 'item_inode', 'item_file_size', 'item_modified_ns'))
        current_identity = (row['library_type'], row['title_key'])
        if current_identity != (library_type, title_key):
            files = self._progress_index_files(current_identity)
        def item_matches(file: dict) -> bool:
            if file['item_kind'] != row['item_kind']:
                return False
            if file['item_kind'] == 'movie':
                return file['movie_key'] == row['movie_key']
            return all(file[name] == row[name] for name in
                       ('season_number', 'episode_number', 'episode_end_number'))
        matches = [file for file in files if item_matches(file) and self._watching_token(file) == token]
        # Do not guess when the selected file occurs more than once.
        result['available'] = len(matches) == 1
        result['media_file_id'] = matches[0]['media_file_id'] if result['available'] else None
        result['completed'] = bool(result['completed'])
        return result

    def _indexed_file_available(self, file: dict) -> bool:
        token = self._watching_token(file)
        return token is not None and token == tuple(
            file[name] for name in ('device_id', 'inode', 'file_size', 'modified_ns'))

    def watch_state_data(self, library_type: str, title_key: str, *,
                         verify_files: bool = True) -> tuple[list[dict], dict | None]:
        """Return watch-state inputs; verify each path when called from a worker thread."""
        files = self._progress_index_files((library_type, title_key))
        policy = coverage_policy(self, library_type, title_key)
        for file in files:
            if policy.mode != "default":
                file["coverage_policy"] = policy
            file['is_movie'] = file['item_kind'] == 'movie'
            if verify_files:
                file['available'] = self._indexed_file_available(file)
            else:
                # Detail pages already verify the selected item at launch. Avoid walking
                # every episode on GTK's main thread just to draw the title header.
                file['available'] = True
        return files, self.title_progress(library_type, title_key)

    def clear_title_progress(self, library_type: str, title_key: str) -> None:
        files = self._progress_index_files((library_type, title_key))
        progress_id = self._progress_resolve((library_type, title_key), files)
        if progress_id is not None:
            with self.user_connection:
                self.user_connection.execute('DELETE FROM title_progress WHERE progress_id=?', (progress_id,))

    def finish_continue_item(self, card: dict) -> None:
        """Finish the displayed file without creating a launch or moving any files."""
        identity = (card["library_type"], card["title_key"])
        shown = card["next_action"]
        saved = card.get("progress")
        if not saved or not shown.primary or shown.kind not in {"continue", "finished_next"}:
            raise ValueError("This item can no longer be marked finished.")
        target = shown.next_file if shown.kind == "finished_next" else shown.current_file
        files, progress = self.watch_state_data(*identity)
        fresh = next_action(card, files, progress, None)
        if (fresh.kind != shown.kind or not fresh.primary or fresh.primary.file != target
                or fresh.primary.warning != shown.primary.warning):
            raise ValueError("The next item changed. Check Continue and try again.")
        current = shown.kind == "continue"
        self.set_title_progress(
            target["title_id"], target["media_file_id"], completed=True,
            position_ms=saved["position_ms"] if current else None,
            duration_ms=saved["duration_ms"] if current else None,
            expected_identity=identity, expected_progress=saved,
            expected_file=(target["location_id"], target["relative_path"]),
            expected_token=tuple(target[k] for k in ("device_id", "inode", "file_size", "modified_ns")))

    def continue_titles(self, limit: int | None = 7, *, session_state: object | None = None,
                        window_active: bool = True, include_finished: bool = False,
                        include_caught_up: bool = False,
                        hidden: frozenset[tuple[str, str]] = frozenset()) -> list[dict]:
        """Prefer playable items. Home can fill unused slots with caught-up series."""
        result, caught_up = [], []
        if limit is not None and limit <= 0:
            return result
        rows = self.user_connection.execute(
            """SELECT library_type,title_key,updated_at FROM title_progress
               WHERE completed=1 OR position_ms>=30000
                  OR (duration_ms>0 AND position_ms>=duration_ms*0.95)
               ORDER BY updated_at DESC,progress_id""").fetchall()
        session_identity = getattr(session_state, 'title_ref', None)
        candidates = [(row['library_type'], row['title_key'], row['updated_at']) for row in rows]
        if isinstance(session_identity, (tuple, list)) and len(session_identity) == 2:
            identity = (str(session_identity[0]), str(session_identity[1]))
            candidates = [candidate for candidate in candidates if candidate[:2] != identity]
            candidates.insert(0, (*identity, ''))
        for library_type, title_key, _updated_at in candidates:
            if (library_type, title_key) in hidden:
                continue
            title = self.connection.execute(
                "SELECT title_id,display_title FROM titles WHERE library_type=? AND title_key=?",
                (library_type, title_key)).fetchone()
            if title is None:
                continue
            files, progress = self.watch_state_data(library_type, title_key)
            card = self.home_title_card(int(title['title_id']), 'preferred')
            if card is None:
                continue
            action = next_action(card, files, progress, session_state, window_active=window_active)
            active = (isinstance(session_identity, (tuple, list)) and
                      tuple(session_identity) == (library_type, title_key) and
                      action.kind in {'playing', 'paused'})
            caught = action.kind == "finished" and include_caught_up and not include_finished
            if caught:
                if (action.current_file["is_movie"] or (limit is not None and len(caught_up) >= limit)):
                    continue
                payload = _payload(self, library_type, title_key) or {}
                if str(payload.get("status", "")).strip().casefold() in {
                        "ended", "finished", "canceled", "cancelled", "completed"}:
                    continue
            elif not active and action.kind not in {'continue', 'finished_next'} and not (
                    include_finished and action.kind == 'finished'):
                continue
            backdrop = self.metadata_backdrop(library_type, title_key)
            card['backdrop_path'] = backdrop['artwork_path'] if backdrop and backdrop['status'] == 'ok' else None
            card['progress'] = progress
            card['watch_files'] = files
            card['next_action'] = action
            card['watch_state'] = action.watch_state
            card['watch_detail'] = action.watch_detail
            if caught:
                caught_up.append(card)
            else:
                result.append(card)
            if limit is not None and len(result) >= limit:
                break
        return (result + caught_up)[:limit]

    def up_next_titles(self, limit: int = 12, *, session_state: object | None = None,
                       window_active: bool = True, continue_limit: int = 7,
                       continued: set[tuple[str, str]] | None = None) -> list[dict]:
        """Exclude the actual Continue shelf when supplied, or resolve it for standalone callers."""
        if limit <= 0:
            return []
        if continued is None:
            continued = {(card['library_type'], card['title_key']) for card in
                         self.continue_titles(continue_limit, session_state=session_state,
                                              window_active=window_active)}
        result = []
        seen = set(continued)
        for entry in self.watching_entries():
            card = entry['card']
            if not entry['available'] or card is None:
                continue
            identity = (card['library_type'], card['title_key'])
            if identity in seen:
                continue
            files, progress = self.watch_state_data(*identity)
            action = next_action(card, files, progress, session_state, window_active=window_active)
            if action.kind not in {'unplayed', 'finished_next'} or action.primary is None:
                continue
            backdrop = self.metadata_backdrop(*identity)
            card['backdrop_path'] = backdrop['artwork_path'] if backdrop and backdrop['status'] == 'ok' else None
            card['progress'] = progress
            card['watch_files'] = files
            card['next_action'] = action
            card['watch_state'] = action.watch_state
            card['watch_detail'] = action.watch_detail
            seen.add(identity)
            result.append(card)
            if len(result) >= limit:
                break
        return result

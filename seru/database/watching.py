"""Durable, explicitly managed Watching membership, independent of index IDs."""
from __future__ import annotations

import json
from pathlib import Path
import uuid

from ..presentation.cards import TitleCardData
from ..presentation.watch_state import next_action


def _snapshot(card: dict) -> dict:
    data = TitleCardData.from_record(card)
    return {"library_type": data.library_type, "title_key": data.title_key,
            "title": data.title, "kind": data.kind, "year": data.release_year.value,
            "year_source": data.release_year.source, "facts": data.facts,
            "details": data.details, "artwork_path": data.artwork_path,
            "backdrop_path": data.backdrop_path}


class WatchingRepositoryMixin:
    def watching_overview(self, *, session_state: object | None = None,
                          window_active: bool = True) -> list[dict]:
        """Combine all Continue titles with separately saved Up Next entries.

        Playback is never inserted into the durable manual membership table.
        Existing unavailable entries and their identities remain recoverable.
        """
        saved = self.watching_entries()
        saved_by_identity = {
            (entry['snapshot']['library_type'], entry['snapshot']['title_key']): entry
            for entry in saved
        }
        result = []
        seen = set()
        for card in self.continue_titles(None, session_state=session_state,
                                         window_active=window_active, include_finished=True):
            identity = (card['library_type'], card['title_key'])
            entry = saved_by_identity.get(identity)
            if entry is None:
                entry = {'watching_id': None, 'created_at': None, 'reason': ''}
            else:
                entry = dict(entry)
            entry.update(snapshot=_snapshot(card), card=card, available=True, automatic=True,
                         progress=card.get('progress'), watch_files=card.get('watch_files', ()),
                         next_action=card.get('next_action'))
            result.append(entry)
            seen.add(identity)
        for saved_entry in saved:
            snapshot = saved_entry['snapshot']
            identity = (snapshot['library_type'], snapshot['title_key'])
            if identity in seen:
                continue
            entry = dict(saved_entry)
            files, progress = self.watch_state_data(*identity)
            action = next_action(snapshot, files, progress, session_state, window_active=window_active)
            entry.update(automatic=False, progress=progress, watch_files=files, next_action=action)
            if entry['card']:
                card = dict(entry['card'])
                card["series"] = self.viewing_progress(*identity, files, progress)
                backdrop = self.metadata_backdrop(*identity)
                card.update(backdrop_path=backdrop['artwork_path'] if backdrop and backdrop['status'] == 'ok' else None,
                            progress=progress, watch_files=files, next_action=action)
                entry['card'] = card
            result.append(entry)
        return result

    def is_watching(self, library_type: str, title_key: str) -> bool:
        return self.user_connection.execute(
            "SELECT 1 FROM watching_aliases WHERE library_type=? AND title_key=?",
            (library_type, title_key)).fetchone() is not None

    def _watching_files(self, identity: tuple[str, str] | None = None) -> list[dict]:
        where = "WHERE t.library_type=? AND t.title_key=?" if identity else ""
        return [dict(row) for row in self.connection.execute(
            f"""SELECT t.library_type,t.title_key,l.root_path,m.relative_path,m.location_id
                FROM media_files m JOIN library_locations l ON l.location_id=m.location_id
                LEFT JOIN episodes e ON e.episode_id=m.episode_id
                LEFT JOIN movies mv ON mv.movie_id=m.movie_id
                JOIN titles t ON t.title_id=COALESCE(e.title_id,mv.title_id) {where}""",
            identity or ())]

    @staticmethod
    def _watching_token(file: dict) -> tuple[int, int, int, int] | None:
        try:
            path = Path(file["root_path"]) / file["relative_path"]
            if not path.is_file():
                return None
            stat = path.stat()
            return stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns
        except OSError:
            return None

    def _save_watching_snapshot(self, watching_id: str, card: dict, tokens: set[tuple]) -> None:
        snapshot = json.dumps(_snapshot(card), ensure_ascii=False, sort_keys=True)
        self.user_connection.execute(
            """UPDATE watching SET library_type=?,title_key=?,snapshot_json=?
               WHERE watching_id=? AND (library_type<>? OR title_key<>? OR snapshot_json<>?)""",
            (card["library_type"], card["title_key"], snapshot, watching_id,
             card["library_type"], card["title_key"], snapshot))
        self.user_connection.executemany(
            """INSERT OR IGNORE INTO watching_files
               (watching_id,device_id,inode,file_size,modified_ns) VALUES(?,?,?,?,?)""",
            [(watching_id, *token) for token in tokens])

    def set_watching(self, title_id: int, active: bool, *, expected_identity: tuple[str, str] | None = None) -> bool:
        cards = self._title_cards("WHERE t.title_id=?", (title_id,), limit=1)
        if not cards:
            raise ValueError("This title is no longer indexed. Refresh the library and try again.")
        card = cards[0]
        identity = (card["library_type"], card["title_key"])
        if expected_identity is not None and identity != expected_identity:
            raise ValueError("The library changed. Refresh the titles and try again.")
        existing = self.user_connection.execute(
            "SELECT watching_id FROM watching_aliases WHERE library_type=? AND title_key=?", identity).fetchone()
        if not active:
            if existing:
                self.remove_watching(existing[0])
            return False
        tokens = {token for file in self._watching_files(identity)
                  if (token := self._watching_token(file)) is not None}
        with self.user_connection:
            watching_id = existing[0] if existing else uuid.uuid4().hex
            if existing is None:
                self.user_connection.execute(
                    """INSERT INTO watching(watching_id,library_type,title_key,snapshot_json)
                       VALUES(?,?,?,?)""", (watching_id, *identity, "{}"))
                self.user_connection.execute(
                    "INSERT INTO watching_aliases(library_type,title_key,watching_id) VALUES(?,?,?)",
                    (*identity, watching_id))
            self._save_watching_snapshot(watching_id, card, tokens)
        return True

    def remove_watching(self, watching_id: str) -> None:
        with self.user_connection:
            self.user_connection.execute("DELETE FROM watching WHERE watching_id=?", (watching_id,))

    def relink_watching(self, watching_id: str, title_id: int, *, expected_identity: tuple[str, str] | None = None) -> None:
        """Explicitly reconnect membership, retaining its ID, age and prior aliases."""
        cards = self._title_cards("WHERE t.title_id=?", (title_id,), limit=1)
        if not cards:
            raise ValueError("This title is no longer indexed. Refresh the library and try again.")
        card = cards[0]
        identity = (card["library_type"], card["title_key"])
        if expected_identity is not None and identity != expected_identity:
            raise ValueError("The library changed. Refresh the titles and try again.")
        tokens = {token for file in self._watching_files(identity)
                  if (token := self._watching_token(file)) is not None}
        with self.user_connection:
            if self.user_connection.execute("SELECT 1 FROM watching WHERE watching_id=?", (watching_id,)).fetchone() is None:
                raise ValueError("This title has already been removed from Watching.")
            owner = self.user_connection.execute(
                "SELECT watching_id FROM watching_aliases WHERE library_type=? AND title_key=?", identity).fetchone()
            if owner is not None and owner[0] != watching_id:
                raise ValueError("This title is already saved for Up Next.")
            self.user_connection.execute(
                "INSERT OR IGNORE INTO watching_aliases(library_type,title_key,watching_id) VALUES(?,?,?)",
                (*identity, watching_id))
            self._save_watching_snapshot(watching_id, card, tokens)

    def watching_entries(self) -> list[dict]:
        """Read membership with offline availability; reconnect only unambiguous moves.

        Strong file identity (device, inode, size, nanosecond mtime) can reconnect
        an unavailable entry after a move/reclassification. Names and provider
        IDs alone never merge memberships. Explicit relinking handles copies to
        another filesystem and ambiguous cases. No media files are changed.
        """
        entries = [dict(row) for row in self.user_connection.execute(
            "SELECT * FROM watching ORDER BY created_at DESC,rowid DESC")]
        if not entries:
            return []
        cards = {(card["library_type"], card["title_key"]): card for card in self._title_cards()}
        tokens_by_identity: dict[tuple, set[tuple]] = {}
        identities_by_token: dict[tuple, set[tuple]] = {}
        sides_by_identity: dict[tuple, set[str]] = {}
        for file in self._watching_files():
            identity = (file["library_type"], file["title_key"])
            if (token := self._watching_token(file)) is not None:
                tokens_by_identity.setdefault(identity, set()).add(token)
                identities_by_token.setdefault(token, set()).add(identity)
                side = "downloads" if file["location_id"].startswith("unwatched:") else "watched"
                sides_by_identity.setdefault(identity, set()).add(side)
        aliases: dict[str, list[tuple]] = {}
        owners = {}
        for row in self.user_connection.execute("SELECT * FROM watching_aliases"):
            identity = (row["library_type"], row["title_key"])
            aliases.setdefault(row["watching_id"], []).append(identity)
            owners[identity] = row["watching_id"]
        links: dict[str, set[tuple]] = {}
        for row in self.user_connection.execute("SELECT * FROM watching_files"):
            links.setdefault(row["watching_id"], set()).add(tuple(row)[1:])
        result = []
        for entry in entries:
            watching_id = entry["watching_id"]
            original = (entry["library_type"], entry["title_key"])
            preferred = [original, *aliases.get(watching_id, [])]
            identity = next((key for key in preferred if key in cards and tokens_by_identity.get(key)), None)
            if identity is None:
                candidates = set().union(*(identities_by_token.get(token, set())
                                           for token in links.get(watching_id, set())))
                candidates = {key for key in candidates if key in cards}
                if len(candidates) == 1 and owners.get(next(iter(candidates)), watching_id) == watching_id:
                    identity = candidates.pop()
                    self.relink_watching(watching_id, int(cards[identity]["title_id"]))
                    owners[identity] = watching_id
            available = identity is not None
            card = cards.get(identity or original)
            if available:
                side = "watched" if "watched" in sides_by_identity[identity] else "downloads"
                if card["collection"] != side:
                    card = self._title_cards("WHERE t.title_id=?", (card["title_id"],), limit=1, side=side)[0]
                with self.user_connection:
                    self._save_watching_snapshot(watching_id, card, tokens_by_identity.get(identity, set()))
                snapshot = _snapshot(card)
            else:
                snapshot = json.loads(entry["snapshot_json"])
            result.append({"watching_id": watching_id, "created_at": entry["created_at"],
                           "snapshot": snapshot, "card": card if available else None,
                           "available": available,
                           "reason": "Files or library folder unavailable" if not available else ""})
        return result

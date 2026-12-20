"""Durable collection membership and cached-TMDB movie collection views."""
from __future__ import annotations

import json
import sqlite3
from collections.abc import Sequence

from ..presentation.watch_state import next_action


def title_member_ref(library_type: str, title_key: str) -> str:
    """Encode a stable title identity without relying on display names or index ids."""
    return json.dumps([library_type, title_key], ensure_ascii=False, separators=(",", ":"))


def collection_member_ref(kind: str, value: object) -> str:
    if kind not in {"tmdb", "manual"}:
        raise ValueError("Collection references must be TMDB or manual collections.")
    return f"{kind}:{value}"


def _parse_member_ref(member_type: str, ref: str) -> tuple[str, str] | None:
    if member_type == "title":
        try:
            value = json.loads(ref)
        except (TypeError, ValueError):
            return None
        if isinstance(value, list) and len(value) == 2:
            return str(value[0]), str(value[1])
        return None
    if member_type == "collection" and ":" in ref:
        kind, value = ref.split(":", 1)
        if kind in {"tmdb", "manual"}:
            return kind, value
    return None


class CollectionsRepositoryMixin:
    """Collection writes are transactional and title references use progress identity."""

    def create_collection(self, name: str) -> int:
        clean = name.strip()
        if not clean:
            raise ValueError("Enter a name for this collection.")
        cursor = self.user_connection.execute("INSERT INTO collections(name) VALUES(?)", (clean,))
        self.user_connection.commit()
        return int(cursor.lastrowid)

    def create_collection_with_title(self, name: str,
                                     identity: tuple[str, str]) -> int:
        clean = name.strip()
        if not clean:
            raise ValueError("Enter a name for this collection.")
        user = self.user_connection
        try:
            cursor = user.execute("INSERT INTO collections(name) VALUES(?)", (clean,))
            collection_id = int(cursor.lastrowid)
            self.add_collection_members(collection_id,
                                        [("title", title_member_ref(*identity))], _commit=False)
            user.commit()
            return collection_id
        except Exception:
            user.rollback()
            raise

    def rename_manual_collection(self, collection_id: int, name: str) -> None:
        clean = name.strip()
        if not clean:
            raise ValueError("Enter a name for this collection.")
        cursor = self.user_connection.execute(
            "UPDATE collections SET name=? WHERE id=?", (clean, int(collection_id)))
        if not cursor.rowcount:
            raise ValueError("That collection no longer exists.")
        self.user_connection.commit()

    def set_manual_collection_hidden(self, collection_id: int, hidden: bool) -> None:
        cursor = self.user_connection.execute(
            "UPDATE collections SET hidden=? WHERE id=?", (int(hidden), int(collection_id)))
        if not cursor.rowcount:
            raise ValueError("That collection no longer exists.")
        self.user_connection.commit()

    def set_collection_override(self, tmdb_collection_id: str, *,
                                hidden: bool | None = None,
                                custom_name: str | None = None) -> None:
        current = self.user_connection.execute(
            "SELECT hidden,custom_name FROM collection_overrides WHERE tmdb_collection_id=?",
            (str(tmdb_collection_id),)).fetchone()
        next_hidden = int(hidden if hidden is not None else bool(current["hidden"]) if current else False)
        next_name = (custom_name.strip() or None) if custom_name is not None else (
            current["custom_name"] if current else None)
        self.user_connection.execute(
            """INSERT INTO collection_overrides(tmdb_collection_id,hidden,custom_name)
               VALUES(?,?,?) ON CONFLICT(tmdb_collection_id) DO UPDATE SET
               hidden=excluded.hidden,custom_name=excluded.custom_name""",
            (str(tmdb_collection_id), next_hidden, next_name))
        self.user_connection.commit()

    def delete_manual_collection(self, collection_id: int) -> None:
        with self.user_connection:
            self.user_connection.execute(
                "DELETE FROM collection_members WHERE member_type='collection' AND member_ref=?",
                (collection_member_ref("manual", int(collection_id)),))
            self.user_connection.execute("DELETE FROM collections WHERE id=?", (int(collection_id),))

    def add_collection_members(self, collection_id: int,
                               members: Sequence[tuple[str, str]], *,
                               _commit: bool = True) -> None:
        """Atomically add validated (member_type, member_ref) values."""
        collection_id = int(collection_id)
        user = self.user_connection
        if user.execute("SELECT 1 FROM collections WHERE id=?", (collection_id,)).fetchone() is None:
            raise ValueError("That collection no longer exists.")
        parent_of_collection = user.execute(
            "SELECT 1 FROM collection_members WHERE member_type='collection' AND member_ref=? LIMIT 1",
            (collection_member_ref("manual", collection_id),)).fetchone() is not None

        needs_auto_validation = any(
            member_type == "collection"
            and (parsed := _parse_member_ref(member_type, member_ref)) is not None
            and parsed[0] == "tmdb"
            for member_type, member_ref in members)
        auto_ids = self._available_tmdb_collection_ids() if needs_auto_validation else set()
        validated: list[tuple[int, str, str, int]] = []
        max_position = int(user.execute(
            "SELECT COALESCE(MAX(position),-1) FROM collection_members WHERE collection_id=?",
            (collection_id,)).fetchone()[0])
        for offset, (member_type, member_ref) in enumerate(members, start=1):
            parsed = _parse_member_ref(member_type, member_ref)
            if parsed is None:
                raise ValueError("One of the selected collection items has an invalid identity.")
            kind, value = parsed
            if member_type == "title":
                if kind not in {"movies", "cartoons"} or not self.connection.execute(
                        """SELECT 1 FROM titles t WHERE t.library_type=? AND t.title_key=?
                           AND NOT EXISTS(SELECT 1 FROM episodes e WHERE e.title_id=t.title_id)
                           AND EXISTS(SELECT 1 FROM movies mv JOIN media_files m
                                      ON m.movie_id=mv.movie_id WHERE mv.title_id=t.title_id)""",
                        (kind, value)).fetchone():
                    raise ValueError("Only currently indexed Movies and Cartoons films can be added.")
            elif kind == "tmdb":
                if value not in auto_ids:
                    raise ValueError("That TMDB collection is no longer available in the indexed library.")
                if parent_of_collection:
                    raise ValueError("Collections can only be nested one level deep.")
            elif kind == "manual":
                child_id = int(value) if value.isdecimal() else -1
                if child_id == collection_id:
                    raise ValueError("A collection cannot contain itself.")
                if user.execute("SELECT 1 FROM collections WHERE id=?", (child_id,)).fetchone() is None:
                    raise ValueError("That child collection no longer exists.")
                child_has_children = user.execute(
                    "SELECT 1 FROM collection_members WHERE collection_id=? AND member_type='collection' LIMIT 1",
                    (child_id,)).fetchone() is not None
                if parent_of_collection or child_has_children:
                    raise ValueError("Collections can only be nested one level deep.")
                if user.execute(
                        "SELECT 1 FROM collection_members WHERE collection_id=? AND member_type='collection' AND member_ref=?",
                        (collection_id, member_ref)).fetchone():
                    continue
            validated.append((collection_id, member_type, member_ref, max_position + offset))

        try:
            user.executemany(
                "INSERT OR IGNORE INTO collection_members(collection_id,member_type,member_ref,position) "
                "VALUES(?,?,?,?)", validated)
            if _commit:
                user.commit()
        except sqlite3.Error:
            user.rollback()
            raise

    def replace_collection_members(self, collection_id: int,
                                   members: Sequence[tuple[str, str]]) -> None:
        """Save a multi-select edit without dropping old members if validation fails."""
        collection_id = int(collection_id)
        wanted = set(members)
        current = {(str(row["member_type"]), str(row["member_ref"]))
                   for row in self.user_connection.execute(
                       "SELECT member_type,member_ref FROM collection_members WHERE collection_id=?",
                       (collection_id,))}
        try:
            self.add_collection_members(collection_id, sorted(wanted - current), _commit=False)
            self.user_connection.executemany(
                "DELETE FROM collection_members WHERE collection_id=? AND member_type=? AND member_ref=?",
                [(collection_id, member_type, ref) for member_type, ref in current - wanted])
            self.user_connection.commit()
        except Exception:
            self.user_connection.rollback()
            raise

    def replace_title_collection_memberships(self, identity: tuple[str, str],
                                             collection_ids: Sequence[int]) -> None:
        """Apply the movie-detail multi-select as one durable edit."""
        ref = title_member_ref(*identity)
        wanted = {int(collection_id) for collection_id in collection_ids}
        current = {int(row["collection_id"]) for row in self.user_connection.execute(
            "SELECT collection_id FROM collection_members WHERE member_type='title' AND member_ref=?",
            (ref,))}
        try:
            for collection_id in sorted(wanted - current):
                self.add_collection_members(collection_id, [("title", ref)], _commit=False)
            self.user_connection.executemany(
                "DELETE FROM collection_members WHERE collection_id=? AND member_type='title' AND member_ref=?",
                [(collection_id, ref) for collection_id in current - wanted])
            self.user_connection.commit()
        except Exception:
            self.user_connection.rollback()
            raise

    def remove_collection_member(self, collection_id: int, member_type: str, member_ref: str) -> None:
        self.user_connection.execute(
            "DELETE FROM collection_members WHERE collection_id=? AND member_type=? AND member_ref=?",
            (int(collection_id), member_type, member_ref))
        self.user_connection.commit()

    def _available_tmdb_collection_ids(self) -> set[str]:
        ids: set[str] = set()
        for library_type in ("movies", "cartoons"):
            for item in self.list_anime(library_type, folder_filter=None, sort_by="title"):
                if item.get("kind") != "movie":
                    continue
                identity = (str(item["library_type"]), str(item["title_key"]))
                source = self.metadata_override(*identity) or self.metadata_match(*identity)
                cached = (self.cached_metadata("tmdb", str(source["provider_id"]))
                          if source is not None and str(source["provider"]).casefold() == "tmdb"
                          else None)
                try:
                    payload = json.loads(cached["payload_json"]) if cached else None
                except (TypeError, ValueError):
                    continue
                collection = payload.get("belongs_to_collection") if isinstance(payload, dict) else None
                if isinstance(collection, dict) and collection.get("id") is not None:
                    ids.add(str(collection["id"]))
        return ids

    def collection_catalog(self, *, session_state: object | None = None,
                           window_active: bool = True) -> dict[str, object]:
        """Build current available groups from cache plus durable manual membership."""
        auto: dict[str, dict[str, object]] = {}
        title_lookup: dict[tuple[str, str], dict[str, object]] = {}
        for library_type in ("movies", "cartoons"):
            for item in self.list_anime(library_type, folder_filter=None, sort_by="title"):
                if item.get("kind") != "movie":
                    continue
                identity = (str(item["library_type"]), str(item["title_key"]))
                source = self.metadata_override(*identity) or self.metadata_match(*identity)
                cached = (self.cached_metadata("tmdb", str(source["provider_id"]))
                          if source is not None and str(source["provider"]).casefold() == "tmdb"
                          else None)
                try:
                    payload = json.loads(cached["payload_json"]) if cached else None
                except (TypeError, ValueError):
                    payload = None
                files, progress = self.watch_state_data(*identity, verify_files=False)
                action = next_action(item, files, progress, session_state, window_active=window_active)
                item = dict(item)
                item["release_date"] = (str(payload.get("release_date") or "")
                                        if isinstance(payload, dict) else
                                        str(item.get("release_year").value or ""))
                item.update({"watch_state": action.watch_state, "watch_detail": action.watch_detail,
                             "next_action": action, "identity": identity,
                             "collection_ref": None})
                title_lookup[identity] = item
                if not isinstance(payload, dict):
                    continue
                collection = payload.get("belongs_to_collection")
                if not isinstance(collection, dict) or collection.get("id") is None:
                    continue
                collection_id = str(collection["id"])
                item["collection_ref"] = collection_member_ref("tmdb", collection_id)
                group = auto.setdefault(collection_id, {
                    "ref": collection_member_ref("tmdb", collection_id), "kind": "automatic",
                    "tmdb_id": collection_id,
                    "name": str(collection.get("name") or "Untitled collection"),
                    "poster_path": None, "cached_poster_path": None,
                    "films": [], "hidden": False, "custom_name": None,
                })
                group["films"].append(item)
                local_collection_art = self.user_connection.execute(
                    "SELECT artwork_path FROM metadata_cache WHERE provider IN ('tmdb_collection','tmdb-collection') "
                    "AND provider_id=? AND artwork_path IS NOT NULL", (collection_id,)).fetchone()
                if local_collection_art is not None:
                    from pathlib import Path
                    if Path(str(local_collection_art[0])).is_file():
                        group["cached_poster_path"] = str(local_collection_art[0])

        for group in auto.values():
            group["films"].sort(key=lambda film: (film["release_date"] or "9999-99-99",
                                                   str(film["title"]).casefold()))
            group["poster_path"] = (group.get("cached_poster_path")
                                    or (group["films"][0].get("artwork_path") if group["films"] else None))
            group["count"] = len(group["films"])
            group["watched_count"] = sum(film["watch_state"] == "Watched" for film in group["films"])

        manual_rows = self.user_connection.execute(
            "SELECT id,name,hidden,created_at FROM collections ORDER BY name COLLATE NOCASE,id").fetchall()
        manual_by_id = {str(row["id"]): {
            "ref": collection_member_ref("manual", row["id"]), "kind": "manual",
            "id": int(row["id"]), "name": str(row["name"]), "hidden": bool(row["hidden"]),
            "poster_path": None,
            "films": [], "sections": [], "loose": [], "members": [],
        } for row in manual_rows}
        members_by_id: dict[str, list[tuple[str, str, int]]] = {}
        for row in self.user_connection.execute(
                "SELECT collection_id,member_type,member_ref,position FROM collection_members "
                "ORDER BY collection_id,position,member_type,member_ref"):
            members_by_id.setdefault(str(row["collection_id"]), []).append(
                (str(row["member_type"]), str(row["member_ref"]), int(row["position"])))
        manual_child_refs = {ref for members in members_by_id.values()
                             for member_type, ref, _position in members if member_type == "collection"}
        overrides = {str(row["tmdb_collection_id"]): dict(row) for row in self.user_connection.execute(
            "SELECT tmdb_collection_id,hidden,custom_name FROM collection_overrides")}
        for collection_id, group in auto.items():
            group.pop("cached_poster_path", None)
            override = overrides.get(collection_id, {})
            group["hidden"] = bool(override.get("hidden", False))
            group["custom_name"] = override.get("custom_name")
            if group["custom_name"]:
                group["name"] = group["custom_name"]

        def available_member(member_type: str, ref: str) -> dict[str, object] | None:
            if member_type == "title":
                identity = _parse_member_ref(member_type, ref)
                return title_lookup.get(identity) if identity else None
            parsed = _parse_member_ref(member_type, ref)
            if parsed is None:
                return None
            kind, value = parsed
            return auto.get(value) if kind == "tmdb" else manual_by_id.get(value)

        # Build manually nested collections bottom-up. This also copes with a child
        # having a larger database id than its parent.
        built: set[str] = set()
        building: set[str] = set()

        def build_manual(collection_id: str) -> dict[str, object]:
            collection = manual_by_id[collection_id]
            if collection_id in built or collection_id in building:
                return collection
            building.add(collection_id)
            seen_titles: set[tuple[str, str]] = set()
            members = members_by_id.get(collection_id, [])
            for member_type, ref, _position in members:
                if member_type != "collection":
                    continue
                parsed = _parse_member_ref(member_type, ref)
                if parsed and parsed[0] == "manual":
                    member = build_manual(parsed[1]) if parsed[1] in manual_by_id else None
                else:
                    member = available_member(member_type, ref)
                collection["members"].append((member_type, ref, member))
                if member is None:
                    continue
                collection["sections"].append(member)
                for film in member["films"]:
                    identity = tuple(film["identity"])
                    if identity not in seen_titles:
                        collection["films"].append(film)
                        seen_titles.add(identity)
            for member_type, ref, _position in members:
                if member_type != "title":
                    continue
                member = available_member(member_type, ref)
                collection["members"].append((member_type, ref, member))
                if member is None:
                    continue
                identity = tuple(member["identity"])
                if identity not in seen_titles:
                    collection["loose"].append(member)
                    collection["films"].append(member)
                    seen_titles.add(identity)
            collection["loose"].sort(key=lambda film: (film["release_date"] or "9999-99-99",
                                                        str(film["title"]).casefold()))
            collection["films"].sort(key=lambda film: (film["release_date"] or "9999-99-99",
                                                        str(film["title"]).casefold()))
            collection["count"] = len(collection["films"])
            collection["watched_count"] = sum(film["watch_state"] == "Watched"
                                               for film in collection["films"])
            collection["poster_path"] = (collection["films"][0].get("artwork_path")
                                          if collection["films"] else None)
            building.discard(collection_id)
            built.add(collection_id)
            return collection

        for collection_id in manual_by_id:
            build_manual(collection_id)

        shown_auto = [group for group in auto.values()
                      if group["count"] >= 2 or group["ref"] in manual_child_refs]
        return {"automatic": list(auto.values()), "manual": list(manual_by_id.values()),
                "collections": [*shown_auto, *manual_by_id.values()], "title_lookup": title_lookup}

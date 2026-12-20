"""Automatic TMDB groups and durable manual collection behavior."""
from __future__ import annotations

import json
from pathlib import Path
import sqlite3
import tempfile
import unittest

from seru.database.collections import collection_member_ref, title_member_ref
from seru.database.repository import LibraryRepository
from seru.database.schema import USER_SCHEMA_VERSION


class CollectionRepositoryTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory(prefix="seru-collections-")
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.index = self.root / "index.db"
        self.user = self.root / "user.db"
        self.repo = LibraryRepository(self.index, self.user)
        self.addCleanup(self.repo.close)
        self._seeded_sides: set[str] = set()

    def add_movie(self, title: str, *, library_type: str = "movies",
                  side: str = "watched", provider_id: str | None = None,
                  payload: dict[str, object] | None = None) -> tuple[str, str]:
        location = library_type if side == "watched" else f"unwatched:{library_type}:{library_type}"
        if location not in self._seeded_sides:
            self.repo.begin_scan(location, self.root / location.replace(":", "_"), library_type)
            self._seeded_sides.add(location)
        key = title.casefold()
        self.repo.save_file(location, f"{title}/{title}.mkv", title=title, title_key=key,
                            season_number=None, episode_number=None, episode_end_number=None,
                            is_movie=True, needs_review=False, review_reason=None,
                            file_size=1024, modified_ns=1, device_id=None, inode=None,
                            metadata=None, probe_status="pending", probe_error=None,
                            library_type=library_type)
        self.repo.commit()
        if provider_id is not None:
            self.repo.cache_metadata("tmdb", provider_id, json.dumps(payload or {}))
            self.repo.set_metadata_match(library_type, key, "tmdb", provider_id)
        return library_type, key

    def test_automatic_groups_require_two_but_manual_child_can_keep_singleton(self) -> None:
        self.add_movie("Alpha (2000)", provider_id="1", payload={
            "release_date": "2000-01-01", "belongs_to_collection": {"id": 20, "name": "Pair"}})
        self.add_movie("Beta (2002)", side="unwatched", provider_id="2", payload={
            "release_date": "2002-01-01", "belongs_to_collection": {"id": 20, "name": "Pair"}})
        self.add_movie("Solo (2020)", provider_id="3", payload={
            "release_date": "2020-01-01", "belongs_to_collection": {"id": 21, "name": "Solo group"}})
        auto = {item["tmdb_id"]: item for item in self.repo.collection_catalog()["collections"]
                if item["kind"] == "automatic"}
        self.assertEqual(set(auto), {"20"})
        self.assertEqual([film["title"] for film in auto["20"]["films"]],
                         ["Alpha", "Beta"])
        self.assertEqual((auto["20"]["count"], auto["20"]["watched_count"]), (2, 1))

        manual_id = self.repo.create_collection("My set")
        self.repo.add_collection_members(manual_id, [
            ("collection", collection_member_ref("tmdb", "21")),
            ("title", title_member_ref("movies", "solo (2020)")),
        ])
        catalog = self.repo.collection_catalog()
        manual = next(item for item in catalog["manual"] if item["id"] == manual_id)
        self.assertEqual(manual["count"], 1)
        self.assertEqual(manual["watched_count"], 1)
        # The standalone title is one film even though the same identity is also
        # represented by its one-film automatic group.
        self.assertEqual(manual["films"][0]["title"], "Solo")
        self.assertIn("21", {item["tmdb_id"] for item in catalog["collections"]
                             if item["kind"] == "automatic"})

    def test_cartoon_film_groups_are_eligible(self) -> None:
        for title, year, provider_id in (("Cartoon A", "2001", "ca"),
                                         ("Cartoon B", "2003", "cb")):
            self.add_movie(title, library_type="cartoons", provider_id=provider_id, payload={
                "release_date": f"{year}-01-01",
                "belongs_to_collection": {"id": 90, "name": "Cartoon pair"},
            })
        groups = [item for item in self.repo.collection_catalog()["collections"]
                  if item["kind"] == "automatic"]
        self.assertEqual(len(groups), 1)
        self.assertEqual({film["library_type"] for film in groups[0]["films"]}, {"cartoons"})
        title_id = groups[0]["films"][0]["title_id"]
        self.assertEqual(self.repo.anime_detail(title_id, "cartoons")["kind"], "movie")

    def test_manual_group_keeps_unmatched_films_and_explicit_members(self) -> None:
        self.add_movie("Grouped", provider_id="1", payload={
            "release_date": "2000-01-01", "belongs_to_collection": {"id": 20, "name": "Group"}})
        self.add_movie("Another", provider_id="2", payload={
            "release_date": "2001-01-01", "belongs_to_collection": {"id": 20, "name": "Group"}})
        self.add_movie("Unmatched", side="unwatched")
        manual_id = self.repo.create_collection("Mixed")
        self.repo.set_manual_collection_hidden(manual_id, True)
        self.repo.add_collection_members(manual_id, [
            ("title", title_member_ref("movies", "grouped")),
            ("title", title_member_ref("movies", "unmatched")),
            ("collection", collection_member_ref("tmdb", "20")),
        ])
        manual = next(item for item in self.repo.collection_catalog()["manual"]
                      if item["id"] == manual_id)
        self.assertTrue(manual["hidden"])
        self.assertEqual((manual["count"], manual["watched_count"]), (3, 2))
        self.assertEqual([film["title"] for film in manual["loose"]], ["Unmatched"])
        self.assertEqual(len(manual["members"]), 3)
        self.assertEqual({ref for member_type, ref, _item in manual["members"]
                          if member_type == "title"},
                         {title_member_ref("movies", "grouped"),
                          title_member_ref("movies", "unmatched")})

    def test_manual_collection_depth_is_limited_and_override_is_durable(self) -> None:
        self.add_movie("First", provider_id="1", payload={
            "release_date": "2000-01-01", "belongs_to_collection": {"id": 20, "name": "Group"}})
        self.add_movie("Second", provider_id="2", payload={
            "release_date": "2001-01-01", "belongs_to_collection": {"id": 20, "name": "Group"}})
        parent = self.repo.create_collection("Parent")
        child = self.repo.create_collection("Child")
        second_child = self.repo.create_collection("Second child")
        self.repo.add_collection_members(child, [("title", title_member_ref("movies", "first"))])
        self.repo.add_collection_members(parent, [
            ("collection", collection_member_ref("manual", child))])
        self.repo.add_collection_members(parent, [
            ("collection", collection_member_ref("manual", second_child))])
        parent_item = next(item for item in self.repo.collection_catalog()["manual"]
                           if item["id"] == parent)
        self.assertEqual(parent_item["count"], 1)
        self.assertEqual(len(parent_item["sections"]), 2)
        with self.assertRaisesRegex(ValueError, "one level deep"):
            self.repo.replace_collection_members(child, [
                ("collection", collection_member_ref("tmdb", "20"))])
        self.assertEqual(self.repo.user_connection.execute(
            "SELECT member_ref FROM collection_members WHERE collection_id=? AND member_type='title'",
            (child,)).fetchone()[0], title_member_ref("movies", "first"))
        self.repo.set_collection_override("20", hidden=True, custom_name="My Group")
        hidden = next(item for item in self.repo.collection_catalog()["automatic"]
                      if item["tmdb_id"] == "20")
        self.assertTrue(hidden["hidden"])
        self.assertEqual(hidden["name"], "My Group")

        # Deleting the rebuildable index leaves manual membership and overrides.
        self.repo.close()
        self.index.unlink()
        rebuilt = LibraryRepository(self.index, self.user)
        try:
            self.assertEqual(rebuilt.user_connection.execute(
                "SELECT COUNT(*) FROM collections").fetchone()[0], 3)
            self.assertEqual(tuple(rebuilt.user_connection.execute(
                "SELECT hidden,custom_name FROM collection_overrides WHERE tmdb_collection_id='20'"
            ).fetchone()), (1, "My Group"))
            self.assertEqual(rebuilt.user_connection.execute(
                "SELECT COUNT(*) FROM collection_members WHERE collection_id=?",
                (parent,)).fetchone()[0], 2)
        finally:
            rebuilt.close()

    def test_deleting_manual_child_clears_parent_reference_before_id_reuse(self) -> None:
        parent = self.repo.create_collection("Parent")
        child = self.repo.create_collection("Child")
        self.repo.add_collection_members(parent, [
            ("collection", collection_member_ref("manual", child))])
        self.repo.delete_manual_collection(child)
        replacement = self.repo.create_collection("Replacement")
        self.assertEqual(replacement, child)
        self.assertEqual(self.repo.user_connection.execute(
            "SELECT COUNT(*) FROM collection_members WHERE collection_id=?", (parent,)
        ).fetchone()[0], 0)

    def test_schema_eight_to_nine_migration_preserves_existing_rows(self) -> None:
        self.repo.user_connection.execute(
            "INSERT INTO favorites(library_type,title_key) VALUES('movies','saved')")
        self.repo.user_connection.execute(
            "INSERT INTO storage_snapshots(taken_at,root,payload_json) VALUES('2026-12-19','/tmp','{}')")
        self.repo.user_connection.commit()
        self.repo.user_connection.execute("DROP INDEX user_collection_members_order_idx")
        self.repo.user_connection.execute("DROP TABLE collection_members")
        self.repo.user_connection.execute("DROP TABLE collection_overrides")
        self.repo.user_connection.execute("DROP TABLE collections")
        self.repo.user_connection.execute("PRAGMA user_version=8")
        self.repo.user_connection.commit()
        self.repo.close()

        migrated = LibraryRepository(self.index, self.user)
        try:
            self.assertEqual(migrated.user_connection.execute("PRAGMA user_version").fetchone()[0],
                             USER_SCHEMA_VERSION)
            self.assertEqual(migrated.user_connection.execute(
                "SELECT COUNT(*) FROM favorites WHERE title_key='saved'").fetchone()[0], 1)
            self.assertEqual(migrated.user_connection.execute(
                "SELECT COUNT(*) FROM storage_snapshots").fetchone()[0], 1)
            self.assertEqual(migrated.user_connection.execute(
                "SELECT COUNT(*) FROM collection_members").fetchone()[0], 0)
        finally:
            migrated.close()


if __name__ == "__main__":
    unittest.main()

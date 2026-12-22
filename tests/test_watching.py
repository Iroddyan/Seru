"""Watching membership is explicit and survives the index/media lifecycle."""
from pathlib import Path
import shutil
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from seru.database.repository import LibraryRepository
from seru.database.schema import USER_SCHEMA_VERSION


class WatchingTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="seru-watching-")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.database = self.root / "index.db"
        self.repo = LibraryRepository(self.database)
        self.addCleanup(lambda: self.repo.close())

    def index(self, title="Example", library="tv", relative="Example/Example S01E01.mkv", side=None,
              *, episode_number=1):
        location = side or library
        root = self.root / "media" / location
        path = root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        if not path.exists():
            path.write_bytes(b"fixture media")
        stat = path.stat()
        self.repo.begin_scan(location, root, library)
        self.repo.save_file(location, relative, title=title, title_key=title.lower(),
                            season_number=1, episode_number=episode_number, episode_end_number=None,
                            is_movie=library == "movies", needs_review=False, review_reason=None,
                            file_size=stat.st_size, modified_ns=stat.st_mtime_ns,
                            device_id=stat.st_dev, inode=stat.st_ino, metadata=None,
                            probe_status="pending", probe_error=None, library_type=library)
        self.repo.commit()
        row = self.repo.connection.execute("SELECT title_id FROM titles WHERE library_type=? AND title_key=?",
                                           (library, title.lower())).fetchone()
        return int(row[0]), path

    def entry(self):
        entries = self.repo.watching_entries()
        self.assertEqual(len(entries), 1)
        return entries[0]

    def rebuild(self):
        self.repo.close()
        self.database.unlink()
        self.repo = LibraryRepository(self.database)

    def test_no_implicit_membership_and_idempotent_add_remove(self):
        title_id, path = self.index()
        self.repo.set_favorite(title_id, True)
        episode_id = self.repo.connection.execute("SELECT episode_id FROM episodes WHERE title_id=?", (title_id,)).fetchone()[0]
        self.repo.record_launch(title_id, episode_id, location_id="tv")
        self.assertEqual(self.repo.watching_entries(), [])
        self.repo.set_watching(title_id, True)
        first = self.entry()
        self.repo.set_watching(title_id, True)
        self.assertEqual(self.entry()["watching_id"], first["watching_id"])
        self.assertTrue(path.exists())
        self.repo.set_watching(title_id, False)
        self.repo.set_watching(title_id, False)
        self.assertEqual(self.repo.watching_entries(), [])
        self.assertTrue(path.exists())
        self.assertTrue(self.repo.is_favorite("tv", "example"))

    def test_up_next_excludes_continue_and_unavailable_titles(self):
        unplayed, _ = self.index("Unplayed", relative="Unplayed/E01.mkv")
        started, _ = self.index("Started", relative="Started/E01.mkv")
        missing, missing_path = self.index("Missing", relative="Missing/E01.mkv")
        self.index("Not Watching", relative="Not Watching/E01.mkv")
        for title in (unplayed, started, missing):
            self.repo.set_watching(title, True)
        media = self.repo.connection.execute(
            "SELECT m.media_file_id FROM media_files m JOIN episodes e ON e.episode_id=m.episode_id WHERE e.title_id=?",
            (started,)).fetchone()[0]
        self.repo.set_title_progress(started, media, position_ms=31000, duration_ms=120000)
        missing_path.unlink()
        continued = self.repo.continue_titles()
        up_next = self.repo.up_next_titles()
        self.assertEqual([card['title_key'] for card in continued], ['started'])
        self.assertEqual([card['title_key'] for card in up_next], ['unplayed'])
        self.assertEqual(up_next[0]['next_action'].kind, 'unplayed')
        self.assertIsNotNone(up_next[0]['next_action'].primary.file)
        self.assertFalse({card['title_id'] for card in continued} & {card['title_id'] for card in up_next})
        self.assertEqual(self.repo.up_next_titles(0), [])

    def test_up_next_finished_series_only_when_not_shown_in_continue(self):
        title, first = self.index("Series", relative="Series/E01.mkv")
        second = first.with_name("E02.mkv")
        second.write_bytes(b"second episode")
        stat = second.stat()
        self.repo.save_file("tv", "Series/E02.mkv", title="Series", title_key="series",
                            season_number=1, episode_number=2, episode_end_number=None,
                            is_movie=False, needs_review=False, review_reason=None,
                            file_size=stat.st_size, modified_ns=stat.st_mtime_ns,
                            device_id=stat.st_dev, inode=stat.st_ino, metadata=None,
                            probe_status="pending", probe_error=None, library_type="tv")
        self.repo.commit()
        media = self.repo.connection.execute(
            "SELECT m.media_file_id FROM media_files m JOIN episodes e ON e.episode_id=m.episode_id "
            "WHERE e.title_id=? AND e.episode_number=1", (title,)).fetchone()[0]
        self.repo.set_watching(title, True)
        self.repo.set_title_progress(title, media, completed=True)
        self.assertEqual(self.repo.continue_titles()[0]['next_action'].kind, 'finished_next')
        self.assertEqual(self.repo.up_next_titles(), [])
        with patch.object(self.repo, "continue_titles", side_effect=AssertionError("repeated query")):
            self.assertEqual(self.repo.up_next_titles(continued={("tv", "series")}), [])
            self.assertEqual(self.repo.up_next_titles(continued=set())[0]["title_key"], "series")
        up_next = self.repo.up_next_titles(continue_limit=0)
        self.assertEqual(up_next[0]['next_action'].kind, 'finished_next')
        self.assertEqual(up_next[0]['next_action'].primary.file['episode_number'], 2)

    def test_index_rebuild_and_changed_ids_preserve_membership(self):
        title_id, _path = self.index()
        self.repo.set_watching(title_id, True)
        saved = self.entry()
        self.rebuild()
        missing = self.entry()
        self.assertFalse(missing["available"])
        self.assertIsNone(missing["card"])
        self.index("Other", relative="Other/Other S01E01.mkv")
        new_id, _path = self.index()
        self.assertNotEqual(new_id, title_id)
        restored = self.entry()
        self.assertTrue(restored["available"])
        self.assertEqual(restored["watching_id"], saved["watching_id"])
        self.assertEqual(restored["created_at"], saved["created_at"])
        self.assertEqual(restored["card"]["title_id"], new_id)

    def test_unavailable_root_keeps_snapshot_and_removal(self):
        title_id, path = self.index()
        self.repo.cache_metadata("tmdb", "1", '{"first_air_date":"1998-01-01"}')
        self.repo.set_metadata_match("tv", "example", "tmdb", "1")
        self.repo.set_watching(title_id, True)
        original = self.entry()
        shutil.rmtree(path.parents[1])
        unavailable = self.entry()
        self.assertFalse(unavailable["available"])
        self.assertEqual(unavailable["snapshot"]["year"], 1998)
        self.assertEqual(unavailable["watching_id"], original["watching_id"])
        self.repo.remove_watching(original["watching_id"])
        for table in ("watching", "watching_aliases", "watching_files"):
            self.assertEqual(self.repo.user_connection.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0], 0)

    def test_side_and_root_changes_keep_one_entry(self):
        title_id, path = self.index(side="unwatched:tv:tv shows")
        self.repo.set_watching(title_id, True)
        saved = self.entry()
        target = self.root / "media/tv/Example/Example S01E01.mkv"
        target.parent.mkdir(parents=True)
        path.rename(target)
        self.index()
        result = self.entry()
        self.assertEqual(result["watching_id"], saved["watching_id"])
        self.assertEqual(result["card"]["collection"], "watched")

    def test_same_files_reconnect_after_rename_reclassification_and_index_rebuild(self):
        title_id, path = self.index()
        self.repo.set_watching(title_id, True)
        saved = self.entry()
        target = self.root / "media/cartoons/Renamed/Renamed S01E01.mkv"
        target.parent.mkdir(parents=True)
        path.rename(target)
        self.rebuild()
        self.index("Renamed", "cartoons", "Renamed/Renamed S01E01.mkv")
        result = self.entry()
        self.assertTrue(result["available"])
        self.assertEqual(result["watching_id"], saved["watching_id"])
        self.assertEqual(result["snapshot"]["library_type"], "cartoons")
        self.assertTrue(self.repo.is_watching("tv", "example"))
        self.assertTrue(self.repo.is_watching("cartoons", "renamed"))

    def test_same_name_in_other_library_is_not_guessed(self):
        title_id, path = self.index()
        self.repo.set_watching(title_id, True)
        saved = self.entry()
        path.unlink()
        target_id, _path = self.index(library="cartoons")
        self.assertFalse(self.entry()["available"])
        self.repo.relink_watching(saved["watching_id"], target_id)
        self.assertTrue(self.entry()["available"])
        self.assertEqual(self.entry()["watching_id"], saved["watching_id"])
        self.assertEqual(self.entry()["created_at"], saved["created_at"])

    def test_relink_conflict_does_not_merge_or_drop_memberships(self):
        first_id, _ = self.index()
        second_id, _ = self.index("Other", relative="Other/Other S01E01.mkv")
        self.repo.set_watching(first_id, True)
        self.repo.set_watching(second_id, True)
        entries = self.repo.watching_entries()
        with self.assertRaisesRegex(ValueError, "already saved for Up Next"):
            self.repo.relink_watching(entries[1]["watching_id"], second_id)
        self.assertEqual(len(self.repo.watching_entries()), 2)

    def test_stale_index_id_does_not_change_another_title(self):
        title_id, _ = self.index()
        with self.assertRaisesRegex(ValueError, "library changed"):
            self.repo.set_watching(title_id, True, expected_identity=("movies", "different"))
        self.assertEqual(self.repo.watching_entries(), [])

    def test_v4_upgrade_backs_up_and_preserves_existing_user_data(self):
        title_id, _ = self.index()
        self.repo.set_favorite(title_id, True)
        self.repo.close()
        user_path = self.root / "user.db"
        with sqlite3.connect(user_path) as connection:
            for table in ("watching_files", "watching_aliases", "watching"):
                connection.execute(f"DROP TABLE {table}")
            connection.execute("PRAGMA user_version=4")
        self.repo = LibraryRepository(self.database)
        self.assertEqual(self.repo.user_connection.execute("PRAGMA user_version").fetchone()[0], USER_SCHEMA_VERSION)
        self.assertTrue(self.repo.is_favorite("tv", "example"))
        self.assertEqual(self.repo.watching_entries(), [])
        backups = list(self.root.glob("user.db.backup-*"))
        self.assertEqual(len(backups), 1)
        with sqlite3.connect(backups[0]) as connection:
            self.assertEqual(connection.execute("PRAGMA user_version").fetchone()[0], 4)

    def test_ambiguous_hardlinked_destinations_require_explicit_relink(self):
        import os
        title_id, path = self.index()
        self.repo.set_watching(title_id, True)
        for name in ("First", "Second"):
            target = self.root / f"media/cartoons/{name}/{name} S01E01.mkv"
            target.parent.mkdir(parents=True)
            os.link(path, target)
            self.index(name, "cartoons", f"{name}/{name} S01E01.mkv")
        path.unlink()
        self.assertFalse(self.entry()["available"])
        self.assertFalse(self.repo.is_watching("cartoons", "first"))
        self.assertFalse(self.repo.is_watching("cartoons", "second"))

    def test_available_original_is_not_reclassified_from_a_hardlink(self):
        import os
        title_id, path = self.index()
        self.repo.set_watching(title_id, True)
        target = self.root / "media/cartoons/Other/Other S01E01.mkv"
        target.parent.mkdir(parents=True)
        os.link(path, target)
        self.index("Other", "cartoons", "Other/Other S01E01.mkv")
        self.assertEqual(self.entry()["snapshot"]["library_type"], "tv")
        self.assertFalse(self.repo.is_watching("cartoons", "other"))

    def test_available_side_is_used_when_preferred_indexed_files_are_missing(self):
        title_id, path = self.index()
        self.repo.set_watching(title_id, True)
        self.index(side="unwatched:tv:tv shows")
        path.unlink()
        self.assertEqual(self.entry()["card"]["collection"], "downloads")

    def test_actual_scanner_rescan_does_not_add_or_remove_membership(self):
        from seru.library.scanner import LibraryScanner
        title_id, path = self.index()
        self.repo.set_watching(title_id, True)
        watching_id = self.entry()["watching_id"]
        scanner = LibraryScanner(self.repo, path.parents[1], "tv", "tv", probe_metadata=False)
        result = scanner.scan()
        self.assertEqual(result.errors, 0)
        self.assertEqual(self.entry()["watching_id"], watching_id)
        self.assertEqual(len(self.repo.watching_entries()), 1)

    def test_automatic_reconnection_cannot_merge_another_membership(self):
        import os
        title_id, path = self.index()
        self.repo.set_watching(title_id, True)
        original = self.entry()["watching_id"]
        target = self.root / "media/cartoons/Other/Other S01E01.mkv"
        target.parent.mkdir(parents=True)
        os.link(path, target)
        other_id, _ = self.index("Other", "cartoons", "Other/Other S01E01.mkv")
        self.repo.set_watching(other_id, True)
        path.unlink()
        entries = self.repo.watching_entries()
        self.assertEqual(len(entries), 2)
        old = next(entry for entry in entries if entry["watching_id"] == original)
        self.assertFalse(old["available"])
        self.assertEqual(old["snapshot"]["library_type"], "tv")

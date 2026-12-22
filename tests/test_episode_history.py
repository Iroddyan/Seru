"""Commit-107. Use only disposable playback files and user databases."""
from contextlib import closing
import os
import sqlite3
import unittest
from unittest.mock import patch

import test_progress as fixtures
from seru.database.repository import LibraryRepository
from seru.database.schema import USER_SCHEMA_VERSION


class EpisodeHistoryTests(unittest.TestCase):
    def setUp(self):
        self.fixture = fixtures.ProgressTests()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.index = self.fixture.index
        self.title, self.first, self.path = self.index()

    @property
    def repo(self):
        return self.fixture.repo

    def reopen(self, *, rebuild=False):
        self.repo.close()
        if rebuild:
            self.fixture.database.unlink()
        self.fixture.repo = LibraryRepository(self.fixture.database)

    def history(self):
        return self.repo.episode_history("tv", "example")

    def test_missing_duration_uses_only_this_files_last_known_duration(self):
        _, second, _ = self.index(name="E02.mkv", number=2)
        self.repo.set_title_progress(self.title, self.first, position_ms=40000, duration_ms=100000)
        self.repo.set_title_progress(self.title, second, position_ms=96000)
        self.repo.set_title_progress(self.title, self.first, position_ms=94999)
        first, other = self.history()
        self.assertFalse(first["completed"])
        self.assertIsNone(other["duration_ms"])
        self.assertFalse(other["completed"])
        self.repo.set_title_progress(self.title, self.first, position_ms=96000)
        first, unchanged = self.history()
        self.assertEqual(unchanged, other)
        self.assertEqual((first["duration_ms"], first["completed"]), (100000, True))
        self.assertEqual(self.repo.title_progress("tv", "example")["duration_ms"], 100000)
        self.repo.set_title_progress(self.title, self.first, position_ms=1000)
        self.assertEqual(self.history()[0]["completed_at"], first["completed_at"])

    def test_switch_episode_restart_and_rewatch(self):
        _, second, _ = self.index(name="E02.mkv", number=2)
        self.repo.set_title_progress(self.title, self.first, position_ms=95000, duration_ms=100000)
        self.repo.set_title_progress(self.title, second, position_ms=94999, duration_ms=100000)
        self.reopen()
        first, other = self.history()
        self.assertTrue(first["completed"])
        self.assertFalse(other["completed"])
        self.assertEqual(self.repo.title_progress("tv", "example")["media_file_id"], second)
        self.repo.set_title_progress(self.title, self.first, position_ms=4000)
        replay, unchanged = self.history()
        self.assertEqual(unchanged, other)
        self.assertEqual(replay["completed_at"], first["completed_at"])
        self.assertEqual((replay["position_ms"], replay["duration_ms"]), (4000, 100000))
        self.assertFalse(self.repo.title_progress("tv", "example")["completed"])

    def test_later_position_disproves_short_duration_estimate(self):
        self.repo.set_title_progress(self.title, self.first, position_ms=1000, duration_ms=60000)
        self.repo.set_title_progress(self.title, self.first, position_ms=65000)
        row, = self.history()
        self.assertEqual((row["position_ms"], row["duration_ms"], row["completed"]), (65000, None, False))
        self.assertIsNone(self.repo.title_progress("tv", "example")["duration_ms"])

    def test_selection_zero_position_movies_and_launch_do_not_seed(self):
        episode = self.repo.connection.execute("SELECT episode_id FROM episodes").fetchone()[0]
        self.repo.record_launch(self.title, episode, location_id="tv")
        self.repo.set_title_progress(self.title, self.first)
        self.repo.set_title_progress(self.title, self.first, position_ms=0)
        title, movie, _ = self.index("Film", "movies", "Film.mkv")
        self.repo.set_title_progress(title, movie, completed=True)
        self.assertEqual(self.history(), [])
        self.assertEqual(self.repo.episode_history("movies", "film"), [])

    def test_range_has_one_checkpoint_and_clear_removes_only_its_title(self):
        self.repo.connection.execute("UPDATE episodes SET episode_end_number=3 WHERE episode_number=1")
        self.repo.commit()
        self.repo.set_title_progress(self.title, self.first, completed=True)
        self.repo.set_title_progress(self.title, self.first)
        row, = self.history()
        self.assertEqual((row["episode_number"], row["episode_end_number"]), (1, 3))
        self.assertTrue(row["completed"])
        self.assertIsNone(row["position_ms"])
        title, media, _ = self.index("Other", name="Other.mkv")
        self.repo.set_title_progress(title, media, position_ms=123)
        self.repo.clear_title_progress("tv", "example")
        self.assertEqual(self.history(), [])
        self.assertEqual(len(self.repo.episode_history("tv", "other")), 1)
        self.assertEqual(self.repo.user_connection.execute("SELECT count(*) FROM episode_history").fetchone()[0], 1)

    def test_replacement_same_path_preserves_old_observation_without_inheriting_it(self):
        self.repo.set_title_progress(self.title, self.first, position_ms=42000, duration_ms=100000, completed=True)
        self.path.write_bytes(b"replacement with a different size")
        self.assertFalse(self.history()[0]["available"])
        title, replacement, _ = self.index()
        self.repo.set_title_progress(title, replacement, position_ms=2200)
        rows = self.history()
        self.assertEqual(len(rows), 2)
        self.assertEqual({(r["available"], r["completed"]) for r in rows}, {(False, True), (True, False)})
        self.assertIsNone(next(row for row in rows if row["available"])["duration_ms"])

    def rename_and_rebuild(self, *, reuse_name=False):
        self.repo.set_title_progress(self.title, self.first, position_ms=15000)
        target = self.fixture.root / "tv" / "Renamed" / "S01E01.mkv"
        target.parent.mkdir()
        self.path.rename(target)
        self.reopen(rebuild=True)
        self.index("Unrelated", name="Another.mkv")
        _, new_id, _ = self.index("Renamed", name="S01E01.mkv")
        if reuse_name:
            self.index(name="Different.mkv")
        return target, new_id

    def resolve_rename(self):
        target, new_id = self.rename_and_rebuild()
        row, = self.repo.episode_history("tv", "renamed")
        self.assertEqual((row["media_file_id"], row["position_ms"]), (new_id, 15000))
        return target, row

    def test_rebuild_and_rename_do_not_depend_on_old_index_ids(self):
        _, row = self.resolve_rename()
        self.assertEqual(self.history(), [row])
        self.assertEqual(self.repo.episode_history("tv", "unrelated"), [])

    def test_reused_name_indexed_before_rename_is_resolved(self):
        _, media = self.rename_and_rebuild(reuse_name=True)
        row, = self.repo.episode_history("tv", "renamed")
        self.assertEqual((row["media_file_id"], row["position_ms"]), (media, 15000))
        self.assertEqual(self.history(), [])

    def test_clearing_reused_name_before_reading_renamed_title(self):
        _, media = self.rename_and_rebuild(reuse_name=True)
        self.repo.clear_title_progress("tv", "example")
        row, = self.repo.episode_history("tv", "renamed")
        self.assertEqual((row["media_file_id"], row["position_ms"]), (media, 15000))

    def test_reused_alias_cannot_read_or_clear_renamed_title(self):
        _, original = self.resolve_rename()
        self.index(name="Different.mkv")
        self.assertEqual(self.history(), [])
        self.assertIsNone(self.repo.title_progress("tv", "example"))
        self.repo.clear_title_progress("tv", "example")
        self.assertEqual(self.repo.episode_history("tv", "renamed"), [original])

    def test_first_save_under_reused_alias_is_independent(self):
        _, original = self.resolve_rename()
        title, media, _ = self.index(name="Different.mkv")
        self.repo.set_title_progress(title, media, position_ms=42000)
        self.reopen()
        rows = self.history()
        self.assertEqual(len(rows), 1)
        new = rows[0]
        self.assertNotEqual(new["progress_id"], original["progress_id"])
        self.assertEqual(new["position_ms"], 42000)
        self.assertEqual(self.repo.episode_history("tv", "renamed"), [original])
        self.repo.clear_title_progress("tv", "example")
        self.assertEqual(self.history(), [])
        self.assertEqual(self.repo.episode_history("tv", "renamed"), [original])

    def test_failed_save_under_reused_alias_preserves_old_mapping(self):
        _, original = self.resolve_rename()
        title, media, _ = self.index(name="Different.mkv")
        with patch("seru.database.progress.record_episode_history", side_effect=sqlite3.OperationalError):
            with self.assertRaises(sqlite3.OperationalError):
                self.repo.set_title_progress(title, media, position_ms=3000)
        self.assertIsNone(self.repo.title_progress("tv", "example"))
        self.reopen(rebuild=True)
        self.index("Renamed", name="S01E01.mkv")
        restored, = self.history()
        self.assertEqual(restored["progress_id"], original["progress_id"])
        self.assertTrue(restored["available"])

    def test_move_back_to_old_name_reconnects_same_file(self):
        target, original = self.resolve_rename()
        target.rename(self.path)
        self.reopen(rebuild=True)
        _, media, _ = self.index()
        restored, = self.history()
        self.assertEqual(restored["progress_id"], original["progress_id"])
        self.assertEqual(restored["media_file_id"], media)
        self.assertTrue(restored["available"])
        self.assertEqual(self.repo.title_progress("tv", "example")["title_key"], "example")

    def test_duplicate_file_identity_does_not_choose_an_episode(self):
        self.repo.set_title_progress(self.title, self.first, completed=True)
        os.link(self.path, self.path.with_name("E02.mkv"))
        self.index(name="E02.mkv", number=2)
        row, = self.history()
        self.assertFalse(row["available"])
        self.assertIsNone(row["media_file_id"])

    def test_history_failure_rolls_back_title_update(self):
        self.repo.set_title_progress(self.title, self.first, position_ms=1000)
        with patch("seru.database.progress.record_episode_history", side_effect=sqlite3.OperationalError):
            with self.assertRaises(sqlite3.OperationalError):
                self.repo.set_title_progress(self.title, self.first, completed=True)
        self.assertFalse(self.history()[0]["completed"])
        self.assertEqual(self.repo.title_progress("tv", "example")["position_ms"], 1000)

    def test_v12_migrates_only_known_checkpoint_and_keeps_timestamp(self):
        _, third, _ = self.index(name="E03.mkv", number=3)
        self.repo.set_title_progress(self.title, third, completed=True)
        for name in ("Selected", "NoFingerprint", "Partial"):
            title, media, _ = self.index(name, name=name + ".mkv")
            self.repo.set_title_progress(title, media, position_ms=None if name == "Selected" else 9000)
        with closing(sqlite3.connect(self.fixture.root / "user.db")) as c, c:
            c.execute("DROP TABLE episode_history")
            c.execute("UPDATE title_progress SET item_inode=NULL WHERE title_key='nofingerprint'")
            c.execute("UPDATE title_progress SET updated_at='2026-12-01 11:00:00'")
            c.execute("PRAGMA user_version=12")
        self.reopen()
        row, = self.history()
        self.assertEqual((row["episode_number"], row["completed_at"]), (3, "2026-12-01 11:00:00"))
        for name in ("selected", "nofingerprint"):
            self.assertEqual(self.repo.episode_history("tv", name), [])
        partial, = self.repo.episode_history("tv", "partial")
        self.assertFalse(partial["completed"])
        self.assertEqual(partial["position_ms"], 9000)
        self.reopen()
        self.assertEqual(self.history(), [row])
        self.assertEqual(len(list(self.fixture.root.glob("user.db.backup-*"))), 1)
        self.assertEqual(self.repo.user_connection.execute("PRAGMA user_version").fetchone()[0], USER_SCHEMA_VERSION)

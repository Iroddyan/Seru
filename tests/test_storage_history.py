"""Durable daily storage snapshots and history calculations."""
from datetime import datetime, timedelta, timezone
from pathlib import Path
import sqlite3
import tempfile
import unittest

from seru.database.repository import LibraryRepository
from seru.database.schema import USER_SCHEMA_VERSION
from seru.library.storage_history import (deltas_for_top_level, last_scanned_label,
                                          snapshot_is_stale, snapshots_in_window,
                                          sparkline_values)


ROOT = "/tmp/Theatre"


def snapshot(taken_at: datetime, main_bytes: int, sub_bytes: int = 0) -> dict[str, object]:
    nodes = [
        {"name": "Theatre", "path": ROOT, "bytes": main_bytes + sub_bytes, "files": 2},
        {"name": "Main", "path": f"{ROOT}/Main", "bytes": main_bytes, "files": 1},
        {"name": "Sub", "path": f"{ROOT}/Sub", "bytes": sub_bytes, "files": 1},
    ]
    return {"taken_at": taken_at.isoformat(timespec="seconds"), "root": ROOT,
            "payload": {"nodes": nodes, "apparent_bytes": main_bytes + sub_bytes,
                        "disk_total": 1000, "disk_free": 500,
                        "per_library": {"anime": {"titles": 1, "episodes": 2}}}}


class StorageHistoryRepositoryTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        folder = Path(self.temporary.name)
        self.index = folder / "index.db"
        self.user = folder / "user.db"
        self.repo = LibraryRepository(self.index, self.user)
        self.addCleanup(self.repo.close)

    def test_same_calendar_day_replaces_and_different_days_are_kept(self):
        self.repo.save_storage_snapshot(ROOT, {"apparent_bytes": 10},
                                        "2026-12-18T09:00:00+00:00")
        self.repo.save_storage_snapshot(ROOT, {"apparent_bytes": 20},
                                        "2026-12-18T23:00:00+00:00")
        self.repo.save_storage_snapshot(ROOT, {"apparent_bytes": 15},
                                        "2026-12-17T20:00:00+00:00")
        rows = self.repo.storage_snapshots(ROOT)
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[-1]["payload"]["apparent_bytes"], 20)

    def test_snapshot_survives_index_deletion_and_includes_library_counts(self):
        self.repo.connection.execute(
            "INSERT INTO library_locations(location_id,root_path,library_type) VALUES(?,?,?)",
            ("anime", "/tmp/Anime", "anime"))
        cursor = self.repo.connection.execute(
            "INSERT INTO titles(library_type,title_key,title,display_title,kind) VALUES(?,?,?,?,?)",
            ("anime", "series", "Series", "Series", "series"))
        title_id = cursor.lastrowid
        first = self.repo.connection.execute(
            "INSERT INTO episodes(title_id,season_number,episode_number) VALUES(?,?,?)",
            (title_id, 1, 1)).lastrowid
        second = self.repo.connection.execute(
            "INSERT INTO episodes(title_id,season_number,episode_number) VALUES(?,?,?)",
            (title_id, 1, 2)).lastrowid
        for path, episode in (("a.mkv", first), ("a-copy.mkv", first), ("b.mkv", second)):
            self.repo.connection.execute(
                """INSERT INTO media_files(location_id,relative_path,episode_id,file_size,modified_ns)
                   VALUES('anime',?,?,1,1)""", (path, episode))
        counts = self.repo.storage_library_counts()
        self.assertEqual(counts["anime"], {"titles": 1, "episodes": 2})
        self.repo.save_storage_snapshot(ROOT, {
            "nodes": [], "apparent_bytes": 13, "files": 1, "disk_total": 100,
            "disk_free": 50, "per_library": counts,
        }, "2026-12-19T10:00:00+00:00")
        self.repo.close()

        self.index.unlink()
        rebuilt = LibraryRepository(self.index, self.user)
        try:
            rows = rebuilt.storage_snapshots(ROOT)
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0]["payload"]["per_library"]["anime"],
                             {"titles": 1, "episodes": 2})
        finally:
            rebuilt.close()

    def test_user_schema_upgrade_preserves_existing_user_rows(self):
        self.repo.user_connection.execute(
            "INSERT INTO favorites(library_type,title_key) VALUES('anime','saved')")
        self.repo.user_connection.commit()
        self.repo.close()
        connection = sqlite3.connect(self.user)
        try:
            connection.execute("DROP INDEX user_storage_snapshots_day_idx")
            connection.execute("DROP INDEX user_storage_snapshots_root_time_idx")
            connection.execute("DROP TABLE storage_snapshots")
            connection.execute("PRAGMA user_version=7")
            connection.commit()
        finally:
            connection.close()

        migrated = LibraryRepository(self.index, self.user)
        try:
            self.assertEqual(migrated.user_connection.execute("PRAGMA user_version").fetchone()[0],
                             USER_SCHEMA_VERSION)
            self.assertEqual(migrated.user_connection.execute(
                "SELECT COUNT(*) FROM storage_snapshots").fetchone()[0], 0)
            self.assertEqual(migrated.user_connection.execute(
                "SELECT COUNT(*) FROM favorites WHERE title_key='saved'").fetchone()[0], 1)
        finally:
            migrated.close()


class StorageHistoryCalculationTests(unittest.TestCase):
    def test_selected_window_delta_and_sparkline_values(self):
        now = datetime(2026, 12, 19, 12, tzinfo=timezone.utc)
        first = snapshot(now - timedelta(days=30), 10 * 1024**3, 2)
        middle = snapshot(now - timedelta(days=7), 11 * 1024**3, 3)
        latest = snapshot(now, 12 * 1024**3, 4)
        history = [first, middle, latest]
        selected = snapshots_in_window(history, 30, now)
        deltas = deltas_for_top_level(selected, ROOT, 30, now)
        self.assertIn("+", deltas[f"{ROOT}/Main"])
        self.assertIn("in 30 days", deltas[f"{ROOT}/Main"])
        self.assertEqual(sparkline_values(history, 7, now), [11 * 1024**3 + 3, 12 * 1024**3 + 4])

    def test_stale_threshold_and_insufficient_history(self):
        now = datetime(2026, 12, 19, 12, tzinfo=timezone.utc)
        recent = snapshot(now - timedelta(hours=24), 10)
        self.assertFalse(snapshot_is_stale([recent], ROOT, now))
        self.assertTrue(snapshot_is_stale([snapshot(now - timedelta(hours=24, seconds=1), 10)], ROOT, now))
        self.assertTrue(snapshot_is_stale([recent], "/other", now))
        self.assertEqual(deltas_for_top_level([recent], ROOT, 30, now), {})
        self.assertEqual(sparkline_values([recent], 30, now), [10])
        self.assertTrue(last_scanned_label(recent["taken_at"]).startswith("Storage scanned · "))


if __name__ == "__main__":
    unittest.main()

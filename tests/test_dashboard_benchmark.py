"""Benchmark snapshot safety and coverage of the real page data paths."""
import importlib.util
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

import test_progress as fixtures

SCRIPT = Path(__file__).resolve().parents[1] / "scripts/benchmark_dashboard.py"
spec = importlib.util.spec_from_file_location("dashboard_benchmark", SCRIPT)
benchmark = importlib.util.module_from_spec(spec)
spec.loader.exec_module(benchmark)


class DashboardBenchmarkTests(unittest.TestCase):
    def test_snapshot_reads_committed_wal_and_source_is_read_only(self):
        with tempfile.TemporaryDirectory() as temporary:
            source = Path(temporary) / "live.db"
            target = Path(temporary) / "snapshot.db"
            with sqlite3.connect(source) as writer:
                self.addCleanup(writer.close)
                writer.execute("PRAGMA journal_mode=WAL")
                writer.execute("PRAGMA wal_autocheckpoint=0")
                writer.execute("CREATE TABLE sample(value)")
                writer.execute("INSERT INTO sample VALUES(7)")
                writer.commit()
                original_connect = sqlite3.connect

                def connect(database, **kwargs):
                    connection = original_connect(database, **kwargs)
                    if isinstance(database, str) and database.startswith("file:"):
                        self.assertEqual(database, source.as_uri() + "?mode=ro")
                        self.assertTrue(kwargs["uri"])
                        with self.assertRaises(sqlite3.OperationalError):
                            connection.execute("INSERT INTO sample VALUES(99)")
                    return connection

                with patch.object(benchmark.sqlite3, "connect", side_effect=connect):
                    benchmark.snapshot_database(source, target)
                with original_connect(target) as copied:
                    self.addCleanup(copied.close)
                    self.assertEqual(copied.execute("SELECT value FROM sample").fetchall(), [(7,)])
                self.assertEqual(writer.execute("SELECT value FROM sample").fetchall(), [(7,)])

    def test_missing_source_is_not_created(self):
        with tempfile.TemporaryDirectory() as temporary:
            source = Path(temporary) / "missing.db"
            with self.assertRaises(sqlite3.OperationalError):
                benchmark.snapshot_database(source, Path(temporary) / "copy.db")
            self.assertFalse(source.exists())

    def test_real_workloads_use_copies_and_preserve_sources_and_ranking(self):
        fixture = fixtures.ProgressTests()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        title, media, _ = fixture.index("Example")
        fixture.repo.set_title_progress(title, media, position_ms=31000, duration_ms=120000)
        fixture.repo.set_watching(title, True)
        next_title, _, _ = fixture.index("Next")
        fixture.repo.set_watching(next_title, True)
        favorites = fixture.root / "personal_favorites.json"
        favorites.write_text(json.dumps({"favorites": [{"rank": 1, "title": "Example"}]}))
        user = fixture.root / "user.db"
        paths = [fixture.database, user, favorites]
        before = benchmark.signatures(paths)
        original_repository = benchmark.LibraryRepository

        def copied_repository(database):
            self.assertNotEqual(Path(database).resolve(), fixture.database.resolve())
            self.assertNotEqual(Path(database).with_name("user.db").resolve(), user.resolve())
            return original_repository(database)

        with patch.object(benchmark, "LibraryRepository", side_effect=copied_repository):
            result = benchmark.benchmark(fixture.database, user, favorites, repeats=2)
        self.assertTrue(result["sources_unchanged"])
        self.assertEqual(benchmark.signatures(paths), before)
        self.assertEqual(result["dataset"]["ranked_entries"], 1)
        rows = {item["name"]: item for item in result["timings"]}
        self.assertEqual(len(rows), 8)
        self.assertEqual(rows["home_personal_favorites"]["result_counts"], {"items": 1})
        self.assertEqual(rows["continue_titles"]["result_counts"], {"items": 1})
        self.assertEqual(rows["up_next_titles"]["result_counts"], {"items": 1})
        self.assertGreater(result["up_next_watch_state_per_title"]["samples"], 0)
        self.assertEqual(rows["favorites_page_load"]["result_counts"]["cards"], 1)
        self.assertEqual(rows["add_title_picker_scan"]["result_counts"], {"items": 1})
        for row in rows.values():
            self.assertGreaterEqual(row["median_ms"], row["min_ms"])
            self.assertLessEqual(row["median_ms"], row["max_ms"])

    def test_queries_cannot_write_to_snapshots(self):
        with tempfile.TemporaryDirectory() as temporary:
            with benchmark.open_snapshot(Path(temporary) / "index.db") as repository:
                for connection in (repository.connection, repository.user_connection):
                    with self.assertRaises(sqlite3.OperationalError):
                        connection.execute("CREATE TABLE forbidden(value)")

    def test_rejects_zero_repeats(self):
        with self.assertRaisesRegex(ValueError, "at least 1"):
            benchmark.benchmark(Path("unused"), Path("unused"), Path("unused"), repeats=0)

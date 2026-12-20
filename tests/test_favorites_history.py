"""Read-only Personal Favorites history and rank changes."""
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import seru.favorites as store


class FavoritesHistoryTests(unittest.TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory(prefix="seru-favorites-history-")
        self.addCleanup(self.temp.cleanup)
        root = Path(self.temp.name)
        self.legacy = root / "installed" / "personal_favorites_history.json"
        self.legacy.parent.mkdir()
        self.user = root / "data" / "seru" / self.legacy.name
        self.env = patch.dict(os.environ, {"XDG_DATA_HOME": str(root / "data")})
        self.env.start()
        self.addCleanup(self.env.stop)
        self.paths = patch.multiple(store, _LEGACY_HISTORY_PATH=self.legacy,
                                    _LEGACY_FAVORITES_PATH=root / "missing.json")
        self.paths.start()
        self.addCleanup(self.paths.stop)

    def write_history(self, document, path=None):
        target = path or self.legacy
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(json.dumps(document), encoding="utf-8")

    def test_sessions_changes_and_rank_history_are_newest_first(self):
        self.write_history({"sessions": [
            {"id": "first", "date": "2026-01-01", "before": ["Alpha", "Beta"],
             "after": ["Beta", "Gamma", "Alpha"]},
            {"id": "second", "date": "2026-01-02", "before": ["Beta", "Gamma", "Alpha"],
             "after": ["Alpha", "Gamma", "Delta"]},
        ], "dropped": []})
        records = store.sessions()
        self.assertEqual([item["id"] for item in records], ["second", "first"])
        self.assertEqual(records[0]["entered"], [
            {"title": "Delta", "before_rank": None, "after_rank": 3}])
        self.assertEqual(records[0]["moved"], [
            {"title": "Alpha", "before_rank": 3, "after_rank": 1}])
        self.assertEqual(records[0]["dropped"], [
            {"title": "Beta", "before_rank": 1, "after_rank": None}])
        self.assertEqual(store.rank_history("beta", records), [
            {"id": "second", "date": "2026-01-02", "rank": None, "available": True},
            {"id": "first", "date": "2026-01-01", "rank": 1, "available": True}])
        self.assertEqual(store.rank_history("Alpha", records)[1]["rank"], 3)

    def test_empty_and_legacy_reads_never_create_or_change_files(self):
        self.assertEqual(store.sessions(), [])
        self.assertFalse(self.user.parent.exists())
        self.write_history({"sessions": [{"before": [], "after": ["Title"]}]})
        before = self.legacy.stat().st_mtime_ns, self.legacy.read_bytes()
        self.assertEqual(len(store.sessions()), 1)
        self.assertEqual(store.rank_history("Title")[0]["rank"], 1)
        self.assertEqual((self.legacy.stat().st_mtime_ns, self.legacy.read_bytes()), before)
        self.assertFalse(self.user.parent.exists())

    def test_user_copy_wins_without_modifying_either_file(self):
        self.write_history({"sessions": [{"before": [], "after": ["Legacy"]}]})
        self.write_history({"sessions": [{"before": [], "after": ["User"]}]}, self.user)
        before = [(p.stat().st_mtime_ns, p.read_bytes()) for p in (self.legacy, self.user)]
        self.assertEqual(store.sessions()[0]["after"], ["User"])
        self.assertEqual([(p.stat().st_mtime_ns, p.read_bytes())
                          for p in (self.legacy, self.user)], before)

    def test_malformed_history_is_reported_instead_of_appearing_empty(self):
        for content in ("not-json", "[]", '{"sessions": 1}',
                        '{"sessions": [{"before": [], "after": [1]}]}',
                        '{"sessions": [], "dropped": [{}]}'):
            with self.subTest(content=content):
                self.legacy.write_text(content, encoding="utf-8")
                with self.assertRaises(store.FavoritesHistoryError):
                    store.sessions()
                self.assertEqual(self.legacy.read_text(encoding="utf-8"), content)
        self.legacy.write_bytes(b"\xff")
        with self.assertRaises(store.FavoritesHistoryError):
            store.sessions()
        self.assertEqual(self.legacy.read_bytes(), b"\xff")

    def test_legacy_before_only_session_is_readable_without_inventing_a_result(self):
        self.write_history({"sessions": [{"before": ["Title"]}]})
        records = store.sessions()
        self.assertTrue(records[0]["incomplete"])
        self.assertIsNone(records[0]["after"])
        self.assertEqual(store.rank_history("Title", records)[0]["available"], False)

    def test_duplicate_names_are_counted_by_occurrence(self):
        self.write_history({"sessions": [{"before": ["Same", "Same", "Other"],
                                         "after": ["Same", "Other"]}]})
        record = store.sessions()[0]
        self.assertEqual(record["dropped"][0]["before_rank"], 2)
        self.assertEqual(record["moved"][0]["title"], "Other")


if __name__ == "__main__":
    unittest.main()

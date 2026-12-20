"""Restore previews preserve metadata and disclose missing historical entries."""
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from seru import favorites as store
from seru.favorites_restore import prepare_restore, restore_preview, verify_preview


class RestorePreviewTests(unittest.TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory(prefix="seru-favorites-restore-")
        self.addCleanup(self.temp.cleanup)
        root = Path(self.temp.name)
        self.legacy_favorites = root / "installed" / "favorites.json"
        self.legacy_history = root / "installed" / "history.json"
        self.legacy_favorites.parent.mkdir()
        self.env = patch.dict(os.environ, {"XDG_DATA_HOME": str(root / "data")})
        self.env.start()
        self.addCleanup(self.env.stop)
        self.paths = patch.multiple(store, _LEGACY_FAVORITES_PATH=self.legacy_favorites,
                                    _LEGACY_HISTORY_PATH=self.legacy_history)
        self.paths.start()
        self.addCleanup(self.paths.stop)

    def write(self, favorites, sessions, dropped=()):
        self.legacy_favorites.write_text(json.dumps({"favorites": favorites}), encoding="utf-8")
        self.legacy_history.write_text(json.dumps({"sessions": sessions, "dropped": list(dropped)}),
                                       encoding="utf-8")

    def test_full_snapshot_preserves_aliases_and_arbitrary_entry_keys(self):
        entry = {"title": "Alpha", "rank": 8, "aliases": ["A"], "notes": {"why": "good"},
                 "library_type": "anime"}
        self.write([], [{"before": [], "after": ["Alpha"], "after_entries": [entry]}])
        before = self.legacy_history.stat().st_mtime_ns
        preview = prepare_restore(0)
        self.assertFalse(preview.legacy)
        self.assertEqual(preview.entries, [{**entry, "rank": 1}])
        self.assertEqual(preview.warnings, [])
        self.assertEqual(self.legacy_history.stat().st_mtime_ns, before)
        verify_preview(preview)

    def test_old_snapshot_reconstructs_available_entries_and_discloses_gaps(self):
        self.write([{"rank": 1, "title": "Current", "aliases": ["Alias"], "note": "kept"}],
                   [{"before": [], "after": ["Dropped", "Unknown", "Current"]}],
                   [{"entry": {"title": "Dropped", "notes": "saved"}}])
        preview = prepare_restore(0)
        self.assertTrue(preview.legacy)
        self.assertEqual(preview.entries, [
            {"rank": 1, "title": "Dropped", "notes": "saved"},
            {"rank": 2, "title": "Unknown"},
            {"rank": 3, "title": "Current", "aliases": ["Alias"], "note": "kept"}])
        self.assertEqual(preview.warnings, [{"rank": 2, "title": "Unknown", "reason": "missing"}])

    def test_ambiguous_legacy_title_is_not_assigned_the_wrong_library(self):
        self.write([{"rank": 1, "title": "Same", "library_type": "anime"},
                    {"rank": 2, "title": "Same", "library_type": "movies"}],
                   [{"before": [], "after": ["Same"]}])
        preview = prepare_restore(0)
        self.assertEqual(preview.entries, [{"rank": 1, "title": "Same"}])
        self.assertEqual(preview.warnings[0]["reason"], "ambiguous")

    def test_legacy_title_matches_a_saved_alias_when_unambiguous(self):
        self.write([{"rank": 1, "title": "Current Name", "aliases": ["Old Name"],
                     "note": "kept"}], [{"before": [], "after": ["Old Name"]}])
        preview = prepare_restore(0)
        self.assertEqual(preview.entries[0]["title"], "Current Name")
        self.assertEqual(preview.entries[0]["note"], "kept")
        self.assertEqual(preview.warnings, [])

    def test_restore_migrates_legacy_and_undo_restores_exact_crlf_bytes(self):
        self.write([{"rank": 1, "title": "Current", "aliases": ["Alias"]}],
                   [{"before": [], "after": ["Earlier"],
                     "after_entries": [{"rank": 1, "title": "Earlier", "note": "saved"}]}])
        for path in (self.legacy_favorites, self.legacy_history):
            path.write_bytes(path.read_bytes().replace(b"{", b"{\r\n", 1) + b"\r\n")
        originals = [path.read_bytes() for path in (self.legacy_favorites, self.legacy_history)]
        preview = prepare_restore(0)
        snapshot = restore_preview(preview)
        target_favorite, target_history = store._user_favorites_path(), store._history_path()
        result = json.loads(target_history.read_bytes())["sessions"][-1]
        self.assertEqual(result["before_entries"][0]["aliases"], ["Alias"])
        self.assertEqual(result["after_entries"][0]["note"], "saved")
        self.assertEqual(json.loads(target_favorite.read_bytes())["favorites"][0]["title"], "Earlier")
        store.restore_favorites(snapshot)
        self.assertEqual([target_favorite.read_bytes(), target_history.read_bytes()], originals)

    def test_failed_history_write_rolls_back_ranking_bytes(self):
        self.write([{"rank": 1, "title": "Current"}],
                   [{"before": [], "after": ["Earlier"]}])
        preview = prepare_restore(0)
        real_write = store._write_text
        def fail_history(text, path=None):
            if path == store._history_path():
                raise store.FavoritesEditError("test failure")
            return real_write(text, path)
        with patch.object(store, "_write_text", side_effect=fail_history):
            with self.assertRaisesRegex(store.FavoritesEditError, "ranking was restored"):
                restore_preview(preview)
        self.assertEqual(store._user_favorites_path().read_bytes(), preview.favorites_bytes)
        self.assertEqual(store._history_path().read_bytes(), preview.history_bytes)

    def test_ordinary_edits_save_full_entries_across_a_coalesced_session(self):
        self.write([{"rank": 1, "title": "Current", "aliases": ["Alias"],
                     "note": {"reason": "favorite"}}], [])
        store.begin_session()
        self.addCleanup(store.end_session)
        store.add_favorite("Added", 1)
        store.move_favorite(2, "Current", 1)
        history = json.loads(store._history_path().read_text(encoding="utf-8"))
        self.assertEqual(len(history["sessions"]), 1)
        session = history["sessions"][0]
        self.assertEqual(session["before_entries"], [
            {"rank": 1, "title": "Current", "aliases": ["Alias"],
             "note": {"reason": "favorite"}}])
        self.assertEqual([entry["title"] for entry in session["after_entries"]],
                         ["Current", "Added"])
        self.assertEqual(session["after_entries"][0]["aliases"], ["Alias"])
        preview = prepare_restore(0)
        self.assertFalse(preview.legacy)
        self.assertEqual(preview.entries[0]["note"], {"reason": "favorite"})

    def test_restore_breaks_active_edit_session_so_following_edits_get_new_history(self):
        self.write([{"rank": 1, "title": "Current"}],
                   [{"before": [], "after": ["Earlier"]}])
        store.begin_session()
        self.addCleanup(store.end_session)
        store.add_favorite("Added")
        original_id = json.loads(store._history_path().read_text())["sessions"][-1]["id"]
        restore_preview(prepare_restore(0))
        store.add_favorite("Another")
        records = json.loads(store._history_path().read_text())["sessions"]
        self.assertEqual(len(records), 4)
        self.assertNotEqual(original_id, records[-1]["id"])
        self.assertNotEqual(records[-2]["id"], records[-1]["id"])
        self.assertEqual(records[-2]["after"], ["Earlier"])

    def test_migration_race_rejects_preview_without_overwriting_changed_copy(self):
        self.write([{"rank": 1, "title": "Current"}],
                   [{"before": [], "after": ["Earlier"]}])
        preview = prepare_restore(0)
        original_migrate = store._migrate_legacy_data
        def competing_writer():
            original_migrate()
            store._user_favorites_path().write_text('{"favorites": []}', encoding="utf-8")
        with patch.object(store, "_migrate_legacy_data", side_effect=competing_writer):
            with self.assertRaisesRegex(store.FavoritesEditError, "changed"):
                restore_preview(preview)
        self.assertEqual(store._user_favorites_path().read_text(), '{"favorites": []}')

    def test_changed_bytes_or_new_user_copy_make_preview_stale(self):
        self.write([], [{"before": [], "after": ["Title"]}])
        preview = prepare_restore(0)
        self.legacy_favorites.write_text('{"favorites": []}\n', encoding="utf-8")
        with self.assertRaises(store.FavoritesEditError):
            verify_preview(preview)
        preview = prepare_restore(0)
        user = store._user_favorites_path()
        user.parent.mkdir(parents=True)
        user.write_bytes(self.legacy_favorites.read_bytes())
        with self.assertRaises(store.FavoritesEditError):
            verify_preview(preview)

    def test_displayed_session_must_still_match_its_original_file_index(self):
        original = {"id": "original", "before": [], "after": ["Original"]}
        self.write([], [original])
        displayed = store.sessions()[0]
        self.write([], [{"id": "inserted", "before": [], "after": ["Other"]}, original])
        with self.assertRaisesRegex(store.FavoritesEditError, "session changed"):
            prepare_restore(0, displayed)
        self.assertEqual(prepare_restore(1, displayed).entries[0]["title"], "Original")

    def test_bad_or_incomplete_snapshot_cannot_be_restored(self):
        for record in ({"before": []},
                       {"before": [], "after": ["A"], "after_entries": [{"title": "B"}]}):
            with self.subTest(record=record):
                self.write([], [record])
                with self.assertRaises(store.FavoritesEditError):
                    prepare_restore(0)


if __name__ == "__main__":
    unittest.main()

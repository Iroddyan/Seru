"""Personal Favorites notes, recovery from removal, and undo safety."""
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from seru import favorites as store


class FavoriteNotesTests(unittest.TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory(prefix="seru-favorites-notes-")
        self.addCleanup(self.temp.cleanup)
        root = Path(self.temp.name)
        self.env = patch.dict(os.environ, {"XDG_DATA_HOME": str(root / "data")})
        self.env.start()
        self.addCleanup(self.env.stop)
        self.paths = patch.multiple(store, _LEGACY_FAVORITES_PATH=root / "favorites.json",
                                    _LEGACY_HISTORY_PATH=root / "history.json")
        self.paths.start()
        self.addCleanup(self.paths.stop)
        self.favorite_path = store._user_favorites_path()
        self.history_path = store._history_path()
        self.favorite_path.parent.mkdir(parents=True)
        self.favorite_path.write_bytes(b'{\r\n "favorites": [{"rank": 1, "title": "Alpha", '
                                       b'"aliases": ["A"], "unknown": {"keep": true}}, '
                                       b'{"rank": 2, "title": "Beta"}], "extra": 7}\r\n')
        self.history_path.write_bytes(b'{\r\n "sessions": [], "dropped": []}\r\n')
        store.favorites.cache_clear()
        self.addCleanup(store.favorites.cache_clear)
        self.addCleanup(store.end_session)

    def test_note_backup_undo_clear_and_no_history_change(self):
        favorite_before = self.favorite_path.read_bytes()
        history_before = self.history_path.read_bytes()
        snapshot = store.set_note(1, "Alpha", "  Why I like it  ")
        self.assertEqual(store.favorites()[0]["note"], "Why I like it")
        self.assertEqual(self.favorite_path.with_name(self.favorite_path.name + ".bak").read_bytes(),
                         favorite_before)
        self.assertEqual(self.history_path.read_bytes(), history_before)
        store.restore_favorites(snapshot)
        self.assertEqual(self.favorite_path.read_bytes(), favorite_before)
        self.assertEqual(self.history_path.read_bytes(), history_before)
        store.set_note(1, "Alpha", "Remember this")
        self.assertIsNone(store.set_note(1, "Alpha", "Remember this"))
        clear = store.set_note(1, "Alpha", "  ")
        self.assertNotIn("note", store.favorites()[0])
        store.restore_favorites(clear)
        self.assertEqual(store.favorites()[0]["note"], "Remember this")

    def test_notes_survive_move_remove_and_add_back_with_unknown_keys(self):
        store.set_note(1, "Alpha", "A note")
        store.move_favorite(1, "Alpha", 2)
        removal = store.remove_favorite(2, "Alpha")
        self.assertEqual(removal.dropped, ())
        self.assertEqual([entry["title"] for entry in store.dropped_off()], ["Alpha"])
        history = json.loads(self.history_path.read_text(encoding="utf-8"))
        self.assertEqual(history["dropped"][0]["entry"]["note"], "A note")
        store.add_favorite("Alpha")
        restored = store.favorites()[1]
        self.assertEqual(restored["note"], "A note")
        self.assertEqual(restored["aliases"], ["A"])
        self.assertEqual(restored["unknown"], {"keep": True})
        self.assertEqual(store.dropped_off(), [])

    def test_remove_undo_restores_both_files_byte_for_byte(self):
        originals = self.favorite_path.read_bytes(), self.history_path.read_bytes()
        snapshot = store.remove_favorite(1, "Alpha")
        store.restore_favorites(snapshot)
        self.assertEqual((self.favorite_path.read_bytes(), self.history_path.read_bytes()), originals)

    def test_malformed_history_blocks_removal_without_changing_ranking(self):
        self.history_path.write_text("invalid JSON", encoding="utf-8")
        before = self.favorite_path.read_bytes()
        with self.assertRaisesRegex(store.FavoritesEditError, "preserve"):
            store.remove_favorite(1, "Alpha")
        self.assertEqual(self.favorite_path.read_bytes(), before)
        self.assertEqual(self.history_path.read_text(), "invalid JSON")

    def test_failed_history_write_rolls_back_removal(self):
        before = self.favorite_path.read_bytes(), self.history_path.read_bytes()
        real_write = store._write_text
        def fail_history(text, path=None):
            if path == self.history_path:
                raise store.FavoritesEditError("test failure")
            return real_write(text, path)
        with patch.object(store, "_write_text", side_effect=fail_history):
            with self.assertRaisesRegex(store.FavoritesEditError, "ranking was restored"):
                store.remove_favorite(1, "Alpha")
        self.assertEqual((self.favorite_path.read_bytes(), self.history_path.read_bytes()), before)

    def test_note_only_edit_does_not_coalesce_or_remove_an_active_ranking_session(self):
        store.begin_session()
        store.move_favorite(1, "Alpha", 2)
        before = self.history_path.read_bytes()
        store.set_note(2, "Alpha", "A note")
        self.assertEqual(self.history_path.read_bytes(), before)
        self.assertEqual(len(json.loads(before)["sessions"]), 1)

    def test_stale_or_oversized_note_is_rejected(self):
        before = self.favorite_path.read_bytes()
        with self.assertRaises(store.FavoritesEditError):
            store.set_note(1, "Different", "note")
        with self.assertRaises(store.FavoritesEditError):
            store.set_note(1, "Alpha", "x" * (store.MAX_NOTE_LENGTH + 1))
        self.assertEqual(self.favorite_path.read_bytes(), before)

    def test_concurrent_note_change_is_not_overwritten(self):
        store.set_note(1, "Alpha", "newer note")
        before = self.favorite_path.read_bytes()
        with self.assertRaisesRegex(store.FavoritesEditError, "note changed"):
            store.set_note(1, "Alpha", "older editor", expected_note="old note")
        self.assertEqual(self.favorite_path.read_bytes(), before)

    def test_alias_collision_does_not_erase_removed_notes_on_later_edits(self):
        self.favorite_path.write_text(json.dumps({"favorites": [
            {"rank": 1, "title": "Alpha", "aliases": ["Beta"], "note": "do not lose"},
            {"rank": 2, "title": "Beta"}]}), encoding="utf-8")
        store.favorites.cache_clear()
        store.remove_favorite(1, "Alpha")
        store.add_favorite("Gamma")
        saved = json.loads(self.history_path.read_text())["dropped"]
        self.assertEqual(saved[0]["entry"]["note"], "do not lose")
        self.assertEqual([entry["title"] for entry in store.dropped_off()], ["Alpha"])
        store.remove_favorite(1, "Beta")
        store.add_favorite("Alpha")
        self.assertEqual(store.favorites()[-1]["note"], "do not lose")

    def test_ambiguous_alias_never_selects_arbitrary_saved_metadata(self):
        self.favorite_path.write_text('{"favorites": []}', encoding="utf-8")
        self.history_path.write_text(json.dumps({"sessions": [], "dropped": [
            {"entry": {"title": "Alpha", "aliases": ["Shared"], "note": "first"}},
            {"entry": {"title": "Other", "aliases": ["Shared"], "note": "second"}}]}),
            encoding="utf-8")
        store.favorites.cache_clear()
        before = self.favorite_path.read_bytes(), self.history_path.read_bytes()
        with self.assertRaisesRegex(store.FavoritesEditError, "ambiguous"):
            store.add_favorite("Shared")
        self.assertEqual((self.favorite_path.read_bytes(), self.history_path.read_bytes()), before)
        store.add_favorite("Alpha")
        self.assertEqual(store.favorites()[0]["note"], "first")

    def test_unambiguous_alias_can_recover_the_saved_entry(self):
        store.set_note(1, "Alpha", "kept")
        store.remove_favorite(1, "Alpha")
        store.add_favorite("A")
        self.assertEqual(store.favorites()[-1]["title"], "Alpha")
        self.assertEqual(store.favorites()[-1]["note"], "kept")


if __name__ == "__main__":
    unittest.main()

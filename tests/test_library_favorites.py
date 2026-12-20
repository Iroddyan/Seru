"""Per-library rankings retain the existing global ranking and unrelated data."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from seru.favorites import FavoritesEditError, add_favorite, restore_favorites
from seru.library_favorites import library_lists, save_library_list


class LibraryFavoritesTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="seru-library-top-")
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / "personal_favorites.json"
        self.path.write_text(json.dumps({"favorites": [{"rank": 1, "title": "Overall", "note": "keep"}],
                                         "other": {"preserve": True}}), encoding="utf-8")
        self.env = patch.dict("os.environ", {"XDG_DATA_HOME": self.temp.name})
        self.env.start()
        self.addCleanup(self.env.stop)
        self.path.parent.joinpath("seru").mkdir()
        self.path.rename(self.path.parent / "seru" / self.path.name)
        self.path = self.path.parent / "seru" / self.path.name

    def test_independent_lists_preserve_global_and_other_fields(self):
        anime = [{"title": "Shared", "title_key": "shared"}]
        movies = [{"title": "Shared", "title_key": "shared"}]
        save_library_list("anime", anime, [])
        save_library_list("movies", movies, [])
        self.assertEqual(library_lists()["anime"], anime)
        self.assertEqual(library_lists()["movies"], movies)
        saved = json.loads(self.path.read_text(encoding="utf-8"))
        self.assertEqual(saved["favorites"][0]["note"], "keep")
        self.assertEqual(saved["other"], {"preserve": True})
        self.assertTrue(self.path.with_name(self.path.name + ".bak").exists())

    def test_stale_and_duplicate_updates_leave_saved_data_alone(self):
        first = [{"title": "One", "title_key": "one"}]
        save_library_list("tv", first, [])
        with self.assertRaises(FavoritesEditError):
            save_library_list("tv", [], [])
        with self.assertRaises(FavoritesEditError):
            save_library_list("tv", first * 2, first)
        self.assertEqual(library_lists()["tv"], first)

    def test_malformed_existing_lists_are_not_overwritten(self):
        original = self.path.read_text(encoding="utf-8")
        document = json.loads(original)
        document["library_lists"] = {"anime": "bad"}
        self.path.write_text(json.dumps(document), encoding="utf-8")
        before = self.path.read_text(encoding="utf-8")
        with self.assertRaises(FavoritesEditError):
            save_library_list("anime", [], [])
        self.assertEqual(self.path.read_text(encoding="utf-8"), before)

    def test_undo_global_edit_preserves_later_library_list_edits(self):
        snapshot = add_favorite("Another")
        save_library_list("anime", [{"title": "One", "title_key": "one"}], [])
        restore_favorites(snapshot)
        document = json.loads(self.path.read_text(encoding="utf-8"))
        self.assertEqual([entry["title"] for entry in document["favorites"]], ["Overall"])
        self.assertEqual(document["library_lists"]["anime"][0]["title"], "One")

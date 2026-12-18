"""M7 user-data migration, year grouping, and storage availability checks."""
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import seru.favorites as favorite_store
from seru.library.availability import expected_mountpoint, path_available
from seru.library.watcher import LibraryWatcher
from seru.presentation.wording import UNKNOWN_YEAR
from seru.ui.years import _year_counts


class PersonalFavoritesStorageTests(unittest.TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory(prefix="seru-m7-favorites-")
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name)
        self.legacy_favorites = self.base / "installed" / "personal_favorites.json"
        self.legacy_history = self.base / "installed" / "personal_favorites_history.json"
        self.legacy_favorites.parent.mkdir()
        self.legacy_favorites.write_text(
            json.dumps({"favorites": [{"rank": 1, "title": "Legacy Favorite"}]}),
            encoding="utf-8")
        self.legacy_history.write_text(json.dumps({"sessions": [], "dropped": []}),
                                       encoding="utf-8")
        self.paths = patch.multiple(
            favorite_store,
            _LEGACY_FAVORITES_PATH=self.legacy_favorites,
            _LEGACY_HISTORY_PATH=self.legacy_history,
        )
        self.paths.start()
        self.addCleanup(self.paths.stop)
        self.env = patch.dict(os.environ, {"XDG_DATA_HOME": str(self.base / "data")})
        self.env.start()
        self.addCleanup(self.env.stop)
        favorite_store.favorites.cache_clear()
        self.addCleanup(favorite_store.favorites.cache_clear)

    def test_valid_list_and_history_migrate_once_with_backups_and_edits_use_user_copy(self):
        self.assertEqual([item["title"] for item in favorite_store.favorites()], ["Legacy Favorite"])
        target = self.base / "data" / "seru"
        favorite_path = target / "personal_favorites.json"
        history_path = target / "personal_favorites_history.json"
        self.assertTrue(favorite_path.is_file())
        self.assertTrue(history_path.is_file())
        self.assertTrue((target / "personal_favorites.json.legacy.bak").is_file())
        self.assertTrue((target / "personal_favorites_history.json.legacy.bak").is_file())
        self.assertEqual(favorite_store.add_favorite("New Favorite").warning, "")
        self.assertIn("New Favorite", favorite_path.read_text(encoding="utf-8"))
        self.assertIn('"sessions"', history_path.read_text(encoding="utf-8"))
        self.assertIn("Legacy Favorite", self.legacy_favorites.read_text(encoding="utf-8"))

    def test_existing_user_copy_wins_and_invalid_legacy_is_never_overwritten(self):
        target = self.base / "data" / "seru" / "personal_favorites.json"
        target.parent.mkdir(parents=True)
        target.write_text(json.dumps({"favorites": [{"rank": 1, "title": "User Copy"}]}),
                          encoding="utf-8")
        self.assertEqual(favorite_store.favorites()[0]["title"], "User Copy")
        self.assertEqual(json.loads(self.legacy_favorites.read_text(encoding="utf-8"))
                         ["favorites"][0]["title"], "Legacy Favorite")

        favorite_store.favorites.cache_clear()
        target.unlink()
        self.legacy_favorites.write_text("not-json", encoding="utf-8")
        self.assertEqual(favorite_store.favorites(), [])
        with self.assertRaises(favorite_store.FavoritesEditError):
            favorite_store.add_favorite("Must Not Replace Legacy")
        self.assertEqual(self.legacy_favorites.read_text(encoding="utf-8"), "not-json")


class M7BrowsingAndAvailabilityTests(unittest.TestCase):
    def test_year_groups_use_resolved_values_and_count_per_library_title(self):
        class Repository:
            def __init__(self, _path):
                self.closed = False

            def list_anime(self, library_type, **_kwargs):
                records = {
                    "anime": [
                        {"title_key": "same", "release_year": SimpleNamespace(label="2020")},
                        {"title_key": "unknown", "release_year": SimpleNamespace(label=UNKNOWN_YEAR)},
                    ],
                    "movies": [
                        {"title_key": "same", "release_year": SimpleNamespace(label="2020")},
                        {"title_key": "same", "release_year": SimpleNamespace(label="2020")},
                    ],
                }
                return records.get(library_type, [])

            def close(self):
                self.closed = True

        with (patch("seru.ui.years.LibraryRepository", Repository),
              patch("seru.ui.years.LIBRARY_TYPES", ("anime", "movies"))):
            counts = _year_counts(Path("unused.db"))
        self.assertEqual(counts, {"2020": 2, UNKNOWN_YEAR: 1})

    def test_mount_presence_prevents_scanning_a_directory_under_an_unmounted_drive(self):
        with TemporaryDirectory(prefix="seru-m7-mount-") as temporary:
            root = Path(temporary) / "Theatre" / "Anime"
            root.mkdir(parents=True)
            mount = Path(temporary)
            self.assertFalse(path_available(root, mounts={Path("/")}, expected=mount))
            self.assertTrue(path_available(root, mounts={Path("/"), mount}, expected=mount))

    def test_conventional_mounts_are_not_hidden_by_mounted_parent_directories(self):
        mounts = {Path("/"), Path("/media"), Path("/run/media"), Path("/mnt")}
        self.assertEqual(expected_mountpoint(Path("/mnt/Warehouse/Theatre/Anime"), mounts),
                         Path("/mnt/Warehouse"))
        self.assertEqual(expected_mountpoint(Path("/media/iroddyan/Drive/Theatre"), mounts),
                         Path("/media/iroddyan/Drive"))
        self.assertEqual(expected_mountpoint(Path("/run/media/iroddyan/Drive/Theatre"), mounts),
                         Path("/run/media/iroddyan/Drive"))

    def test_watcher_walk_skips_hidden_and_review_folders(self):
        with TemporaryDirectory(prefix="seru-m7-watcher-") as temporary:
            root = Path(temporary)
            for name in ("Season 1", ".cache", "_Needs Manual Sorting", "_Duplicate Review"):
                (root / name).mkdir()
            available, directories, errors = LibraryWatcher._walk(root)
        self.assertTrue(available)
        self.assertEqual(directories, [root, root / "Season 1"])
        self.assertEqual(errors, [])


if __name__ == "__main__":
    unittest.main()

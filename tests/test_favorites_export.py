"""Personal Favorites exports contain only the requested shareable data."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from seru.favorites_export import serialize_favorites, write_export


class FavoritesExportTests(unittest.TestCase):
    def setUp(self):
        self.entries = [
            {"rank": 3, "title": "星 *Three*", "note": "A [favorite]", "path": "/private/file"},
            {"rank": 1, "title": "One", "aliases": ["private alias"]},
            {"rank": 3, "title": "Duplicate rank"},
        ]

    def test_json_ranks_notes_unicode_and_excluded_internal_fields(self):
        text = serialize_favorites(self.entries, "json")
        self.assertEqual(json.loads(text), {"favorites": [
            {"rank": 1, "title": "One"},
            {"rank": 3, "title": "星 *Three*", "note": "A [favorite]"},
        ]})
        self.assertIn("星", text)
        self.assertNotIn("private", text)

    def test_markdown_preserves_ranks_and_escapes_title_and_note(self):
        text = serialize_favorites(self.entries, "markdown")
        self.assertEqual(text, "# My Top 20\n\n- **#1** One\n"
                               "- **#3** 星 \\*Three\\*\n  - A \\[favorite\\]\n")
        self.assertNotIn("private", text)

    def test_limits_to_twenty_and_rejects_unknown_format(self):
        entries = [{"rank": rank, "title": str(rank)} for rank in range(30, 0, -1)]
        exported = json.loads(serialize_favorites(entries, "json"))["favorites"]
        self.assertEqual([item["rank"] for item in exported], list(range(1, 21)))
        with self.assertRaises(ValueError):
            serialize_favorites(entries, "image")

    def test_atomic_write_failure_keeps_existing_file_and_removes_temporary(self):
        with TemporaryDirectory() as folder:
            path = Path(folder) / "top.md"
            path.write_text("original")
            with patch("seru.favorites_export.os.replace", side_effect=OSError("disk error")):
                with self.assertRaises(OSError):
                    write_export(path, "replacement")
            self.assertEqual(path.read_text(), "original")
            self.assertEqual(list(Path(folder).iterdir()), [path])
            write_export(path, "finished")
            self.assertEqual(path.read_text(), "finished")

    def test_protected_database_and_symlink_are_not_replaced(self):
        with TemporaryDirectory() as folder:
            protected = Path(folder) / "user.db"
            protected.write_text("data")
            link = Path(folder) / "link.json"
            link.symlink_to(protected)
            for path in (protected, link):
                with self.assertRaises(ValueError):
                    write_export(path, "new", protected_paths=[protected])
            self.assertEqual(protected.read_text(), "data")
            self.assertTrue(link.is_symlink())


if __name__ == "__main__":
    unittest.main()

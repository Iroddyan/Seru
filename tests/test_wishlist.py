"""Wishlist survives index rebuilds and upgrades without touching media."""
from pathlib import Path
import sqlite3
import tempfile
import unittest

from seru.database.repository import LibraryRepository
from seru.database.schema import USER_SCHEMA_VERSION
from seru.library.scanner import LibraryScanner


class WishlistTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="seru-wishlist-")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.database = self.root / "index.db"
        self.repo = LibraryRepository(self.database)
        self.addCleanup(lambda: self.repo.close())

    def test_typed_entries_are_normalized_unique_and_library_specific(self):
        self.assertTrue(self.repo.add_wishlist("  Same   Name ", "tv"))
        self.assertFalse(self.repo.add_wishlist("same name", "tv"))
        self.assertTrue(self.repo.add_wishlist("Same Name", "anime"))
        entries = self.repo.wishlist_entries()
        self.assertEqual({(e["library_type"], e["title_key"]) for e in entries},
                         {("tv", "same name"), ("anime", "same name")})
        self.assertTrue(all(not e["in_library"] and e["title_id"] is None for e in entries))
        for title, library in [("  ", "tv"), ("Test", "bad"), (None, "tv")]:
            with self.assertRaises(ValueError):
                self.repo.add_wishlist(title, library)
        self.assertEqual(len(self.repo.wishlist_entries()), 2)

    def test_scan_match_rescan_restart_and_rebuild(self):
        self.repo.add_wishlist("Example", "tv")
        self.repo.add_wishlist("Example", "anime")
        media = self.root / "media" / "Example" / "Example S01E01.mkv"
        media.parent.mkdir(parents=True)
        media.write_bytes(b"fixture media")
        scanner = LibraryScanner(self.repo, self.root / "media", "tv", "tv", probe_metadata=False)
        scanner.scan()
        by_library = {e["library_type"]: e for e in self.repo.wishlist_entries()}
        self.assertTrue(by_library["tv"]["in_library"])
        self.assertIsInstance(by_library["tv"]["title_id"], int)
        self.assertFalse(by_library["anime"]["in_library"])
        scanner.scan()
        self.assertTrue(next(e for e in self.repo.wishlist_entries() if e["library_type"] == "tv")["in_library"])
        self.repo.close()
        self.repo = LibraryRepository(self.database)
        self.assertTrue(next(e for e in self.repo.wishlist_entries() if e["library_type"] == "tv")["in_library"])
        self.repo.close()
        self.database.unlink()
        self.repo = LibraryRepository(self.database)
        self.assertEqual(len(self.repo.wishlist_entries()), 2)
        self.assertTrue(all(not e["in_library"] for e in self.repo.wishlist_entries()))
        LibraryScanner(self.repo, self.root / "media", "tv", "tv", probe_metadata=False).scan()
        self.assertTrue(next(e for e in self.repo.wishlist_entries() if e["library_type"] == "tv")["in_library"])
        self.assertTrue(media.exists())

    def test_remove_restore_preserves_fields_and_never_overwrites_readdition(self):
        self.repo.add_wishlist("Example", "movies")
        original = self.repo.wishlist_entries()[0]
        removed = self.repo.remove_wishlist("movies", "example")
        self.assertEqual(self.repo.wishlist_entries(), [])
        self.assertIsNone(self.repo.remove_wishlist("movies", "example"))
        self.assertTrue(self.repo.restore_wishlist(removed))
        self.assertEqual(self.repo.wishlist_entries()[0], original)
        self.repo.remove_wishlist("movies", "example")
        self.repo.add_wishlist("EXAMPLE", "movies")
        self.assertFalse(self.repo.restore_wishlist(removed))
        self.assertEqual(self.repo.wishlist_entries()[0]["title"], "EXAMPLE")

    def test_remove_snapshots_the_actual_deleted_row_when_another_connection_updates_it(self):
        self.repo.add_wishlist("Example", "movies")
        other = sqlite3.connect(self.root / "user.db")
        self.addCleanup(other.close)
        ran = []

        def update_before_delete(sql):
            if sql.lstrip().upper().startswith("DELETE FROM WISHLIST") and not ran:
                ran.append(True)
                with other:
                    other.execute("UPDATE wishlist SET title=?,created_at=? WHERE library_type=? AND title_key=?",
                                  ("  EXAMPLE  ", "2001-01-01 00:00:00", "movies", "example"))

        self.repo.user_connection.set_trace_callback(update_before_delete)
        try:
            removed = self.repo.remove_wishlist("movies", "example")
        finally:
            self.repo.user_connection.set_trace_callback(None)
        self.assertEqual(ran, [True])
        self.assertEqual(removed["title"], "  EXAMPLE  ")
        self.assertEqual(removed["created_at"], "2001-01-01 00:00:00")
        self.assertTrue(self.repo.restore_wishlist(removed))
        restored = self.repo.wishlist_entries()[0]
        self.assertEqual(restored["title"], "  EXAMPLE  ")
        self.assertEqual(restored["created_at"], "2001-01-01 00:00:00")

    def test_additive_migration_from_v9_preserves_user_data(self):
        self.repo.user_connection.execute("INSERT INTO favorites(library_type,title_key) VALUES('tv','kept')")
        self.repo.user_connection.execute("DROP TABLE wishlist")
        self.repo.user_connection.execute("PRAGMA user_version=9")
        self.repo.user_connection.commit()
        self.repo.close()
        self.repo = LibraryRepository(self.database)
        self.assertEqual(self.repo.user_connection.execute("PRAGMA user_version").fetchone()[0], USER_SCHEMA_VERSION)
        self.assertEqual(self.repo.user_connection.execute("SELECT title_key FROM favorites").fetchone()[0], "kept")
        self.assertTrue(self.repo.add_wishlist("New", "anime"))
        backups = list(self.root.glob("user.db.backup-*"))
        self.assertEqual(len(backups), 1)
        with sqlite3.connect(backups[0]) as backup:
            self.assertEqual(backup.execute("PRAGMA user_version").fetchone()[0], 9)
            self.assertEqual(backup.execute("SELECT title_key FROM favorites").fetchone()[0], "kept")


if __name__ == "__main__":
    unittest.main()

"""User decisions belong to the exact reviewed file, not its filename."""
from pathlib import Path
import os
import sqlite3
import tempfile
import unittest

from seru.database.corrections import correction_for_file, save_file_correction, saved_file_corrections
from seru.database.repository import LibraryRepository
from seru.database.schema import USER_SCHEMA_VERSION
from seru.library.scanner import LibraryScanner


class FileCorrectionTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.base = Path(self.temporary.name)
        self.root = self.base / "tv"
        self.path = self.root / "Uncertain" / "episode.mkv"
        self.path.parent.mkdir(parents=True)
        self.path.write_bytes(b"fixture")
        self.repo = LibraryRepository(self.base / "index.db", self.base / "user.db")
        self.addCleanup(lambda: self.repo.close())
        self.scanner = LibraryScanner(self.repo, self.root, "tv", "tv", probe_metadata=False)
        self.scanner.scan()
        self.issue = self.repo.list_scan_issues()[0]

    def save(self, **kwargs):
        values = {"title": "Correct Show", "item_kind": "episode", "season_number": 2,
                  "episode_number": 5, "episode_end_number": 6}
        values.update(kwargs)
        return save_file_correction(self.repo, self.issue["media_file_id"], **values)

    def test_corrected_item_survives_rescan_and_index_rebuild(self):
        self.save()
        self.scanner.scan()
        self.assertEqual(self.repo.scan_issue_count(), 0)
        row = self.repo.connection.execute(
            "SELECT t.title,e.season_number,e.episode_number,e.episode_end_number FROM titles t JOIN episodes e ON t.title_id=e.title_id"
        ).fetchone()
        self.assertEqual(tuple(row), ("Correct Show", 2, 5, 6))
        self.repo.close()
        (self.base / "index.db").unlink()
        self.repo = LibraryRepository(self.base / "index.db", self.base / "user.db")
        self.scanner = LibraryScanner(self.repo, self.root, "tv", "tv", probe_metadata=False)
        self.scanner.scan()
        self.assertEqual(self.repo.scan_issue_count(), 0)
        self.assertEqual(self.repo.connection.execute("SELECT title FROM titles").fetchone()[0], "Correct Show")

    def test_replacement_at_same_path_does_not_inherit_correction(self):
        self.save()
        self.path.unlink()
        self.path.write_bytes(b"another file")
        self.scanner.scan()
        self.assertEqual(self.repo.scan_issue_count(), 1)
        self.assertIsNone(correction_for_file(self.repo.user_connection, "tv", self.root,
                                             self.path.relative_to(self.root).as_posix(), self.path.stat()))

    def test_same_inode_relocation_works_but_hardlinks_are_not_guessed(self):
        self.save()
        other = self.root / "Other" / "episode.mkv"
        other.parent.mkdir()
        os.link(self.path, other)
        self.assertIsNone(correction_for_file(self.repo.user_connection, "tv", self.root,
                                             other.relative_to(self.root).as_posix(), other.stat()))
        self.path.unlink()
        corrected = correction_for_file(self.repo.user_connection, "tv", self.root,
                                        other.relative_to(self.root).as_posix(), other.stat())
        self.assertEqual(corrected.title, "Correct Show")
        self.scanner.scan()
        self.assertEqual(self.repo.scan_issue_count(), 0)

    def test_changed_file_and_invalid_range_are_rejected(self):
        with self.assertRaisesRegex(ValueError, "last episode"):
            self.save(episode_end_number=3)
        self.path.write_bytes(b"changed since scan")
        with self.assertRaisesRegex(ValueError, "changed since"):
            self.save()
        self.assertEqual(self.repo.scan_issue_count(), 1)

    def test_movie_correction_changes_only_item_kind_not_library(self):
        self.save(item_kind="movie")
        self.scanner.scan()
        row = self.repo.connection.execute(
            "SELECT t.library_type,t.title FROM titles t JOIN movies m ON m.title_id=t.title_id"
        ).fetchone()
        self.assertEqual(tuple(row), ("tv", "Correct Show"))
        self.assertEqual(self.repo.scan_issue_count(), 0)

    def test_saved_correction_can_be_edited_after_review(self):
        self.save()
        self.scanner.scan()
        saved = saved_file_corrections(self.repo)
        self.assertEqual(len(saved), 1)
        save_file_correction(self.repo, saved[0]["media_file_id"], title="Revised Show",
                             item_kind="episode", season_number=1, episode_number=7,
                             expected_file=(str(self.root), saved[0]["relative_path"], saved[0]["expected_identity"]))
        self.scanner.scan()
        self.assertEqual(saved_file_corrections(self.repo)[0]["candidate_title"], "Revised Show")
        self.assertEqual(self.repo.connection.execute("SELECT title FROM titles").fetchone()[0], "Revised Show")

    def test_stale_open_dialog_is_rejected_even_after_rescan(self):
        st = self.path.stat()
        expected = (str(self.root), self.path.relative_to(self.root).as_posix(),
                    (st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns))
        self.path.write_bytes(b"changed")
        self.scanner.scan()
        with self.assertRaisesRegex(ValueError, "since this review"):
            self.save(expected_file=expected)

    def test_v6_user_database_is_backed_up_and_preserved_before_upgrade(self):
        self.repo.user_connection.execute("INSERT INTO favorites(library_type,title_key) VALUES('tv','kept')")
        self.repo.user_connection.execute("DROP TABLE file_corrections")
        self.repo.user_connection.execute("PRAGMA user_version=6")
        self.repo.user_connection.commit()
        self.repo.close()
        self.repo = LibraryRepository(self.base / "index.db", self.base / "user.db")
        self.assertEqual(self.repo.user_connection.execute("PRAGMA user_version").fetchone()[0], USER_SCHEMA_VERSION)
        self.assertEqual(self.repo.user_connection.execute("SELECT title_key FROM favorites").fetchone()[0], "kept")
        self.assertIsNotNone(self.repo.user_connection.execute(
            "SELECT name FROM sqlite_master WHERE name='file_corrections'").fetchone())
        backups = list(self.base.glob("user.db.backup-*"))
        self.assertEqual(len(backups), 1)
        backup = sqlite3.connect(backups[0])
        try:
            self.assertEqual(backup.execute("PRAGMA user_version").fetchone()[0], 6)
            self.assertEqual(backup.execute("SELECT title_key FROM favorites").fetchone()[0], "kept")
            self.assertIsNone(backup.execute("SELECT name FROM sqlite_master WHERE name='file_corrections'").fetchone())
        finally:
            backup.close()


if __name__ == "__main__":
    unittest.main()

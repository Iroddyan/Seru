"""Regression checks for full-root and file watcher scan batches."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from seru.database.corrections import save_file_correction
from seru.database.repository import LibraryRepository
from seru.library.scanner import LibraryScanner


class ScanBatchTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name) / "tv"
        self.root.mkdir()
        self.repo = LibraryRepository(self.root.parent / "index.db")
        self.addCleanup(self.repo.close)
        self.db = self.repo.connection
        self.scanner = LibraryScanner(self.repo, self.root, "tv", "tv", probe_metadata=False)

    def episode(self, number):
        path = self.root / "Example" / "Season 1" / f"Example S01E{number:02}.mkv"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(f"episode {number}".encode())
        return path

    def test_one_cleanup_per_root_no_unchanged_content_writes(self):
        for number in range(1, 41):
            self.episode(number)
        with patch.object(self.repo, "_remove_orphan_items", wraps=self.repo._remove_orphan_items) as clean:
            self.assertTrue(self.scanner.scan().index_changed)
            clean.assert_called_once()
            before = self.db.total_changes
            again = self.scanner.scan()
            self.assertEqual(clean.call_count, 2)
            self.assertEqual((again.errors, again.scanned, again.reused_metadata), (0, 40, 40))
            self.assertFalse(again.index_changed)
            self.assertEqual(self.db.total_changes - before, 1)  # root timestamp only
        self.assertEqual(self.repo.user_connection.execute(
            "SELECT COUNT(*) FROM discovery_episodes").fetchone()[0], 40)

    def test_watcher_batch_removes_old_items_and_publishes_after_cleanup(self):
        removed = [self.episode(1), self.episode(2)]
        self.scanner.scan()
        for path in removed:
            path.unlink()
        added = [self.episode(3), self.episode(4)]
        with patch.object(self.repo, "_remove_orphan_items", wraps=self.repo._remove_orphan_items) as clean:
            result = self.scanner.refresh_paths(set(removed + added))
            clean.assert_called_once()
        self.assertEqual((result.errors, result.scanned, result.stale_removed), (0, 2, 2))
        self.assertTrue(result.index_changed)
        self.assertEqual([r[0] for r in self.db.execute(
            "SELECT episode_number FROM episodes ORDER BY 1")], [3, 4])
        self.assertFalse(self.scanner.refresh_paths(set(added)).index_changed)
        self.assertEqual(self.repo.user_connection.execute(
            "SELECT COUNT(*) FROM discovery_episodes").fetchone()[0], 4)

    def test_existing_index_gets_nonunique_relocation_index_and_preserves_rename(self):
        original = self.episode(1)
        self.scanner.scan()
        self.db.execute("DROP INDEX media_files_relocation_idx")
        self.db.execute("UPDATE media_files SET discovered_at='2000-01-01'")
        self.repo.commit()
        query = "SELECT media_file_id,discovered_at FROM media_files"
        before = tuple(self.db.execute(query).fetchone())
        destination = original.with_name("Renamed S01E01.mkv")
        original.rename(destination)
        result = self.scanner.scan()
        self.assertEqual((result.errors, result.stale_removed, result.reused_metadata), (0, 0, 1))
        self.assertTrue(result.index_changed)
        self.assertEqual(tuple(self.db.execute(query).fetchone()), before)
        self.assertEqual([row[2] for row in self.db.execute(
            "PRAGMA index_info(media_files_relocation_idx)")], ["location_id", "device_id", "inode"])
        self.assertEqual(self.db.execute("PRAGMA user_version").fetchone()[0], 2)

    def test_hardlinks_keep_distinct_paths_and_ambiguous_renames_are_not_guessed(self):
        first = self.episode(1)
        second = first.with_name("Example S01E02.mkv")
        second.hardlink_to(first)
        self.assertEqual(self.scanner.scan().errors, 0)
        self.assertEqual(self.db.execute("SELECT COUNT(*) FROM media_files").fetchone()[0], 2)
        first.unlink()
        third = second.with_name("Example S01E03.mkv")
        second.rename(third)
        result = self.scanner.scan()
        self.assertEqual((result.errors, result.stale_removed), (0, 2))
        self.assertEqual([r[0] for r in self.db.execute("SELECT relative_path FROM media_files")],
                         [third.relative_to(self.root).as_posix()])

    def test_partial_walk_retains_unseen_files_and_finalizes_successful_changes(self):
        first = self.episode(1)
        self.episode(2)
        self.scanner.scan()
        first.write_bytes(b"changed media")
        def partial(on_error):
            yield first
            on_error(PermissionError("inaccessible directory"))
        with patch.object(self.scanner, "_media_files", partial):
            result = self.scanner.scan()
        self.assertEqual((result.errors, result.stale_removed), (1, 0))
        self.assertTrue(result.index_changed)
        self.assertEqual(self.db.execute("SELECT COUNT(*) FROM media_files").fetchone()[0], 2)
        self.assertFalse(self.scanner.scan().index_changed)

    def test_failed_cleanup_rolls_back_and_discovery_does_not_leak(self):
        first = self.episode(1)
        with patch.object(self.repo, "_remove_orphan_items", side_effect=RuntimeError("interrupted")):
            with self.assertRaisesRegex(RuntimeError, "interrupted"):
                self.scanner.scan()
        self.assertFalse(self.db.in_transaction)
        self.assertEqual(self.db.execute("SELECT COUNT(*) FROM media_files").fetchone()[0], 0)
        self.assertEqual(self.repo.user_connection.execute(
            "SELECT COUNT(*) FROM discovery_titles").fetchone()[0], 0)
        first.unlink()
        self.episode(2)
        self.assertEqual(self.scanner.scan().errors, 0)
        self.assertEqual([r[0] for r in self.repo.user_connection.execute(
            "SELECT episode FROM discovery_episodes")], [2])

    def test_unchanged_file_still_applies_correction_and_recomputes_review(self):
        good = self.episode(1)
        unclear = good.with_name("unclear.mkv")
        unclear.write_bytes(b"unknown")
        self.scanner.scan()
        issue, = self.repo.list_scan_issues()
        self.assertFalse(self.scanner.scan().index_changed)
        save_file_correction(self.repo, issue["media_file_id"], title="Another",
                             item_kind="movie")
        result = self.scanner.refresh_paths({unclear})
        self.assertTrue(result.index_changed)
        self.assertEqual(result.errors, 0)
        self.assertEqual(self.repo.scan_issue_count(), 0)
        self.assertEqual(self.db.execute("SELECT SUM(needs_review) FROM titles").fetchone()[0], 0)
        self.assertEqual(self.db.execute("SELECT COUNT(*) FROM episodes").fetchone()[0], 1)
        self.assertEqual(self.db.execute("SELECT COUNT(*) FROM movies").fetchone()[0], 1)
        self.assertFalse(self.scanner.scan().index_changed)
        self.assertEqual(self.db.execute("PRAGMA foreign_key_check").fetchall(), [])

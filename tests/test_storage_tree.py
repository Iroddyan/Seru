"""Theatre disk usage stays separate from media parsing and scanner writes."""
import os
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch

from seru.library.storage_tree import StorageWalkCancelled, StorageWalkError, walk_storage_tree


class StorageTreeTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name) / "Theatre"
        self.root.mkdir()

    @staticmethod
    def write(path: Path, size: int) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"x" * size)

    def test_hidden_files_count_and_deeper_paths_aggregate_at_depth_three(self):
        self.write(self.root / ".root-hidden", 3)
        self.write(self.root / "Main/Watched/Anime/Season 1/episode.mkv", 5)
        self.write(self.root / "Main/Watched/Anime/Season 1/.hidden", 2)
        self.write(self.root / "Main/Trash(Bin)/old.bin", 7)
        self.write(self.root / "Sub/Music Videos/clip.mp4", 11)
        progress = []

        result = walk_storage_tree(self.root, progress=progress.append)
        records = {row["path"]: row for row in result.root.records()}
        anime = records[str(self.root / "Main/Watched/Anime")]
        main = records[str(self.root / "Main")]
        sub = records[str(self.root / "Sub")]

        self.assertEqual(anime["bytes"], 7)
        self.assertEqual(anime["files"], 2)
        self.assertEqual(main["bytes"], 14)
        self.assertEqual(sub["bytes"], 11)
        self.assertEqual(result.root.apparent_bytes, 28)
        self.assertEqual(result.root.files, 5)
        self.assertEqual(result.directories, 8)
        self.assertEqual(progress[-1]["complete"], True)
        self.assertEqual(result.payload({"anime": {"titles": 1, "episodes": 2}})["per_library"],
                         {"anime": {"titles": 1, "episodes": 2}})

    def test_symlinked_directories_are_skipped_and_symlink_files_use_link_size(self):
        outside = Path(self.temporary.name) / "outside"
        self.write(outside / "secret.bin", 101)
        link_dir = self.root / "Main" / "linked-directory"
        link_dir.parent.mkdir(parents=True)
        link_file = self.root / "linked-file"
        try:
            link_dir.symlink_to(outside, target_is_directory=True)
            link_file.symlink_to(outside / "secret.bin")
        except OSError as error:
            self.skipTest(f"symbolic links unavailable: {error}")
        self.write(self.root / "visible.bin", 4)

        result = walk_storage_tree(self.root)
        records = {row["path"]: row for row in result.root.records()}
        self.assertNotIn(str(link_dir), records)
        self.assertEqual(result.root.apparent_bytes,
                         4 + link_file.lstat().st_size)
        self.assertEqual(result.root.files, 2)

    def test_cancellation_and_incomplete_walk_do_not_return_partial_snapshots(self):
        self.write(self.root / "one.bin", 1)
        cancelled = threading.Event()
        cancelled.set()
        with self.assertRaises(StorageWalkCancelled):
            walk_storage_tree(self.root, cancel_event=cancelled)

        with patch("seru.library.storage_tree.os.scandir", side_effect=PermissionError("denied")):
            with self.assertRaises(StorageWalkError) as raised:
                walk_storage_tree(self.root)
        self.assertEqual(raised.exception.error_count, 1)


if __name__ == "__main__":
    unittest.main()

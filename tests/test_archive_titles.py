"""Archive titles come from the storage walk and never enter the media index."""
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
import unittest
from unittest.mock import Mock, patch

from seru.database.repository import LibraryRepository
from seru.library.storage_history import archive_nodes
from seru.library.storage_tree import walk_storage_tree
from seru.ui.statistics_storage import _archive_summary, _load_or_scan, _tree_store


class ArchiveTitlesTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.database = Path(tmp.name) / "index.db"
        self.root = Path(tmp.name) / "Theatre"
        self.archive = self.root / "Main/Archive"
        self.archive.mkdir(parents=True)

    def add(self, relative):
        path = self.archive / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"x")
        return path

    def test_title_folders_count_once_and_files_still_include_sidecars(self):
        self.add("Anime/Show/Season 01/1.mkv")
        self.add("Anime/Show/Season 02/2.mp4")
        self.add("Anime/Show/Season 02/2.srt")
        self.add("Anime/Second/1.MKV")
        self.add("Anime/Notes/README.md")
        self.add("Anime/.ignored/2.mkv")
        rows = walk_storage_tree(self.root).root.records()
        nodes = archive_nodes({"nodes": rows})
        self.assertEqual(nodes[0]["archive_titles"], {"Anime": 2})
        self.assertEqual(_archive_summary(nodes), ("6 B  ·  6 files  ·  2 titles in Anime", ""))
        self.assertFalse(any("Season 01" in row["path"] for row in rows))
        _, roots = _tree_store(rows, str(self.root))
        self.assertIsNone(roots[0].titles)
        archive = roots[0].children.get_item(0)
        self.assertEqual(archive.titles, 2)
        self.assertEqual(archive.children.get_item(0).titles, 2)

    def test_multiple_categories_loose_files_and_empty_group(self):
        self.add("Movies/Sunrise (2025) [1080p].mp4")
        self.add("Movies/Sunrise (2025) [720p].mkv")
        self.add("TV Shows/Twilight S01E01.mp4")
        self.add("TV Shows/Twilight S02E04.mp4")
        self.add("TV Shows/Another/1.webm")
        self.add("Anime/Show/1.mkv")
        (self.archive / "Cartoons").mkdir()
        nodes = archive_nodes(walk_storage_tree(self.root).payload({}))
        self.assertEqual(nodes[0]["archive_titles"], {"Anime": 1, "Movies": 1, "TV Shows": 2, "Cartoons": 0})
        detail, breakdown = _archive_summary(nodes)
        self.assertIn("4 titles", detail)
        for text in ("Anime (1 title)", "Movies (1 title)", "TV Shows (2 titles)", "Cartoons (0 titles)"):
            self.assertIn(text, breakdown)

    def test_counts_survive_depth_limit_without_following_links(self):
        self.add("Anime/Series/Season 1/1.mp4")
        (self.archive / "Anime/Copy").symlink_to(self.archive / "Anime/Series", target_is_directory=True)
        nodes = archive_nodes(walk_storage_tree(self.root, max_depth=2).payload({}))
        self.assertEqual(nodes[0]["archive_titles"], {"Anime": 1})

    def test_cached_snapshot_gets_counts_once_without_indexing(self):
        self.add("Anime/Example/episode.mkv")
        old = walk_storage_tree(self.root).payload({})
        del archive_nodes(old)[0]["archive_titles"]
        self.assertNotIn("title", _archive_summary(archive_nodes(old))[0])
        repo = LibraryRepository(self.database)
        self.addCleanup(repo.close)
        repo.save_storage_snapshot(str(self.root), old)
        with patch("seru.ui.statistics_storage.walk_storage_tree", wraps=walk_storage_tree) as walk:
            for _ in range(2):
                send = Mock()
                _load_or_scan(self.database, self.root, False, Event(), send, watch_changes=False)
                send.assert_called_with("done")
            walk.assert_called_once()
        latest = repo.storage_snapshots(str(self.root))[-1]["payload"]
        self.assertEqual(archive_nodes(latest)[0]["archive_titles"], {"Anime": 1})
        self.assertEqual(repo.connection.execute("SELECT COUNT(*) FROM titles").fetchone()[0], 0)

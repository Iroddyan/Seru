"""Repository-local snapshots keep one load consistent across concurrent edits."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from seru.database.repository import LibraryRepository
from seru.presentation.favorites_snapshot import FavoriteSnapshot


class FavoriteSnapshotTests(unittest.TestCase):
    def test_snapshot_freezes_normalized_aliases_and_all_matching_ranks(self):
        entries = [{"rank": 2, "title": "BETA"},
                   {"rank": 1, "title": "Alpha", "aliases": ["beta!", "Other"]}]
        snapshot = FavoriteSnapshot.from_entries(entries)
        entries[1]["aliases"].clear()
        entries[1]["rank"] = 10
        self.assertEqual(snapshot.ranks_for("Béta", "beta"), (1, 2))
        self.assertEqual(snapshot.rank_for("beta"), 1)
        self.assertEqual(snapshot.ranks_for("other"), (1,))
        self.assertIsNone(snapshot.rank_for("not present"))

    def test_repository_snapshot_is_local_and_overlap_does_not_hide_either_rank(self):
        with TemporaryDirectory(prefix="seru-favorite-snapshot-") as directory:
            root = Path(directory)
            repo = LibraryRepository(root / "index.db")
            self.addCleanup(repo.close)
            for library, title in (("anime", "Alpha"), ("movies", "Beta")):
                repo.begin_scan(library, root / library, library)
                repo.save_file(library, f"{title}.mkv", title=title, title_key=title.lower(),
                               season_number=None, episode_number=None,
                               episode_end_number=None, is_movie=True, needs_review=False,
                               review_reason=None, file_size=1, modified_ns=1, device_id=None,
                               inode=None, metadata=None, probe_status="pending", probe_error=None,
                               library_type=library)
            repo.commit()
            entries = [{"rank": 1, "title": "Alpha", "aliases": ["Beta"]},
                       {"rank": 2, "title": "Beta"}]
            snapshot = FavoriteSnapshot.from_entries(entries)
            repo.set_favorites_snapshot(snapshot)
            # Another worker's live ranking changes while this repository is reading.
            with patch("seru.database.repository.rank_for", return_value=99):
                ranked = repo.home_personal_favorites()
                self.assertEqual([(card["title"], card["personal_rank"]) for card in ranked],
                                 [("Alpha", 1), ("Beta", 1), ("Beta", 2)])
                self.assertEqual({m["title"] for m in ranked[0]["personal_rank_matches"]},
                                 {"Alpha", "Beta"})
                self.assertNotIn("personal_rank_matches", ranked[-1])
                beta = repo.list_anime("movies", folder_filter="preferred")[0]
                self.assertEqual(beta["personal_rank"], 1)
                detail = repo.anime_detail(beta["title_id"], "movies")
                self.assertEqual(detail["personal_rank"], 1)

                # A separate repository remains live and honors normal test mocks.
                other = LibraryRepository(root / "index.db")
                try:
                    self.assertEqual(other.list_anime("movies")[0]["personal_rank"], 99)
                finally:
                    other.close()
                repo.set_favorites_snapshot(None)
                self.assertEqual(repo.list_anime("movies")[0]["personal_rank"], 99)


if __name__ == "__main__":
    unittest.main()

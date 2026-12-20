"""Filtering retains global ranking and uses the watched side for Share."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from seru.database.repository import LibraryRepository
from seru.presentation.favorites_filter import filter_favorites, watched_library_summary


class FavoritesFilterTests(unittest.TestCase):
    def setUp(self):
        self.entries = [{"rank": 1, "title": "Shared"},
                        {"rank": 2, "title": "Missing"},
                        {"rank": 3, "title": "Movie"}]
        matches = ({"title": "Shared", "library_type": "anime", "title_id": 1},
                   {"title": "Shared", "library_type": "movies", "title_id": 2})
        self.cards = [{"personal_rank": 1, "library_type": "anime", "personal_rank_matches": matches},
                      {"personal_rank": 1, "library_type": "movies", "personal_rank_matches": matches},
                      {"personal_rank": 3, "library_type": "movies"}]
        self.starred = [{"title": "Starred anime", "library_type": "anime"},
                        {"title": "Starred film", "library_type": "movies"}]

    def test_filter_keeps_global_ranks_and_all_ambiguity_information(self):
        entries, cards, starred = filter_favorites(self.entries, self.cards, self.starred, "movies")
        self.assertEqual([entry["rank"] for entry in entries], [1, 3])
        self.assertEqual([card["personal_rank"] for card in cards], [1, 3])
        self.assertEqual(len(cards[0]["personal_rank_matches"]), 2)
        self.assertEqual([card["title"] for card in starred], ["Starred film"])
        self.assertEqual([entry["rank"] for entry in self.entries], [1, 2, 3])
        anime_entries, anime_cards, _ = filter_favorites(self.entries, self.cards, self.starred, "anime")
        self.assertEqual([entry["rank"] for entry in anime_entries], [1])
        self.assertEqual(anime_cards[0]["personal_rank"], 1)

    def test_all_includes_unmatched_and_empty_filter_stays_empty(self):
        self.assertEqual(filter_favorites(self.entries, self.cards, self.starred, None),
                         (self.entries, self.cards, self.starred))
        self.assertEqual(filter_favorites(self.entries, self.cards, self.starred, "tv"),
                         ([], [], []))
        with self.assertRaises(ValueError):
            filter_favorites(self.entries, self.cards, self.starred, "unknown")

    def test_share_denominator_excludes_unwatched_and_other_libraries(self):
        available = [{"library_type": "anime", "collection": "watched", "episode_count": 12, "total_size": 100},
                     {"library_type": "anime", "collection": "downloads", "episode_count": 4, "total_size": 30},
                     {"library_type": "movies", "collection": "watched", "episode_count": 0, "total_size": 200}]
        self.assertEqual(watched_library_summary(available, "anime"),
                         {"titles": 1, "episodes": 12, "size": 100})
        self.assertEqual(watched_library_summary(available, "movies"),
                         {"titles": 1, "episodes": 0, "size": 200})
        self.assertEqual(watched_library_summary(available, "tv"),
                         {"titles": 0, "episodes": 0, "size": 0})

    def test_share_denominator_matches_watched_index_with_both_sides(self):
        with TemporaryDirectory(prefix="seru-filter-summary-") as directory:
            root = Path(directory)
            repo = LibraryRepository(root / "index.db")
            self.addCleanup(repo.close)
            for location in ("anime", "unwatched:anime:fixture"):
                repo.begin_scan(location, root / location, "anime")

            def save(location, title, episode, size):
                repo.save_file(location, f"{title}-{episode}.mkv", title=title,
                               title_key=title.casefold(), season_number=1,
                               episode_number=episode, episode_end_number=None,
                               is_movie=False, needs_review=False, review_reason=None,
                               file_size=size, modified_ns=1, device_id=None, inode=None,
                               metadata=None, probe_status="pending", probe_error=None,
                               library_type="anime")

            save("anime", "Both", 1, 100)
            save("anime", "Both", 2, 200)
            save("unwatched:anime:fixture", "Both", 3, 300)
            save("unwatched:anime:fixture", "Unwatched only", 1, 500)
            repo.commit()
            with patch("seru.database.repository.rank_for", return_value=None):
                available = repo.list_anime("anime", folder_filter="preferred")
            selected = watched_library_summary(available, "anime")
            summary = repo.home_insights()["library"]
            self.assertEqual(selected, {key: summary[key] for key in selected})
            self.assertEqual(selected, {"titles": 1, "episodes": 2, "size": 300})


if __name__ == "__main__":
    unittest.main()

"""Ambiguous ranked titles remain distinct and report all library matches."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from seru.database.repository import LibraryRepository


class FavoriteAmbiguityTests(unittest.TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory(prefix="seru-favorite-ambiguity-")
        self.addCleanup(self.temp.cleanup)
        self.repo = LibraryRepository(Path(self.temp.name) / "index.db")
        self.addCleanup(self.repo.close)

    def add(self, title, library, side=None):
        location = side or library
        self.repo.begin_scan(location, Path(self.temp.name) / location, library)
        self.repo.save_file(
            location, f"{title}.mkv", title=title, title_key=title.casefold(),
            season_number=None, episode_number=None, episode_end_number=None,
            is_movie=True, needs_review=False, review_reason=None, file_size=1,
            modified_ns=1, device_id=None, inode=None, metadata=None,
            probe_status="pending", probe_error=None, library_type=library)
        self.repo.commit()

    def test_matches_across_libraries_are_marked_but_single_match_is_unchanged(self):
        self.add("Shared", "anime")
        self.add("Shared", "movies")
        self.add("Shared", "movies", "unwatched:movies:fixture")
        self.add("Unique", "tv")
        entries = [{"rank": 1, "title": "Shared"}, {"rank": 2, "title": "Unique"}]
        with patch("seru.favorites.favorites", return_value=entries):
            cards = self.repo.home_personal_favorites()

        self.assertEqual([card["personal_rank"] for card in cards], [1, 1, 2])
        for card in cards[:2]:
            matches = card["personal_rank_matches"]
            self.assertEqual({(m["title"], m["library_type"]) for m in matches},
                             {("Shared", "anime"), ("Shared", "movies")})
            self.assertEqual(len({m["title_id"] for m in matches}), 2)
        self.assertNotIn("personal_rank_matches", cards[2])

    def test_alias_matches_in_same_library_are_also_ambiguous(self):
        self.add("Original", "anime")
        self.add("Alternate", "anime")
        entries = [{"rank": 1, "title": "Original", "aliases": ["Alternate"]}]
        with patch("seru.favorites.favorites", return_value=entries):
            cards = self.repo.home_personal_favorites()
        self.assertEqual(len(cards), 2)
        for card in cards:
            self.assertEqual({m["title"] for m in card["personal_rank_matches"]},
                             {"Original", "Alternate"})


if __name__ == "__main__":
    unittest.main()

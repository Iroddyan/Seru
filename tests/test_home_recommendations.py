"""Home recommendations use only local data and honor the selected pool."""
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

from seru.database.recommendations import home_pick
from seru.database.repository import LibraryRepository


class HomeRecommendationsTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="seru-home-pick-")
        self.addCleanup(self.temp.cleanup)
        self.repo = LibraryRepository(Path(self.temp.name) / "index.db")
        self.addCleanup(self.repo.close)
        self.ranks = {}
        rank_patch = patch("seru.database.repository.rank_for",
                           side_effect=lambda title, key: self.ranks.get(key))
        rank_patch.start()
        self.addCleanup(rank_patch.stop)

    def add(self, name, library="movies", side="watched", genres=None):
        location = library if side == "watched" else f"unwatched:{library}:fixture"
        self.repo.begin_scan(location, Path(self.temp.name) / location, library)
        self.repo.save_file(location, f"{name}.mkv", title=name, title_key=name.lower(),
                            season_number=None, episode_number=None, episode_end_number=None,
                            is_movie=True, needs_review=False, review_reason=None,
                            file_size=100, modified_ns=1, device_id=None, inode=None,
                            metadata=None, probe_status="pending", probe_error=None,
                            library_type=library)
        self.repo.commit()
        row = self.repo.connection.execute(
            "SELECT title_id FROM titles WHERE library_type=? AND title_key=?",
            (library, name.lower())).fetchone()
        if genres is not None:
            self.repo.cache_metadata("tmdb", name, json.dumps({"genres": genres}))
            self.repo.set_metadata_match(library, name.lower(), "tmdb", name)
        return int(row[0])

    def test_rank_and_star_seed_genres_across_libraries_and_sides_offline(self):
        self.add("Ranked", "tv", genres=["Sci-Fi & Fantasy"])
        starred = self.add("Starred", "anime", genres=["Action & Adventure"])
        self.ranks["ranked"] = 1
        self.repo.set_favorite(starred, True)
        self.add("Science", side="unwatched", genres=["Science Fiction"])
        self.add("Action", side="unwatched", genres=["Action"])
        self.add("Other", side="unwatched", genres=["Comedy"])
        self.add("Wrong Side", genres=["Science Fiction"])
        with patch("socket.socket", side_effect=AssertionError("network used")):
            science, reason, reset = home_pick(
                self.repo, "movies", "downloads", use_favorites=True,
                recent=[("movies", "action")])
            self.assertEqual(science["title_key"], "science")
            self.assertIn("Sci-Fi", reason)
            self.assertFalse(reset)
            action, reason, _ = home_pick(
                self.repo, "movies", "downloads", use_favorites=True,
                recent=[("movies", "science")])
            self.assertEqual(action["title_key"], "action")
            self.assertIn("Action", reason)

    def test_full_eligible_pool_is_exhausted_before_repeating(self):
        self.add("Favorite", "tv", genres=["Drama"])
        self.ranks["favorite"] = 1
        self.add("Match", side="unwatched", genres=["Drama"])
        self.add("No Match", side="unwatched", genres=["Comedy"])
        recent = []
        with patch("seru.database.recommendations.random.choice", side_effect=lambda values: values[0]):
            first, _, reset = home_pick(self.repo, "movies", "downloads", recent=recent, use_favorites=True)
            self.assertEqual(first["title_key"], "match")
            self.assertFalse(reset)
            recent.append((first["library_type"], first["title_key"]))
            second, reason, reset = home_pick(self.repo, "movies", "downloads", recent=recent, use_favorites=True)
            self.assertEqual(second["title_key"], "no match")
            self.assertIn("Random pick", reason)
            self.assertFalse(reset)
            recent.append((second["library_type"], second["title_key"]))
            third, _, reset = home_pick(self.repo, "movies", "downloads", recent=recent, use_favorites=True)
            self.assertTrue(reset)
            self.assertEqual(third["title_key"], "match")

    def test_missing_and_malformed_cached_metadata_fall_back_and_single_title_repeats(self):
        favorite = self.add("Favorite", "tv", genres=["Drama"])
        self.repo.set_favorite(favorite, True)
        self.repo.cache_metadata("tmdb", "Favorite", "not json")
        self.add("Only", side="unwatched")
        card, reason, reset = home_pick(self.repo, "movies", "downloads",
                                        recent=[("movies", "only")], use_favorites=True)
        self.assertEqual(card["title_key"], "only")
        self.assertIn("no cached genres", reason)
        self.assertTrue(reset)
        self.assertEqual(home_pick(self.repo, "anime", "downloads"), (None, None, False))

    def test_manual_metadata_override_is_used(self):
        self.add("Favorite", "tv", genres=["Comedy"])
        self.ranks["favorite"] = 1
        self.repo.cache_metadata("tmdb", "override", json.dumps({"genres": ["War & Politics"]}))
        self.repo.set_metadata_override("tv", "favorite", "tmdb", "override")
        self.add("Match", side="unwatched", genres=["War"])
        card, reason, _ = home_pick(self.repo, "movies", "downloads", use_favorites=True)
        self.assertEqual(card["title_key"], "match")
        self.assertIn("War", reason)

    def test_unavailable_current_pick_prefers_a_playable_alternative(self):
        repo = Mock()
        missing = {'library_type': 'tv', 'title_key': 'missing'}
        available = {'library_type': 'tv', 'title_key': 'available'}
        repo._title_cards.return_value = [missing, available]
        repo.watch_state_data.side_effect = lambda _library, key: ([{'available': key == 'available'}], None)
        card, _, _ = home_pick(repo, 'tv', 'preferred', recent=[('tv', 'missing')],
                               prefer_available=True)
        self.assertEqual(card, available)


if __name__ == "__main__":
    unittest.main()

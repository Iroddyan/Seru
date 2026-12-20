"""Cached taste features and deterministic offline recommendation scoring."""
import json
import unittest
from unittest.mock import Mock

from seru.presentation.taste import _genres, _payload, _studios, ranked_recommendations


def card(title, *, rank=None, genres=(), studios=(), library="movies", watching=False):
    return {"title": title, "title_key": title.lower(), "library_type": library,
            "personal_rank": rank, "watching": watching,
            "_taste_genres": list(genres), "_taste_studios": list(studios)}


class CachedTasteTests(unittest.TestCase):
    def test_payload_prefers_override_and_handles_missing_or_invalid_cache(self):
        repo = Mock()
        repo.metadata_override.return_value = {"provider": "tmdb", "provider_id": "42"}
        repo.cached_metadata.return_value = {"payload_json": json.dumps({"genres": ["Drama"]})}
        self.assertEqual(_payload(repo, "movies", "example"), {"genres": ["Drama"]})
        repo.metadata_match.assert_not_called()
        repo.cached_metadata.assert_called_once_with("tmdb", "42")
        for bad in (None, {"payload_json": None}, {"payload_json": "broken"},
                    {"payload_json": "[]"}):
            repo.cached_metadata.return_value = bad
            self.assertIsNone(_payload(repo, "movies", "example"))
        repo.metadata_override.return_value = None
        repo.metadata_match.return_value = None
        self.assertIsNone(_payload(repo, "movies", "example"))

    def test_extractors_keep_existing_genre_and_studio_semantics(self):
        data = {"genres": ["Science Fiction", {"name": "Sci-Fi & Fantasy"}, "Drama"],
                "studios": {"nodes": [{"name": " Studio A "}, {"name": "Studio A"}]},
                "production_companies": [{"name": "Company"}]}
        self.assertEqual(_genres(data), ["Sci-Fi", "Drama"])
        self.assertEqual(_studios(data), ["Studio A", "Company"])
        self.assertEqual(_studios({"networks": [{"name": "Network"}]}), ["Network"])
        self.assertEqual(_genres(None), [])
        self.assertEqual(_studios({"studios": {"nodes": "bad"}}), [])

    def test_overlap_scores_choose_seed_and_order_deterministically(self):
        seeds = [card("Second", rank=2, genres=["Drama"], studios=["Studio B"]),
                 card("First", rank=1, genres=["Science Fiction"], studios=["Studio A"])]
        candidates = [card("Zeta", genres=["Sci-Fi & Fantasy"], studios=[" studio   a "]),
                      card("Beta", genres=["Drama"], studios=["Studio B"]),
                      card("Alpha", genres=["Drama"]), card("No match", genres=["Comedy"])]
        results = ranked_recommendations(seeds, candidates)
        self.assertEqual([(r["card"]["title"], r["matched_favorite"], r["score"]) for r in results],
                         [("Zeta", "First", 2), ("Beta", "Second", 2), ("Alpha", "Second", 1)])
        tied = card("Tied", genres=["Drama", "Sci-Fi"])
        self.assertEqual(ranked_recommendations(seeds, [tied])[0]["matched_favorite"], "First")
        self.assertEqual(results, ranked_recommendations(reversed(seeds), reversed(candidates)))

    def test_excludes_ranked_and_active_progress_and_caps_at_twelve(self):
        seed = card("Seed", rank=1, genres=["Drama"])
        candidates = [card(f"Match {i:02}", genres=["Drama"]) for i in range(15)]
        candidates.extend([card("Ranked", rank=4, genres=["Drama"]),
                           card("Watching", watching=True, genres=["Drama"]),
                           card("Progress", genres=["Drama"])])
        results = ranked_recommendations([seed], candidates, excluded={("movies", "progress")}, limit=100)
        self.assertEqual(len(results), 12)
        self.assertEqual([r["card"]["title"] for r in results], [f"Match {i:02}" for i in range(12)])
        self.assertEqual(len(ranked_recommendations([seed], candidates, limit=3)), 3)
        self.assertEqual(ranked_recommendations([seed], candidates, limit=0), [])
        self.assertEqual(ranked_recommendations([seed], [card("Watching", watching=True,
                                                              genres=["Drama"])])[0]["card"]["title"],
                         "Watching")

    def test_no_favorite_features_or_no_matching_candidate_hides_row(self):
        self.assertEqual(ranked_recommendations([], [card("A", genres=["Drama"])]), [])
        self.assertEqual(ranked_recommendations([card("Seed", rank=1)], [card("A", genres=["Drama"])]), [])
        self.assertEqual(ranked_recommendations([card("Seed", rank=1, genres=["Drama"])],
                                                [card("A", genres=["Comedy"])]), [])
        self.assertEqual(ranked_recommendations([card("Seed", rank=None, genres=["Drama"])],
                                                [card("A", genres=["Drama"])]), [])


if __name__ == "__main__":
    unittest.main()

"""M3 card metadata acceptance checks, using isolated index and user databases."""
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from seru.database.repository import LibraryRepository
from seru.presentation.cards import ReleaseYear, TitleCardData


class CardRepositoryTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="seru-m3-")
        self.addCleanup(self.temp.cleanup)
        self.repo = LibraryRepository(Path(self.temp.name) / "index.db")
        self.addCleanup(self.repo.close)
        for side in ("movies", "unwatched:movies:movies"):
            self.repo.begin_scan(side, Path(self.temp.name) / side, "movies")

    def add_movie(self, title="Sample", filename="Sample.mkv", side="movies"):
        self.repo.save_file(side, filename, title=title, title_key=title.lower(),
                           season_number=None, episode_number=None, episode_end_number=None,
                           is_movie=True, needs_review=False, review_reason=None,
                           file_size=1024, modified_ns=1, device_id=None, inode=None,
                           metadata=None, probe_status="pending", probe_error=None,
                           library_type="movies")
        self.repo.commit()
        return self.repo.list_anime("movies")[0]

    def match(self, payload, provider_id="1"):
        self.repo.cache_metadata("tmdb", provider_id, json.dumps(payload))
        self.repo.set_metadata_match("movies", "sample", "tmdb", provider_id)

    def test_same_year_across_libraries_home_rankings_tags_and_random(self):
        card = self.add_movie()
        self.match({"release_date": "1998-02-10", "vote_average": 8,
                    "genres": [{"name": "Drama"}], "production_companies": [{"name": "Studio"}]})
        with patch("seru.database.repository.rank_for", return_value=1):
            cards = [self.repo.list_anime("movies")[0],
                     self.repo.home_recent_titles()[0], self.repo.home_top_rated()[0],
                     self.repo.home_personal_favorites()[0],
                     self.repo.home_random_title(), self.repo.home_title_card(card["title_id"])]
            for tag, value in (("genre", "Drama"), ("studio", "Studio"), ("year", "1998"), ("rating", "8")):
                cards.extend(self.repo.titles_with_metadata_tag(tag, value))
        self.assertGreaterEqual(len(cards), 9)
        for record in cards:
            with self.subTest(record=record):
                data = TitleCardData.from_record(record)
                self.assertEqual(data.release_year, ReleaseYear(1998, "provider"))
                self.assertIn("1998 · Movie", data.facts)

    def test_manual_provider_correction_beats_match_and_index(self):
        self.add_movie("Sample (2001)")
        self.repo.set_metadata_match("movies", "sample (2001)", "tmdb", "1")
        self.repo.cache_metadata("tmdb", "1", '{"release_date":"1998-01-01"}')
        self.repo.set_metadata_override("movies", "sample (2001)", "tmdb", "2")
        self.repo.cache_metadata("tmdb", "2", '{"release_date":"2014-01-01"}')
        self.assertEqual(TitleCardData.from_record(self.repo.list_anime("movies")[0]).release_year,
                         ReleaseYear(2014, "provider"))

    def test_duplicate_encodings_and_sides_count_one_film(self):
        self.add_movie(filename="Sample-720p.mkv")
        self.add_movie(filename="Sample-1080p.mkv")
        self.add_movie(filename="Sample-2160p.mkv", side="unwatched:movies:movies")
        data = TitleCardData.from_record(self.repo.list_anime("movies")[0])
        self.assertEqual(data.movie_count, 1)
        self.assertEqual(data.facts, "Year Unknown · Movie")
        card = self.repo.list_anime("movies", folder_filter="downloads")[0]
        self.assertEqual(card["collection"], "downloads")

    def test_filename_fallback_and_unknown_results_without_provider(self):
        self.add_movie(filename="Sample (2010).mkv")
        self.assertEqual(self.repo.list_anime("movies")[0]["release_year"], ReleaseYear(2010, "filename"))
        self.assertEqual(len(self.repo.titles_with_metadata_tag("year", "2010")), 1)
        self.add_movie(filename="Sample (2011).mkv")
        self.assertEqual(self.repo.list_anime("movies")[0]["release_year"], ReleaseYear())
        self.assertEqual(len(self.repo.titles_with_metadata_tag("year", "Year Unknown")), 1)

    def test_malformed_cache_falls_back_and_missing_cache_keeps_poster(self):
        self.add_movie("Sample (2001)")
        for raw in ('[]', 'null', 'not json', '{"title":42,"release_date":"bad"}'):
            with self.subTest(raw=raw):
                self.repo.cache_metadata("tmdb", "1", raw)
                self.repo.set_metadata_match("movies", "sample (2001)", "tmdb", "1")
                self.assertEqual(self.repo.list_anime("movies")[0]["release_year"], ReleaseYear(2001, "index"))
        self.repo.set_metadata_match("movies", "sample (2001)", "tmdb", "missing", "/poster.png")
        self.assertEqual(self.repo.list_anime("movies")[0]["artwork_path"], "/poster.png")

    def test_anime_film_and_multi_film_titles_use_movie_dates_and_distinct_counts(self):
        self.repo.begin_scan("anime", Path(self.temp.name) / "anime", "anime")
        for relative in ("Collection/Film A/encode1.mkv", "Collection/Film A/encode2.mkv",
                         "Collection/Film B/encode1.mkv"):
            self.repo.save_file("anime", relative, title="Collection", title_key="collection",
                               season_number=None, episode_number=None, episode_end_number=None,
                               is_movie=True, needs_review=False, review_reason=None, file_size=1,
                               modified_ns=1, device_id=None, inode=None, metadata=None,
                               probe_status="pending", probe_error=None, library_type="anime")
        self.repo.commit()
        self.repo.set_metadata_match("anime", "collection", "tmdb", "anime-film")
        self.repo.cache_metadata("tmdb", "anime-film", '{"release_date":"2005-01-01","first_air_date":"1998-01-01"}')
        record = self.repo.list_anime("anime")[0]
        data = TitleCardData.from_record(record)
        self.assertEqual(data.kind, "movie")
        self.assertEqual(data.facts, "2005 · 2 Movies")
        self.assertEqual(record["file_count"], 3)

    def test_invalid_provider_ratings_cannot_break_card_adaptation(self):
        self.add_movie()
        for score in (1000, -1, True, float("nan"), float("inf")):
            with self.subTest(score=score):
                self.match({"vote_average": score})
                self.assertEqual(self.repo.ranked_titles(), [])
                self.assertEqual(self.repo.titles_with_metadata_tag("rating", "8"), [])

"""Offline global search uses the same data and semantics as library cards."""
import json
import unittest
from unittest.mock import patch

from seru.database.search import search_title_cards
from test_watching import WatchingTests


class GlobalSearchTests(unittest.TestCase):
    def setUp(self):
        self.fixture = WatchingTests()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.repo = self.fixture.repo
        self.fixture.index("Local Series", library="tv", relative="Local Series/E01.mkv")
        self.fixture.index("Local Film", library="movies", relative="Local Film/Film.mkv")
        self.fixture.index("No Details", library="anime", relative="No Details/E01.mkv")
        self.metadata("tv", "local series", "series", {
            "name": "Provider Series", "first_air_date": "2012-05-04",
            "genres": [{"name": "Science Fiction"}, {"name": "Drama"}],
            "production_companies": [{"name": "Studio One"}],
        })
        self.metadata("movies", "local film", "movie", {
            "title": "Provider Film", "release_date": "2020-01-01",
            "genres": ["Drama"], "production_companies": [{"name": "Studio One"}],
        })

    def metadata(self, library, key, provider_id, payload):
        self.repo.cache_metadata("tmdb", provider_id, json.dumps(payload))
        self.repo.set_metadata_match(library, key, "tmdb", provider_id)

    def titles(self, query):
        return [card["title_key"] for card in search_title_cards(self.repo, query)]

    def test_titles_and_provider_display_across_libraries(self):
        self.assertEqual(self.titles("PROVIDER"), ["local film", "local series"])
        self.assertEqual(self.titles("local film"), ["local film"])
        self.assertEqual(self.titles("  "), [])

    def test_genres_studios_and_aliases_return_each_title_once(self):
        self.assertEqual(self.titles("drama"), ["local film", "local series"])
        self.assertEqual(self.titles("SCIENCE FICTION"), ["local series"])
        self.assertEqual(self.titles("sci-fi"), ["local series"])
        self.assertEqual(self.titles("studio one"), ["local film", "local series"])
        self.assertEqual(self.titles("not present"), [])

    def test_year_search_uses_card_resolution_and_unknown(self):
        self.assertEqual(self.titles("2012"), ["local series"])
        self.assertEqual(self.titles("202"), ["local film"])
        self.assertEqual(self.titles("year unknown"), ["no details"])
        self.repo.set_year_correction("movies", "local film", 1999)
        with patch.object(self.repo, "_decorate_title", wraps=self.repo._decorate_title) as decorate:
            self.assertEqual(self.titles("1999"), ["local film"])
        self.assertEqual(decorate.call_count, 1)

    def test_corrected_metadata_and_bad_payload_are_handled(self):
        self.repo.cache_metadata("tmdb", "override", json.dumps({"genres": ["Comedy"]}))
        self.repo.set_metadata_override("tv", "local series", "tmdb", "override")
        self.assertEqual(self.titles("science fiction"), [])
        self.assertEqual(self.titles("comedy"), ["local series"])
        self.repo.cache_metadata("tmdb", "override", "bad json")
        self.assertEqual(self.titles("comedy"), [])
        self.assertEqual(self.titles("local series"), ["local series"])

    def test_text_query_decorates_only_matches(self):
        with patch.object(self.repo, "_decorate_title", wraps=self.repo._decorate_title) as decorate:
            self.assertEqual(self.titles("studio one"), ["local film", "local series"])
        self.assertEqual(decorate.call_count, 2)
        with patch.object(self.repo, "_decorate_title", wraps=self.repo._decorate_title) as decorate:
            self.assertEqual(self.titles("not present"), [])
        self.assertEqual(decorate.call_count, 0)


if __name__ == "__main__":
    unittest.main()

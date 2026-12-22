"""Top Rated must preserve the ordered single-card results with bounded SQL."""
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from seru.database.repository import LibraryRepository
from seru.presentation.cards import ReleaseYear


class RankedTitlesTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.repo = LibraryRepository(self.root / "index.db")
        self.addCleanup(self.repo.close)
        self.enterContext(patch("seru.database.repository.rank_for",
                                side_effect=lambda title, key: 2 if key == "zulu" else None))

    def add(self, key, library="tv", *, downloads=False, filename=None):
        location = f"unwatched:{library}:incoming" if downloads else library
        self.repo.begin_scan(location, self.root / location, library)
        self.repo.save_file(
            location, filename or f"{key}.mkv", title=key.title(), title_key=key,
            season_number=1, episode_number=1, episode_end_number=None,
            is_movie=library == "movies", needs_review=False, review_reason=None,
            file_size=1024, modified_ns=1, device_id=None, inode=None,
            metadata=None, probe_status="pending", probe_error=None, library_type=library)
        return self.repo.connection.execute(
            "SELECT title_id FROM titles WHERE library_type=? AND title_key=?",
            (library, key)).fetchone()[0]

    def rate(self, key, score, library="tv", **metadata):
        provider_id = f"{library}-{key}"
        self.repo.cache_metadata("tmdb", provider_id, json.dumps(dict(metadata, vote_average=score)))
        self.repo.set_metadata_match(library, key, "tmdb", provider_id, "/match.png")

    def single_cards(self, library=None):
        """Reference order from the original title scan and single-card reads."""
        sql = "SELECT title_id,library_type,title_key FROM titles"
        args = ()
        if library:
            sql += " WHERE library_type=?"
            args = (library,)
        cards = []
        for row in self.repo.connection.execute(sql, args):
            card = self.repo.home_title_card(row["title_id"])
            if card and card["_sort_rating"] is not None:
                cards.append(dict(card, rating=card["_sort_rating"]))
        return sorted(cards, key=lambda card: (-card["rating"], card["title_key"]))

    def traced(self, **kwargs):
        index, user = [], []
        self.repo.connection.set_trace_callback(index.append)
        self.repo.user_connection.set_trace_callback(user.append)
        try:
            cards = self.repo.ranked_titles(**kwargs)
        finally:
            self.repo.connection.set_trace_callback(None)
            self.repo.user_connection.set_trace_callback(None)
        return cards, len(index), len(user)

    def test_full_card_equality_filters_ties_and_overrides(self):
        zulu = self.add("zulu")
        self.add("zulu", downloads=True)
        self.add("alpha", "movies", downloads=True, filename="Alpha (2014).mkv")
        self.add("alpha")
        self.add("beta")
        self.rate("zulu", 1)
        self.rate("alpha", 8, "movies")
        self.rate("alpha", 8, name="ZZZ", first_air_date="2010-01-01")
        self.rate("beta", 8, name="AAA")
        self.repo.cache_metadata("anilist", "manual", json.dumps({
            "averageScore": 95, "title": {"english": "Alternate"},
            "genres": ["Action"], "studios": {"nodes": [{"name": "Studio"}]},
            "seasonYear": 2010}), "/override.png")
        self.repo.set_metadata_override("tv", "zulu", "anilist", "manual")
        self.repo.set_year_correction("tv", "zulu", 2009)
        self.repo.set_favorite(zulu, True)
        self.repo.set_watching(zulu, True)
        for library in (None, "tv", "movies", "anime", "cartoons"):
            with self.subTest(library=library):
                expected = self.single_cards(library)
                self.assertEqual(self.repo.ranked_titles(library), expected)
                self.assertEqual(self.repo.ranked_titles(library, 2), expected[:2])
        cards = self.repo.ranked_titles()
        self.assertEqual([c["title_key"] for c in cards], ["zulu", "alpha", "alpha", "beta"])
        first = cards[0]
        self.assertEqual((first["rating"], first["personal_rank"], first["file_count"]), (9.5, 2, 1))
        self.assertTrue(first["watching"] and first["favorite"])
        self.assertEqual(first["release_year"], ReleaseYear(2009, "override"))
        self.assertEqual(first["artwork_path"], "/override.png")
        film = next(c for c in cards if c["library_type"] == "movies")
        self.assertEqual(film["collection"], "downloads")
        self.assertEqual(film["release_year"], ReleaseYear(2014, "filename"))
        self.assertEqual(film["artwork_path"], "/match.png")

    def test_limit_skips_missing_files_bad_payload_and_uncached_override(self):
        for key in ("absent", "invalid", "overridden", "valid"):
            self.add(key)
            self.rate(key, 10 if key != "valid" else 6)
        self.repo.connection.execute("DELETE FROM media_files WHERE relative_path='absent.mkv'")
        self.repo.cache_metadata("tmdb", "tv-invalid", "{")
        self.repo.set_metadata_override("tv", "overridden", "tmdb", "missing")
        self.assertEqual(self.repo.ranked_titles(), self.single_cards())
        self.assertEqual([c["title_key"] for c in self.repo.home_top_rated(1)], ["valid"])
        self.assertEqual(self.traced(limit=0), ([], 0, 0))
        self.assertEqual(self.traced(library_type="invalid"), ([], 0, 0))

    def test_curated_coverage_and_filename_fallback_across_sides(self):
        for key in ("naruto", "death note", "ordinary"):
            self.add(key, "anime", filename=f"{key} (2001).mkv")
            self.add(key, "anime", downloads=True, filename=f"{key} (2002).mkv")
            self.rate(key, 7, "anime")
        cards, index, user = self.traced()
        self.assertEqual(cards, self.single_cards())
        self.assertEqual([c["title_key"] for c in cards if "coverage" in c], ["death note", "naruto"])
        self.assertTrue(all(c["release_year"] == ReleaseYear() for c in cards))
        self.assertFalse(any("_coverage_payload" in c for c in cards))
        # Title IDs, grouped cards, filenames, episodes. Metadata and coverage policies.
        self.assertEqual((index, user), (4, 2))

    def test_query_count_grows_by_batch_not_by_title(self):
        self.repo.cache_metadata("tmdb", "shared", '{"vote_average":7}')
        for i in range(501):
            key = f"title {500-i:03d}"
            self.add(key)
            self.repo.user_connection.execute(
                "INSERT INTO metadata_matches(library_type,title_key,provider,provider_id) "
                "VALUES('tv',?,'tmdb','shared')", (key,))
            if i + 1 in (1, 100, 500, 501):
                with self.subTest(size=i + 1):
                    cards, index, user = self.traced()
                    self.assertEqual(len(cards), i + 1)
                    # A single metadata read, one title scan, then one grouped
                    # card query and one filename fallback per 500 titles.
                    self.assertEqual((index, user), (3 if i < 500 else 5, 1))
        self.assertEqual([c["title_key"] for c in cards], [f"title {i:03d}" for i in range(501)])

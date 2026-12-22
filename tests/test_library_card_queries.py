"""Library and compact cards must preserve identity, ordering and query bounds."""
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest

from seru.database.repository import LibraryRepository
from seru.presentation.cards import ReleaseYear
from seru.presentation.favorites_snapshot import FavoriteSnapshot


class LibraryCardQueryTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.repo = LibraryRepository(self.root / "index.db")
        self.addCleanup(self.repo.close)
        self.repo.set_favorites_snapshot(FavoriteSnapshot.from_entries([
            {"rank": 3, "title": "Preferred Name"}]))

    def add(self, key, library="movies", *, incoming=False, year=2001):
        location = f"unwatched:{library}:incoming" if incoming else library
        self.repo.begin_scan(location, self.root / location, library)
        self.repo.save_file(
            location, f"{key} ({year}).mkv", title=key.title(), title_key=key,
            season_number=1, episode_number=1, episode_end_number=None,
            is_movie=library == "movies", needs_review=False, review_reason=None,
            file_size=20 if incoming else 10, modified_ns=1, device_id=None, inode=None,
            metadata=None, probe_status="pending", probe_error=None, library_type=library)
        return self.repo.connection.execute(
            "SELECT title_id FROM titles WHERE library_type=? AND title_key=?", (library, key)
        ).fetchone()[0]

    def traced(self, read, index, user):
        statements = [], []
        self.repo.connection.set_trace_callback(statements[0].append)
        self.repo.user_connection.set_trace_callback(statements[1].append)
        try:
            cards = read()
        finally:
            self.repo.connection.set_trace_callback(None)
            self.repo.user_connection.set_trace_callback(None)
        self.assertEqual(tuple(map(len, statements)), (index, user))
        self.assertFalse(any("_coverage_payload" in card for card in cards))
        return cards

    def test_unmatched_flags_overrides_artwork_and_filters(self):
        repo = self.repo
        title = self.add("same")
        self.add("same", "tv")
        self.add("same", incoming=True, year=2002)
        repo.set_favorite(title, True)
        repo.set_watching(title, True)
        repo.set_year_correction("movies", "same", 2010)
        for key in ("automatic", "manual", "missing", "bad"):
            self.add(key)
            repo.set_metadata_match("movies", key, "tmdb", "auto", "/auto.jpg")
        repo.cache_metadata("tmdb", "auto", '{"title":"Automatic Name","vote_average":7}')
        repo.cache_metadata("tmdb", "bad", "{")
        repo.set_metadata_match("movies", "bad", "tmdb", "bad", "/bad.jpg")
        repo.set_metadata_override("movies", "missing", "tmdb", "uncached")
        repo.set_metadata_override("movies", "manual", "tmdb", "chosen")
        repo.cache_metadata("tmdb", "chosen", json.dumps({
            "title": "Preferred Name", "genres": ["Science Fiction"],
            "networks": [{"name": "Studio"}], "release_date": "2020-01-01",
            "vote_average": 9}), "/manual.jpg")
        cards = self.traced(lambda: repo.list_anime("movies", folder_filter="preferred"), 2, 1)
        by_key = {c["title_key"]: c for c in cards}
        self.assertEqual(list(by_key), ["automatic", "bad", "missing", "manual", "same"])
        self.assertEqual(by_key["automatic"]["artwork_path"], "/auto.jpg")
        self.assertEqual(by_key["bad"]["artwork_path"], "/bad.jpg")
        self.assertIsNone(by_key["missing"]["artwork_path"])
        self.assertIsNone(by_key["missing"]["_sort_rating"])
        manual = by_key["manual"]
        self.assertEqual((manual["artwork_path"], manual["_filter_genres"], manual["_filter_studios"],
                          manual["personal_rank"]), ("/manual.jpg", ["Sci-Fi"], ["Studio"], 3))
        self.assertEqual(manual["release_year"], ReleaseYear(2020, "provider"))
        for search in ("MANUAL", "preferred name"):
            self.assertEqual(repo.list_anime("movies", search), [manual])
        self.assertEqual(repo.list_anime("movies", sort_by="rating")[0], manual)
        same = by_key["same"]
        self.assertTrue(same["watching"] and same["favorite"])
        self.assertEqual(same["release_year"], ReleaseYear(2010, "override"))
        self.assertEqual(repo.list_anime("movies", folder_filter="preferred", favorites_only=True), [same])
        self.assertEqual(same["total_size"], 10)
        self.assertEqual(repo.list_anime("movies", folder_filter="downloads", favorites_only=True)[0]["total_size"], 20)
        compact = self.traced(repo._title_cards, 2, 1)
        tv = next(c for c in compact if c["library_type"] == "tv")
        self.assertFalse(tv["watching"] or tv["favorite"])
        self.assertEqual(tv["release_year"], ReleaseYear(2001, "filename"))
        repo.set_year_correction("movies", "same", None)
        self.assertEqual(repo.list_anime("movies", folder_filter="watched", favorites_only=True)[0]["release_year"],
                         ReleaseYear())

    def test_sql_grows_by_batch_and_preserves_order(self):
        db = self.repo.connection
        self.repo.begin_scan("movies", self.root / "movies", "movies")
        self.repo.cache_metadata("tmdb", "shared", '{"vote_average":8}')
        self.traced(lambda: self.repo.list_anime("movies"), 1, 0)
        start = 1
        for size in (32, 500, 501, 5000):
            ids = [(i,) for i in range(start, size + 1)]
            db.executemany("""INSERT INTO titles(title_id,library_type,title_key,title,display_title,kind)
                              VALUES(?1,'movies',?1,?1,?1,'movie')""", ids)
            db.executemany("""INSERT INTO movies(movie_id,title_id,movie_key,title)
                              VALUES(?1,?1,?1,?1)""", ids)
            db.executemany("""INSERT INTO media_files(location_id,relative_path,movie_id,file_size,modified_ns)
                              VALUES('movies',?1 || ' (2001).mkv',?1,?1,1)""", ids)
            self.repo.user_connection.executemany("""
                INSERT INTO metadata_matches(library_type,title_key,provider,provider_id)
                VALUES('movies',?,'tmdb','shared')""", ids)
            start = size + 1
            with self.subTest(size=size):
                batches = (size + 499) // 500
                for read in (lambda: self.repo.list_anime("movies", sort_by="size"),
                             lambda: self.repo._title_cards(order="t.title_id DESC")):
                    cards = self.traced(read, 2, batches)
                    self.assertEqual([c["title_id"] for c in cards], list(range(size, 0, -1)))
                    self.assertTrue(all(c["release_year"] == ReleaseYear(2001, "filename")
                                        and c["_sort_rating"] == 8 for c in cards))

    @unittest.skipUnless(hasattr(sqlite3.Connection, "setlimit"), "Requires adjustable SQLite limits")
    def test_low_bind_limit_and_repeated_identities(self):
        for key in ("alpha", "beta", "gamma"):
            self.add(key)
        self.repo.user_connection.setlimit(sqlite3.SQLITE_LIMIT_VARIABLE_NUMBER, 4)
        rows = self.repo.connection.execute(
            f"{self.repo._CARD_SELECT} GROUP BY t.title_id ORDER BY t.title_id").fetchall()
        cards = self.traced(lambda: self.repo._decorate_titles([*rows, rows[0]]), 1, 2)
        self.assertEqual([c["title_key"] for c in cards], ["alpha", "beta", "gamma", "alpha"])

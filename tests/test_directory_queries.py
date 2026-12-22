"""Directory results and statement counts across both Seru databases."""
import json
from pathlib import Path
import tempfile
import unittest

from seru.database.repository import LibraryRepository
from seru.presentation.wording import UNKNOWN_YEAR
from seru.ui.genres import _genre_counts


class DirectoryQueryTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.repo = LibraryRepository(self.root / "index.db")
        self.addCleanup(self.repo.close)

    def add(self, key, library="tv", *, incoming=False, path=None, movie=False):
        location = f"unwatched:{library}:incoming" if incoming else library
        self.repo.begin_scan(location, self.root / location, library)
        self.repo.save_file(
            location, path or f"{key}.mkv", title=key.title(), title_key=key,
            season_number=None if movie else 1, episode_number=None if movie else 1,
            episode_end_number=None, is_movie=movie, needs_review=False, review_reason=None,
            file_size=100, modified_ns=1, device_id=None, inode=None, metadata=None,
            probe_status="pending", probe_error=None, library_type=library)

    def match(self, key, library="tv", **metadata):
        provider_id = f"{library}-{key}"
        self.repo.cache_metadata("tmdb", provider_id, json.dumps(metadata))
        self.repo.set_metadata_match(library, key, "tmdb", provider_id)

    def test_effective_metadata_and_identity_across_sides_and_libraries(self):
        self.add("same", incoming=True)
        self.add("same", "movies", movie=True)
        self.match("same", "movies", genres=["Science Fiction"], first_air_date="1999-01-01",
                   release_date="2020-01-01", networks=[{"name": "One"}])
        for key in ("same", "missing", "bad", "array", "orphan"):
            self.add(key)
            self.match(key, genres=["Wrong"], first_air_date="1999-01-01", networks=[{"name": "Wrong"}])
        self.repo.connection.execute("DELETE FROM media_files WHERE relative_path='orphan.mkv'")
        self.repo.cache_metadata("tmdb", "tv-bad", "{")
        self.repo.cache_metadata("tmdb", "tv-array", "[]")
        self.repo.set_metadata_override("tv", "missing", "tmdb", "not-cached")
        self.repo.set_metadata_override("tv", "same", "tmdb", "manual")
        self.repo.cache_metadata("tmdb", "manual", json.dumps(dict(
            genres=["Sci-Fi", {"name": "Science Fiction"}], first_air_date="2020-01-01",
            production_companies=[{"name": "One"}, {"name": "ONE"}])))
        self.assertEqual(_genre_counts(self.repo), {"sci-fi": 2})
        self.assertEqual(self.repo.production_studios(), [
            dict(name="One", title_count=2, company_id=None, logo_path=None)])
        self.assertEqual(self.repo.year_counts(), {"2020": 2, UNKNOWN_YEAR: 3})

    def test_studio_precedence_and_first_logo_in_display_order(self):
        for key, display, library in (("alpha", "Zulu", "anime"), ("zulu", "Alpha", "anime"),
                                      ("another", "A", "tv")):
            self.add(key, library)
            node = dict(name="Studio" if key == "zulu" else "STUDIO", isAnimationStudio=True,
                        logo_path=f"/{key}.png", id=7 if key == "zulu" else 8)
            self.match(key, library, title=display, studios={"nodes": [node, {"name": "Other"}]},
                       production_companies=[{"name": "Ignored"}])
        self.assertEqual(self.repo.production_studios(), [
            dict(name="Studio", title_count=3, company_id=7, logo_path="/zulu.png")])

    def test_year_sources_and_ambiguous_filenames(self):
        self.add("film", "anime", movie=True)
        self.match("film", "anime", first_air_date="1999-01-01", release_date="2004-01-01")
        self.add("corrected", incoming=True)
        self.repo.set_year_correction("tv", "corrected", 2005)
        self.add("series (2001)")
        self.match("series (2001)", first_air_date="2002-01-01")
        self.repo.set_year_correction("tv", "series (2001)", 2003)
        self.add("indexed (2006)", path="indexed (1999).mkv")
        for key, year in (("conflict", 1999), ("agreed", 2007)):
            self.add(key, path=f"{key} (2007).mkv")
            self.add(key, path=f"{key} ({year}).mkv", incoming=True)
        self.assertEqual(self.repo.year_counts(), {
            "2003": 1, "2004": 1, "2005": 1, "2006": 1, "2007": 1, UNKNOWN_YEAR: 1})

    def traced(self, read, expected):
        statements = []
        self.repo.connection.set_trace_callback(statements.append)
        self.repo.user_connection.set_trace_callback(statements.append)
        try:
            result = read()
        finally:
            self.repo.connection.set_trace_callback(None)
            self.repo.user_connection.set_trace_callback(None)
        self.assertEqual(len(statements), expected)
        return result

    def test_constant_sql_even_when_every_year_needs_filename_fallback(self):
        db = self.repo.connection
        self.repo.begin_scan("movies", self.root / "movies", "movies")
        self.repo.cache_metadata("tmdb", "shared", json.dumps(dict(
            genres=["Action"], production_companies=[{"name": "Film Studio"}])))
        start = 1
        for size in (32, 500, 501, 5000):
            ids = [(i,) for i in range(start, size + 1)]
            db.executemany("""INSERT INTO titles(title_id,library_type,title_key,title,display_title,kind)
                              VALUES(?1,'movies',?1,?1,?1,'movie')""", ids)
            db.executemany("""INSERT INTO movies(movie_id,title_id,movie_key,title)
                              VALUES(?1,?1,?1,?1)""", ids)
            db.executemany("""INSERT INTO media_files(location_id,relative_path,movie_id,file_size,modified_ns)
                              VALUES('movies',?1 || ' (2001).mkv',?1,10,1)""", ids)
            self.repo.user_connection.executemany("""
                INSERT INTO metadata_matches(library_type,title_key,provider,provider_id)
                VALUES('movies',?,'tmdb','shared')""", ids)
            start = size + 1
            with self.subTest(size=size):
                self.assertEqual(self.traced(lambda: _genre_counts(self.repo), 2), {"action": size})
                self.assertEqual(self.traced(self.repo.production_studios, 2), [
                    dict(name="Film Studio", title_count=size, company_id=None, logo_path=None)])
                self.assertEqual(self.traced(self.repo.year_counts, 4), {"2001": size})

"""Migration and ownership acceptance tests for the S2 database split."""
from __future__ import annotations

from pathlib import Path
import sqlite3
import tempfile
import unittest

from seru.database.repository import LibraryRepository
from seru.config.settings import Settings
from seru.database.schema import INDEX_BASE_SCHEMA_SQL, INDEX_SCHEMA_VERSION, USER_SCHEMA_VERSION
from seru.library.scanner import LibraryScanner


LEGACY_SCHEMA = """
PRAGMA foreign_keys=ON;
CREATE TABLE library_locations (
 location_id TEXT PRIMARY KEY,root_path TEXT NOT NULL,
 library_type TEXT NOT NULL DEFAULT 'anime',updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE anime (
 anime_id INTEGER PRIMARY KEY,title TEXT NOT NULL,title_key TEXT NOT NULL UNIQUE,
 library_type TEXT NOT NULL DEFAULT 'anime',needs_review INTEGER NOT NULL DEFAULT 0,
 favorite INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE episodes (
 episode_id INTEGER PRIMARY KEY,anime_id INTEGER NOT NULL REFERENCES anime(anime_id) ON DELETE CASCADE,
 season_number INTEGER,episode_number INTEGER,episode_end_number INTEGER,
 is_movie INTEGER NOT NULL DEFAULT 0,needs_review INTEGER NOT NULL DEFAULT 0,review_reason TEXT
);
CREATE TABLE media_files (
 media_file_id INTEGER PRIMARY KEY,location_id TEXT NOT NULL REFERENCES library_locations(location_id) ON DELETE CASCADE,
 relative_path TEXT NOT NULL,episode_id INTEGER NOT NULL REFERENCES episodes(episode_id) ON DELETE CASCADE,
 file_size INTEGER NOT NULL,modified_ns INTEGER NOT NULL,device_id INTEGER,inode INTEGER,
 video_codec TEXT,audio_codec TEXT,width INTEGER,height INTEGER,duration_seconds REAL,
 probe_status TEXT NOT NULL DEFAULT 'pending',probe_error TEXT,
 discovered_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,UNIQUE(location_id,relative_path)
);
CREATE TABLE launches (
 launch_id INTEGER PRIMARY KEY,anime_id INTEGER NOT NULL REFERENCES anime(anime_id) ON DELETE CASCADE,
 episode_id INTEGER NOT NULL REFERENCES episodes(episode_id) ON DELETE CASCADE,
 timestamp TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE launch_history (
 history_id INTEGER PRIMARY KEY,legacy_launch_id INTEGER UNIQUE,location_id TEXT NOT NULL,
 anime_id INTEGER NOT NULL,title TEXT NOT NULL,season_number INTEGER,episode_number INTEGER,
 episode_end_number INTEGER,is_movie INTEGER NOT NULL DEFAULT 0,relative_path TEXT NOT NULL,
 timestamp TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
"""


class DatabaseMigrationTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.index_path = self.root / "index.db"
        self.user_path = self.root / "user.db"

    def tearDown(self) -> None:
        self.temp.cleanup()

    def make_current_legacy_database(self) -> None:
        connection = sqlite3.connect(self.index_path)
        try:
            connection.executescript(LEGACY_SCHEMA)
            connection.execute("INSERT INTO library_locations(location_id,root_path,library_type) VALUES('default','/media/anime','anime')")
            connection.execute("INSERT INTO anime(anime_id,title,title_key,library_type,favorite) VALUES(7,'Bleach','bleach','anime',1)")
            connection.execute("INSERT INTO episodes(episode_id,anime_id,season_number,episode_number) VALUES(9,7,1,1)")
            connection.execute("""INSERT INTO media_files(media_file_id,location_id,relative_path,episode_id,
                file_size,modified_ns,device_id,inode,video_codec,audio_codec,width,height,duration_seconds,
                probe_status,discovered_at) VALUES(11,'default','Bleach/Season 1/Bleach - S01E001.mkv',9,
                123,456,1,2,'hevc','aac',1920,1080,1420,'ok','2026-10-01 12:00:00')""")
            connection.execute("INSERT INTO launches(launch_id,anime_id,episode_id,timestamp) VALUES(13,7,9,'2026-10-02 13:14:15')")
            # record_launch wrote this native event, and the old startup backfill
            # then added the legacy_launch_id copy of the same launch.
            event = ("default", 7, "Bleach", 1, 1, None, 0,
                     "Bleach/Season 1/Bleach - S01E001.mkv", "2026-10-02 13:14:15")
            connection.execute("""INSERT INTO launch_history(location_id,anime_id,title,season_number,
                episode_number,episode_end_number,is_movie,relative_path,timestamp)
                VALUES(?,?,?,?,?,?,?,?,?)""", event)
            connection.execute("""INSERT INTO launch_history(legacy_launch_id,location_id,anime_id,title,
                season_number,episode_number,episode_end_number,is_movie,relative_path,timestamp)
                VALUES(?,?,?,?,?,?,?,?,?,?)""", (13, *event))
            connection.commit()
        finally:
            connection.close()

    def test_legacy_favorites_history_and_positions_survive_index_rebuild(self) -> None:
        self.make_current_legacy_database()
        repository = LibraryRepository(self.index_path, self.user_path)
        try:
            self.assertTrue(repository.is_favorite("anime", "bleach"))
            history, _recent = repository.home_dashboard("default")
            self.assertEqual(len(history), 1)
            self.assertEqual(history[0]["title"], "Bleach")
            self.assertEqual(repository.connection.execute("PRAGMA user_version").fetchone()[0],
                             INDEX_SCHEMA_VERSION)
            self.assertEqual(repository.user_connection.execute("PRAGMA user_version").fetchone()[0],
                             USER_SCHEMA_VERSION)
            repository.set_playback_position("anime", "bleach", item_kind="episode",
                                             season_number=1, episode_number=1,
                                             position_ms=812000, duration_ms=1420000)
        finally:
            repository.close()

        # Reopening the migrated DB must be a no-op for user-owned rows.
        repository = LibraryRepository(self.index_path, self.user_path)
        try:
            self.assertEqual(repository.user_connection.execute("SELECT COUNT(*) FROM launch_history").fetchone()[0], 1)
            self.assertEqual(repository.user_connection.execute("SELECT COUNT(*) FROM favorites").fetchone()[0], 1)
        finally:
            repository.close()

        self.index_path.unlink()
        library = self.root / "library"
        media = library / "Bleach" / "Season 1" / "Bleach - S01E001.mkv"
        media.parent.mkdir(parents=True)
        media.write_bytes(b"fixture")
        repository = LibraryRepository(self.index_path, self.user_path)
        try:
            LibraryScanner(repository, library, "default", "anime", probe_metadata=False).scan()
            titles = repository.list_anime("default")
            self.assertEqual(len(titles), 1)
            self.assertEqual(titles[0]["title_key"], "bleach")
            self.assertEqual(titles[0]["favorite"], 1)
            history, _recent = repository.home_dashboard("default")
            self.assertEqual(len(history), 1)
            position = repository.playback_position("anime", "bleach", item_kind="episode",
                                                    season_number=1, episode_number=1)
            self.assertEqual(position["position_ms"], 812000)
        finally:
            repository.close()

    def test_movie_year_strips_display_title_but_keeps_identity_key(self) -> None:
        repository = LibraryRepository(self.index_path, self.user_path)
        try:
            root = self.root / "Movies"
            movie = root / "John Wick (2014)" / "John Wick (2014).mkv"
            movie.parent.mkdir(parents=True)
            movie.write_bytes(b"movie")
            LibraryScanner(repository, root, "movies", "movies", probe_metadata=False).scan()
            row = repository.connection.execute(
                "SELECT title,title_key,display_title,year,kind FROM titles WHERE library_type='movies'"
            ).fetchone()
            self.assertEqual((row["title"], row["title_key"], row["display_title"], row["year"], row["kind"]),
                             ("John Wick (2014)", "john wick (2014)", "John Wick", 2014, "movie"))
            movie_row = repository.connection.execute("SELECT title,year FROM movies").fetchone()
            self.assertEqual((movie_row["title"], movie_row["year"]), ("John Wick", 2014))
        finally:
            repository.close()

    def test_two_movies_roots_share_titles_but_keep_distinct_file_locations(self) -> None:
        repository = LibraryRepository(self.index_path, self.user_path)
        try:
            for location, folder in (("movies", "Movies"), ("movies:root:1", "Animated Movies")):
                root = self.root / folder
                movie = root / "John Wick (2014)" / "John Wick (2014).mkv"
                movie.parent.mkdir(parents=True)
                movie.write_bytes(folder.encode())
                LibraryScanner(repository, root, location, "movies", probe_metadata=False).scan()
            rows = repository.list_anime("movies")
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0]["file_count"], 2)
            self.assertEqual(repository.connection.execute("SELECT COUNT(*) FROM library_locations WHERE library_type='movies'").fetchone()[0], 2)
        finally:
            repository.close()

    def test_metadata_overrides_and_cache_survive_index_rebuild(self) -> None:
        repository = LibraryRepository(self.index_path, self.user_path)
        repository.set_metadata_override("movies", "john wick (2014)", "tmdb", "245891")
        repository.cache_metadata("tmdb", "245891", '{"title":"John Wick"}', "/cache/poster.jpg")
        repository.close()

        self.index_path.unlink()
        repository = LibraryRepository(self.index_path, self.user_path)
        try:
            override = repository.metadata_override("movies", "john wick (2014)")
            cached = repository.cached_metadata("tmdb", "245891")
            self.assertEqual((override["provider"], override["provider_id"]), ("tmdb", "245891"))
            self.assertEqual((cached["payload_json"], cached["artwork_path"]),
                             ('{"title":"John Wick"}', "/cache/poster.jpg"))
        finally:
            repository.close()

    def test_conventional_animated_movies_sibling_is_an_additional_root(self) -> None:
        movies = self.root / "Theatre" / "Movies"
        animated = movies.parent / "Animated Movies"
        movies.mkdir(parents=True)
        animated.mkdir()
        settings = Settings(self.root / "settings.json")
        settings.set_library_path("movies", movies)

        self.assertEqual(settings.library_paths("movies"), [movies, animated])

    def test_migration_copies_existing_needs_review_files_to_queue(self) -> None:
        connection = sqlite3.connect(self.index_path)
        connection.executescript(LEGACY_SCHEMA)
        connection.execute("INSERT INTO library_locations(location_id,root_path) VALUES('default','/media/anime')")
        connection.execute("INSERT INTO anime(anime_id,title,title_key) VALUES(1,'Overlord','overlord')")
        connection.execute("INSERT INTO episodes(episode_id,anime_id,needs_review,review_reason) VALUES(1,1,1,'No episode number')")
        connection.execute("""INSERT INTO media_files(location_id,relative_path,episode_id,file_size,modified_ns)
                              VALUES('default','Overlord/Season 1/ambiguous.mkv',1,123,456)""")
        connection.commit()
        connection.close()

        repository = LibraryRepository(self.index_path, self.user_path)
        try:
            issues = repository.list_scan_issues("anime")
            self.assertEqual(len(issues), 1)
            self.assertEqual(issues[0]["reason"], "No episode number")
            self.assertEqual(issues[0]["relative_path"], "Overlord/Season 1/ambiguous.mkv")
        finally:
            repository.close()

    def test_s2_index_migrates_to_file_review_schema_and_seeds_existing_issues(self) -> None:
        connection = sqlite3.connect(self.index_path)
        connection.executescript(INDEX_BASE_SCHEMA_SQL)
        connection.execute("INSERT INTO library_locations(location_id,root_path,library_type) VALUES('tv','/tv','tv')")
        title_id = connection.execute(
            "INSERT INTO titles(library_type,title_key,title,display_title,kind,needs_review) "
            "VALUES('tv','the office','The Office','The Office','series',1)"
        ).lastrowid
        episode_id = connection.execute(
            "INSERT INTO episodes(title_id,needs_review,review_reason) VALUES(?,1,'Episode number missing')",
            (title_id,),
        ).lastrowid
        connection.execute(
            """INSERT INTO media_files(location_id,relative_path,episode_id,file_size,modified_ns)
               VALUES('tv','The Office/unknown.mkv',?,100,200)""", (episode_id,)
        )
        connection.execute("PRAGMA user_version=1")
        connection.commit()
        connection.close()

        repository = LibraryRepository(self.index_path, self.user_path)
        try:
            self.assertEqual(repository.connection.execute("PRAGMA user_version").fetchone()[0], 2)
            issues = repository.list_scan_issues("tv")
            self.assertEqual(len(issues), 1)
            self.assertEqual(issues[0]["reason"], "Episode number missing")
        finally:
            repository.close()

    def test_tv_scan_and_file_level_review_queue_are_repeatable(self) -> None:
        root = self.root / "TV"
        valid = root / "The Office" / "Season 2" / "The Office - S02E03.mkv"
        invalid = root / "The Office" / "Season 2" / "unclear release.mkv"
        valid.parent.mkdir(parents=True)
        valid.write_bytes(b"episode")
        invalid.write_bytes(b"unclear")
        repository = LibraryRepository(self.index_path, self.user_path)
        try:
            scanner = LibraryScanner(repository, root, "tv", "tv", probe_metadata=False)
            scanner.scan()
            episode = repository.connection.execute(
                "SELECT e.season_number,e.episode_number FROM episodes e JOIN titles t USING(title_id) "
                "WHERE t.title='The Office' AND e.needs_review=0"
            ).fetchone()
            self.assertEqual(tuple(episode), (2, 3))
            issues = repository.list_scan_issues("tv")
            self.assertEqual(len(issues), 1)
            self.assertEqual(issues[0]["relative_path"], "The Office/Season 2/unclear release.mkv")

            scanner.scan()
            self.assertEqual(len(repository.list_scan_issues("tv")), 1)

            renamed = invalid.parent / "The Office S02E04.mkv"
            invalid.rename(renamed)
            scanner.scan()
            self.assertEqual(repository.list_scan_issues("tv"), [])
        finally:
            repository.close()

    def test_root_level_movie_filename_is_cleaned_and_unclassifiable_movie_is_reviewed(self) -> None:
        root = self.root / "Movies"
        root.mkdir()
        (root / "John.Wick.2014.1080p.BluRay.x264.mkv").write_bytes(b"movie")
        (root / "1080p.HEVC.mkv").write_bytes(b"unknown")
        repository = LibraryRepository(self.index_path, self.user_path)
        try:
            scanner = LibraryScanner(repository, root, "movies", "movies", probe_metadata=False)
            scanner.scan()
            movie = repository.connection.execute(
                "SELECT title,year FROM movies WHERE title LIKE 'John%'"
            ).fetchone()
            self.assertEqual(tuple(movie), ("John Wick", 2014))
            issues = repository.list_scan_issues("movies")
            self.assertEqual(len(issues), 1)
            self.assertIn("1080p.HEVC.mkv", issues[0]["relative_path"])
        finally:
            repository.close()


if __name__ == "__main__":
    unittest.main()

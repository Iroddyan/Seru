"""M6 Cartoons migration planning and execution use disposable fixtures only."""
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from seru.config.settings import Settings
from seru.database.repository import LibraryRepository, unwatched_location_id
from seru.library.migration import (apply_cartoon_migration_plan, apply_mark_watched_plan,
                                    build_cartoon_migration_plan, build_mark_watched_plan,
                                    undo_cartoon_migration)
from seru.library.scanner import LibraryScanner


class CartoonMigrationTests(unittest.TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory(prefix="seru-m6-")
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name)
        self.data = self.base / "data"
        self.env = patch.dict(os.environ, {"XDG_DATA_HOME": str(self.data)})
        self.env.start()
        self.addCleanup(self.env.stop)
        self.tv = self.base / "TV Shows" / "Library"
        self.movies = self.base / "Movies" / "Library"
        self.cartoons = self.base / "Cartoons"
        self.unwatched_base = self.base / "Organized Titles"
        self.unwatched_cartoons = self.unwatched_base / "Cartoons"
        for root in (self.tv, self.movies, self.cartoons, self.unwatched_cartoons):
            root.mkdir(parents=True)
        self.settings = Settings(self.base / "settings.json")
        self.settings.data["libraries"] = {
            "tv": [str(self.tv)], "movies": [str(self.movies)], "cartoons": [str(self.cartoons)]
        }
        self.settings.data["unwatched_folder"] = str(self.unwatched_base)
        self.database = self.data / "seru" / "index.db"
        self.repo = LibraryRepository(self.database)
        self.addCleanup(self.repo.close)

    def add_media(self, root, relative, library, location, title, title_key, *, movie):
        path = root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"disposable M6 migration fixture")
        result = LibraryScanner(self.repo, root, location, library, probe_metadata=False).scan()
        self.assertEqual(result.errors, 0)
        row = self.repo.connection.execute(
            "SELECT title_id FROM titles WHERE library_type=? AND title_key=?", (library, title_key)
        ).fetchone()
        self.assertIsNotNone(row, title)
        return int(row["title_id"]), path

    def add_animation_metadata(self, library, title_key, provider_id="fixture"):
        self.repo.cache_metadata("tmdb", provider_id,
                                 json.dumps({"genres": [{"name": "Animation"}, {"name": "Family"}]}))
        self.repo.set_metadata_match(library, title_key, "tmdb", provider_id)

    def test_plan_routes_watched_and_unwatched_and_keeps_uncertain_items_out(self):
        _, watched = self.add_media(self.movies, "Film (2020)/Film (2020).mkv", "movies", "movies",
                                   "Film (2020)", "film (2020)", movie=True)
        self.add_animation_metadata("movies", "film (2020)")
        self.add_media(self.tv, "Bluey/Season 01/Bluey - S01E01.mkv", "tv", "tv",
                       "Bluey", "bluey", movie=False)
        plan = build_cartoon_migration_plan(self.repo, self.settings)
        self.assertEqual(len(plan.candidates), 1)
        candidate = plan.candidates[0]
        self.assertTrue(candidate.eligible, candidate.reason)
        self.assertEqual(candidate.files[0].source, watched)
        self.assertEqual(candidate.files[0].destination,
                         self.cartoons / "Film (2020)" / "Film (2020).mkv")
        self.assertIn(("tv", "Bluey"), plan.unclassified)

    def test_move_transfers_metadata_favorites_corrections_and_added_date(self):
        title_id, source = self.add_media(
            self.movies, "Film (2020)/Film (2020).mkv", "movies", "movies",
            "Film (2020)", "film (2020)", movie=True,
        )
        self.add_animation_metadata("movies", "film (2020)")
        media = self.repo.connection.execute(
            "SELECT media_file_id,device_id,inode,file_size,modified_ns FROM media_files WHERE location_id='movies'"
        ).fetchone()
        self.repo.connection.execute("UPDATE media_files SET discovered_at='2001-02-03 04:05:06'")
        self.repo.connection.commit()
        self.repo.set_favorite(title_id, True)
        self.repo.set_metadata_override("movies", "film (2020)", "tmdb", "fixture")
        self.repo.user_connection.execute(
            """INSERT INTO file_corrections(location_id,root_path,relative_path,device_id,inode,file_size,
               modified_ns,title,item_kind,season_number,episode_number,episode_end_number)
               VALUES(?,?,?,?,?,?,?,?,?,?,?,?)""",
            ("movies", str(self.movies.resolve()), "Film (2020)/Film (2020).mkv",
             media["device_id"], media["inode"], media["file_size"], media["modified_ns"],
             "Film (2020)", "movie", None, None, None),
        )
        self.repo.user_connection.commit()

        plan = build_cartoon_migration_plan(self.repo, self.settings)
        candidate = plan.eligible[0]
        with patch.dict(os.environ, {"XDG_DATA_HOME": str(self.base / "other-data")}):
            manifest, errors = apply_cartoon_migration_plan(plan, {candidate.candidate_id}, self.database)
        self.assertEqual(manifest.parent, self.database.parent / "operations")
        self.assertTrue(manifest.is_file())
        self.assertEqual(errors, [])
        self.assertFalse(source.exists())
        destination = self.cartoons / "Film (2020)" / "Film (2020).mkv"
        self.assertTrue(destination.is_file())

        migrated = LibraryRepository(self.database)
        self.addCleanup(migrated.close)
        self.assertTrue(migrated.is_favorite("cartoons", "film (2020)"))
        self.assertEqual(migrated.metadata_override("cartoons", "film (2020)")["provider_id"], "fixture")
        self.assertEqual(migrated._progress_index_files(("movies", "film (2020)")), [])
        self.assertIsNone(migrated.connection.execute(
            "SELECT 1 FROM titles WHERE library_type='movies' AND title_key='film (2020)'"
        ).fetchone())
        self.assertEqual(len(migrated._progress_index_files(("cartoons", "film (2020)"))), 1)
        added = migrated.connection.execute(
            "SELECT discovered_at FROM media_files WHERE location_id='cartoons'"
        ).fetchone()[0]
        self.assertEqual(added, "2001-02-03 04:05:06")
        correction = migrated.user_connection.execute("SELECT * FROM file_corrections").fetchone()
        self.assertEqual((correction["location_id"], correction["relative_path"]),
                         ("cartoons", "Film (2020)/Film (2020).mkv"))
        self.assertIsNone(migrated.user_connection.execute(
            "SELECT 1 FROM favorites WHERE library_type='movies' AND title_key='film (2020)'"
        ).fetchone())

        self.assertEqual(undo_cartoon_migration(manifest, self.database), [])
        self.assertTrue(source.is_file())
        self.assertFalse(destination.exists())
        restored = LibraryRepository(self.database)
        self.addCleanup(restored.close)
        self.assertTrue(restored.is_favorite("movies", "film (2020)"))
        self.assertEqual(restored.metadata_override("movies", "film (2020)")["provider_id"], "fixture")
        self.assertEqual(restored.connection.execute(
            "SELECT discovered_at FROM media_files WHERE location_id='movies'"
        ).fetchone()[0], "2001-02-03 04:05:06")
        correction = restored.user_connection.execute("SELECT * FROM file_corrections").fetchone()
        self.assertEqual((correction["location_id"], correction["relative_path"]),
                         ("movies", "Film (2020)/Film (2020).mkv"))

    def test_destination_conflict_and_unavailable_source_are_not_selectable(self):
        _, source = self.add_media(self.movies, "Film (2020)/Film (2020).mkv", "movies", "movies",
                                   "Film (2020)", "film (2020)", movie=True)
        self.add_animation_metadata("movies", "film (2020)")
        target = self.cartoons / "Film (2020)"
        target.mkdir()
        plan = build_cartoon_migration_plan(self.repo, self.settings)
        self.assertFalse(plan.candidates[0].eligible)
        self.assertIn("already exists", plan.candidates[0].reason)
        self.assertTrue(source.exists())

    def test_anime_is_never_included_even_with_animation_genre(self):
        anime = self.base / "Anime"
        anime.mkdir()
        _, _ = self.add_media(anime, "Film/Film.mkv", "anime", "anime", "Film", "film", movie=True)
        self.add_animation_metadata("anime", "film")
        plan = build_cartoon_migration_plan(self.repo, self.settings)
        self.assertEqual(plan.candidates, [])

    def test_series_move_keeps_each_episode_on_its_original_side(self):
        self.settings.data["unwatched_folder"] = str(self.unwatched_base)
        watched_episode = self.tv / "Bluey" / "Season 01" / "Bluey - S01E01.mkv"
        watched_episode.parent.mkdir(parents=True)
        watched_episode.write_bytes(b"watched episode")
        self.assertEqual(LibraryScanner(self.repo, self.tv, "tv", "tv", probe_metadata=False).scan().errors, 0)
        unwatched_tv = self.unwatched_base / "TV Shows"
        unwatched_episode = unwatched_tv / "Bluey" / "Season 01" / "Bluey - S01E02.mkv"
        unwatched_episode.parent.mkdir(parents=True)
        unwatched_episode.write_bytes(b"unwatched episode")
        source_unwatched_location = unwatched_location_id("tv", "TV Shows")
        self.assertEqual(LibraryScanner(self.repo, unwatched_tv, source_unwatched_location,
                                        "tv", probe_metadata=False).scan().errors, 0)
        self.add_animation_metadata("tv", "bluey")

        plan = build_cartoon_migration_plan(self.repo, self.settings)
        candidate = plan.eligible[0]
        self.assertEqual(len(candidate.files), 2)
        self.assertEqual({"unwatched" if file.destination_location.startswith("unwatched:") else "watched"
                          for file in candidate.files}, {"watched", "unwatched"})
        manifest, errors = apply_cartoon_migration_plan(plan, {candidate.candidate_id}, self.database)
        self.assertTrue(manifest.is_file())
        self.assertEqual(errors, [])
        self.assertFalse(watched_episode.exists())
        self.assertFalse(unwatched_episode.exists())
        self.assertTrue((self.cartoons / "Bluey" / "Season 01" / watched_episode.name).is_file())
        self.assertTrue((self.unwatched_cartoons / "Bluey" / "Season 01" / unwatched_episode.name).is_file())
        locations = {row[0] for row in self.repo.connection.execute(
            "SELECT DISTINCT location_id FROM media_files WHERE "
            "(episode_id IN (SELECT episode_id FROM episodes WHERE title_id=(SELECT title_id FROM titles "
            "WHERE library_type='cartoons' AND title_key='bluey')))"
        )}
        self.assertEqual(locations, {"cartoons", unwatched_location_id("cartoons", "Cartoons")})

    def test_mark_as_watched_moves_only_unwatched_files_and_is_reversible(self):
        self.settings.data["unwatched_folder"] = str(self.unwatched_base)
        watched_episode = self.tv / "Bluey" / "Season 01" / "Bluey - S01E01.mkv"
        watched_episode.parent.mkdir(parents=True)
        watched_episode.write_bytes(b"watched episode")
        self.assertEqual(LibraryScanner(self.repo, self.tv, "tv", "tv", probe_metadata=False).scan().errors, 0)
        unwatched_tv = self.unwatched_base / "TV Shows"
        unwatched_episode = unwatched_tv / "Bluey" / "Season 01" / "Bluey - S01E02.mkv"
        unwatched_episode.parent.mkdir(parents=True)
        unwatched_episode.write_bytes(b"unwatched episode")
        unwatched_location = unwatched_location_id("tv", "TV Shows")
        self.assertEqual(LibraryScanner(self.repo, unwatched_tv, unwatched_location,
                                        "tv", probe_metadata=False).scan().errors, 0)
        title_id = self.repo.connection.execute(
            "SELECT title_id FROM titles WHERE library_type='tv' AND title_key='bluey'"
        ).fetchone()[0]
        self.repo.set_favorite(title_id, True)
        episode_id = self.repo.connection.execute(
            "SELECT episode_id FROM episodes WHERE title_id=? AND episode_number=2", (title_id,)
        ).fetchone()[0]
        self.repo.record_launch(title_id, episode_id, location_id=unwatched_location)
        self.repo.connection.execute("UPDATE media_files SET discovered_at='2002-03-04 05:06:07'")
        self.repo.connection.commit()

        plan = build_mark_watched_plan(self.repo, self.settings, ("tv", "bluey"))
        self.assertTrue(plan.eligible, plan.reason)
        self.assertEqual(len(plan.files), 1)
        destination = self.tv / "Bluey" / "Season 01" / unwatched_episode.name
        self.assertEqual(plan.files[0].destination, destination)
        with patch.dict(os.environ, {"XDG_DATA_HOME": str(self.base / "other-data")}):
            manifest, errors = apply_mark_watched_plan(plan, self.database)
        self.assertEqual(manifest.parent, self.database.parent / "operations")
        self.assertTrue(manifest.is_file())
        self.assertEqual(errors, [])
        self.assertTrue(watched_episode.is_file())
        self.assertFalse(unwatched_episode.exists())
        self.assertTrue(destination.is_file())
        history = self.repo.user_connection.execute("SELECT location_id,relative_path FROM launch_history").fetchone()
        self.assertEqual(tuple(history), ("tv", "Bluey/Season 01/Bluey - S01E02.mkv"))
        self.assertTrue(self.repo.is_favorite("tv", "bluey"))

        self.assertEqual(undo_cartoon_migration(manifest, self.database), [])
        self.assertTrue(unwatched_episode.is_file())
        self.assertFalse(destination.exists())
        history = self.repo.user_connection.execute("SELECT location_id,relative_path FROM launch_history").fetchone()
        self.assertEqual(tuple(history), (unwatched_location, "Bluey/Season 01/Bluey - S01E02.mkv"))
        self.assertEqual(build_mark_watched_plan(self.repo, self.settings, ("tv", "bluey")).files[0].source,
                         unwatched_episode)


if __name__ == "__main__":
    unittest.main()

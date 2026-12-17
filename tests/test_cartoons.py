"""Mixed Cartoons library fixtures; no live media or user data is opened."""
from pathlib import Path
import os
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from seru.database.repository import LibraryRepository, unwatched_location_id
from seru.library.organizer import apply_plan, build_plan
from seru.library.scanner import LibraryScanner
from seru.metadata.sync import load_titles


class CartoonsLibraryTests(unittest.TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory(prefix="seru-cartoons-")
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name)
        self.watched = self.base / "Cartoons"
        self.unwatched = self.base / "Organized Titles" / "Cartoons"
        self.watched.mkdir()
        self.unwatched.mkdir(parents=True)
        self.env = patch.dict(os.environ, {"XDG_DATA_HOME": str(self.base / "data")})
        self.env.start()
        self.addCleanup(self.env.stop)
        self.repo = LibraryRepository(self.base / "index.db")
        self.addCleanup(self.repo.close)

    @staticmethod
    def media(root, relative):
        path = root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"tiny disposable media fixture")
        return path

    def scan(self, root=None, location="cartoons"):
        return LibraryScanner(self.repo, root or self.watched, location,
                              "cartoons", probe_metadata=False).scan()

    def titles(self):
        return {row["title_key"]: dict(row) for row in self.repo.connection.execute("SELECT * FROM titles")}

    def test_flat_small_films_keep_sequel_numbers_and_years_on_both_sides(self):
        self.media(self.watched, "The Bad Guys - 2.mp4")
        self.media(self.watched, "Open Season 2.mkv")
        self.media(self.watched, "Mystery Season 2.mkv")
        self.media(self.watched, "Looney Tunes; Classic Bugs Bunny & Daffy Duck (1080p).mp4")
        self.media(self.unwatched, "Toy Story 5 (2026) - [1080p HEVC AAC].mp4")
        self.media(self.unwatched, "Zootopia 2 (2025) - [1080p HEVC AAC].mp4")
        self.assertEqual(self.scan().errors, 0)
        location = unwatched_location_id("cartoons", "Cartoons")
        self.assertEqual(self.scan(self.unwatched, location).errors, 0)
        rows = self.titles()
        self.assertEqual(set(rows), {"the bad guys - 2", "open season 2", "mystery season 2",
                                     "looney tunes; classic bugs bunny & daffy duck",
                                     "toy story 5 (2026)", "zootopia 2 (2025)"})
        self.assertTrue(all(row["kind"] == "movie" and not row["needs_review"] for row in rows.values()))
        self.assertEqual((rows["toy story 5 (2026)"]["display_title"], rows["toy story 5 (2026)"]["year"]),
                         ("Toy Story 5", 2026))
        self.assertEqual({row["title_key"] for row in self.repo.list_anime("cartoons", folder_filter="watched")},
                         {"the bad guys - 2", "open season 2", "mystery season 2",
                          "looney tunes; classic bugs bunny & daffy duck"})
        self.assertEqual({row["title_key"] for row in self.repo.list_anime("cartoons", folder_filter="downloads")},
                         {"toy story 5 (2026)", "zootopia 2 (2025)"})
        queued = {item.title_key: item for item in load_titles(self.repo.connection)}
        self.assertEqual((queued["toy story 5 (2026)"].kind, queued["toy story 5 (2026)"].title,
                          queued["toy story 5 (2026)"].year), ("movie", "Toy Story 5", 2026))
        self.assertEqual(self.repo.connection.execute("SELECT count(*) FROM episodes").fetchone()[0], 0)

    def test_explicit_episodes_and_season_folders_still_identify_series(self):
        for relative in ("Bluey - S02E003.mkv", "Gravity Falls - 1x02.mkv", "Hilda - E004.mkv",
                         "DuckTales/Season 02/03.mkv"):
            self.media(self.watched, relative)
        self.assertEqual(self.scan().errors, 0)
        rows = self.titles()
        self.assertEqual(set(rows), {"bluey", "gravity falls", "hilda", "ducktales"})
        self.assertTrue(all(row["kind"] == "series" and not row["needs_review"] for row in rows.values()))
        episodes = {row["title_key"]: (row["season_number"], row["episode_number"])
                    for row in self.repo.connection.execute(
                        "SELECT t.title_key,e.season_number,e.episode_number FROM episodes e JOIN titles t USING(title_id)")}
        self.assertEqual(episodes, {"bluey": (2, 3), "gravity falls": (1, 2),
                                    "hilda": (None, 4), "ducktales": (2, 3)})

    def test_organization_rescan_agrees_and_keeps_added_dates_and_associations(self):
        self.media(self.watched, "Toy Story 5 (2026) - [1080p HEVC AAC].mp4")
        self.media(self.watched, "WALL-E.mp4")
        self.media(self.watched, "Bluey - S01E001.mkv")
        self.scan()
        movie = self.titles()["toy story 5 (2026)"]
        self.repo.set_favorite(movie["title_id"], True)
        self.repo.set_metadata_match("cartoons", movie["title_key"], "tmdb", "fixture")
        self.repo.connection.execute("UPDATE media_files SET discovered_at='2001-02-03 04:05:06',"
                                     "probe_status='ok',height=1080,video_codec='hevc',audio_codec='aac'")
        self.repo.commit()
        plan = build_plan(self.repo, self.watched, "cartoons", "cartoons")
        self.assertEqual(plan.skipped, [])
        self.assertEqual({action.destination.relative_to(self.watched).as_posix() for action in plan.actions},
                         {"Toy Story 5 (2026)/Toy Story 5 (2026).mp4", "WALL-E/WALL-E.mp4",
                          "Bluey/Season 01/Bluey - S01E001 - [1080p HEVC AAC].mkv"})
        _, errors = apply_plan(plan, self.watched)
        self.assertEqual(errors, [])
        self.assertEqual(self.scan().errors, 0)
        self.assertEqual(build_plan(self.repo, self.watched, "cartoons", "cartoons").actions, [])
        self.assertEqual(set(self.titles()), {"toy story 5 (2026)", "wall-e", "bluey"})
        self.assertEqual({row[0] for row in self.repo.connection.execute("SELECT discovered_at FROM media_files")},
                         {"2001-02-03 04:05:06"})
        self.assertTrue(self.repo.is_favorite("cartoons", "toy story 5 (2026)"))
        self.assertEqual(self.repo.metadata_match("cartoons", "toy story 5 (2026)")["provider_id"], "fixture")

    def test_mixed_title_stays_series_until_its_last_episode_is_removed(self):
        episode = self.media(self.watched, "Example/Season 01/Example S01E01.mkv")
        self.media(self.watched, "Example/Example Movie.mkv")
        self.scan()
        self.assertEqual(self.titles()["example"]["kind"], "series")
        episode.unlink()
        self.scan()
        self.assertEqual(self.titles()["example"]["kind"], "movie")
        self.assertEqual(load_titles(self.repo.connection)[0].kind, "movie")

    def test_ambiguous_files_need_review_and_are_not_organized(self):
        self.media(self.watched, "1080p HEVC AAC.mkv")
        self.media(self.watched, "x.mkv")
        self.scan()
        self.assertEqual(self.repo.scan_issue_count(), 2)
        plan = build_plan(self.repo, self.watched, "cartoons", "cartoons")
        self.assertEqual(plan.actions, [])
        self.assertEqual(len(plan.skipped), 2)
        self.assertEqual(load_titles(self.repo.connection), [])

    def test_specials_keep_season_zero_and_dotted_folder_titles_survive(self):
        self.media(self.watched, "Bluey - S00E001.mkv")
        self.media(self.watched, "Fantastic Mr. Fox (2009)/Fantastic Mr. Fox (2009).mp4")
        self.assertEqual(self.scan().errors, 0)
        self.assertIn("fantastic mr fox (2009)", self.titles())
        episode = self.repo.connection.execute("SELECT season_number,episode_number FROM episodes").fetchone()
        self.assertEqual(tuple(episode), (0, 1))


if __name__ == "__main__":
    unittest.main()

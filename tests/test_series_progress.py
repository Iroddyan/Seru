"""Series viewing evidence is independent of file position and folder placement."""
import unittest

import test_progress as fixtures
from test_episode_coverage import file
from seru.database.coverage import save_policy
from seru.metadata.episode_coverage import Policy
from seru.presentation.series_progress import series_progress
from seru.ui.watching import watching_groups, _progress_fraction


class SeriesRules(unittest.TestCase):
    def test_overlap_duplicates_extras_and_season_restart(self):
        files = [file(1, end=2), file(2), file(2), file(1, season=0), file(1, season=2)]
        for index, row in enumerate(files):
            row.update(media_file_id=index, coverage_policy=Policy("custom", "S1=1-2 | S2=1"))
        result = series_progress("tv", "example", files, {0, 1, 2, 3}, {})
        self.assertEqual((result.watched, result.total, result.status), (2, 3, None))
        self.assertEqual(series_progress("tv", "example", files, set(range(5)), {}).status, "Finished")

    def test_count_without_status_does_not_prove_an_ongoing_run(self):
        payload = {"last_episode_to_air": {"season_number": 1, "episode_number": 1}}
        result = series_progress("tv", "example", [file(1, media_file_id=4)], {4}, payload)
        self.assertEqual(result.fraction, 1)
        self.assertIsNone(result.status)

    def test_canon_and_unverified_numbering(self):
        rows = [file(1, end=176, media_file_id=1)]
        result = series_progress("anime", "Black Clover", rows, {1}, {})
        self.assertEqual(result.watched, result.total)
        self.assertEqual(result.total, 158)
        self.assertEqual(result.status, "Caught Up")
        rows.append(file(1, season=2, media_file_id=2))
        self.assertIsNone(series_progress("anime", "Black Clover", rows, {1, 2}, {}).status)


class SeriesHistory(unittest.TestCase):
    def setUp(self):
        self.f = fixtures.ProgressTests()
        self.f.setUp()
        self.addCleanup(self.f.doCleanups)
        self.repo = self.f.repo
        self.title, self.first, self.path = self.f.index()
        _, self.last, _ = self.f.index(name="S01E02.mkv", number=2)

    def complete(self, item):
        self.repo.set_title_progress(self.title, item, completed=True)

    def groups(self):
        return watching_groups(self.repo.watching_overview())

    def test_last_only_and_unknown_totals(self):
        self.complete(self.last)
        entry, = self.groups()["In Progress"]
        self.assertEqual(_progress_fraction(entry), .5)
        self.assertEqual(entry["card"]["series"].caption, "Local episodes watched · 1/2")
        self.complete(self.first)
        self.complete(self.last)
        self.assertTrue(self.groups()["In Progress"])
        self.assertFalse(self.repo.continue_titles(include_caught_up=True))

    def test_ongoing_new_release_and_final(self):
        self.repo.set_watching(self.title, True)
        self.repo.cache_metadata("tmdb", "show", '{"status":"Returning Series","last_episode_to_air":'
                                 '{"season_number":1,"episode_number":2}}')
        self.repo.set_metadata_match("tv", "example", "tmdb", "show")
        self.complete(self.last)
        self.assertFalse(self.groups()["Caught Up"])
        self.complete(self.first)
        groups = self.groups()
        self.assertEqual(groups["Caught Up"], groups["Up Next"])
        self.assertEqual(len(groups["All"]), 1)
        self.assertEqual(len(self.repo.continue_titles(include_caught_up=True)), 1)
        self.repo.cache_metadata("tmdb", "show", '{"status":"Returning Series","last_episode_to_air":'
                                 '{"season_number":1,"episode_number":3}}')
        self.assertEqual(self.groups()["In Progress"][0]["card"]["series"].total, 3)
        self.repo.cache_metadata("tmdb", "show", '{"status":"Ended","seasons":'
                                 '[{"season_number":1,"episode_count":2}]}')
        self.assertTrue(self.groups()["Finished"])
        self.assertFalse(self.repo.up_next_titles())
        self.assertFalse(self.repo.continue_titles())
        self.assertFalse(self.repo.continue_titles(include_caught_up=True))

    def test_missing_last_file_keeps_verified_earlier_progress(self):
        save_policy(self.repo, self.title, ("tv", "example"), Policy("custom", "1-2"))
        self.complete(self.last)
        self.complete(self.first)
        self.path.unlink()
        entry, = self.groups()["In Progress"]
        self.assertEqual(_progress_fraction(entry), .5)
        self.assertFalse(self.repo.continue_titles(include_caught_up=True))

    def test_rewatch_and_replacement(self):
        save_policy(self.repo, self.title, ("tv", "example"), Policy("custom", "1-2"))
        self.complete(self.first)
        self.complete(self.last)
        self.repo.set_title_progress(self.title, self.last, position_ms=35000, duration_ms=100000)
        entry, = self.groups()["In Progress"]
        self.assertEqual(entry["next_action"].kind, "continue")
        self.assertEqual(_progress_fraction(entry), 1)
        self.path.write_bytes(b"replacement")
        self.complete(self.last)
        self.assertEqual(_progress_fraction(self.groups()["In Progress"][0]), .5)

    def test_short_checkpoint_does_not_hide_previous_completion(self):
        self.complete(self.first)
        self.repo.set_title_progress(self.title, self.last, position_ms=1000, duration_ms=100000)
        self.assertEqual(_progress_fraction(self.groups()["In Progress"][0]), .5)
        self.assertFalse(self.repo.continue_titles())

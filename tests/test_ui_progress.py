"""Playback copy uses only recorded facts and handles unknown or missing files."""
import unittest

from seru.ui.playback_progress import format_time, progress_caption, progress_description


class ProgressPresentationTests(unittest.TestCase):
    def test_unknown_progress_and_position(self):
        self.assertEqual(progress_description(None), "No saved progress")
        self.assertEqual(progress_description({"item_kind": "episode", "season_number": 1,
                                               "episode_number": 5, "available": True}),
                         "Season 1 · Episode 5 · Position unknown")

    def test_episode_ranges_position_and_missing_file(self):
        result = progress_description({"item_kind": "episode", "season_number": 2,
                                       "episode_number": 5, "episode_end_number": 6,
                                       "position_ms": 83500, "duration_ms": 120000,
                                       "available": False})
        self.assertEqual(result, "Season 2 · Episode 5–6 · 1:23 / 2:00 · Files moved or archived")

    def test_completion_is_item_level(self):
        self.assertEqual(progress_description({"item_kind": "movie", "movie_title": "Movie A",
                                               "completed": True, "available": True}),
                         "Movie A · Finished")
        self.assertEqual(format_time(3723000), "1:02:03")

    def test_compact_caption_uses_supplied_story_unit_or_omits_unknown_unit(self):
        progress = {"item_kind": "episode", "episode_number": 4, "position_ms": 31000,
                    "duration_ms": 120000, "available": True}
        self.assertEqual(progress_caption(progress, "Episode 4 of Cour 2"),
                         "Episode 4 of Cour 2 · 0:31 of 2:00")
        self.assertEqual(progress_caption(progress), "Episode 4 · 0:31 of 2:00")

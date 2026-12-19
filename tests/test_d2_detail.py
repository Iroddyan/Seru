"""Detail-page media facts and outlier presentation."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from seru.ui.library_detail import (
    default_playback_episode, dominant_specs, duration_fact, episode_chips,
    episode_column_limit,
)


def episode(height=1080, video="h264", audio="aac", duration=1440):
    return {"height": height, "video_codec": video, "audio_codec": audio,
            "duration_seconds": duration, "season_number": 1}


class DetailSpecificationTests(unittest.TestCase):
    def test_detail_grid_targets_two_rows_without_changing_six_to_eight_column_bounds(self):
        self.assertEqual(episode_column_limit(12), 6)
        self.assertEqual(episode_column_limit(13), 7)
        self.assertEqual(episode_column_limit(24), 8)

    def test_identical_facts_show_once_and_duration_remains(self):
        rows = [episode(), episode(video="avc")]
        dominant = dominant_specs(rows)
        self.assertEqual(dominant, {"height": "1080p", "video_codec": "H.264", "audio_codec": "AAC"})
        self.assertEqual(episode_chips(rows[0], {}, False, None, dominant=dominant), ["24m"])

    def test_outlier_retains_only_different_facts(self):
        rows = [episode(), episode(), episode(height=720, video="hevc")]
        dominant = dominant_specs(rows)
        self.assertEqual(episode_chips(rows[2], {}, False, None, dominant=dominant),
                         ["720p", "HEVC", "24m"])

    def test_tied_values_are_not_presented_as_dominant(self):
        rows = [episode(height=720), episode(height=1080), episode(height=None, audio=None)]
        dominant = dominant_specs(rows)
        self.assertNotIn("height", dominant)
        self.assertEqual(episode_chips(rows[0], {}, False, None, dominant=dominant), ["720p", "24m"])
        self.assertEqual(duration_fact(8580), "2h 23m")

    def test_unknown_facts_do_not_hide_known_outliers(self):
        self.assertEqual(dominant_specs([episode(height=None, video=None, audio=None)]), {})
        self.assertEqual(episode_chips(episode(), {}, False, None, dominant={}),
                         ["1080p", "H.264", "AAC", "24m"])


class DefaultPlaybackTests(unittest.TestCase):
    def test_prefers_available_unwatched_files_in_episode_order(self):
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            rows = [dict(root_path=temporary, relative_path=name, location_id=location,
                         season_number=1, episode_number=number)
                    for name, location, number in (
                        ("watched.mkv", "default", 1),
                        ("later.mkv", "unwatched:tv", 3),
                        ("missing.mkv", "unwatched:tv", 1),
                        ("first.mkv", "unwatched:tv", 2))]
            for name in ("watched.mkv", "later.mkv", "first.mkv"):
                (root / name).write_bytes(b"temporary fixture")
            self.assertIs(default_playback_episode(rows), rows[3])
            (root / "first.mkv").unlink()
            (root / "later.mkv").unlink()
            self.assertIs(default_playback_episode(rows), rows[0])
            (root / "watched.mkv").unlink()
            self.assertIsNone(default_playback_episode(rows))

    def test_inaccessible_location_does_not_abort_selection(self):
        row = dict(root_path="/temporary-fixture", relative_path="file.mkv", location_id="default",
                   season_number=1, episode_number=1)
        with patch("seru.ui.library_detail.Path.is_file", side_effect=PermissionError):
            self.assertIsNone(default_playback_episode([row]))

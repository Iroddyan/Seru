"""Detail-page media facts and outlier presentation."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

from seru.database.repository import LibraryRepository, unwatched_location_id
from seru.media.ffprobe import MediaMetadata
from seru.ui.library_detail import (
    DetailHeroMixin, default_playback_episode, dominant_specs, duration_fact, episode_chips,
    dominant_specs_by_group, episode_column_limit, format_specs, resolution_fact,
    show_season_heading, summary_specs, technical_specs,
)
from seru.presentation.story_units import build_episode_layout


def episode(height=1080, video="h264", audio="aac", duration=1440, width=None):
    return {"width": width, "height": height, "video_codec": video, "audio_codec": audio,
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

    def test_hero_line_shows_every_tied_value_instead_of_hiding_the_field(self):
        mixed = [episode(video="hevc"), episode(video="hevc"), episode(video="avc"), episode(video="avc")]
        self.assertNotIn("video_codec", dominant_specs(mixed))
        self.assertEqual(summary_specs(mixed)["video_codec"], "H.264 / HEVC")
        self.assertEqual(format_specs(summary_specs(mixed)), "1080p (H.264 / HEVC) AAC")
        resolutions = [episode(height=720), episode(height=1080)]
        self.assertEqual(summary_specs(resolutions)["height"], "1080p / 720p")

    def test_hero_line_shows_a_clear_majority_alone(self):
        rows = [episode(video="hevc"), episode(video="hevc"), episode(video="avc")]
        self.assertEqual(format_specs(summary_specs(rows)), "1080p HEVC AAC")
        self.assertEqual(format_specs(summary_specs([])), "")
        self.assertEqual(format_specs(summary_specs([episode(height=None, video=None, audio="aac")])), "AAC")

    def test_each_season_dedupes_against_its_own_baseline(self):
        rows = [episode(video="hevc")] * 3 + [episode(video="avc")] * 3
        baselines = dominant_specs_by_group(rows, [1, 1, 1, 2, 2, 2])
        self.assertEqual(baselines[1]["video_codec"], "HEVC")
        self.assertEqual(baselines[2]["video_codec"], "H.264")
        self.assertEqual(episode_chips(rows[0], {}, False, None, dominant=baselines[1]), ["24m"])
        self.assertEqual(episode_chips(rows[3], {}, False, None, dominant=baselines[2]), ["24m"])
        # Against the whole title the codecs tie, so every card repeated its codec.
        self.assertIn("HEVC", episode_chips(rows[0], {}, False, None, dominant=dominant_specs(rows)))

    def test_a_season_of_one_file_uses_the_title_baseline_so_differences_still_show(self):
        rows = [episode(video="hevc")] * 3 + [episode(video="avc")]
        baselines = dominant_specs_by_group(rows, [1, 1, 1, 2])
        self.assertEqual(baselines[2], dominant_specs(rows))
        self.assertIn("H.264", episode_chips(rows[3], {}, False, None, dominant=baselines[2]))

    def test_cropped_encodes_keep_their_standard_resolution_name(self):
        self.assertEqual(resolution_fact(1920, 1040), "1080p")
        self.assertEqual(resolution_fact(1920, 800), "1080p")
        self.assertEqual(resolution_fact(1280, 720), "720p")
        self.assertEqual(resolution_fact(1280, 544), "720p")
        self.assertEqual(resolution_fact(3840, 1600), "2160p")
        self.assertEqual(resolution_fact(None, 1080), "1080p")
        self.assertEqual(resolution_fact(1920, None), "1080p")
        self.assertIsNone(resolution_fact(None, None))

    def test_specs_use_width_so_a_1040_line_file_is_not_an_outlier(self):
        rows = [episode(width=1920, height=1040), episode(width=1920, height=1080)]
        self.assertEqual(technical_specs(rows[0])["height"], "1080p")
        self.assertEqual(dominant_specs(rows)["height"], "1080p")
        self.assertEqual(episode_chips(rows[0], {}, False, None, dominant=dominant_specs(rows)), ["24m"])

    def test_unknown_facts_do_not_hide_known_outliers(self):
        self.assertEqual(dominant_specs([episode(height=None, video=None, audio=None)]), {})
        self.assertEqual(episode_chips(episode(), {}, False, None, dominant={}),
                         ["1080p", "H.264", "AAC", "24m"])


class EpisodeQueryResolutionTests(unittest.TestCase):
    """The index query hands the detail page both dimensions, so cropped files label correctly."""

    def test_episode_and_movie_rows_carry_width_and_label_as_1080p(self):
        with TemporaryDirectory() as temporary:
            repo = LibraryRepository(Path(temporary) / "index.db")
            self.addCleanup(repo.close)
            for library in ("anime", "movies"):
                repo.begin_scan(library, Path(temporary) / library, library)
            repo.save_file("anime", "Show/S01E01.mkv", title="Show", title_key="show",
                           season_number=1, episode_number=1, episode_end_number=None,
                           is_movie=False, needs_review=False, review_reason=None,
                           file_size=10, modified_ns=1, device_id=None, inode=None,
                           metadata=MediaMetadata("hevc", "aac", 1920, 1040, 1440.0),
                           probe_status="ok", probe_error=None, library_type="anime")
            repo.save_file("movies", "Film.mkv", title="Film", title_key="film",
                           season_number=None, episode_number=None, episode_end_number=None,
                           is_movie=True, needs_review=False, review_reason=None,
                           file_size=10, modified_ns=1, device_id=None, inode=None,
                           metadata=MediaMetadata("hevc", "aac", 1920, 800, 5400.0),
                           probe_status="ok", probe_error=None, library_type="movies")
            repo.commit()
            for library in ("anime", "movies"):
                title_id = repo.list_anime(library)[0]["title_id"]
                (row,) = repo.anime_episodes(title_id, library)
                with self.subTest(library=library):
                    self.assertEqual(row["width"], 1920)
                    self.assertEqual(technical_specs(row)["height"], "1080p")


class SideCountsTests(unittest.TestCase):
    def test_counts_files_on_each_side_of_a_title(self):
        with TemporaryDirectory() as temporary:
            repo = LibraryRepository(Path(temporary) / "index.db")
            self.addCleanup(repo.close)
            unwatched = unwatched_location_id("anime", "downloads")
            for location in ("anime", unwatched):
                repo.begin_scan(location, Path(temporary) / location.replace(":", "_"), "anime")
            for location, season, number in (("anime", 1, 1), ("anime", 1, 2),
                                             (unwatched, 3, 1)):
                repo.save_file(location, f"Show/S{season:02d}E{number:02d}.mkv", title="Show",
                               title_key="show", season_number=season, episode_number=number,
                               episode_end_number=None, is_movie=False, needs_review=False,
                               review_reason=None, file_size=10, modified_ns=1, device_id=None,
                               inode=None, metadata=MediaMetadata("hevc", "aac", 1920, 1080, 1440.0),
                               probe_status="ok", probe_error=None, library_type="anime")
            repo.commit()
            title_id = repo.list_anime("anime")[0]["title_id"]
            self.assertEqual(repo.title_side_counts(title_id), {"watched": 2, "downloads": 1})
            self.assertEqual(repo.title_side_counts(title_id + 999), {"watched": 0, "downloads": 0})


class DetailHeroTests(unittest.TestCase):
    def test_late_local_art_cannot_replace_another_title(self):
        hero = Mock(_poster_fallback="poster.png", _backdrop_generation=5)
        with patch("seru.ui.library_detail.run_in_pool") as worker:
            DetailHeroMixin._show_title_backdrop(
                hero, {"local_frame": {"inode": 4}, "artwork_path": "sequel.jpg"})
        hero._show_backdrop.assert_called_once_with("poster.png")
        ready = worker.call_args.args[1]
        hero._backdrop_generation += 1
        ready(Path("sequel.jpg"))
        hero._show_backdrop.assert_called_once_with("poster.png")

    def test_metadata_does_not_add_a_synopsis_to_title_heroes(self):
        for field in ("overview", "description"):
            hero = Mock()
            DetailHeroMixin._set_show_metadata(hero, {field: "Plot text"}, "Title")
            hero.synopsis_label.set_label.assert_not_called()
            hero._update_synopsis.assert_not_called()
            hero.hero_info.append.assert_not_called()


class SeasonHeadingTests(unittest.TestCase):
    @staticmethod
    def layout(*seasons):
        return build_episode_layout([
            {"season_number": season, "relative_path": f"Show/S{season:02d}E01.mkv",
             "is_movie": False} for season in seasons])

    def test_lone_later_season_or_story_unit_gets_a_plain_heading(self):
        layouts = [self.layout(3, 3)]
        for name in ("Cour 1", "Final Arc", "Part 1"):
            layouts.append(build_episode_layout([
                {"season_number": 1, "relative_path": f"Show/{name}/E1.mkv"}]))
        for layout in layouts:
            self.assertTrue(show_season_heading(layout))
            self.assertFalse(layout.needs_selector)

    def test_lone_season_one_needs_no_heading_on_either_side(self):
        self.assertFalse(show_season_heading(self.layout(1, 1)))
        self.assertFalse(show_season_heading(self.layout()))

    def test_several_seasons_always_use_the_selector(self):
        layout = self.layout(1, 2)
        self.assertTrue(show_season_heading(layout))
        self.assertTrue(layout.needs_selector)

    def test_a_movie_page_has_no_season_heading(self):
        movie = build_episode_layout([{"season_number": None, "relative_path": "Film.mkv",
                                       "is_movie": True}])
        self.assertFalse(show_season_heading(movie))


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

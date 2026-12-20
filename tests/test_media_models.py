"""Typed media models retain index identity without implying viewing state."""
from dataclasses import FrozenInstanceError
import unittest

from seru.metadata.canon_runs import CanonRun
from seru.models import Episode, FileFingerprint, MediaFile, Movie, Season, Series, TitleIdentity


class MediaModelTests(unittest.TestCase):
    def test_series_models_seasoned_and_unnumbered_episodes(self):
        series = Series(
            TitleIdentity("anime", "example"), "Example",
            (Season(1, (Episode(1, 2, 1), Episode(None, season_number=1))),),
        )
        self.assertEqual(list(series.seasons[0].episodes[0].numbers()), [1, 2])
        self.assertEqual(list(series.seasons[0].episodes[1].numbers()), [])
        with self.assertRaises(FrozenInstanceError):
            series.title = "Another title"

    def test_media_file_has_exactly_one_indexed_item(self):
        identity = TitleIdentity("anime", "example")
        movie = Movie(identity, "Example", "example-movie", 2020)
        fingerprint = FileFingerprint(123, 456, 7, 8)
        episode = Episode(3, season_number=1)
        self.assertEqual(MediaFile("watched", "a.mkv", fingerprint, episode=episode).episode,
                         episode)
        self.assertEqual(MediaFile("watched", "b.mkv", fingerprint, movie=movie).movie, movie)
        with self.assertRaises(ValueError):
            MediaFile("watched", "a.mkv", fingerprint)
        with self.assertRaises(ValueError):
            MediaFile("watched", "a.mkv", fingerprint, episode=episode, movie=movie)

    def test_canon_coverage_deduplicates_ranges_and_ignores_unknown_numbers(self):
        run = CanonRun(frozenset({1, 2, 4}))
        ranges = [(1, 2), (2, None), (None, None), (4, 3)]
        self.assertEqual(run.indexed(ranges), {1, 2, 4})
        self.assertEqual(run.present(ranges), 3)
        self.assertTrue(run.complete(ranges))


if __name__ == "__main__":
    unittest.main()

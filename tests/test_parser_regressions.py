"""Regression fixtures based on names in the current Theatre/Anime library.

These are tiny placeholder files in temporary directories; the tests never
read, move, or modify media from the real library.
"""
from __future__ import annotations

from pathlib import Path
import tempfile
import unittest

from seru.library.parser import parse_media_file, parse_movie_file
from seru.library.scanner import LibraryScanner


class ParserRegressionTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)

    def tearDown(self) -> None:
        self.temp.cleanup()

    def media(self, relative: str, *, size: int = 1024) -> Path:
        path = self.root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("wb") as stream:
            stream.truncate(size)
        return path

    def parse(self, title: str, relative: str, *, size: int = 1024):
        title_dir = self.root / title
        path = self.media(f"{title}/{relative}", size=size)
        return parse_media_file(path, title_dir)

    def test_bleach_arc_numbers_do_not_become_seasons(self) -> None:
        parsed = self.parse(
            "Bleach",
            "001 - [Ep 001–020] The Substitute Arc/"
            "Bleach - E001 - [480p AVC VORBIS].mkv",
        )
        self.assertEqual((parsed.title, parsed.season_number, parsed.episode_number),
                         ("Bleach", None, 1))
        self.assertTrue(parsed.absolute_numbering)
        self.assertFalse(parsed.needs_review)

    def test_tybw_cour_range_normalizes_bleach_absolute_number(self) -> None:
        parsed = self.parse(
            "Bleach; Thousand-Year Blood War",
            "Cour 2 - [Episodes 14–26] The Separation/"
            "Bleach; Thousand-Year Blood War - E380 - [720p AVC AAC].mkv",
        )
        self.assertEqual(parsed.episode_number, 14)
        self.assertIsNone(parsed.season_number)
        self.assertTrue(parsed.absolute_numbering)

    def test_demon_slayer_arc_season_comes_from_episode_token(self) -> None:
        parsed = self.parse(
            "Demon Slayer",
            "04 - Swordsmith Village Arc (S3)/"
            "04 - Swordsmith Village Arc (S3) - S03E011 - [720p AVC OPUS].mkv",
        )
        self.assertEqual((parsed.season_number, parsed.episode_number), (3, 11))
        self.assertFalse(parsed.is_movie)

    def test_demon_slayer_numbered_infinity_castle_part_is_a_movie(self) -> None:
        parsed = self.parse(
            "Demon Slayer",
            "06 - Infinity Castle Trilogy/"
            "06 - Infinity Castle Trilogy - Movie 1 - [1080p AVC OPUS].mkv",
        )
        self.assertTrue(parsed.is_movie)
        self.assertFalse(parsed.needs_review)
        self.assertIsNone(parsed.episode_number)

    def test_overlord_s2_s3_s4_release_names_keep_episode_and_season_separate(self) -> None:
        cases = (
            ("Season 2/Overlord - S2 - 03.mkv", 2, 3),
            ("Season 3/Overlord - 3rd Season - 06.mkv", 3, 6),
            ("Season 4/Overlord - S04E008 - [1080p HEVC AAC].mkv", 4, 8),
        )
        for relative, season, episode in cases:
            with self.subTest(relative=relative):
                parsed = self.parse("Overlord", relative)
                self.assertEqual((parsed.season_number, parsed.episode_number), (season, episode))
                self.assertFalse(parsed.needs_review)

    def test_ambiguous_filename_is_reviewed_instead_of_guessed_from_resolution(self) -> None:
        parsed = self.parse("Unknown Show", "1080p HEVC AAC.mkv")
        self.assertTrue(parsed.needs_review)
        self.assertIsNone(parsed.episode_number)

    def test_scanner_keeps_arc_folder_inside_title_and_skips_manual_review(self) -> None:
        arc_file = self.media(
            "Library/Bleach/001 - [Ep 001–020] The Substitute Arc/"
            "Bleach - E001 - [480p AVC VORBIS].mkv"
        )
        self.media("Library/_Needs Manual Sorting/Unsorted/unknown.mkv")
        scanner = LibraryScanner(None, self.root / "Library")  # type: ignore[arg-type]

        self.assertEqual(scanner._title_directory(arc_file), self.root / "Library" / "Bleach")
        self.assertEqual(list(scanner._media_files()), [arc_file])

    def test_scanner_excludes_storage_bins_case_insensitively(self) -> None:
        kept = self.media("Library/Series/episode.mkv")
        for directory in (
            "Trash(Bin)", "tRaSh", "tRuNcAtEd", "aRcHiVe", "wOrKsPaCe",
            "_nEeDs MaNuAl SoRtInG", "_dUpLiCaTe ReViEw", ".hidden",
        ):
            self.media(f"Library/{directory}/episode.mkv")

        scanner = LibraryScanner(None, self.root / "Library")  # type: ignore[arg-type]
        self.assertEqual(list(scanner._media_files()), [kept])

    def test_tv_parser_supports_season_x_episode_without_anime_movie_rules(self) -> None:
        file_path = self.media("The Office/The Office - 2x03.mkv")
        parsed = parse_media_file(file_path,
                                  self.root / "The Office", "tv")
        self.assertEqual((parsed.season_number, parsed.episode_number, parsed.is_movie,
                          parsed.needs_review), (2, 3, False, False))

    def test_movie_parser_preserves_year_and_rejects_release_noise_only(self) -> None:
        root = self.root / "Movies"
        root.mkdir()
        good = self.media("Movies/John.Wick.2014.1080p.BluRay.x264.mkv")
        bad = self.media("Movies/1080p.HEVC.mkv")
        parsed_good = parse_movie_file(good, root)
        parsed_bad = parse_movie_file(bad, root)
        self.assertEqual((parsed_good.title, parsed_good.needs_review), ("John Wick (2014)", False))
        self.assertTrue(parsed_bad.needs_review)


if __name__ == "__main__":
    unittest.main()

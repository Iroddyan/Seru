"""The hero synopsis: cleaned from cached AniList and TMDB payloads (no GTK)."""
import unittest

from seru.ui.library_metadata import parse_show_metadata


def description(payload):
    return parse_show_metadata(payload, "Title").description


class SynopsisParsingTests(unittest.TestCase):
    def test_anilist_markup_becomes_one_plain_line(self):
        raw = ("A pop idol retires.<br><br>Soon <i>strange</i> things happen &amp; "
               "she is watched.\n\n(Source: MAL Rewrite)")
        self.assertEqual(description({"description": raw}),
                         "A pop idol retires. Soon strange things happen & she is watched.")

    def test_spoiler_spans_are_dropped(self):
        raw = "The setup. ~!The hidden twist.!~ The ending of act one."
        self.assertEqual(description({"description": raw}), "The setup. The ending of act one.")

    def test_written_by_credit_is_dropped_but_inner_brackets_stay(self):
        self.assertEqual(description({"description": "A (quiet) story. [Written by MAL Rewrite]"}),
                         "A (quiet) story.")

    def test_tmdb_overview_is_used(self):
        self.assertEqual(description({"overview": "A film about a film."}), "A film about a film.")

    def test_missing_or_non_text_description_is_empty(self):
        self.assertEqual(description({}), "")
        self.assertEqual(description(None), "")
        self.assertEqual(description({"description": None, "overview": ""}), "")
        self.assertEqual(description({"description": 42}), "")

    def test_existing_fields_are_unchanged(self):
        show = parse_show_metadata({"title": {"english": "Perfect Blue"}, "seasonYear": 1998,
                                    "averageScore": 85, "genres": ["Drama"],
                                    "description": "Text."}, "x")
        self.assertEqual((show.english_title, show.year, show.score, show.genres),
                         ("Perfect Blue", "1998", 8.5, ["Drama"]))


if __name__ == "__main__":
    unittest.main()

"""M1 contracts: offline year handling, stable identities, counts, and font assets."""
from dataclasses import FrozenInstanceError
import hashlib
import json
import unittest

from seru.presentation.cards import (
    ARTWORK_VARIANTS, ReleaseYear, TitleCardData, content_label, resolve_release_year,
)
from seru.presentation.fonts import DEFAULT_FONT_KEY, FONT_ASSETS, bundled_fonts
from seru.ui.library_format import count_line


class ReleaseYearTests(unittest.TestCase):
    def test_correction_provider_index_and_filename_precedence(self) -> None:
        sources = dict(kind="movie", override=2015, payload={"release_date": "2014-10-24"},
                       indexed=2013, filename="Movie (2012).mkv")
        self.assertEqual(resolve_release_year(**sources), ReleaseYear(2015, "override"))
        sources["override"] = None
        self.assertEqual(resolve_release_year(**sources), ReleaseYear(2014, "provider"))
        sources["payload"] = None
        self.assertEqual(resolve_release_year(**sources), ReleaseYear(2013, "index"))
        sources["indexed"] = None
        self.assertEqual(resolve_release_year(**sources), ReleaseYear(2012, "filename"))

    def test_series_and_movie_use_their_own_release_dates(self) -> None:
        payload = {"release_date": "2005-01-01", "first_air_date": "1998-04-02"}
        self.assertEqual(resolve_release_year(kind="movie", payload=payload).value, 2005)
        self.assertEqual(resolve_release_year(kind="series", payload=payload).value, 1998)
        self.assertIsNone(resolve_release_year(kind="series",
                                              payload={"release_date": "2005-01-01"}).value)

    def test_anilist_partial_start_date_precedes_season_year(self) -> None:
        self.assertEqual(resolve_release_year(kind="series", payload={
            "startDate": {"year": 1999, "month": None}, "seasonYear": 2000,
        }), ReleaseYear(1999, "provider"))

    def test_existing_normalized_kitsu_cache_and_json_cache(self) -> None:
        self.assertEqual(resolve_release_year(kind="series", payload={"seasonYear": 2004}),
                         ReleaseYear(2004, "provider"))
        self.assertEqual(resolve_release_year(kind="movie",
                                              payload='{"release_date":"2014-10-24"}'),
                         ReleaseYear(2014, "provider"))

    def test_bad_provider_data_falls_back_without_guessing(self) -> None:
        payloads = ["not JSON", "[]", [], {"release_date": "2014-99-99"},
                    {"seasonYear": True}, {"seasonYear": 1080}, {"seasonYear": 2014.5},
                    {"release_date": "2014garbage"}, {"seasonYear": {"year": 2014}}]
        for payload in payloads:
            with self.subTest(payload=payload):
                self.assertEqual(resolve_release_year(kind="movie", payload=payload, indexed=2001),
                                 ReleaseYear(2001, "index"))

    def test_filename_fallback_rejects_ambiguous_digits_and_parent_years(self) -> None:
        for filename in ("2001 A Space Odyssey 1080p.mkv", "Show S20E14.mkv",
                         "Remake (1999) (2019).mkv", "/Movies (2014)/unknown.mkv"):
            with self.subTest(filename=filename):
                self.assertEqual(resolve_release_year(kind="movie", filename=filename).label,
                                 "Year Unknown")
        self.assertEqual(resolve_release_year(kind="movie", filename="Movie (2014) 2160p.mkv"),
                         ReleaseYear(2014, "filename"))

    def test_unknown_year_has_no_fabricated_source(self) -> None:
        self.assertEqual(resolve_release_year(kind="series"), ReleaseYear())
        for value, source in ((None, "provider"), (2000, "unknown"), (1080, "index"),
                              (True, "override"), ("2000", "index")):
            with self.subTest(value=value, source=source), self.assertRaises(ValueError):
                ReleaseYear(value, source)


class TitleCardTests(unittest.TestCase):
    def record(self) -> dict:
        return dict(anime_id=7, library_type="movies", title_key="john wick (2014)",
                    title="John Wick", kind="movie", year=2014, episode_count=0,
                    movie_count=1, total_size=1024, file_count=2)

    def test_duplicate_encodings_do_not_inflate_movie_label(self) -> None:
        card = TitleCardData.from_record(self.record())
        self.assertEqual(card.facts, "2014 · Movie")
        self.assertEqual(card.details, "2014 · Movie · 1.0 KiB")
        self.assertEqual(card.identity, ("movies", "john wick (2014)"))
        self.assertEqual(card.title_id, 7)

    def test_adapter_keeps_identity_and_input_unchanged(self) -> None:
        record = self.record()
        original = record.copy()
        card = TitleCardData.from_record(record, payload={"release_date": "2015-01-01"})
        self.assertEqual(card.release_year, ReleaseYear(2015, "provider"))
        self.assertEqual(record, original)
        record.update(title_id=10, title="A different display title")
        renamed = TitleCardData.from_record(record)
        self.assertEqual(renamed.identity, card.identity)
        self.assertEqual(renamed.title_id, 10)
        with self.assertRaises(FrozenInstanceError):
            card.title = "Changed"

    def test_optional_metadata_remains_available_to_all_renderers(self) -> None:
        card = TitleCardData.from_record(self.record() | dict(
            rating=8.5, favorite=1, personal_rank=2, collection="downloads",
            artwork_path="/cached/poster.jpg", backdrop_path="/cached/backdrop.jpg"))
        self.assertEqual((card.rating, card.favorite, card.personal_rank, card.collection),
                         (8.5, True, 2, "downloads"))
        self.assertEqual(card.artwork_path, "/cached/poster.jpg")
        self.assertEqual(card.backdrop_path, "/cached/backdrop.jpg")

    def test_unknown_year_is_visible_and_file_count_is_not_used(self) -> None:
        record = self.record()
        record.pop("year")
        record.pop("movie_count")
        card = TitleCardData.from_record(record)
        self.assertEqual(card.facts, "Year Unknown")
        self.assertEqual(card.movie_count, 0)

    def test_single_multiple_and_mixed_content_labels(self) -> None:
        for counts, expected in [((0, 1), "Movie"), ((0, 2), "2 Movies"),
                                 ((1, 0), "1 episode"), ((12, 1), "12 episodes · 1 movie"),
                                 ((12, 2), "12 episodes · 2 movies"), ((0, 0), "")]:
            with self.subTest(counts=counts):
                self.assertEqual(content_label(*counts), expected)
                self.assertEqual(count_line(*counts, "1.0 GiB"),
                                 " · ".join(filter(None, (expected, "1.0 GiB"))))

    def test_invalid_identity_and_counts_are_not_silently_reinterpreted(self) -> None:
        for changes in ({"anime_id": 0}, {"kind": "unknown"}, {"library_type": "other"},
                        {"title_key": ""}, {"title": None}, {"episode_count": -1},
                        {"movie_count": True}, {"total_size": -1}, {"rating": float("nan")},
                        {"rating": 101}, {"favorite": "false"}, {"personal_rank": 0},
                        {"collection": "watching"}):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                TitleCardData.from_record(self.record() | changes)

    def test_artwork_variants_preserve_aspect_and_equal_insets(self) -> None:
        poster, backdrop = ARTWORK_VARIANTS["poster"], ARTWORK_VARIANTS["backdrop"]
        self.assertEqual((poster.aspect_width, poster.aspect_height), (2, 3))
        self.assertEqual((backdrop.aspect_width, backdrop.aspect_height), (16, 9))
        for variant in (poster, backdrop):
            self.assertEqual(variant.margins, (0, 0, 0, 0))
            self.assertEqual(variant.with_inset(10).margins, (10, 10, 10, 10))
            self.assertEqual(variant.crop, "cover")
            with self.assertRaises(ValueError):
                variant.with_inset(-1)


class BundledFontTests(unittest.TestCase):
    def test_catalog_has_required_families_default_and_regular_bold_faces(self) -> None:
        families = bundled_fonts()
        self.assertEqual([family.label for family in families],
                         ["Cantarell", "Dosis", "Ubuntu", "Comic Relief"])
        self.assertIn(DEFAULT_FONT_KEY, [family.key for family in families])
        self.assertEqual(len({family.key for family in families}), 4)
        for family in families:
            with self.subTest(family=family.label):
                self.assertTrue(family.license_path.is_file())
                self.assertTrue({(400, "normal"), (700, "normal")}.issubset(
                    {(face.weight, face.style) for face in family.faces}))

    def test_distributed_fonts_and_licenses_match_source_hashes(self) -> None:
        catalog = json.loads((FONT_ASSETS / "catalog.json").read_text())
        expected = set()
        for family in catalog["families"]:
            files = [(family["license"], family["license_sha256"])]
            files += [(face["path"], face["sha256"]) for face in family["faces"]]
            for relative, digest in files:
                with self.subTest(path=relative):
                    path = FONT_ASSETS / relative
                    self.assertTrue(path.resolve().is_relative_to(FONT_ASSETS.resolve()))
                    self.assertEqual(hashlib.sha256(path.read_bytes()).hexdigest(), digest)
                    if path.suffix == ".ttf":
                        expected.add(path)
        self.assertEqual(set(FONT_ASSETS.rglob("*.ttf")), expected)
        self.assertEqual(catalog["default"], DEFAULT_FONT_KEY)


if __name__ == "__main__":
    unittest.main()

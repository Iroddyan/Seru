"""D2 studio and genre counts, logo plates, and theme-aware icons."""
from collections import Counter
from contextlib import contextmanager
from io import BytesIO
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from test_ui_m2 import HAS_DISPLAY
from gi.repository import GdkPixbuf, GLib
from seru.ui.genres import _genre_counts, _icon_filename, _icon_for_theme
from seru.ui.studios import _cached_logo, _cached_luminance, _logo_plate, _mean_luminance


class Repository:
    def __init__(self, _path=None):
        self.studios = [
            {"name": "One", "title_count": 1},
            {"name": "Alpha", "title_count": 2},
            {"name": "Zed", "title_count": 5},
        ]

    def list_anime(self, library, **_kwargs):
        return ([{"title_key": "one"}, {"title_key": "two"}]
                if library == "anime" else [])

    def metadata_override(self, *_identity):
        return None

    def metadata_match(self, _library, title):
        return {"provider": "test", "provider_id": title}

    def cached_metadata(self, _provider, provider_id):
        genres = (["Action", "action", {"name": "Sci-Fi"}] if provider_id == "one"
                  else [{"name": "Action"}, "Science Fiction"])
        return {"payload_json": json.dumps({"genres": genres})}

    def production_studios(self):
        return list(self.studios)

    def close(self):
        pass


class DirectoryDataTests(unittest.TestCase):
    def test_counts_unique_titles_after_alias_merge(self):
        counts = _genre_counts(Repository())
        self.assertEqual(counts, Counter({"action": 2, "sci-fi": 2}))

    def test_logo_plate_and_cached_luminance(self):
        with tempfile.TemporaryDirectory() as temp:
            for name, rgba, expected in (("black", 0x000000ff, "light"),
                                         ("white", 0xffffffff, "dark"),
                                         ("transparent", 0xffffff00, "light")):
                path = Path(temp) / f"{name}.png"
                image = GdkPixbuf.Pixbuf.new(GdkPixbuf.Colorspace.RGB, True, 8, 4, 4)
                image.fill(rgba)
                try:
                    image.savev(str(path), "png", [], [])
                except GLib.Error as error:
                    self.skipTest(f"GTK image loader unavailable: {error}")
                self.assertEqual(_logo_plate(path), expected)
                self.assertTrue(path.with_name(path.name + ".luminance").is_file())
                with patch("seru.ui.studios._mean_luminance", side_effect=AssertionError("recomputed")):
                    _cached_luminance(path)

    def test_luminance_weights_alpha_and_ignores_invisible_pixels(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "transparent-white-and-black.png"
            # An invisible white pixel contributes no luminance beside opaque black.
            data = GLib.Bytes.new(bytes((255, 255, 255, 0, 0, 0, 0, 255)))
            image = GdkPixbuf.Pixbuf.new_from_bytes(
                data, GdkPixbuf.Colorspace.RGB, True, 8, 2, 1, 8)
            try:
                image.savev(str(path), "png", [], [])
            except GLib.Error as error:
                self.skipTest(f"GTK image loader unavailable: {error}")
            luminance = _mean_luminance(path)
            if luminance is None:
                self.skipTest("GTK PNG loader unavailable")
            self.assertAlmostEqual(luminance, 0, places=4)

    def test_malformed_luminance_sidecar_is_regenerated(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "logo.png"
            path.with_name(path.name + ".luminance").write_bytes(b"\xffbroken")
            with patch("seru.ui.studios._mean_luminance", return_value=0.6) as measure:
                self.assertEqual(_cached_luminance(path), 0.6)
                self.assertEqual(_cached_luminance(path), 0.6)
                measure.assert_called_once_with(path)

    def test_logo_without_company_id_stays_in_artwork_cache(self):
        with tempfile.TemporaryDirectory() as temp:
            directory = Path(temp)
            with patch("seru.ui.studios._LOGO_DIRECTORY", directory), \
                    patch("seru.ui.studios.urlopen", return_value=BytesIO(b"\x89PNG\r\n\x1a\nfixture")), \
                    patch("seru.ui.studios._cached_luminance", return_value=0.6):
                path = _cached_logo(None, "/a-logo-without-an-id.png")
                self.assertIsNotNone(path)
                self.assertEqual(path.parent, directory)
                self.assertTrue(path.is_file())

    def test_svg_strokes_are_visible_in_both_themes(self):
        path = _icon_filename("Action")
        dark = _icon_for_theme(path, True)
        light = _icon_for_theme(path, False)
        if dark is None or light is None:
            self.skipTest("GTK SVG loader unavailable")
        self.assertNotEqual(dark.get_pixels(), light.get_pixels())


@unittest.skipUnless(HAS_DISPLAY, "Directory UI checks require a GTK display")
class DirectoryInterfaceTests(unittest.TestCase):
    def test_studios_default_filter_sort_and_text_only_card(self):
        from seru.ui.studios import ProductionStudiosPage
        from seru.ui.theme import install_theme
        install_theme()
        with patch("seru.ui.studios.LibraryRepository", Repository):
            page = ProductionStudiosPage(Path("unused"), lambda *_args: None)
            page.reload()
            self.assertEqual(page.count_label.get_text(), "Showing 2 of 3 studios")
            first = page.grid.get_first_child().get_child()
            body = first.get_child()
            logo = body.get_first_child()
            self.assertFalse(logo.get_visible())
            self.assertEqual(logo.get_next_sibling().get_text(), "Zed")
            page.hide_single.set_active(False)
            self.assertEqual(page.count_label.get_text(), "Showing 3 of 3 studios")
            page.sort_dropdown.set_selected(1)
            first = page.grid.get_first_child().get_child().get_child()
            self.assertEqual(first.get_first_child().get_next_sibling().get_text(), "Alpha")

    @contextmanager
    def genre_page(self):
        from seru.ui.genres import GenresPage
        with tempfile.TemporaryDirectory() as directory, patch("seru.ui.genres.LibraryRepository", Repository):
            page = GenresPage(lambda *_args: None, Path(directory) / "index.db")
            page.reload()
            try:
                yield page
            finally:
                page._style_manager.disconnect_by_func(page._on_theme_changed)

    def test_genre_fixture_stops_reloading_when_theme_changes_after_teardown(self):
        with self.genre_page() as page:
            manager = page._style_manager
        with patch.object(page, "reload") as reload_page:
            manager.notify("dark")
            reload_page.assert_not_called()

    def test_genre_counts_default_sort_and_search(self):
        with self.genre_page() as page:
            first_body = page.grid.get_first_child().get_child().get_child()
            label = first_body.get_first_child().get_next_sibling()
            self.assertEqual(label.get_text(), "Action")
            self.assertEqual(label.get_next_sibling().get_text(), "2 titles")
            page.reload("science fiction")
            self.assertEqual(page.count_label.get_text(), "1 genre")
            page.sort_dropdown.set_selected(1)
            first = page.grid.get_first_child().get_child().get_child()
            self.assertEqual(first.get_first_child().get_next_sibling().get_text(), "Sci-Fi")
            self.assertEqual(first.get_first_child().get_next_sibling().get_next_sibling().get_text(),
                             "2 titles")


if __name__ == "__main__":
    unittest.main()

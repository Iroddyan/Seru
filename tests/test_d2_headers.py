"""D2 library header controls and large-text layout, using temporary fixtures."""
import unittest

from test_ui_m2 import HAS_DISPLAY

if HAS_DISPLAY:
    from gi.repository import Gtk, GLib
    import time
    from seru.ui.appearance import apply_appearance
    from seru.ui.downloads_library import DownloadsLibraryPage
    from seru.ui.page_header import PageHeader
    from seru.ui.statistics import StatisticsPage
    from seru.ui.watched_library import WatchedLibraryPage
    import test_watching as watching_fixture


@unittest.skipUnless(HAS_DISPLAY, "D2 header checks require a GTK display")
class HeaderInterfaceTests(unittest.TestCase):
    def setUp(self):
        self.fixture = watching_fixture.WatchingTests()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        for side in ("tv", "unwatched:tv:fixture"):
            favorite_id, _ = self.fixture.index("Favorite", side=side,
                                               relative="Favorite/Favorite S01E01.mkv")
            self.fixture.index("Other", side=side, relative="Other/Other S01E01.mkv")
        self.fixture.repo.set_favorite(favorite_id, True)

    def test_favorites_pressed_state_filters_both_library_sides(self):
        for page_type in (WatchedLibraryPage, DownloadsLibraryPage):
            with self.subTest(page=page_type.__name__):
                page = page_type(self.fixture.database, lambda *_: None)
                page.location_id = "tv"
                page.header.set_title("TV Shows")
                page.reload()
                self.assertEqual(page.count_label.get_text(), "2 titles")
                self.assertFalse(page.favorites_toggle.get_active())
                page.favorites_toggle.set_active(True)
                self.assertTrue(page.favorites_toggle.get_active())
                self.assertEqual(page.count_label.get_text(), "1 title")
                # Sorting must retain the visibly selected Favorites filter.
                page.sort_dropdown.set_selected(1)
                self.assertTrue(page.favorites_toggle.get_active())
                self.assertEqual(page.count_label.get_text(), "1 title")
                page.favorites_toggle.set_active(False)
                self.assertEqual(page.count_label.get_text(), "2 titles")

    def test_statistics_header_count_survives_reload(self):
        page = StatisticsPage(self.fixture.database)
        page.location_id = "tv"
        page.reload()
        self.assertIsInstance(page.header, PageHeader)
        self.assertEqual(page.header.title.get_text(), "Statistics")
        deadline = time.monotonic() + 5
        while page._pending and time.monotonic() < deadline:
            while GLib.MainContext.default().pending():
                GLib.MainContext.default().iteration(False)
            time.sleep(0.01)
        self.assertFalse(page._pending)
        self.assertEqual(page.header.subtitle.get_text(), "All libraries · 2 titles · Watched and Unwatched")
        page.reload()
        deadline = time.monotonic() + 5
        while page._pending and time.monotonic() < deadline:
            while GLib.MainContext.default().pending():
                GLib.MainContext.default().iteration(False)
            time.sleep(0.01)
        self.assertFalse(page._pending)
        self.assertEqual(page.header.subtitle.get_text(), "All libraries · 2 titles · Watched and Unwatched")

    def test_library_header_controls_fit_large_text_for_each_bundled_font(self):
        from seru.presentation.fonts import bundled_fonts
        settings = Gtk.Settings.get_default()
        original_dpi = settings.get_property("gtk-xft-dpi")
        self.addCleanup(settings.set_property, "gtk-xft-dpi", original_dpi)
        self.addCleanup(apply_appearance, {"font": "cantarell", "theme": "system"})
        settings.set_property("gtk-xft-dpi", 96 * 1024 * 3 // 2)
        for family in bundled_fonts():
            with self.subTest(font=family.key):
                apply_appearance({"font": family.key, "theme": "dark"})
                page = DownloadsLibraryPage(self.fixture.database, lambda *_: None)
                page.header.set_title("TV Shows")
                switch = Gtk.Box()
                switch.add_css_class("linked")
                switch.append(Gtk.ToggleButton(label="Watched"))
                switch.append(Gtk.ToggleButton(label="Unwatched"))
                page.header.actions.prepend(switch)
                minimum, *_ = page.header.measure(Gtk.Orientation.HORIZONTAL, -1)
                self.assertLessEqual(minimum, 820,
                                     "Header controls must fit beside the sidebar in a 1120px window")


if __name__ == "__main__":
    unittest.main()

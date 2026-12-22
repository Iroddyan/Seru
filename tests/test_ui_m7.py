"""M7 Years page interactions at narrow sizes, using disposable media/index fixtures."""
import json
import time
import unittest

from test_ui_m2 import HAS_DISPLAY
import test_watching as fixtures

if HAS_DISPLAY:
    from gi.repository import GLib, Gtk
    from seru.ui.years import YearsPage


@unittest.skipUnless(HAS_DISPLAY, "M7 Years interface checks require a GTK display")
class YearsPageTests(unittest.TestCase):
    def setUp(self):
        self.fixture = fixtures.WatchingTests()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.fixture.index("Known", library="tv")
        self.fixture.repo.cache_metadata("tmdb", "known-year",
                                         json.dumps({"first_air_date": "2020-07-12"}))
        self.fixture.repo.set_metadata_match("tv", "known", "tmdb", "known-year")
        self.fixture.index("Mystery", library="movies", relative="Mystery/Mystery.mkv")
        self.opened = []
        self.page = YearsPage(self.fixture.database,
                              lambda tag, value: self.opened.append((tag, value)))
        self.page.reload()
        self.window = Gtk.Window(default_width=360, default_height=260)
        self.window.set_child(self.page)
        self.window.present()
        self.addCleanup(self.cleanup_window)
        self.wait_for(lambda: self.page.count_label.get_text() == "2 year groups"
                      and self.window.get_width() > 0)

    def cleanup_window(self):
        self.page.stop()
        self.window.destroy()
        self.pump()

    @staticmethod
    def pump():
        while GLib.MainContext.default().pending():
            GLib.MainContext.default().iteration(False)

    def wait_for(self, predicate):
        deadline = time.monotonic() + 5
        while not predicate() and time.monotonic() < deadline:
            self.pump()
            time.sleep(.005)
        self.pump()
        self.assertTrue(predicate())

    def test_unknown_group_search_and_year_result_activation_fit_narrow_window(self):
        self.assertEqual(self.window.get_width(), 360)
        self.assertEqual(self.page.grid.get_first_child().get_child().get_child()
                         .get_first_child().get_label(), "2020")
        last = self.page.grid.get_last_child()
        self.assertEqual(last.get_child().get_child().get_first_child().get_label(), "Year Unknown")

        first_button = self.page.grid.get_first_child().get_child()
        first_button.emit("clicked")
        self.assertEqual(self.opened, [("year", "2020")])

        self.page.reload("Unknown")
        self.wait_for(lambda: self.page.count_label.get_text() == "1 year groups")
        self.assertEqual(self.page.grid.get_first_child().get_child().get_child()
                         .get_first_child().get_label(), "Year Unknown")
        self.page.reload("2099")
        self.wait_for(lambda: self.page.content.get_visible_child_name() == "empty")


@unittest.skipUnless(HAS_DISPLAY, "Favorites interface checks require a GTK display")
class FavoritesLoadingTests(unittest.TestCase):
    def setUp(self):
        import threading
        from unittest.mock import patch
        from seru.ui.personal_favorites import PersonalFavoritesPage
        self.threading = threading
        self.favorites_patch = patch("seru.ui.personal_favorites.favorites")
        self.favorites = self.favorites_patch.start()
        self.favorites.return_value = []
        self.addCleanup(self.favorites_patch.stop)
        self.entries_patch = patch("seru.ui.personal_favorites._read_entries",
                                   side_effect=lambda: self.favorites.return_value)
        self.entries_patch.start()
        self.addCleanup(self.entries_patch.stop)
        self.moves_patch = patch("seru.ui.personal_favorites.movements", return_value={})
        self.moves_patch.start()
        self.addCleanup(self.moves_patch.stop)
        self.dropped_patch = patch("seru.ui.personal_favorites.dropped_off", return_value=[])
        self.dropped_patch.start()
        self.addCleanup(self.dropped_patch.stop)
        self.page = PersonalFavoritesPage(None, lambda *_args: None)
        self.window = Gtk.Window(default_width=360, default_height=400)
        self.window.set_child(self.page)
        self.window.present()
        self.addCleanup(self.window.destroy)

    @staticmethod
    def data(starred=None):
        return {"cards": [], "extras": {}, "library": {}, "starred": starred or [],
                "available": []}

    def pump_until(self, condition):
        deadline = time.monotonic() + 5
        while not condition() and time.monotonic() < deadline:
            while GLib.MainContext.default().pending():
                GLib.MainContext.default().iteration(False)
            time.sleep(.005)
        self.assertTrue(condition())

    def test_slow_reload_keeps_input_live_and_cannot_replace_newer_content(self):
        gate = self.threading.Event()
        started = self.threading.Event()
        def slow(_snapshot):
            started.set()
            gate.wait(4)
            return self.data()
        self.page._load = slow
        self.page.reload()
        self.assertTrue(started.wait(1))
        self.assertEqual(self.page.content.get_visible_child_name(), "loading")
        handled = []
        GLib.idle_add(lambda: handled.append(True) or GLib.SOURCE_REMOVE)
        self.pump_until(lambda: handled)
        self.favorites.return_value = [{"rank": 1, "title": "Unavailable"}]
        self.page._load = lambda _snapshot: self.data()
        self.page.reload()
        self.pump_until(lambda: self.page.summary_label.get_label().startswith("1 ranked"))
        self.assertIn("not in the library", self.page.rank_hint.get_label())
        gate.set()
        self.pump_until(lambda: not self.page._loading)
        # Allow the older completion to arrive and verify it was discarded.
        time.sleep(.05)
        while GLib.MainContext.default().pending():
            GLib.MainContext.default().iteration(False)
        self.assertTrue(self.page.summary_label.get_label().startswith("1 ranked"))

    def test_load_error_retry_and_picker_search_use_latest_scan(self):
        def fail(_snapshot):
            raise RuntimeError("Fixture failure")
        self.page._load = fail
        self.page.reload()
        self.pump_until(lambda: self.page.content.get_visible_child_name() == "error")
        self.assertIn("Fixture failure", self.page.error.get_description())
        self.page._load = lambda _snapshot: self.data()
        self.page.error.get_child().emit("clicked")
        self.pump_until(lambda: self.page.content.get_visible_child_name() == "empty")
        gate = self.threading.Event()
        started = self.threading.Event()
        def slow(_snapshot):
            started.set()
            gate.wait(4)
            return ["Old title"]
        self.page._unranked_titles = slow
        self.page._fill_add_list(self.page.add_popover)
        self.assertTrue(started.wait(1))
        self.page._unranked_titles = lambda _snapshot: ["Alpha", "Beta"]
        self.page._fill_add_list(self.page.add_popover)
        self.page.add_search.set_text("Beta")
        self.pump_until(lambda: self.page.add_list.get_last_child() is not None)
        gate.set()
        time.sleep(.05)
        while GLib.MainContext.default().pending():
            GLib.MainContext.default().iteration(False)
        first = self.page.add_list.get_first_child()
        second = first.get_next_sibling()
        self.assertEqual((first.favorite_title, second.favorite_title), ("Alpha", "Beta"))
        self.assertFalse(self.page._add_row_visible(first))
        self.assertTrue(self.page._add_row_visible(second))

        self.page._unranked_titles = fail
        self.page._fill_add_list(self.page.add_popover)
        self.pump_until(lambda: self.page.picker_retry.get_visible())
        self.assertIn("Fixture failure", self.page.picker_status.get_label())
        self.page._unranked_titles = lambda _snapshot: ["Current title"]
        self.page.picker_retry.emit("clicked")
        self.pump_until(lambda: self.page.add_list.get_first_child() is not None)
        self.assertEqual(self.page.add_list.get_first_child().favorite_title, "Current title")

    def test_starred_only_onboarding_at_large_text_and_stop_discards_results(self):
        settings = Gtk.Settings.get_default()
        old_dpi = settings.get_property("gtk-xft-dpi")
        self.addCleanup(settings.set_property, "gtk-xft-dpi", old_dpi)
        settings.set_property("gtk-xft-dpi", round(96 * 1024 * 1.5))
        card = dict(anime_id=7, title_id=7, library_type="movies", title_key="sample",
                    title="Sample", kind="movie", year=2014, episode_count=0,
                    movie_count=1, total_size=1024, collection="watched")
        self.page._load = lambda _snapshot: self.data([card])
        self.page.reload()
        self.pump_until(lambda: self.page.content.get_visible_child_name() == "results")
        self.assertTrue(self.page.starred_grid.get_visible())
        self.assertIn("without ranking", self.page.rank_hint.get_label())
        self.assertTrue(self.page.edit_button.grab_focus())
        self.page.edit_button.set_active(True)
        self.assertTrue(self.page.add_menu.get_visible())
        self.assertTrue(self.page.add_menu.grab_focus())
        self.assertLessEqual(self.page.get_width(), 360)
        self.pump_until(lambda: self.page.header.get_orientation() == Gtk.Orientation.VERTICAL)
        self.assertLessEqual(self.page.content.measure(Gtk.Orientation.HORIZONTAL, -1)[0], 360)

        gate = self.threading.Event()
        started = self.threading.Event()
        def slow(_snapshot):
            started.set()
            gate.wait(4)
            return self.data()
        self.page._load = slow
        self.page.reload()
        self.assertTrue(started.wait(1))
        self.page.stop()
        self.window.destroy()
        gate.set()
        time.sleep(.05)
        while GLib.MainContext.default().pending():
            GLib.MainContext.default().iteration(False)
        self.assertEqual(self.page.content.get_visible_child_name(), "loading")


if __name__ == "__main__":
    unittest.main()

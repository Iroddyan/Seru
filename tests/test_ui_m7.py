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
        self.window = Gtk.Window(default_width=360, default_height=260)
        self.window.set_child(self.page)
        self.window.present()
        self.addCleanup(self.cleanup_window)
        self.wait_for(lambda: self.page.count_label.get_text() == "2 year groups")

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


if __name__ == "__main__":
    unittest.main()

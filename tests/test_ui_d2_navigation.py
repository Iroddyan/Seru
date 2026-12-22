"""D2 navigation and search integration, using temporary local fixtures."""
import time
import threading
import unittest
from unittest.mock import patch

from test_ui_m2 import HAS_DISPLAY
import test_watching as fixtures

if HAS_DISPLAY:
    from gi.repository import Gdk, GLib, Gtk
    from seru.config.settings import Settings
    from seru.ui.window import SeruWindow


@unittest.skipUnless(HAS_DISPLAY, "D2 navigation checks require a GTK display")
class D2NavigationTests(unittest.TestCase):
    def setUp(self):
        self.fixture = fixtures.WatchingTests()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.fixture.index("Shared Series", library="tv")
        self.fixture.index("Shared Movie", library="movies", relative="Shared Movie/Movie.mkv")
        settings = Settings(self.fixture.root / "settings.json")
        settings.data.update(display_name="Tester", watch_changes=False,
                             scan_on_startup=False, probe_metadata=False,
                             libraries={kind: str(self.fixture.root / "media" / kind)
                                        for kind in ("tv", "movies")})
        self.window = SeruWindow(settings=settings, database_path=self.fixture.database)
        self.window.present()
        self.addCleanup(self.cleanup_window)
        self.wait_for(lambda: self.window.get_width() > 0)

    def cleanup_window(self):
        self.window.global_search_page.cancel()
        self.window.watching_page.stop()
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
        self.assertTrue(predicate(), (self.window.stack.get_visible_child_name(),
                                    self.window.search.get_text(),
                                    self.window.global_search_page.header.subtitle.get_text(),
                                    self.window.global_search_page.empty.get_description(),
                                    self.window._global_search_origin))

    def search(self, text):
        changed = []
        handler = self.window.search.connect("search-changed", lambda *_args: changed.append(True))
        try:
            self.window.search.set_text(text)
            self.wait_for(lambda: bool(changed))
        finally:
            self.window.search.disconnect(handler)

    def test_every_destination_keeps_search_available(self):
        for show in (self.window.show_home, self.window.show_statistics,
                     self.window.show_personal_favorites, self.window.show_rankings,
                     self.window.show_review, self.window.show_watching,
                     self.window.show_genres, self.window.show_studios,
                     self.window._open_settings,
                     lambda: self.window.show_placeholder("Years")):
            show()
            self.assertTrue(self.window.search.get_visible())
        self.assertIs(self.window.navigation.get_selected_row(), self.window.navigation_rows["years"])

    def test_global_search_matches_across_libraries_and_returns_to_origin(self):
        self.window.show_home()
        self.search("shared")
        self.wait_for(lambda: self.window.global_search_page.header.subtitle.get_text() == "2 titles")
        self.assertEqual(self.window.stack.get_visible_child_name(), "global-search")
        self.assertEqual(self.window.active_view, "home")
        self.search("")
        self.assertEqual(self.window.stack.get_visible_child_name(), "home")
        self.assertIs(self.window.home_navigation.get_selected_row(), self.window.navigation_rows["home"])

    def test_search_returns_to_populated_top_rated_after_first_visit(self):
        page = self.window.rankings_page
        self.assertIsNone(page.grid.get_first_child())
        self.fixture.repo.cache_metadata("tmdb", "rated", '{"vote_average": 8}')
        self.fixture.repo.set_metadata_match("tv", "shared series", "tmdb", "rated")
        self.fixture.repo.commit()
        self.window.show_rankings()
        card = page.grid.get_first_child()
        self.assertIsNotNone(card)
        self.search("shared")
        self.wait_for(lambda: self.window.global_search_page.header.subtitle.get_text() == "2 titles")
        self.search("")
        self.assertIs(self.window.stack.get_visible_child(), page)
        self.assertIs(page.grid.get_first_child(), card)

    def test_global_search_does_not_wait_for_artwork_workers(self):
        from seru.ui.library_background import METADATA_DETAIL_WORKERS
        gate = threading.Event()
        jobs = [METADATA_DETAIL_WORKERS.submit(gate.wait, 5) for _ in range(2)]
        try:
            self.window.show_home()
            self.search("shared")
            self.wait_for(lambda: self.window.global_search_page.header.subtitle.get_text() == "2 titles")
        finally:
            gate.set()
            for job in jobs:
                job.cancel()

    def test_editing_global_search_after_opening_a_result_keeps_its_origin(self):
        self.window.show_home()
        self.search("shared")
        self.wait_for(lambda: self.window.global_search_page.header.subtitle.get_text() == "2 titles")
        title_id = self.fixture.repo.connection.execute(
            "SELECT title_id FROM titles WHERE library_type='movies'").fetchone()[0]
        with patch.object(self.window.detail_page, "show_anime"):
            self.window.show_title(title_id)
        # Append as keyboard input would. set_text() first empties the entry,
        # which intentionally finishes the old search before starting a new one.
        self.window.search.insert_text(" movie", len(self.window.search.get_text()))
        self.wait_for(lambda: self.window.global_search_page.header.subtitle.get_text() == "1 title")
        self.assertEqual(self.window._global_search_origin, "home")
        self.search("")
        self.assertEqual(self.window.stack.get_visible_child_name(), "home")
        self.assertIs(self.window.home_navigation.get_selected_row(), self.window.navigation_rows["home"])

    def test_scoped_library_search_does_not_switch_to_global_results(self):
        self.window._select_library("tv")
        self.search("Shared")
        self.assertEqual(self.window.stack.get_visible_child_name(), "watched-library")
        self.assertEqual(self.window.watched_library_page.count_label.get_text(), "1 title")
        self.assertIsNone(self.window._global_search_origin)

    def test_reactivating_selected_sidebar_row_exits_search(self):
        self.window.show_home()
        self.search("shared")
        row = self.window.navigation_rows["home"]
        self.window.home_navigation.emit("row-activated", row)
        self.assertEqual(self.window.stack.get_visible_child_name(), "home")
        self.assertEqual(self.window.search.get_text(), "")
        self.assertIsNone(self.window._global_search_origin)

    def test_shortcuts_focus_search_and_allow_slashes_in_an_editable(self):
        self.window.show_home()
        self.assertTrue(self.window._on_key_pressed(None, Gdk.KEY_f, 0, Gdk.ModifierType.CONTROL_MASK))
        self.window._open_settings()
        self.window.settings_page.name.grab_focus()
        self.assertFalse(self.window._on_key_pressed(None, Gdk.KEY_slash, 0, Gdk.ModifierType(0)))
        self.window.navigation_rows["settings"].grab_focus()
        self.assertTrue(self.window._on_key_pressed(None, Gdk.KEY_slash, 0, Gdk.ModifierType(0)))

    def test_stale_search_results_do_not_replace_newer_results(self):
        self.window.show_home()
        callbacks = []
        with patch("seru.ui.global_search.run_search", side_effect=lambda work, done: callbacks.append(done)):
            self.window.global_search_page.reload("one")
            self.window.global_search_page.reload("two")
        callbacks[-1](([], "new result"))
        callbacks[0](([], "stale result"))
        self.assertEqual(self.window.global_search_page.empty.get_description(), "new result")
        self.window._open_settings()
        callbacks[-1](([], "should be ignored"))
        self.assertEqual(self.window.stack.get_visible_child_name(), "settings")

    def test_location_row_edits_and_resets_stay_pending_until_apply(self):
        self.window._open_settings()
        row = self.window.settings_page.rows["anime"]
        self.assertEqual(row.get_subtitle(), "Not set")
        self.assertFalse(row.reset_button.get_sensitive())
        row._edit_path()
        self.assertTrue(row.entry.get_visible())
        row.set_text(str(self.fixture.root / "new-anime"))
        self.assertTrue(row.reset_button.get_sensitive())
        self.assertNotIn("anime", self.window.settings.data["libraries"])
        row.reset_button.emit("clicked")
        self.assertEqual(row.get_subtitle(), "Not set")
        self.assertFalse(row.reset_button.get_sensitive())


if __name__ == "__main__":
    unittest.main()

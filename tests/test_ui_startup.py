"""Page data is loaded by navigation, including the restored library on startup."""
import gc
import time
import unittest
from unittest.mock import patch

from test_ui_m2 import HAS_DISPLAY
import test_watching as fixtures

if HAS_DISPLAY:
    from gi.repository import GLib
    from seru.config.settings import LIBRARY_TYPES, Settings
    from seru.media.player import PlaybackSnapshot
    from seru.ui import window as ui


@unittest.skipUnless(HAS_DISPLAY, "Startup navigation requires a GTK display")
class StartupTests(unittest.TestCase):
    def setUp(self):
        self.fixture = fixtures.WatchingTests()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.fixture.index()
        self.settings = Settings(self.fixture.root / "settings.json")
        self.settings.data.update(display_name="Tester", last_library="tv",
                                  libraries={"tv": str(self.fixture.root / "media/tv")},
                                  scan_on_startup=False, watch_changes=False)
        self.enterContext(patch.object(ui.SeruWindow, "_reset_watchers"))

    def open_window(self):
        window = ui.SeruWindow(settings=self.settings, database_path=self.fixture.database)
        self.addCleanup(window.destroy)
        self.addCleanup(window.do_close_request)
        window.present()
        self.wait_for(window.get_mapped)
        return window

    def wait_for(self, ready):
        context = GLib.MainContext.default()
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            while context.pending():
                context.iteration(False)
            if ready():
                return
            time.sleep(.005)
        self.fail("Page did not become ready")

    def record_loads(self):
        calls = []
        for cls in (ui.WatchedLibraryPage, ui.DownloadsLibraryPage, ui.GenresPage,
                    ui.RankingsPage, ui.YearsPage, ui.HomePage, ui.WatchingPage,
                    ui.PersonalFavoritesPage, ui.WishlistPage, ui.PeoplePage,
                    ui.ProductionStudiosPage, ui.CollectionsPage, ui.StatisticsPage,
                    ui.ScanReviewPage, ui.GlobalSearchPage):
            def record(page, *args, original=cls.reload, **kwargs):
                calls.append(type(page))
                return original(page, *args, **kwargs)
            self.enterContext(patch.object(cls, "reload", record))
        return calls

    def test_startup_loads_only_the_restored_grid_for_every_library_and_side(self):
        calls = self.record_loads()
        for kind in LIBRARY_TYPES:
            self.settings.data["libraries"][kind] = str(self.fixture.root / "media" / kind)
            for side, page in (("watched", ui.WatchedLibraryPage),
                               ("downloads", ui.DownloadsLibraryPage)):
                with self.subTest(kind=kind, side=side):
                    self.settings.data.update(last_library=kind, library_sides={kind: side})
                    calls.clear()
                    window = self.open_window()
                    self.assertEqual(window.library_type, kind)
                    self.assertEqual(window.stack.get_visible_child_name(), side + "-library")
                    self.assertEqual(calls, [page])

    def test_rebuilding_live_library_releases_discarded_cards(self):
        window = self.open_window()
        page = window.watched_library_page
        discarded = []
        for _ in range(3):
            window.set_focus(None)
            child = page.poster_grid.get_first_child()
            discarded.extend((child.weak_ref(), child.get_child().weak_ref()))
            del child
            page.reload()
        gc.collect()
        self.wait_for(lambda: all(ref() is None for ref in discarded))
        self.assertIsNotNone(page.poster_grid.get_first_child())

    def test_restore_unwatched_then_background_update_loads_only_that_side(self):
        self.settings.data["library_sides"] = {"tv": "downloads"}
        calls = self.record_loads()
        with patch.object(ui.SetupPage, "_update_structure_preview") as preview:
            window = self.open_window()
            preview.assert_not_called()
        self.assertEqual(window.stack.get_visible_child_name(), "downloads-library")
        self.assertEqual(calls, [ui.DownloadsLibraryPage])
        window._refresh_library_in_background()
        self.assertEqual(calls, [ui.DownloadsLibraryPage] * 2)

    def test_setup_defers_even_the_library_until_completion(self):
        self.settings.data["display_name"] = ""
        calls = self.record_loads()
        window = self.open_window()
        self.assertIs(window.stack.get_visible_child(), window.setup_page)
        self.assertEqual(calls, [])
        window.setup_page.name_entry.set_text("Tester")
        with patch.object(window, "_start_startup_scans"):
            window.setup_page._finish(None)
        self.assertIs(window.stack.get_visible_child(), window.watched_library_page)
        self.assertTrue(window.stack.get_mapped())
        self.assertEqual(calls, [ui.WatchedLibraryPage])

    def test_notifications_before_first_visit_and_first_sidebar_loads(self):
        calls = self.record_loads()
        window = self.open_window()
        self.assertEqual(window.stack.get_visible_child_name(), "watched-library")
        genres = window.genres_page
        genres._on_theme_changed(genres._style_manager, None)
        genres.sort_dropdown.set_selected(1)
        window.rankings_page.library_filter.set_selected(1)
        window.rankings_page.library_filter.set_selected(0)
        self.assertEqual(calls, [ui.WatchedLibraryPage])
        self.assertEqual(window.years_page._generation, 0)

        # A match acquired after startup must be reflected on the first visit.
        repo = self.fixture.repo
        repo.cache_metadata("tmdb", "example",
                            '{"vote_average":8,"first_air_date":"2020-01-01","genres":["Action"]}')
        repo.set_metadata_match("tv", "example", "tmdb", "example")
        repo.commit()
        for name, cls in (("rankings", ui.RankingsPage), ("genres", ui.GenresPage),
                          ("years", ui.YearsPage)):
            calls.clear()
            window.navigation.select_row(window.navigation_rows[name])
            self.assertEqual(window.stack.get_visible_child_name(), name)
            self.assertEqual(calls, [cls])
        self.wait_for(lambda: window.years_page.grid.get_first_child() is not None)
        self.assertIn("1 rated title", window.rankings_page.count_label.get_text())
        self.assertEqual(genres.grid.get_first_child().get_child().get_tooltip_text(),
                         "Show titles tagged Action")
        year = window.years_page.grid.get_first_child().get_child()
        self.assertEqual(year.get_tooltip_text(), "Show 1 titles from 2020")
        self.addCleanup(genres._style_manager.disconnect_by_func, genres._on_theme_changed)
        window.show_genres()
        with patch.object(genres, "reload") as reload_page:
            genres._on_theme_changed(genres._style_manager, None)
            reload_page.assert_called_once_with("")

    def test_playback_before_watching_visit_is_used_by_first_query(self):
        window = self.open_window()
        state = PlaybackSnapshot("playing", title_ref=("tv", "example"))
        with patch("seru.ui.watching.watching_task") as task:
            window._playback_state_changed(state)
            task.assert_not_called()
            window.show_watching()
            task.assert_called_once()
            read_entries = task.call_args.args[1]
            with patch.object(self.fixture.repo, "watching_overview") as overview:
                read_entries(self.fixture.repo)
                self.assertIs(overview.call_args.kwargs["session_state"], state)

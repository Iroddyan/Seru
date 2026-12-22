"""Home preferences persist independently of asynchronous section visibility."""
import time
import unittest
from unittest.mock import patch

from test_ui_m2 import HAS_DISPLAY
import test_progress as fixtures

if HAS_DISPLAY:
    from gi.repository import Adw, GLib, Gtk
    from seru.config.settings import HOME_SECTION_ORDER, Settings
    from seru.database.repository import LibraryRepository
    from seru.media.player import PlaybackSnapshot
    from seru.ui.home import HomePage
    from seru.ui.home_sections import HomeSectionsDialog


@unittest.skipUnless(HAS_DISPLAY, "Home preferences require a GTK display")
class HomeSectionsUiTests(unittest.TestCase):
    def setUp(self):
        self.f = fixtures.ProgressTests()
        self.f.setUp()
        self.addCleanup(self.f.doCleanups)
        self.settings = Settings(self.f.root / "settings.json")
        self.pages = []
        self.windows = []
        self.addCleanup(self.cleanup)

    @staticmethod
    def pump():
        while GLib.MainContext.default().pending():
            GLib.MainContext.default().iteration(False)

    def wait(self, condition):
        deadline = time.monotonic() + 6
        while not condition() and time.monotonic() < deadline:
            self.pump()
            time.sleep(.005)
        self.pump()
        self.assertTrue(condition())

    def cleanup(self):
        for page in self.pages:
            page.stop()
            for job in page._jobs.values():
                if not job.cancelled():
                    job.result(timeout=5)
        for window in self.windows:
            window.destroy()
        self.pump()

    def page(self):
        page = HomePage(self.f.database, settings=self.settings)
        self.pages.append(page)
        page.reload()
        return page

    def ordered(self, page):
        names = {widget: name for name, widget in page._section_containers.items()}
        result = []
        child = page.content.get_first_child()
        while child:
            if child in names:
                result.append(names[child])
            child = child.get_next_sibling()
        return result

    def test_save_reorders_actual_children_and_all_hidden_survives_reload(self):
        page = self.page()
        self.wait(lambda: not page._pending)
        self.assertEqual(self.ordered(page), list(HOME_SECTION_ORDER))
        order = list(reversed(HOME_SECTION_ORDER))
        page._save_home_sections(order, set(HOME_SECTION_ORDER))
        self.assertEqual(self.ordered(page), order)
        self.assertTrue(all(not section.get_visible() for section in page._section_containers.values()))
        self.assertTrue(page.header.get_visible())
        self.assertIsNotNone(page.header.actions.get_first_child())
        page.reload()
        self.wait(lambda: not page._pending)
        self.assertEqual(self.ordered(page), order)
        self.assertTrue(all(not section.get_visible() for section in page._section_containers.values()))
        self.assertEqual(Settings(self.settings.path).home_sections(), (order, set(order)))
        self.assertFalse(page._continue_widgets or page._up_next_widgets)
        self.assertIsNone(page._pick_result)
        self.assertIsNone(page._recent_row)
        page._save_home_sections(list(HOME_SECTION_ORDER), set())
        self.wait(lambda: not page._pending)
        self.assertEqual(self.ordered(page), list(HOME_SECTION_ORDER))
        self.assertTrue(page._section_containers["recent"].get_visible())
        self.assertTrue(page._section_containers["pick"].get_visible())
        self.assertFalse(page._slots["continue"].get_visible())
        self.assertFalse(page._slots["up_next"].get_visible())
        self.assertFalse(page._section_containers["continue"].get_visible())
        self.assertFalse(page._section_containers["up_next"].get_visible())

    def test_discovery_shelf_actions_and_empty_filters(self):
        from seru.ui.discovery import RecentGrid
        self.f.index("Series")
        self.f.index("Series", name="Series S01E02.mkv", number=2)
        self.settings.set_home_sections(list(HOME_SECTION_ORDER),
                                        set(HOME_SECTION_ORDER) - {"recent", "new_episodes"})
        activated = []
        page = HomePage(self.f.database, settings=self.settings,
                        on_arrival=lambda card, play: activated.append((card["title_key"], play)))
        self.pages.append(page)
        with patch("seru.ui.discovery.backdrops.load_async"), patch("seru.ui.home.ThumbnailBatch"):
            page.reload()
            self.wait(lambda: not page._pending)
            self.assertFalse(page._slots["new_episodes"].get_visible())
            page._episode_filter("side", None)
            self.wait(lambda: not page._pending)
            self.assertTrue(page._slots["new_episodes"].get_visible())
            tile = page._episode_row.strip.get_first_child()
            tile.get_child().emit("clicked")
            tile.get_last_child().emit("clicked")
            page._recent_row.strip.get_first_child().emit("clicked")
            self.assertEqual(activated, [("series", False), ("series", True), ("series", False)])
            page._episode_filter("library", "anime")
            self.wait(lambda: not page._pending)
            self.assertIsNone(page._episode_row.strip.get_first_child())
            self.assertTrue(page._slots["new_episodes"].get_visible())

            activated.clear()
            window = Adw.Window(content=page, default_width=1100, default_height=850)
            self.windows.append(window)
            window.present()
            self.wait(page.get_mapped)
            see_all, = [child for child in page._recent_row.header.observe_children()
                        if isinstance(child, Gtk.Button) and child.get_label() == "See All"]
            see_all.emit("clicked")
            grid = window.get_visible_dialog()
            self.assertIsInstance(grid, RecentGrid)
            self.wait(lambda: grid.get_mapped() and grid.grid.get_first_child() is not None)
            self.assertFalse(grid.next.get_sensitive())
            self.assertFalse(grid.previous.get_sensitive())
            grid.grid.get_first_child().get_child().emit("clicked")
            self.wait(lambda: window.get_visible_dialog() is None)
            self.assertEqual(activated, [("series", False)])

    def test_hidden_sections_skip_workers_even_after_playback(self):
        self.settings.set_home_sections(list(HOME_SECTION_ORDER), {"continue", "taste", "new_episodes", "recent"})
        with patch.object(LibraryRepository, "home_new_episodes") as arrivals, \
                patch.object(LibraryRepository, "home_recent_titles") as recent, \
                patch.object(LibraryRepository, "home_playable_matches") as matches, \
                patch.object(LibraryRepository, "continue_titles") as continued, \
                patch.object(LibraryRepository, "up_next_titles", return_value=[]) as queue:
            page = self.page()
            self.wait(lambda: not page._pending)
            page.refresh_continue()
            page.set_playback_snapshot(PlaybackSnapshot("playing", title_ref=("tv", "in progress")))
            self.wait(lambda: not page._pending)
            arrivals.assert_not_called()
            recent.assert_not_called()
            matches.assert_not_called()
            continued.assert_not_called()
            self.assertEqual(queue.call_args.kwargs["continued"], set())
            self.assertFalse(page._slots["continue"].get_visible())
            self.assertFalse(page._slots["taste"].get_visible())

    def test_unhiding_starts_worker_only_then_and_reports_errors(self):
        self.settings.set_home_sections(list(HOME_SECTION_ORDER), {"taste"})
        with patch.object(LibraryRepository, "home_playable_matches", side_effect=OSError("broken")) as query:
            page = self.page()
            self.wait(lambda: not page._pending)
            query.assert_not_called()
            self.assertNotIn("taste", page._errors)
            page._save_home_sections(list(HOME_SECTION_ORDER), set())
            self.wait(lambda: not page._pending)
            query.assert_called_once()
            self.assertIn("taste", page._errors)
            self.assertTrue(page._section_containers["taste"].get_visible())

    def test_return_reuses_shelves_and_refresh_preserves_feature(self):
        for n in range(3):
            title, media, _ = self.f.index(f"Title {n}", name=f"{n}.mkv")
            self.f.repo.set_title_progress(title, media, position_ms=30000, duration_ms=120000)
        page = self.page()
        self.wait(lambda: not page._pending)
        page._select_feature(None, 2, False)
        selected = page._featured_identity
        hero, recent = page._feature.get_child(), page._recent_row
        page.revisit(page.location_id)
        self.wait(lambda: not page._pending)
        self.assertIs(page._recent_row, recent)
        self.assertIs(page._feature.get_child(), hero)
        page.reload()
        self.wait(lambda: not page._pending)
        self.assertEqual(page._featured_identity, selected)
        self.assertEqual(page._feature.get_child().card["title_key"], selected[1])

    def test_dialog_controls_apply_visible_and_order_preferences(self):
        page = self.page()
        self.wait(lambda: not page._pending)
        window = Gtk.Window(default_width=500, default_height=600, child=page)
        self.windows.append(window)
        window.present()
        dialog = HomeSectionsDialog(*self.settings.home_sections(), page._save_home_sections)
        dialog.present(page)
        self.pump()
        first_row = dialog.rows.get_first_child()
        switch = first_row.get_first_child()
        switch.set_active(False)
        down = first_row.get_last_child()
        down.emit("clicked")
        self.assertEqual(dialog.order[:2], ["up_next", "continue"])
        self.assertEqual(dialog.hidden, {"continue"})
        dialog.save_button.emit("clicked")
        self.pump()
        self.assertEqual(self.ordered(page)[:2], ["up_next", "continue"])
        self.assertEqual(Settings(self.settings.path).home_sections()[1], {"continue"})

    def test_dialog_cancel_reset_and_save_error_preserve_old_layout(self):
        page = self.page()
        self.wait(lambda: not page._pending)
        window = Gtk.Window(default_width=500, default_height=600, child=page)
        self.windows.append(window)
        window.present()
        dialog = HomeSectionsDialog(*self.settings.home_sections(), page._save_home_sections)
        dialog.present(page)
        self.pump()
        dialog._move(None, "pick", -1)
        dialog.hidden.add("continue")
        with patch.object(self.settings, "save", side_effect=OSError("disk full")):
            dialog._save()
        self.assertIn("disk full", dialog.error.get_label())
        self.assertEqual(self.ordered(page), list(HOME_SECTION_ORDER))
        self.assertTrue(page._section_containers["recent"].get_visible())
        self.assertEqual(self.settings.home_sections(), (list(HOME_SECTION_ORDER), set()))
        dialog._reset()
        self.assertEqual((dialog.order, dialog.hidden), (list(HOME_SECTION_ORDER), set()))
        dialog.close()

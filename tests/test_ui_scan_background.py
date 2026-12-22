"""Background scans must not navigate away from the page in use.

The fixtures use a disposable library and database. Network work is mocked.
"""
from pathlib import Path
import tempfile
import threading
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from test_ui_m2 import HAS_DISPLAY

if HAS_DISPLAY:
    from gi.repository import GLib
    from seru.config.settings import Settings
    from seru.database.repository import LibraryRepository
    from seru.library.scanner import LibraryScanner
    from seru.ui.window import SeruWindow


@unittest.skipUnless(HAS_DISPLAY, "Background scanning checks require a GTK display")
class BackgroundScanInterfaceTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="seru-background-scan-")
        self.root = Path(self.temp.name)
        self.library = self.root / "Anime"
        media = self.library / "Example" / "Season 1" / "Example - S01E01.mkv"
        media.parent.mkdir(parents=True)
        media.write_bytes(b"fixture")
        self.database = self.root / "index.db"
        repo = LibraryRepository(self.database)
        try:
            LibraryScanner(repo, self.library, "default", "anime", False).scan()
            self.title_id = repo.connection.execute("SELECT title_id FROM titles").fetchone()[0]
        finally:
            repo.close()
        self.settings = Settings(self.root / "settings.json")
        self.settings.data.update(display_name="Tester", watch_changes=False,
                                  scan_on_startup=False, probe_metadata=False)
        self.settings.set_library_path("anime", self.library)
        self.window = SeruWindow(settings=self.settings, database_path=self.database)
        self.window.present()
        self.wait_for(lambda: self.window.get_width() > 0)

    def tearDown(self):
        if self.window.settings_page:
            self.wait_for(lambda: not self.window.settings_page._history_loading)
        self.window.global_search_page.cancel()
        self.window.watching_page.stop()
        self.window.destroy()
        self.pump()
        self.temp.cleanup()

    @staticmethod
    def pump():
        while GLib.MainContext.default().pending():
            GLib.MainContext.default().iteration(False)

    def wait_for(self, predicate, seconds=8):
        deadline = time.monotonic() + seconds
        while not predicate() and time.monotonic() < deadline:
            self.pump()
            time.sleep(.005)
        self.pump()
        self.assertTrue(predicate(), "Background scan UI condition did not finish")

    def run_delayed_scan(self, while_scanning):
        """Hold real filesystem scanning until after the user changes the page."""
        started, proceed = threading.Event(), threading.Event()
        original_scan = LibraryScanner.scan

        def delayed_scan(scanner):
            started.set()
            if not proceed.wait(8):
                raise RuntimeError("Test did not release scanner")
            return original_scan(scanner)

        with patch.object(LibraryScanner, "scan", delayed_scan), \
                patch.object(self.window, "_start_metadata_sync"):
            try:
                self.window._start_rescan(None)
                self.wait_for(started.is_set)
                while_scanning()
            finally:
                proceed.set()
            self.wait_for(lambda: not self.window._rescan_running)

    def test_finishing_a_scan_keeps_an_open_title_on_screen(self):
        def open_title():
            self.window.show_title(self.title_id)
            self.assertEqual(self.window.stack.get_visible_child_name(), "detail")
            self.assertEqual(self.window.detail_page.anime_id, self.title_id)

        self.run_delayed_scan(open_title)
        self.assertEqual(self.window.stack.get_visible_child_name(), "detail")
        self.assertEqual(self.window.detail_page.anime_id, self.title_id)
        self.assertIn("Scanned 1 file", self.window.status.get_label())

    def test_finishing_a_scan_keeps_a_search_result_open(self):
        def open_search_result():
            self.window.show_home()
            self.window.search.set_text("Example")
            self.wait_for(lambda: self.window.stack.get_visible_child_name() == "global-search")
            self.window.show_title(self.title_id)
            self.assertEqual(self.window.stack.get_visible_child_name(), "detail")

        self.run_delayed_scan(open_search_result)
        self.assertEqual(self.window.stack.get_visible_child_name(), "detail")
        self.assertEqual(self.window.search.get_text(), "Example")
        self.assertEqual(self.window.detail_page.anime_id, self.title_id)

    def test_finishing_a_scan_keeps_settings_section_and_pending_edits(self):
        def edit_settings():
            self.window._open_settings(section="maintenance")
            self.window.settings_page.rows["anime"].set_text(str(self.root / "pending"))
            self.assertEqual(self.window.stack.get_visible_child_name(), "settings")

        self.run_delayed_scan(edit_settings)
        page = self.window.settings_page
        self.assertEqual(self.window.stack.get_visible_child_name(), "settings")
        self.assertIs(page.get_visible_page(), page.maintenance)
        self.assertEqual(page.rows["anime"].get_text(), str(self.root / "pending"))
        self.assertEqual(self.settings.library_paths("anime"), [self.library])

    def test_successful_metadata_matching_keeps_an_open_title_on_screen(self):
        self.window.show_title(self.title_id)
        self.assertEqual(self.window.stack.get_visible_child_name(), "detail")
        report = SimpleNamespace(matched=1, deferred=0, summary=lambda: "Finished")
        with patch.object(self.window, "_start_backdrop_sync"), \
                patch.object(self.window, "_start_details_backfill"):
            self.window._metadata_sync_finished(report, None)
        self.assertEqual(self.window.stack.get_visible_child_name(), "detail")
        self.assertEqual(self.window.detail_page.anime_id, self.title_id)

    def test_unchanged_scans_keep_the_visible_grid_and_still_start_sync(self):
        self.window.show_library()
        self.window.search.grab_focus()
        page = self.window.watched_library_page
        card = page.poster_grid.get_first_child().get_child()
        with patch.object(page, "reload", wraps=page.reload) as reload_grid, \
                patch.object(self.window, "_start_metadata_sync") as sync:
            self.window._start_startup_scans(initial=True)
            self.wait_for(lambda: not self.window._rescan_running)
            self.window._start_rescan(None)
            self.wait_for(lambda: not self.window._rescan_running)
            self.assertIn("Scanned 1 file", self.window.status.get_label())
            self.assertEqual(sync.call_count, 2)
            reload_grid.assert_not_called()
            self.assertIs(page.poster_grid.get_first_child().get_child(), card)
            # A reconciliation after an operation may already have an updated
            # index, even when its follow-up scan has nothing left to write.
            self.window._start_startup_scans()
            self.wait_for(lambda: not self.window._rescan_running)
            reload_grid.assert_called_once()

    def test_removing_the_only_file_refreshes_the_visible_grid(self):
        self.window.show_library()
        self.window.search.grab_focus()
        next(self.library.rglob("*.mkv")).unlink()
        self.run_delayed_scan(lambda: None)
        self.assertIsNone(self.window.watched_library_page.poster_grid.get_first_child())

    def test_a_visible_library_refreshes_with_new_media_after_scan(self):
        self.window.show_library()
        media = self.library / "Another" / "Season 1" / "Another - S01E01.mkv"
        media.parent.mkdir(parents=True)
        media.write_bytes(b"second fixture")
        self.run_delayed_scan(lambda: self.assertEqual(
            self.window.stack.get_visible_child_name(), "watched-library"))
        self.assertEqual(self.window.stack.get_visible_child_name(), "watched-library")
        self.wait_for(lambda: "2 titles" in self.window.watched_library_page.count_label.get_text())

    def test_a_visible_library_keeps_keyboard_focus_on_the_same_card(self):
        self.window.show_library()
        grid = self.window.watched_library_page.poster_grid
        self.wait_for(lambda: grid.get_first_child() is not None)
        card = grid.get_first_child().get_child()
        self.wait_for(card.get_mapped)
        self.assertTrue(card.grab_focus())
        self.pump()
        self.assertIs(self.window.get_focus(), card)
        card_tooltip = card.get_tooltip_text()

        self.run_delayed_scan(lambda: None)
        focus = self.window.get_focus()
        self.assertIsNotNone(focus)
        self.assertEqual(focus.get_tooltip_text(), card_tooltip)
        self.assertIs(focus.get_parent().get_parent(), grid)

    def test_library_refresh_waits_for_card_focus_to_move(self):
        self.window.show_library()
        page = self.window.watched_library_page
        card = page.poster_grid.get_first_child().get_child()
        self.wait_for(card.get_mapped)
        self.assertTrue(card.grab_focus())
        media = self.library / "Another" / "Season 1" / "Another - S01E01.mkv"
        media.parent.mkdir(parents=True)
        media.write_bytes(b"second fixture")
        self.run_delayed_scan(lambda: None)
        self.assertIn("1 title", page.count_label.get_text())
        self.window.search.grab_focus()
        self.wait_for(lambda: "2 titles" in page.count_label.get_text())

    def test_library_refresh_waits_for_filter_popover_to_close(self):
        self.window.show_library()
        page = self.window.watched_library_page
        page.filter_control.button.popup()
        self.wait_for(page.filter_control.popover.get_visible)
        entry = page.filter_control.year_from
        entry.grab_focus()
        entry.set_text("2020")
        media = self.library / "Another" / "Season 1" / "Another - S01E01.mkv"
        media.parent.mkdir(parents=True)
        media.write_bytes(b"second fixture")
        with patch.object(page, "reload", wraps=page.reload) as refresh:
            self.run_delayed_scan(lambda: None)
            refresh.assert_not_called()
            self.assertTrue(page.filter_control.popover.get_visible())
            self.assertEqual(entry.get_text(), "2020")
            page.filter_control.popover.popdown()
            self.wait_for(lambda: refresh.call_count == 1)

    def test_open_title_offers_an_optional_in_place_refresh(self):
        self.run_delayed_scan(lambda: self.window.show_title(self.title_id))
        self.assertTrue(self.window.refresh_view_button.get_visible())
        with patch.object(self.window.detail_page, "show_anime", wraps=self.window.detail_page.show_anime) as refresh:
            self.window.refresh_view_button.emit("clicked")
        refresh.assert_called_once_with(self.title_id, self.window.detail_page.folder_filter)
        self.assertEqual(self.window.stack.get_visible_child_name(), "detail")
        self.assertTrue(self.window.refresh_view_button.get_visible())
        self.assertFalse(self.window.refresh_view_button.get_sensitive())

    def test_refresh_offer_clears_when_leaving_the_page(self):
        self.run_delayed_scan(lambda: self.window.show_title(self.title_id))
        self.assertTrue(self.window.refresh_view_button.get_visible())
        self.window.show_library()
        self.assertTrue(self.window.refresh_view_button.get_visible())
        self.assertFalse(self.window.refresh_view_button.get_sensitive())

    def test_details_update_does_not_rebuild_the_open_page(self):
        self.window.show_home()
        self.wait_for(lambda: not self.window.home_page._pending)
        report = SimpleNamespace(fetched=1, failed=0, summary=lambda: "Finished")
        with patch.object(self.window.home_page, "reload") as reload_home:
            self.window._details_sync_finished(report, None)
            # Continue and discovery refresh asynchronously without rebuilding Home.
            self.wait_for(lambda: not self.window.home_page._pending)
            reload_home.assert_not_called()
            self.assertTrue(self.window.refresh_view_button.get_visible())
            self.window.refresh_view_button.emit("clicked")
            reload_home.assert_called_once()
        self.assertEqual(self.window.stack.get_visible_child_name(), "home")

    def test_finishing_a_scan_keeps_a_collection_open(self):
        repo = LibraryRepository(self.database)
        try:
            repo.create_collection("My collection")
        finally:
            repo.close()

        def open_collection():
            self.window.show_collections()
            page = self.window.collections_page
            self.wait_for(lambda: page._catalog_loaded)
            collection = next(item for item in page._catalog["collections"]
                              if item["name"] == "My collection")
            page.open_collection(collection["ref"])
            self.assertEqual(page._detail_ref, collection["ref"])

        self.run_delayed_scan(open_collection)
        page = self.window.collections_page
        self.wait_for(lambda: page.count_label.get_text() != "Loading collections…")
        self.assertEqual(self.window.stack.get_visible_child_name(), "collections")
        self.assertIsNotNone(page._detail_ref)
        self.assertEqual(page._find_collection(page._detail_ref)["name"], "My collection")

    def test_a_visible_library_keeps_its_scroll_position_after_scan(self):
        for index in range(24):
            media = self.library / f"Series {index:02}" / "Season 1" / f"Series {index:02} - S01E01.mkv"
            media.parent.mkdir(parents=True)
            media.write_bytes(b"fixture")
        repo = LibraryRepository(self.database)
        try:
            LibraryScanner(repo, self.library, "default", "anime", False).scan()
        finally:
            repo.close()
        self.window.show_library()
        adjustment = self.window.watched_library_page.scroll.get_vadjustment()
        self.wait_for(lambda: adjustment.get_upper() > adjustment.get_page_size() + 100)
        adjustment.set_value((adjustment.get_upper() - adjustment.get_page_size()) / 2)
        before = adjustment.get_value()
        self.assertGreater(before, 0)
        self.run_delayed_scan(lambda: None)
        self.pump()
        self.assertAlmostEqual(adjustment.get_value(), before, delta=2)


if __name__ == "__main__":
    unittest.main()

"""Wishlist interactions with isolated SQLite data and a desktop display."""
from pathlib import Path
import json
import os
import tempfile
import time
import unittest
from unittest.mock import patch
from types import SimpleNamespace

from test_ui_m2 import HAS_DISPLAY

if HAS_DISPLAY:
    from gi.repository import GLib, Gtk
    from seru.ui.library_data import open_repository
    from seru.ui.wishlist import WishlistPage
    from seru.config.settings import Settings
    from seru.ui.window import SeruWindow
    import seru.favorites as favorites


def descendants(widget):
    yield widget
    child = widget.get_first_child()
    while child:
        yield from descendants(child)
        child = child.get_next_sibling()


@unittest.skipUnless(HAS_DISPLAY, "Wishlist interface checks require a GTK display")
class WishlistPageTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="seru-wishlist-ui-")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.database = self.root / "index.db"
        self.opened = []
        self.page = WishlistPage(self.database, lambda title_id: self.opened.append(title_id))
        self.window = Gtk.Window(default_width=400, default_height=550)
        self.window.set_child(self.page)
        self.window.present()
        self.addCleanup(self.close)
        self.page.reload()
        self.wait_for(lambda: self.page.status.get_label() == "0 titles")

    def close(self):
        self.page.stop()
        self.window.destroy()
        while GLib.MainContext.default().pending():
            GLib.MainContext.default().iteration(False)

    def wait_for(self, condition):
        deadline = time.monotonic() + 5
        while not condition() and time.monotonic() < deadline:
            while GLib.MainContext.default().pending():
                GLib.MainContext.default().iteration(False)
            time.sleep(.005)
        self.assertTrue(condition())

    def test_add_typed_title_detect_library_then_dismiss_and_undo(self):
        self.assertEqual(self.page.content.get_visible_child_name(), "empty")
        self.page.add_button.emit("clicked")
        dialog = self.page.add_dialog
        dialog.title_entry.set_text("Example")
        dialog.library.set_selected(1)  # TV Shows
        dialog.save_button.emit("clicked")
        self.wait_for(lambda: self.page.status.get_label() == "1 title")
        row = self.page.rows.get_first_child()
        self.assertEqual(row.get_title(), "Example")
        self.assertEqual(row.get_subtitle(), "TV Shows · Not in library")
        with open_repository(self.database) as repo:
            repo.begin_scan("tv", self.root / "media", "tv")
            repo.save_file("tv", "Example/Episode 1.mkv", title="Example", title_key="example",
                           season_number=1, episode_number=1, episode_end_number=None,
                           is_movie=False, needs_review=False, review_reason=None, file_size=1,
                           modified_ns=1, device_id=None, inode=None, metadata=None,
                           probe_status="pending", probe_error=None, library_type="tv")
            repo.commit()
            title_id = repo.wishlist_entries()[0]["title_id"]
        self.page.reload()
        self.wait_for(lambda: self.page.rows.get_first_child().get_subtitle() == "TV Shows · In library")
        row = self.page.rows.get_first_child()
        row.emit("activated")
        self.assertEqual(self.opened, [title_id])
        dismiss = next(widget for widget in descendants(row)
                       if isinstance(widget, Gtk.Button) and widget.get_label() == "Dismiss")
        dismiss.emit("clicked")
        self.wait_for(lambda: self.page.status.get_label() == "0 titles" and self.page._toast is not None
                      and self.page._toast.get_button_label() == "Undo")
        self.page._toast.emit("button-clicked")
        self.wait_for(lambda: self.page.status.get_label() == "1 title")
        self.assertEqual(self.page.rows.get_first_child().get_subtitle(), "TV Shows · In library")

    def test_empty_title_is_rejected_and_prefill_is_preserved(self):
        self.page.open_add_dialog("Remember me")
        dialog = self.page.add_dialog
        self.assertEqual(dialog.title_entry.get_text(), "Remember me")
        dialog.title_entry.set_text("  ")
        dialog.save_button.emit("clicked")
        self.assertEqual(dialog.status.get_label(), "Enter a title.")
        with open_repository(self.database) as repo:
            self.assertEqual(repo.wishlist_entries(), [])
        dialog.close()


@unittest.skipUnless(HAS_DISPLAY, "Wishlist navigation checks require a GTK display")
class WishlistNavigationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="seru-wishlist-nav-")
        self.addCleanup(self.temp.cleanup)
        root = Path(self.temp.name)
        environment = patch.dict(os.environ, {"XDG_DATA_HOME": str(root / "data")})
        environment.start()
        self.addCleanup(environment.stop)
        legacy = patch.multiple(favorites, _LEGACY_FAVORITES_PATH=root / "missing.json",
                                _LEGACY_HISTORY_PATH=root / "missing-history.json")
        legacy.start()
        self.addCleanup(legacy.stop)
        ranking = favorites._user_favorites_path()
        ranking.parent.mkdir(parents=True)
        ranking.write_text(json.dumps({"favorites": [{"rank": 1, "title": "Missing film"}]}),
                           encoding="utf-8")
        favorites.favorites.cache_clear()
        self.addCleanup(favorites.favorites.cache_clear)
        settings = Settings(root / "settings.json")
        settings.data.update(display_name="Tester", watch_changes=False,
                             scan_on_startup=False, probe_metadata=False)
        self.window = SeruWindow(settings=settings, database_path=root / "index.db")
        self.window.present()
        self.addCleanup(self.close)

    def close(self):
        self.window.global_search_page.cancel()
        self.window.watching_page.stop()
        self.window.wishlist_page.stop()
        self.window.personal_favorites_page.stop()
        self.window.destroy()
        while GLib.MainContext.default().pending():
            GLib.MainContext.default().iteration(False)

    def wait_for(self, condition):
        deadline = time.monotonic() + 5
        while not condition() and time.monotonic() < deadline:
            while GLib.MainContext.default().pending():
                GLib.MainContext.default().iteration(False)
            time.sleep(.005)
        self.assertTrue(condition())

    def test_missing_favorite_opens_prefilled_wishlist_and_sidebar_destination(self):
        self.window.show_personal_favorites()
        page = self.window.personal_favorites_page
        self.wait_for(lambda: not page._loading)
        button = next(widget for widget in descendants(page.tiles)
                      if isinstance(widget, Gtk.Button) and widget.get_label() == "Add to Wishlist")
        button.emit("clicked")
        self.wait_for(lambda: self.window.stack.get_visible_child_name() == "wishlist")
        wishlist = self.window.wishlist_page
        self.assertIs(self.window.home_navigation.get_selected_row(), self.window.navigation_rows["wishlist"])
        self.assertEqual(wishlist.add_dialog.title_entry.get_text(), "Missing film")
        wishlist.add_dialog.library.set_selected(2)  # Movies
        wishlist.add_dialog.save_button.emit("clicked")
        self.wait_for(lambda: wishlist.status.get_label() == "1 title")
        self.assertEqual(wishlist.rows.get_first_child().get_subtitle(), "Movies · Not in library")
        self.window.search.set_text("different")
        self.wait_for(lambda: self.window.stack.get_visible_child_name() == "global-search")
        with open_repository(self.window.database_path) as repo:
            repo.begin_scan("movies", self.window.database_path.parent / "media", "movies")
            repo.save_file("movies", "Missing film/Movie.mkv", title="Missing film",
                           title_key="missing film", season_number=None, episode_number=None,
                           episode_end_number=None, is_movie=True, needs_review=False,
                           review_reason=None, file_size=1, modified_ns=1, device_id=None,
                           inode=None, metadata=None, probe_status="pending", probe_error=None,
                           library_type="movies")
            repo.commit()
        result = SimpleNamespace(scanned=1, probed=0, stale_titles=0, stale_removed=0,
                                 stale_title_names=[], errors=0)
        with patch.object(self.window, "_start_metadata_sync"):
            self.window._finish_scan(result, None)
        self.window.search.set_text("")
        self.wait_for(lambda: self.window.stack.get_visible_child_name() == "wishlist")
        self.wait_for(lambda: wishlist.rows.get_first_child().get_subtitle() == "Movies · In library")
        self.window.show_home()
        self.window.home_navigation.select_row(self.window.navigation_rows["wishlist"])
        self.assertEqual(self.window.stack.get_visible_child_name(), "wishlist")
        # The stack switches before either page finishes its first queries.
        # Let both readers release the fixture database before teardown.
        self.wait_for(lambda: not self.window.home_page._pending
                      and wishlist.status.get_label() == "1 title")
        self.window.show_active_view()
        self.assertEqual(self.window.stack.get_visible_child_name(), "wishlist")
        self.wait_for(lambda: wishlist.status.get_label() == "1 title")

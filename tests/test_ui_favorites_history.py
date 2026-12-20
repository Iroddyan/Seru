"""Desktop checks for the read-only Favorites history dialog."""
import json
import os
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch

from test_ui_m2 import HAS_DISPLAY

if HAS_DISPLAY:
    from gi.repository import GLib, Gtk
    import seru.favorites as store
    from seru.ui.personal_favorites import PersonalFavoritesPage


@unittest.skipUnless(HAS_DISPLAY, "Favorites history checks require a GTK display")
class FavoritesHistoryDialogTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="seru-history-ui-")
        self.addCleanup(self.temp.cleanup)
        root = Path(self.temp.name)
        self.history = root / "history.json"
        self.paths = patch.multiple(store, _LEGACY_HISTORY_PATH=self.history,
                                    _LEGACY_FAVORITES_PATH=root / "favorites.json")
        self.paths.start()
        self.addCleanup(self.paths.stop)
        self.environment = patch.dict(os.environ, {"XDG_DATA_HOME": str(root / "data")})
        self.environment.start()
        self.addCleanup(self.environment.stop)
        self.favorites = patch("seru.ui.personal_favorites.favorites")
        mocked = self.favorites.start()
        mocked.return_value = []
        self.addCleanup(self.favorites.stop)
        self.entries = patch("seru.ui.personal_favorites._read_entries", return_value=[])
        self.entries.start()
        self.addCleanup(self.entries.stop)
        self.dropped = patch("seru.ui.personal_favorites.dropped_off", return_value=[])
        self.dropped.start()
        self.addCleanup(self.dropped.stop)
        self.moves = patch("seru.ui.personal_favorites.movements", return_value={})
        self.moves.start()
        self.addCleanup(self.moves.stop)
        self.page = PersonalFavoritesPage(root / "index.db", lambda *_args: None)
        self.page._load = lambda _snapshot: {"cards": [], "extras": {}, "library": {},
                                   "starred": [], "available": []}
        self.window = Gtk.Window(default_width=360, default_height=500)
        self.window.set_child(self.page)
        self.window.present()
        self.addCleanup(self.close)
        self.page.reload()
        self.wait_for(lambda: self.page.content.get_visible_child_name() == "empty")

    def close(self):
        self.page.stop()
        self.window.destroy()
        while GLib.MainContext.default().pending():
            GLib.MainContext.default().iteration(False)

    def wait_for(self, predicate):
        deadline = time.monotonic() + 5
        while not predicate() and time.monotonic() < deadline:
            while GLib.MainContext.default().pending():
                GLib.MainContext.default().iteration(False)
            time.sleep(.005)
        self.assertTrue(predicate())

    @staticmethod
    def labels(container):
        labels = []
        child = container.get_first_child()
        while child:
            if isinstance(child, Gtk.Label):
                labels.append(child.get_text())
            child = child.get_next_sibling()
        return labels

    def open_history(self):
        self.page.empty_history.emit("clicked")
        return self.page.history_dialog

    def test_empty_and_malformed_history_leave_favorites_page_usable(self):
        dialog = self.open_history()
        self.wait_for(lambda: "No history yet" in self.labels(dialog.body))
        self.assertFalse(self.history.exists())
        dialog.close()
        self.history.write_text("invalid JSON", encoding="utf-8")
        before = (self.history.read_bytes(), self.history.stat().st_mtime_ns)
        dialog = self.open_history()
        self.wait_for(lambda: any("Could not load ranking history" in text
                                  for text in self.labels(dialog.body)))
        self.assertEqual((self.history.read_bytes(), self.history.stat().st_mtime_ns), before)
        self.assertEqual(self.page.content.get_visible_child_name(), "empty")
        self.assertFalse((Path(self.temp.name) / "data").exists())
        dialog.close()

    def test_sessions_and_per_title_history_are_read_only(self):
        self.history.write_text(json.dumps({"sessions": [
            {"id": "first", "date": "2026-01-01", "before": ["Alpha", "Beta"],
             "after": ["Beta", "Gamma", "Alpha"]},
            {"id": "old", "date": "2026-01-02", "before": ["Beta"]},
            {"id": "last", "date": "2026-01-03", "before": ["Beta", "Gamma", "Alpha"],
             "after": ["Alpha", "Gamma", "Delta"]}], "dropped": []}), encoding="utf-8")
        before = (self.history.read_bytes(), self.history.stat().st_mtime_ns)
        dialog = self.open_history()
        self.wait_for(lambda: hasattr(dialog, "rank_list"))
        self.assertEqual(dialog._titles, ["Alpha", "Beta", "Delta", "Gamma"])
        self.assertEqual(self.labels(dialog.rank_list), ["2026-01-03 · #1",
                         "2026-01-02 · Unavailable", "2026-01-01 · #3"])
        dialog.title_select.set_selected(1)
        self.assertEqual(self.labels(dialog.rank_list), ["2026-01-03 · Not ranked",
                         "2026-01-02 · Unavailable", "2026-01-01 · #1"])
        rows = []
        child = dialog.body.get_first_child()
        while child:
            if hasattr(child, "get_subtitle"):
                rows.append((child.get_title(), child.get_subtitle()))
            child = child.get_next_sibling()
        self.assertEqual(rows, [("2026-01-03", "1 entered · 1 moved · 1 dropped"),
                                ("2026-01-02", "Older session: final ranking unavailable"),
                                ("2026-01-01", "1 entered · 2 moved · 0 dropped")])
        self.assertEqual((self.history.read_bytes(), self.history.stat().st_mtime_ns), before)
        self.assertFalse((Path(self.temp.name) / "data").exists())
        dialog.close()

"""Desktop checks for editing and displaying Personal Favorites notes."""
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
    from seru.ui.personal_favorites import PersonalFavoritesPage, _ranked_tile, _NoteDialog


def descendants(widget):
    yield widget
    child = widget.get_first_child()
    while child:
        yield from descendants(child)
        child = child.get_next_sibling()


@unittest.skipUnless(HAS_DISPLAY, "Favorites notes checks require a GTK display")
class FavoritesNotesUiTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="seru-notes-ui-")
        self.addCleanup(self.temp.cleanup)
        root = Path(self.temp.name)
        env = patch.dict(os.environ, {"XDG_DATA_HOME": str(root / "data")})
        env.start()
        self.addCleanup(env.stop)
        paths = patch.multiple(store, _LEGACY_FAVORITES_PATH=root / "missing.json",
                               _LEGACY_HISTORY_PATH=root / "missing-history.json")
        paths.start()
        self.addCleanup(paths.stop)
        self.path = store._user_favorites_path()
        self.path.parent.mkdir(parents=True)
        self.path.write_text(json.dumps({"favorites": [{"rank": 1, "title": "Missing"}]}),
                             encoding="utf-8")
        store.favorites.cache_clear()
        self.addCleanup(store.favorites.cache_clear)
        self.addCleanup(store.end_session)
        self.page = PersonalFavoritesPage(root / "index.db", lambda *_args: None)
        self.page._load = lambda _snapshot: {"cards": [], "extras": {}, "library": {},
                                             "starred": [], "available": []}
        self.window = Gtk.Window(default_width=360, default_height=400)
        self.window.set_child(self.page)
        self.window.present()
        self.addCleanup(self.close)
        self.page.reload()
        self.wait_for(lambda: not self.page._loading)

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

    def test_edit_note_tooltip_and_undo_for_missing_title(self):
        before = self.path.read_bytes()
        self.page.edit_button.set_active(True)
        self.wait_for(lambda: self.page.header.get_orientation() == Gtk.Orientation.VERTICAL)
        self.assertLessEqual(self.page.content.measure(Gtk.Orientation.HORIZONTAL, -1)[0], 360)
        button = next(item for item in descendants(self.page.tiles)
                      if isinstance(item, Gtk.Button) and item.get_tooltip_text() == "Edit note…")
        button.emit("clicked")
        self.wait_for(lambda: getattr(self.page, "note_dialog", None) is not None)
        dialog = self.page.note_dialog
        dialog.note_entry.set_text("Why this is a favorite")
        dialog.save_button.emit("clicked")
        self.wait_for(lambda: self.page._toast is not None and not self.page._loading)
        self.assertEqual(store.favorites()[0]["note"], "Why this is a favorite")
        self.assertTrue(any("Why this is a favorite" in (item.get_tooltip_text() or "")
                            for item in descendants(self.page.tiles)))
        self.assertTrue(any(item.get_focusable() and "Why this is a favorite" in
                            (item.get_tooltip_text() or "") for item in descendants(self.page.tiles)))
        self.page._toast.emit("button-clicked")
        self.wait_for(lambda: self.path.read_bytes() == before and not self.page._loading)

    def test_ranked_tile_appends_note_to_existing_tooltip(self):
        card = dict(anime_id=7, title_id=7, library_type="movies", title_key="sample",
                    title="Sample", kind="movie", year=2014, episode_count=0,
                    movie_count=1, total_size=1024, collection="watched")
        tile = _ranked_tile(1, card, {}, lambda: None, note="A lasting favorite")
        button = next(item for item in descendants(tile)
                      if isinstance(item, Gtk.Button) and item.has_css_class("favorites-tile"))
        self.assertIn("#1 Sample", button.get_tooltip_text())
        self.assertIn("A lasting favorite", button.get_tooltip_text())

    def test_long_existing_note_is_not_truncated_or_saved(self):
        long_note = "x" * 501
        saved = []
        dialog = _NoteDialog("Missing", long_note, saved.append)
        dialog.present(self.page)
        self.assertEqual(dialog.note_entry.get_text(), long_note)
        dialog.save_button.emit("clicked")
        self.assertTrue(dialog.note_error.get_visible())
        self.assertEqual(dialog.note_entry.get_text(), long_note)
        self.assertEqual(saved, [])
        dialog.close()

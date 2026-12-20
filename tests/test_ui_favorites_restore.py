"""Desktop checks of explicit confirmation and Undo for ranking restore."""
import json
import os
from pathlib import Path
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

from test_ui_m2 import HAS_DISPLAY

if HAS_DISPLAY:
    from gi.repository import GLib, Gtk
    import seru.favorites as store
    from seru.ui.personal_favorites import PersonalFavoritesPage


@unittest.skipUnless(HAS_DISPLAY, "Favorites restore checks require a GTK display")
class FavoritesRestoreDialogTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="seru-restore-ui-")
        self.addCleanup(self.temp.cleanup)
        root = Path(self.temp.name)
        self.environment = patch.dict(os.environ, {"XDG_DATA_HOME": str(root / "data")})
        self.environment.start()
        self.addCleanup(self.environment.stop)
        self.paths = patch.multiple(store, _LEGACY_FAVORITES_PATH=root / "missing-favorites.json",
                                    _LEGACY_HISTORY_PATH=root / "missing-history.json")
        self.paths.start()
        self.addCleanup(self.paths.stop)
        self.favorite_file = store._user_favorites_path()
        self.history_file = store._history_path()
        self.favorite_file.parent.mkdir(parents=True)
        self.favorite_file.write_text(json.dumps({"favorites": [
            {"title": "Same", "rank": 1, "library_type": "anime"},
            {"title": "Same", "rank": 2, "library_type": "movies"},
            {"title": "Current", "rank": 3, "aliases": ["C"], "note": "kept"}]}),
            encoding="utf-8")
        self.history_file.write_text(json.dumps({"sessions": [
            {"id": "first", "date": "2026-01-01", "before": [],
             "after": ["Unknown", "Same", "Current"]},
            {"id": "incomplete", "date": "2026-01-02", "before": ["Current"]}],
            "dropped": []}), encoding="utf-8")
        store.favorites.cache_clear()
        self.addCleanup(store.favorites.cache_clear)
        self.page = PersonalFavoritesPage(root / "index.db", lambda *_args: None)
        self.page._load = lambda _snapshot: {"cards": [], "extras": {}, "library": {},
                                   "starred": [], "available": []}
        self.window = Gtk.Window(default_width=480, default_height=600)
        self.window.set_child(self.page)
        self.window.present()
        self.addCleanup(self.close)
        self.page.reload()
        self.wait_for(lambda: self.page.content.get_visible_child_name() == "results")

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
        result = []
        child = container.get_first_child()
        while child:
            if isinstance(child, Gtk.Label):
                result.append(child.get_text())
            child = child.get_next_sibling()
        return result

    def open_preview(self):
        self.page.history_button.emit("clicked")
        history = self.page.history_dialog
        self.wait_for(lambda: len(history._records) == 2)
        history._open_restore(0, history._records[1])
        dialog = history.restore_dialog
        self.wait_for(lambda: dialog.preview is not None)
        return history, dialog

    def test_preview_cancel_preserves_files_and_explains_legacy_gaps(self):
        originals = (self.favorite_file.read_bytes(), self.history_file.read_bytes())
        history, dialog = self.open_preview()
        labels = self.labels(dialog.body)
        self.assertTrue(any("older session" in text for text in labels))
        self.assertTrue(any("No saved entry details" in text for text in labels))
        self.assertTrue(any("Multiple saved entries" in text for text in labels))
        self.assertEqual([x for x in labels if x.startswith("#")],
                         ["#1  Unknown", "#2  Same", "#3  Current"])
        self.assertEqual((self.favorite_file.read_bytes(), self.history_file.read_bytes()), originals)
        dialog.cancel_button.emit("clicked")
        self.assertEqual((self.favorite_file.read_bytes(), self.history_file.read_bytes()), originals)
        history.close()

    def test_confirmation_restores_and_toast_undo_restores_both_files(self):
        originals = (self.favorite_file.read_bytes(), self.history_file.read_bytes())
        _history, dialog = self.open_preview()
        dialog.restore_button.emit("clicked")
        self.wait_for(lambda: self.page._toast is not None)
        data = json.loads(self.favorite_file.read_bytes())["favorites"]
        self.assertEqual([entry["title"] for entry in data], ["Unknown", "Same", "Current"])
        self.assertEqual(data[2]["aliases"], ["C"])
        history = json.loads(self.history_file.read_bytes())["sessions"]
        self.assertEqual(history[-1]["after_entries"], data)
        self.page._toast.emit("button-clicked")
        self.wait_for(lambda: (self.favorite_file.read_bytes(), self.history_file.read_bytes()) == originals)

    def test_changed_source_rejects_confirmed_preview(self):
        _history, dialog = self.open_preview()
        changed = self.history_file.read_bytes() + b"\n"
        self.history_file.write_bytes(changed)
        original_favorites = self.favorite_file.read_bytes()
        dialog.restore_button.emit("clicked")
        self.wait_for(lambda: any("changed" in text for text in self.labels(dialog.body)))
        self.assertEqual(self.favorite_file.read_bytes(), original_favorites)
        self.assertEqual(self.history_file.read_bytes(), changed)
        self.assertIsNone(self.page._toast)
        self.assertFalse(dialog.restore_button.get_sensitive())
        dialog.cancel_button.emit("clicked")

    def test_incomplete_session_restore_is_disabled(self):
        self.page.history_button.emit("clicked")
        history = self.page.history_dialog
        self.wait_for(lambda: len(history._records) == 2)
        row = history._session_row(history._records[0], 1)
        def descendants(widget):
            yield widget
            child = widget.get_first_child()
            while child:
                yield from descendants(child)
                child = child.get_next_sibling()
        buttons = [item for item in descendants(row)
                   if isinstance(item, Gtk.Button) and item.get_label() == "Restore…"]
        self.assertEqual(len(buttons), 1)
        self.assertFalse(buttons[0].get_sensitive())
        history.close()

    def test_completed_restore_offers_undo_after_forced_dialog_close(self):
        from seru.favorites_restore import restore_preview
        _history, dialog = self.open_preview()
        started, gate = threading.Event(), threading.Event()
        def slow(preview):
            started.set()
            gate.wait(4)
            return restore_preview(preview)
        with patch("seru.ui.personal_favorites.restore_preview", side_effect=slow):
            dialog.restore_button.emit("clicked")
            self.assertTrue(started.wait(1))
            self.assertFalse(dialog.get_can_close())
            dialog.force_close()
            gate.set()
            self.wait_for(lambda: self.page._toast is not None)
        self.assertEqual(self.page._toast.get_button_label(), "Undo")

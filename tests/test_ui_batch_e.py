"""Display-backed checks for the new Batch E dialogs."""
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from test_ui_m2 import HAS_DISPLAY

if HAS_DISPLAY:
    from gi.repository import GLib, Gtk
    from seru.library_favorites import library_lists
    from seru.ui.library_favorites import LibraryFavoritesDialog
    from seru.ui.year_correction import YearCorrectionDialog


@unittest.skipUnless(HAS_DISPLAY, "Batch E dialogs require a GTK display")
class BatchEDialogTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="seru-batch-e-ui-")
        self.addCleanup(self.temporary.cleanup)
        self.environment = patch.dict(os.environ, {"XDG_DATA_HOME": self.temporary.name})
        self.environment.start()
        self.addCleanup(self.environment.stop)
        self.window = Gtk.Window(default_width=600, default_height=600)
        self.window.present()
        self.addCleanup(self.window.destroy)

    @staticmethod
    def pump():
        while GLib.MainContext.default().pending():
            GLib.MainContext.default().iteration(False)

    def test_year_validation_and_clear(self):
        changes = []
        dialog = YearCorrectionDialog("Example", 2000, changes.append)
        dialog.present(self.window)
        self.pump()
        dialog.entry.set_text("1700")
        dialog._save()
        self.assertEqual(changes, [])
        self.assertIn("1800", dialog.error.get_label())
        dialog.entry.set_text("")
        dialog._save()
        self.assertEqual(changes, [None])
        self.pump()

    def test_separate_library_rankings_are_editable(self):
        dialog = LibraryFavoritesDialog([
            {"library_type": "anime", "title_key": "a", "title": "A"},
            {"library_type": "anime", "title_key": "b", "title": "B"},
            {"library_type": "movies", "title_key": "a", "title": "A"},
        ])
        dialog.present(self.window)
        self.pump()
        dialog._add()
        dialog._add()
        dialog._move(None, 1, -1)
        self.assertEqual([entry["title"] for entry in library_lists()["anime"]], ["B", "A"])
        dialog.selector.set_selected(2)
        dialog._add()
        self.assertEqual([entry["title"] for entry in library_lists()["movies"]], ["A"])
        self.assertEqual(len(library_lists()["anime"]), 2)
        dialog.close()
        self.pump()

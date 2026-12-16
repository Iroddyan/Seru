"""Display-backed test for correcting and amending a reviewed file."""
from pathlib import Path
import tempfile
import time
import unittest

from test_ui_m2 import HAS_DISPLAY

if HAS_DISPLAY:
    from gi.repository import Adw, GLib, Gtk
    from seru.database.repository import LibraryRepository
    from seru.library.scanner import LibraryScanner
    from seru.ui.review import ScanReviewPage


@unittest.skipUnless(HAS_DISPLAY, "File correction UI checks require a GTK display")
class FileCorrectionUiTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        base = Path(self.temp.name)
        self.root, self.database = base / "media", base / "index.db"
        path = self.root / "Series" / "unknown.mkv"
        path.parent.mkdir(parents=True)
        path.write_bytes(b"fixture")
        self.repo = LibraryRepository(self.database)
        self.addCleanup(self.repo.close)
        LibraryScanner(self.repo, self.root, "tv", "tv", probe_metadata=False).scan()
        self.changed = []
        self.page = ScanReviewPage(self.database, lambda: self.changed.append(True))
        self.window = Adw.Window(content=self.page)
        self.window.present()
        self.addCleanup(self.window.destroy)
        self.page.reload()

    def wait_for(self, predicate):
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            while GLib.MainContext.default().pending():
                GLib.MainContext.default().iteration(False)
            if predicate():
                return
            time.sleep(.005)
        self.fail("The correction did not finish")

    def test_correction_dialog_saves_and_reopens_for_editing(self):
        issue = self.repo.list_scan_issues()[0]
        st = (self.root / issue["relative_path"]).stat()
        issue["expected_identity"] = (st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns)
        self.page._correct(issue)
        dialog = self.page.correction_dialog
        dialog.title_entry.set_text("Show")
        dialog.season.set_text("1")
        dialog.episode.set_text("2")
        dialog.save_button.emit("clicked")
        self.wait_for(lambda: len(self.changed) == 1)
        self.assertEqual(self.repo.scan_issue_count(), 0)
        row = self.page.list_box.get_first_child()
        self.assertIsNotNone(row)
        # The saved decision remains available in the review page after resolving it.
        from seru.database.corrections import saved_file_corrections
        saved = saved_file_corrections(self.repo)
        self.assertEqual(saved[0]["candidate_title"], "Show")
        self.page._correct(saved[0])
        dialog = self.page.correction_dialog
        dialog.title_entry.set_text("Revised Show")
        dialog.save_button.emit("clicked")
        self.wait_for(lambda: len(self.changed) == 2)
        self.assertEqual(saved_file_corrections(self.repo)[0]["candidate_title"], "Revised Show")


if __name__ == "__main__":
    unittest.main()

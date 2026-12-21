"""Display-backed title actions using temporary index and user databases."""
from pathlib import Path
from contextlib import closing
import tempfile
import unittest
from unittest.mock import patch

from test_ui_m2 import HAS_DISPLAY

if HAS_DISPLAY:
    from gi.repository import GLib, Gtk
    from seru.database.repository import LibraryRepository
    from seru.ui.file_coverage import FileCoverageDialog
    from seru.ui.library_detail import AnimeDetailPage
    from seru.ui.year_correction import YearCorrectionDialog


@unittest.skipUnless(HAS_DISPLAY, "Title actions require a GTK display")
class CoverageYearActionsTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="seru-e-actions-")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.database = self.root / "index.db"
        with closing(LibraryRepository(self.database)) as repository:
            repository.begin_scan("default", self.root, "anime")
            for title, key, filename, season, episode in (
                ("Naruto", "naruto", "naruto01.mkv", 1, 1),
                ("Naruto", "naruto", "naruto02.mkv", 2, 2),
                ("Example", "example", "example01.mkv", 1, 1),
            ):
                repository.save_file(
                    "default", filename, title=title, title_key=key,
                    season_number=season, episode_number=episode,
                    episode_end_number=None, is_movie=False, needs_review=False,
                    review_reason=None, file_size=1, modified_ns=1,
                    device_id=None, inode=None, metadata=None,
                    probe_status="pending", probe_error=None, library_type="anime")
            repository.commit()
            self.ids = {row["title_key"]: row["title_id"] for row in
                        repository.connection.execute("SELECT title_id,title_key FROM titles")}

        self.window = Gtk.Window(default_width=800, default_height=600)
        self.page = AnimeDetailPage(self.database, self.root, lambda: None)
        self.window.set_child(self.page)
        self.window.present()
        self.addCleanup(self.window.destroy)
        self.titles_patch = patch.object(self.page, "_request_episode_titles")
        self.titles_patch.start()
        self.addCleanup(self.titles_patch.stop)
        self.pump()

    @staticmethod
    def pump():
        while GLib.MainContext.default().pending():
            GLib.MainContext.default().iteration(False)

    @staticmethod
    def labels(widget):
        found = []
        pending = [widget]
        while pending:
            current = pending.pop()
            if isinstance(current, Gtk.Label):
                found.append(current.get_label())
            child = current.get_first_child()
            while child is not None:
                pending.append(child)
                child = child.get_next_sibling()
        return found

    def test_selector_disappears_when_switching_to_a_single_season(self):
        self.page.show_anime(self.ids["naruto"])
        self.assertTrue(self.page.episodes_heading.get_visible())
        self.page.show_anime(self.ids["example"])
        self.assertFalse(self.page.episodes_heading.get_visible())
        self.assertFalse(self.page.episode_group_label.get_visible())

    def test_coverage_action_for_all_series_and_displays_uncertainty(self):
        self.page.show_anime(self.ids["example"])
        self.assertTrue(self.page.file_coverage_button.get_visible())
        self.assertIn("Unverified", self.page.coverage_summary.get_label())
        self.page.show_anime(self.ids["naruto"])
        self.assertTrue(self.page.file_coverage_button.get_visible())
        dialogs = []

        def create(*args):
            dialog = FileCoverageDialog(*args)
            dialogs.append(dialog)
            return dialog

        with patch("seru.ui.library_detail.FileCoverageDialog", side_effect=create):
            self.page.file_coverage_button.emit("clicked")
        self.pump()
        self.assertEqual(len(dialogs), 1)
        labels = self.labels(dialogs[0])
        self.assertTrue(any("1 of" in label and "canon episodes indexed" in label for label in labels))
        self.assertTrue(any("not viewing progress" in label for label in labels))
        self.assertTrue(any("1 file(s)" in label and "season-relative" in label for label in labels))
        self.assertIn("Indexed canon episodes", labels)
        self.assertIn("Not identified in indexed files", labels)
        self.assertIn("1", labels)
        self.assertTrue(any(label.startswith("2–25") for label in labels))
        dialogs[0].close()
        self.pump()

    def test_coverage_custom_validation_save_and_reset(self):
        from seru.ui.library_filter import LibraryFilterControl

        self.page.show_anime(self.ids["example"])
        dialogs = []

        def create(*args):
            dialogs.append(FileCoverageDialog(*args))
            return dialogs[-1]

        with patch("seru.ui.library_detail.FileCoverageDialog", side_effect=create):
            self.page.coverage_summary.emit("clicked")
            dialog = dialogs[-1]
            dialog.mode.set_selected(3)
            dialog.entry.set_text("5-1")
            dialog.save.emit("clicked")
            self.assertTrue(dialog.error.get_visible())
            dialog.entry.set_text("1,3")
            dialog.save.emit("clicked")
            self.pump()
            self.assertIn("1 missing", self.page.coverage_summary.get_label())
            self.page.file_coverage_button.emit("clicked")
            dialogs[-1].mode.set_selected(0)
            dialogs[-1].save.emit("clicked")
            self.pump()
            self.assertIn("Unverified", self.page.coverage_summary.get_label())
        control = LibraryFilterControl(lambda: None)
        control.coverage.set_selected(1)
        self.assertEqual(control.filters()["coverage"], "Incomplete")
        self.assertEqual(control.active_facets(), 1)
        control.clear_all()
        self.assertEqual(control.active_facets(), 0)

    def test_year_action_saves_and_stale_dialog_cannot_change_another_title(self):
        self.page.show_anime(self.ids["naruto"])
        dialogs = []

        def create(*args):
            dialog = YearCorrectionDialog(*args)
            dialogs.append(dialog)
            return dialog

        with patch("seru.ui.library_detail.YearCorrectionDialog", side_effect=create):
            self.page.correct_year_button.emit("clicked")
            self.pump()
            dialogs[-1].entry.set_text("2002")
            dialogs[-1]._save()
            self.pump()
            with closing(LibraryRepository(self.database)) as repository:
                self.assertEqual(repository.year_correction("anime", "naruto"), 2002)
            self.page.correct_year_button.emit("clicked")
            self.pump()
            self.page.show_anime(self.ids["example"])
            dialogs[-1].entry.set_text("2003")
            dialogs[-1]._save()
            self.assertIn("displayed title has changed", dialogs[-1].error.get_label())
            with closing(LibraryRepository(self.database)) as repository:
                self.assertEqual(repository.year_correction("anime", "naruto"), 2002)
                self.assertIsNone(repository.year_correction("anime", "example"))
            dialogs[-1].close()
            self.pump()

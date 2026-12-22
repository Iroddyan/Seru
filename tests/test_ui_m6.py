"""M6 review/apply interaction uses a disposable library under GTK."""
from pathlib import Path
import tempfile
import time
import unittest

from test_ui_m2 import HAS_DISPLAY

if HAS_DISPLAY:
    from gi.repository import GLib, Gtk
    from seru.config.settings import Settings
    from seru.database.repository import LibraryRepository
    from seru.library.scanner import LibraryScanner
    from seru.metadata.credits import CreditBatch
    from seru.ui.window import SeruWindow


@unittest.skipUnless(HAS_DISPLAY, "M6 interface checks require a GTK display")
class M6MigrationInterfaceTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="seru-m6-ui-")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.settings = Settings(self.root / "settings.json")
        self.settings.data.update(display_name="Tester", watch_changes=False,
                                  scan_on_startup=False, probe_metadata=False)
        self.tv = self.root / "TV Shows" / "Library"
        self.cartoons = self.root / "Cartoons"
        self.unwatched_base = self.root / "Organized Titles"
        self.unwatched_cartoons = self.unwatched_base / "Cartoons"
        for path in (self.tv, self.cartoons, self.unwatched_cartoons):
            path.mkdir(parents=True)
        self.settings.data["libraries"] = {
            "tv": [str(self.tv)], "cartoons": [str(self.cartoons)]
        }
        self.settings.data["unwatched_folder"] = str(self.unwatched_base)
        self.database = self.root / "data" / "index.db"

        source = self.tv / "Bluey" / "Season 01" / "Bluey - S01E01.mkv"
        source.parent.mkdir(parents=True)
        source.write_bytes(b"disposable M6 UI media")
        repository = LibraryRepository(self.database)
        try:
            result = LibraryScanner(repository, self.tv, "tv", "tv", probe_metadata=False).scan()
            self.assertEqual(result.errors, 0)
            # Opening the mixed title should use cached details and credits offline.
            repository.cache_metadata("tmdb", "bluey",
                                      '{"seru_details_cached":true,"genres":[{"name":"Animation"}]}')
            repository.set_metadata_match("tv", "bluey", "tmdb", "bluey")
            job = repository.credit_job("tv", "bluey", "series")
            repository.save_credits(job, repository.claim_credits(job), CreditBatch(()))
        finally:
            repository.close()

        self.window = SeruWindow(settings=self.settings, database_path=self.database)
        self.window.present()
        self.window._open_settings(section="maintenance")

    def tearDown(self):
        if self.window.settings_page:
            self.wait(lambda: not self.window.settings_page._history_loading)
        self.window.destroy()
        self.pump()

    @staticmethod
    def pump():
        while GLib.MainContext.default().pending():
            GLib.MainContext.default().iteration(False)

    def wait(self, condition, seconds=6):
        deadline = time.monotonic() + seconds
        while not condition() and time.monotonic() < deadline:
            self.pump()
            time.sleep(0.005)
        self.pump()
        self.assertTrue(condition(), "M6 UI work did not finish")

    @staticmethod
    def descendants(widget):
        result, stack = [], [widget]
        while stack:
            current = stack.pop()
            result.append(current)
            child = current.get_first_child()
            while child is not None:
                stack.append(child)
                child = child.get_next_sibling()
        return result

    def test_review_shows_paths_then_moves_selected_title(self):
        maintenance = self.window.settings_page.maintenance
        self.assertTrue(any(widget is self.window.migrate_cartoons_button
                            for widget in self.descendants(maintenance)))
        self.window._review_cartoon_migration()
        self.wait(lambda: hasattr(self.window, "_cartoon_migration_dialog"))
        dialog = self.window._cartoon_migration_dialog
        contents = self.descendants(dialog)
        text = "\n".join(widget.get_label() for widget in contents if isinstance(widget, Gtk.Label))
        self.assertIn(str(self.tv / "Bluey" / "Season 01" / "Bluey - S01E01.mkv"), text)
        self.assertIn(str(self.cartoons / "Bluey" / "Season 01" / "Bluey - S01E01.mkv"), text)
        move = next(widget for widget in contents if isinstance(widget, Gtk.Button)
                    and widget.get_label() == "Move Selected Titles")
        move.emit("clicked")
        self.wait(lambda: not self.window._cartoon_migration_running)
        self.assertFalse((self.tv / "Bluey" / "Season 01" / "Bluey - S01E01.mkv").exists())
        self.assertTrue((self.cartoons / "Bluey" / "Season 01" / "Bluey - S01E01.mkv").is_file())
        self.assertTrue(str(self.settings.data.get("last_organization_manifest", "")).startswith(
            str(self.root / "data" / "operations" / "migration-")))

    def test_mark_as_watched_previews_mixed_title_and_moves_only_unwatched_files(self):
        unwatched_tv = self.unwatched_base / "TV Shows"
        source = unwatched_tv / "Bluey" / "Season 01" / "Bluey - S01E02.mkv"
        source.parent.mkdir(parents=True)
        source.write_bytes(b"disposable unwatched episode")
        repository = LibraryRepository(self.database)
        try:
            result = LibraryScanner(repository, unwatched_tv, "unwatched:tv:tv shows",
                                    "tv", probe_metadata=False).scan()
            self.assertEqual(result.errors, 0)
            title_id = repository.connection.execute(
                "SELECT title_id FROM titles WHERE library_type='tv' AND title_key='bluey'"
            ).fetchone()[0]
        finally:
            repository.close()

        self.window.show_title(int(title_id), "downloads")
        self.assertTrue(self.window.detail_page.mark_watched_button.get_visible())
        self.window.detail_page.mark_watched_button.emit("clicked")
        self.wait(lambda: hasattr(self.window, "_mark_watched_dialog"))
        dialog = self.window._mark_watched_dialog
        contents = self.descendants(dialog)
        expected = self.tv / "Bluey" / "Season 01" / source.name
        text = "\n".join(widget.get_label() for widget in contents if isinstance(widget, Gtk.Label))
        self.assertIn(str(source), text)
        self.assertIn(str(expected), text)
        move = next(widget for widget in contents if isinstance(widget, Gtk.Button)
                    and widget.get_label() == "Mark as Watched")
        move.emit("clicked")
        self.wait(lambda: not self.window._cartoon_migration_running)
        self.assertTrue((self.tv / "Bluey" / "Season 01" / "Bluey - S01E01.mkv").is_file())
        self.assertFalse(source.exists())
        self.assertTrue(expected.is_file())


if __name__ == "__main__":
    unittest.main()

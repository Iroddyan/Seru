"""Home preferences persist independently of asynchronous section visibility."""
import threading
import time
import unittest
from unittest.mock import patch

from test_ui_m2 import HAS_DISPLAY
import test_progress as fixtures

if HAS_DISPLAY:
    from gi.repository import GLib, Gtk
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
        page._save_home_sections(list(HOME_SECTION_ORDER), set())
        self.assertEqual(self.ordered(page), list(HOME_SECTION_ORDER))
        self.assertTrue(page._section_containers["recent"].get_visible())
        self.assertTrue(page._section_containers["pick"].get_visible())
        self.assertFalse(page._slots["continue"].get_visible())
        self.assertFalse(page._slots["up_next"].get_visible())
        self.assertFalse(page._section_containers["continue"].get_visible())
        self.assertFalse(page._section_containers["up_next"].get_visible())

    def test_hidden_sections_stay_hidden_when_workers_and_playback_complete(self):
        title, media, _ = self.f.index("In Progress", name="progress.mkv")
        self.f.repo.set_title_progress(title, media, position_ms=30000, duration_ms=120000)
        self.settings.set_home_sections(list(HOME_SECTION_ORDER), {"continue", "taste"})
        gate = threading.Event()

        def slow(_repo):
            gate.wait(5)
            return []

        card = self.f.repo.home_title_card(title)
        with patch.object(LibraryRepository, "home_ranked_recommendations", new=slow), \
                patch.object(LibraryRepository, "up_next_titles", return_value=[card]):
            page = self.page()
            try:
                self.wait(lambda: page._slots["continue"].get_visible())
                self.assertFalse(page._section_containers["continue"].get_visible())
                self.assertIn("taste", page._pending)
                page.refresh_continue()
                page.set_playback_snapshot(PlaybackSnapshot("playing", title_ref=("tv", "in progress")))
                gate.set()
                self.wait(lambda: not page._pending)
                self.assertFalse(page._section_containers["continue"].get_visible())
                self.assertFalse(page._section_containers["taste"].get_visible())
                self.assertEqual(page._up_next_cards, [card])
                self.assertFalse(page._slots["up_next"].get_visible())
            finally:
                gate.set()

    def test_hidden_failure_never_displays_an_error_section(self):
        self.settings.set_home_sections(list(HOME_SECTION_ORDER), {"taste"})
        with patch.object(LibraryRepository, "home_ranked_recommendations", side_effect=OSError("broken")):
            page = self.page()
            self.wait(lambda: not page._pending)
            self.assertTrue(page._slots["taste"].get_visible())
            self.assertFalse(page._section_containers["taste"].get_visible())
            self.assertIn("taste", page._errors)
            page._save_home_sections(list(HOME_SECTION_ORDER), set())
            self.assertTrue(page._section_containers["taste"].get_visible())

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

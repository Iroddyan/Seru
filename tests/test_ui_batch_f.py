"""Batch F Settings navigation checks with temporary settings."""
from pathlib import Path
import tempfile
import time
import unittest

try:
    import gi
    gi.require_version("Gtk", "4.0")
    gi.require_version("Adw", "1")
    from gi.repository import Adw, Gdk, GLib, Gtk
    Gtk.init_check()
    HAS_DISPLAY = Gdk.Display.get_default() is not None
    if HAS_DISPLAY:
        Adw.init()
except (ImportError, ValueError):
    HAS_DISPLAY = False


@unittest.skipUnless(HAS_DISPLAY, "Settings navigation checks require a GTK display")
class BatchFNavigationTests(unittest.TestCase):
    def setUp(self):
        from seru.config.settings import Settings
        from seru.ui.settings import SettingsPage
        self.temp = tempfile.TemporaryDirectory(prefix="seru-f-test-")
        self.settings = Settings(Path(self.temp.name) / "settings.json")
        self.window = Gtk.Window(default_width=360, default_height=640)
        self.page = SettingsPage(self.window, self.settings, lambda _group: None)
        self.window.set_child(self.page)
        self.window.present()
        self.wait_for(lambda: self.page.get_mapped() and self.page.get_width() > 0)

    def tearDown(self):
        self.window.destroy()
        self.pump()
        self.temp.cleanup()

    @staticmethod
    def pump():
        while GLib.MainContext.default().pending():
            GLib.MainContext.default().iteration(False)

    def wait_for(self, condition):
        deadline = time.monotonic() + 4
        while not condition() and time.monotonic() < deadline:
            self.pump()
            time.sleep(.005)
        self.pump()
        self.assertTrue(condition(), "Settings window did not settle")

    def test_all_sections_remain_reachable_with_large_text_in_a_narrow_window(self):
        settings = Gtk.Settings.get_default()
        original_dpi = settings.get_property("gtk-xft-dpi")
        try:
            settings.set_property("gtk-xft-dpi", round(96 * 1024 * 1.5))
            self.wait_for(lambda: self.page.switcher.get_title_visible())
            self.wait_for(lambda: self.page.switcher_bar.get_height() > 0)
            self.assertLess(self.window.get_width(), 600)
            self.assertTrue(self.page.switcher_bar.get_reveal())
            pending = [self.page.switcher_bar]
            buttons = []
            while pending:
                widget = pending.pop()
                if isinstance(widget, Gtk.Button) and widget.get_mapped():
                    buttons.append(widget)
                child = widget.get_first_child()
                while child is not None:
                    pending.append(child)
                    child = child.get_next_sibling()
            sections = (self.page.basic, self.page.maintenance, self.page.advanced,
                        self.page.about, self.page.app_info)
            self.assertEqual(len(buttons), len(sections))
            for button, section in zip(reversed(buttons), sections):
                self.assertGreater(button.get_width(), 0)
                self.assertTrue(button.grab_focus())
                self.assertTrue(button.activate())
                self.wait_for(lambda: self.page.get_visible_page() is section)
                self.assertIs(self.page.get_visible_page(), section)
                self.assertIsNotNone(self.page.sections.get_page(section).get_icon_name())
        finally:
            settings.set_property("gtk-xft-dpi", original_dpi)

    def test_opening_and_navigating_does_not_save_or_change_settings(self):
        before = dict(self.settings.data)
        for section in (self.page.about, self.page.app_info, self.page.maintenance,
                        self.page.advanced, self.page.basic):
            self.page.set_visible_page(section)
            self.pump()
        self.assertEqual(self.settings.data, before)
        self.assertFalse(self.settings.path.exists())

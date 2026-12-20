"""GTK checks for responsive App Info loading and plain-text package facts."""
import threading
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


@unittest.skipUnless(HAS_DISPLAY, "App Info UI checks require a GTK display")
class AppInfoUITests(unittest.TestCase):
    def test_package_metadata_is_rendered_as_plain_text(self):
        from seru.ui.app_info import _fact_row
        row = _fact_row("License & terms", "A & B <C>")
        self.assertFalse(row.get_use_markup())
        self.assertEqual(row.get_title(), "License & terms")
        self.assertEqual(row.get_subtitle(), "A & B <C>")

    def test_background_load_updates_main_thread_and_plain_text_rows(self):
        from seru.app_info import AppInfo, InfoField
        from seru.ui.app_info import AppInfoPage
        main_thread = threading.get_ident()
        loader_thread = []
        release = threading.Event()

        def loader():
            loader_thread.append(threading.get_ident())
            release.wait(3)
            return AppInfo("8.1", "Not available", (InfoField("Summary", "<b>plain</b>"),), "done")

        page = AppInfoPage(loader)
        self.assertFalse(page.copy_button.get_sensitive())
        self.assertIsNone(page.info)
        release.set()
        deadline = time.monotonic() + 3
        while page.info is None and time.monotonic() < deadline:
            while GLib.MainContext.default().pending():
                GLib.MainContext.default().iteration(False)
            time.sleep(.005)
        self.assertIsNotNone(page.info)
        self.assertTrue(page.copy_button.get_sensitive())
        self.assertNotEqual(main_thread, loader_thread[0])
        self.assertEqual(page.status_row.get_subtitle(), "done")
        self.assertFalse(page.status_row.get_use_markup())

    def test_copy_omits_host_until_requested(self):
        from seru.app_info import AppInfo, InfoField
        from seru.ui.app_info import AppInfoPage
        copied = []
        page = AppInfoPage(lambda: AppInfo("8.1", "Not available", (
            InfoField("Build Host", "private-host", True), InfoField("Name", "seru")), "done"),
            clipboard_writer=copied.append)
        deadline = time.monotonic() + 3
        while page.info is None and time.monotonic() < deadline:
            while GLib.MainContext.default().pending():
                GLib.MainContext.default().iteration(False)
            time.sleep(.005)
        self.assertIsNotNone(page.info)

        page.copy_button.emit("clicked")
        self.assertNotIn("private-host", copied[-1])
        page.include_private.set_active(True)
        page.copy_button.emit("clicked")
        self.assertIn("private-host", copied[-1])


if __name__ == "__main__":
    unittest.main()

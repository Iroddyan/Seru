"""About page checks. GTK checks require a display."""
from pathlib import Path
import tempfile
import unittest

try:
    import gi
    gi.require_version("Gtk", "4.0")
    gi.require_version("Adw", "1")
    from gi.repository import Adw, Gdk, Gtk
    Gtk.init_check()
    HAS_DISPLAY = Gdk.Display.get_default() is not None
    if HAS_DISPLAY:
        Adw.init()
except (ImportError, ValueError):
    HAS_DISPLAY = False


@unittest.skipUnless(HAS_DISPLAY, "About page checks require a GTK display")
class AboutPageTests(unittest.TestCase):
    def setUp(self) -> None:
        from seru.ui.about import AboutPage
        self.parent = Gtk.Window()
        self.page = AboutPage()
        self.parent.set_child(self.page)

    def tearDown(self) -> None:
        if self.page._license_window is not None:
            self.page._license_window.destroy()
        self.parent.destroy()

    def test_creator_and_all_assistance_credits(self) -> None:
        self.assertEqual(self.page.creator_row.get_title(), "Iroddyan Waykins")
        self.assertEqual(self.page.email_link.get_uri(), "mailto:iroddyan@gmail.com")
        self.assertEqual(self.page.github_link.get_uri(), "https://github.com/Iroddyan")
        self.assertEqual([(row.get_title(), row.get_subtitle()) for row in self.page.credit_rows], [
            ("Primary Coding Assistant", "OpenAI Codex (GPT-6.1 Terra • Ultra & GPT-6 Luna • Extra High)"),
            ("Secondary Coding Assistant", "Claude 5.5 • High"),
            ("UI & Design Assistance", "Claude 5.5 • High"),
            ("Secondary Assistant", "Gemini • Hydrogen & Helium"),
        ])

    def test_license_viewer_displays_the_local_license(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "LICENSE"
            path.write_text("Local license text", encoding="utf-8")
            self.page._show_license(self.page.license_buttons[0], "Example", (path,))
            viewer = self.page._license_window.get_child().get_child()
            buffer = viewer.get_buffer()
            self.assertEqual(buffer.get_text(buffer.get_start_iter(), buffer.get_end_iter(), True),
                             "Local license text")

    def test_missing_license_is_reported(self) -> None:
        from seru.ui.about import _license_text
        with tempfile.TemporaryDirectory() as directory:
            self.assertEqual(_license_text((Path(directory) / "missing",)),
                             "License text is not available in this installation.")


if __name__ == "__main__":
    unittest.main()

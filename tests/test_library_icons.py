"""Check the bundled sidebar symbols without creating a window."""
import unittest
from xml.etree import ElementTree

from seru.config.settings import LIBRARY_TYPES
from seru.ui.navigation import LIBRARY_ICONS
from gi.repository import Gio, Gtk


class LibraryIconTests(unittest.TestCase):
    def test_every_library_has_a_distinct_symbol(self):
        self.assertEqual(set(LIBRARY_ICONS), set(LIBRARY_TYPES))
        shapes = set()
        for kind, path in LIBRARY_ICONS.items():
            with self.subTest(kind=kind):
                self.assertTrue(path.name.endswith("-symbolic.svg"))
                svg = ElementTree.parse(path).getroot()
                self.assertEqual(svg.get("viewBox"), "0 0 16 16")
                paths = tuple(node.get("d") for node in svg.iter("{http://www.w3.org/2000/svg}path"))
                self.assertTrue(paths and all(paths))
                shapes.add(paths)
                file = Gio.File.new_for_path(str(path))
                icon = Gtk.IconPaintable.new_for_file(file, 16, 1)
                self.assertTrue(icon.get_file().equal(file))
        self.assertEqual(len(shapes), len(LIBRARY_TYPES))

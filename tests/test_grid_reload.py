"""Protect the work done on the main thread during a library switch."""
import gc
import time
import unittest
from unittest.mock import Mock

from seru.library import summary
from seru.presentation import story_units
from test_ui_m2 import HAS_DISPLAY

if HAS_DISPLAY:
    from gi.repository import Gtk, GLib
    from seru.ui.library_filter import LibraryFilterControl


class FolderGroupingTests(unittest.TestCase):
    def test_layout_parses_each_parent_once_and_separates_repeated_story_names(self):
        rows = [{"season_number": season, "relative_path": f"Show/Cour {season}/01 - Part A/E{i}.mkv"}
                for season in (1, 2) for i in range(100)]
        story_units._story_for_parent.cache_clear()
        layout = story_units.build_episode_layout(rows)
        self.assertEqual(layout.choices, [("story:part a:1", "Cour 1 · Part A"),
                                          ("story:part a:2", "Cour 2 · Part A")])
        self.assertEqual(layout.groups, ["story:part a:1"] * 100 + ["story:part a:2"] * 100)
        self.assertEqual(story_units._story_for_parent.cache_info().misses, 2)
        rows[0]["relative_path"] = "Show/Season 1/Final Arc/E1.mkv"
        self.assertEqual(story_units.build_episode_layout(rows).groups[0], "story:final arc")

    def test_download_classification_includes_season_and_keeps_filename_out_of_key(self):
        summary._classify_folder.cache_clear()
        for episode in range(100):
            row = {"season_number": 1, "relative_path": f"Show/Cour 1/{episode}.mkv"}
            self.assertEqual(summary._classify(row)[0], ("cour", 1))
        self.assertEqual(summary._classify_folder.cache_info().misses, 1)
        self.assertEqual(summary._classify(dict(row, season_number=2))[0], ("season", 2))
        self.assertEqual(summary._classify(dict(row, relative_path="Show/Cour 2/E1.mkv"))[0], ("season", 1))
        self.assertEqual(summary._classify(dict(row, relative_path="Movie.mkv", season_number=None))[0],
                         ("flat", 0))


@unittest.skipUnless(HAS_DISPLAY, "Filter controls require GTK")
class GridFilterTests(unittest.TestCase):
    def setUp(self):
        self.changed = Mock()
        self.control = LibraryFilterControl(self.changed)
        self.window = Gtk.Window(default_width=600, default_height=700)
        self.control.button.set_halign(Gtk.Align.CENTER)
        self.control.button.set_valign(Gtk.Align.START)
        self.window.set_child(self.control.button)
        self.addCleanup(self.window.destroy)
        self.window.present()
        self.wait_for(lambda: self.control.button.get_width() > 0)

    def wait_for(self, ready):
        context = GLib.MainContext.default()
        until = time.monotonic() + 5
        while time.monotonic() < until:
            while context.pending():
                context.iteration(False)
            if ready():
                return
            time.sleep(.005)
        self.fail("Filter popover did not reach expected state")

    def test_hidden_options_use_latest_rows_and_release_replaced_controls(self):
        c = self.control
        boxes = (c.genre_options, c.studio_options, c.resolution_options)
        c.set_available([{"_filter_genres": ["Old"]}])
        c.reset_for_library()
        c.set_available([{"_filter_genres": ["Science Fiction"], "_filter_studios": ["Studio"],
                          "_filter_resolutions": ["1080p"]}])
        self.assertTrue(all(box.get_first_child() is None for box in boxes))
        c.button.popup()
        self.wait_for(c.popover.get_visible)
        self.assertEqual([box.get_first_child().get_label() for box in boxes],
                         ["Sci-Fi", "Studio", "1080p"])
        self.changed.assert_not_called()
        c.genre_options.get_first_child().set_active(True)
        self.changed.assert_called_once_with()
        self.assertEqual(c.filters()["genres"], {"sci-fi"})
        discarded = [box.get_first_child().weak_ref() for box in boxes]
        c.popover.popdown()
        self.wait_for(lambda: not c.popover.get_visible())
        self.window.set_focus(None)
        c.reset_for_library()
        c.set_available([{"_filter_genres": ["Comedy"], "_filter_studios": ["New"]}])
        c.studio_search.emit("search-changed")
        gc.collect()
        self.wait_for(lambda: all(ref() is None for ref in discarded))
        self.assertFalse(c.active_facets())
        self.assertIsNone(c.studio_options.get_first_child())
        c.button.popup()
        self.wait_for(c.popover.get_visible)
        self.assertEqual(c.genre_options.get_first_child().get_label(), "Comedy")
        self.assertEqual(c.studio_options.get_first_child().get_label(), "New")
        self.changed.assert_called_once_with()
        c.popover.popdown()

    def test_open_filter_refreshes_and_search_keeps_selected_studio(self):
        c = self.control
        c.set_available([{"_filter_studios": ["A", "B"]}])
        c.button.popup()
        self.wait_for(c.popover.get_visible)
        c.studio_options.get_first_child().set_active(True)
        c.studio_search.set_text("B")
        c.studio_search.emit("search-changed")
        self.assertTrue(c.studio_options.get_first_child().get_active())
        self.assertEqual(c.studio_options.get_last_child().get_label(), "B")
        c.set_available([{"_filter_genres": ["Drama"], "_filter_studios": ["A", "B"]}])
        self.assertEqual(c.genre_options.get_first_child().get_label(), "Drama")
        c.clear_all()
        self.assertFalse(c.active_facets())
        self.assertFalse(c.studio_options.get_first_child().get_active())
        self.assertEqual(self.changed.call_count, 2)
        c.popover.popdown()

"""Library chips preserve ranks and recompute Favorites panels."""
from pathlib import Path
from tempfile import TemporaryDirectory
import threading
import time
import unittest
from unittest.mock import patch

from test_ui_m2 import HAS_DISPLAY

if HAS_DISPLAY:
    from gi.repository import GLib, Gtk
    from seru.ui.personal_favorites import PersonalFavoritesPage


def descendants(widget):
    yield widget
    child = widget.get_first_child()
    while child is not None:
        yield from descendants(child)
        child = child.get_next_sibling()


@unittest.skipUnless(HAS_DISPLAY, "Favorites filter checks require a GTK display")
class FavoritesFilterInterfaceTests(unittest.TestCase):
    def setUp(self):
        self.entries = [{"rank": 1, "title": "Shared", "aliases": ["Overlap"]},
                        {"rank": 2, "title": "Overlap"},
                        {"rank": 3, "title": "Film"},
                        {"rank": 4, "title": "Missing"}]
        for name, value in (("_read_entries", self.entries), ("movements", {}), ("dropped_off", [])):
            manager = patch(f"seru.ui.personal_favorites.{name}", return_value=value)
            manager.start()
            self.addCleanup(manager.stop)
        self.page = PersonalFavoritesPage(None, lambda *_: None)
        self.window = Gtk.Window(default_width=360, default_height=500)
        self.window.set_child(self.page)
        self.window.present()
        self.addCleanup(self.close)

        def card(identity, library, title, rank=None, episodes=0, size=100):
            result = dict(anime_id=identity, title_id=identity, title=title, title_key=title.lower(),
                          library_type=library, kind="series" if episodes else "movie",
                          year=2020, episode_count=episodes, movie_count=int(not episodes),
                          total_size=size, collection="watched")
            if rank is not None:
                result["personal_rank"] = rank
            return result

        anime = card(1, "anime", "Overlap", 1, episodes=12, size=100)
        overlap = dict(anime, personal_rank=2)
        film = card(2, "movies", "Film", 3, size=300)
        anime_star = card(3, "anime", "Star anime", episodes=2, size=100)
        movie_star = card(4, "movies", "Star movie", size=100)
        matches = ({"title": "Overlap", "library_type": "anime", "title_id": 1},
                   {"title": "Film", "library_type": "movies", "title_id": 2})
        anime["personal_rank_matches"] = matches
        extras = {1: {"rating": None, "genres": ["Drama"], "studios": [],
                       "resolution": "1080p", "waiting": None},
                  2: {"rating": None, "genres": ["Comedy"], "studios": [],
                       "resolution": "720p", "waiting": None}}
        self.data = {"cards": [anime, overlap, film], "extras": extras,
                     "library": {"titles": 4, "episodes": 14, "size": 600},
                     "starred": [anime_star, movie_star],
                     "available": [anime, film, anime_star, movie_star]}
        self.page._load = lambda _snapshot: self.data
        self.page.reload()
        self.wait_for(lambda: self.page.content.get_visible_child_name() == "results")

    def close(self):
        self.page.stop()
        self.window.destroy()
        while GLib.MainContext.default().pending():
            GLib.MainContext.default().iteration(False)

    def wait_for(self, predicate):
        deadline = time.monotonic() + 5
        while not predicate() and time.monotonic() < deadline:
            while GLib.MainContext.default().pending():
                GLib.MainContext.default().iteration(False)
            time.sleep(.005)
        self.assertTrue(predicate())

    @staticmethod
    def labels(widget):
        return [node.get_text() for node in descendants(widget) if isinstance(node, Gtk.Label)]

    def test_filters_keep_ranks_and_update_panels_without_double_counting(self):
        self.page.edit_button.set_active(True)
        self.page.filter_buttons["anime"].set_active(True)
        self.assertFalse(self.page.edit_button.get_active())
        self.assertFalse(self.page.edit_button.get_sensitive())
        self.assertFalse(self.page.add_menu.get_visible())
        self.assertEqual([node.get_text() for node in descendants(self.page.tiles)
                          if isinstance(node, Gtk.Label) and node.has_css_class("favorites-rank")],
                         ["1", "2"])
        self.assertIn("Multiple matches", self.labels(self.page.tiles))
        self.assertIn("1 series · 0 movies", self.labels(self.page.taste_body))
        self.assertIn("Drama", self.labels(self.page.taste_body))
        self.assertNotIn("Comedy", self.labels(self.page.taste_body))
        self.assertTrue(any("1 of 2 · 50%" in label for label in self.labels(self.page.share_body)))
        self.assertEqual(self.page.starred_heading.get_label(), "Honorable Mentions · 1")
        self.assertTrue(self.page.summary_label.get_label().startswith("2 ranked"))

        self.page.filter_buttons["movies"].set_active(True)
        self.assertEqual([node.get_text() for node in descendants(self.page.tiles)
                          if isinstance(node, Gtk.Label) and node.has_css_class("favorites-rank")], ["3"])
        self.assertIn("Comedy", self.labels(self.page.taste_body))
        self.assertTrue(any("1 of 2 · 50%" in label for label in self.labels(self.page.share_body)))

        self.page.filter_buttons["tv"].set_active(True)
        self.assertTrue(self.page.filter_empty.get_visible())
        self.assertEqual(self.page.content.get_visible_child_name(), "results")
        self.page.filter_buttons[None].set_active(True)
        self.assertTrue(self.page.edit_button.get_sensitive())
        self.assertIn("Missing", self.labels(self.page.tiles))
        self.assertTrue(self.page.summary_label.get_label().startswith("4 ranked"))


@unittest.skipUnless(HAS_DISPLAY, "Favorites snapshot checks require a GTK display")
class FavoritesSnapshotInterfaceTests(unittest.TestCase):
    def setUp(self):
        from seru.database.repository import LibraryRepository
        self.temp = TemporaryDirectory(prefix="seru-snapshot-ui-")
        self.addCleanup(self.temp.cleanup)
        root = Path(self.temp.name)
        repo = LibraryRepository(root / "index.db")
        for title in ("Alpha", "Beta"):
            repo.begin_scan("movies", root / "media", "movies")
            repo.save_file("movies", f"{title}.mkv", title=title, title_key=title.lower(),
                           season_number=None, episode_number=None, episode_end_number=None,
                           is_movie=True, needs_review=False, review_reason=None, file_size=100,
                           modified_ns=1, device_id=None, inode=None, metadata=None,
                           probe_status="pending", probe_error=None, library_type="movies")
        repo.commit()
        repo.set_favorite_key("movies", "beta", True)
        repo.close()
        self.read_entries = patch("seru.ui.personal_favorites._read_entries",
                                  return_value=[{"rank": 1, "title": "Alpha"}])
        self.entries = self.read_entries.start()
        self.addCleanup(self.read_entries.stop)
        for name, value in (("movements", {}), ("dropped_off", [])):
            manager = patch(f"seru.ui.personal_favorites.{name}", return_value=value)
            manager.start()
            self.addCleanup(manager.stop)
        # A concurrent consumer using the global matcher sees a conflicting ranking.
        self.live = patch("seru.database.repository.rank_for", return_value=99)
        self.live.start()
        self.addCleanup(self.live.stop)
        self.page = PersonalFavoritesPage(root / "index.db", lambda *_: None)
        self.window = Gtk.Window(default_width=420, default_height=500)
        self.window.set_child(self.page)
        self.window.present()
        self.addCleanup(self.close)

    def close(self):
        self.page.stop()
        self.window.destroy()
        while GLib.MainContext.default().pending():
            GLib.MainContext.default().iteration(False)

    def wait_for(self, predicate):
        deadline = time.monotonic() + 5
        while not predicate() and time.monotonic() < deadline:
            while GLib.MainContext.default().pending():
                GLib.MainContext.default().iteration(False)
            time.sleep(.005)
        self.assertTrue(predicate())

    def test_running_load_and_picker_use_their_own_captured_entries(self):
        gate, started = threading.Event(), threading.Event()
        self.addCleanup(gate.set)
        load = self.page._load
        def slow(snapshot):
            started.set()
            gate.wait(4)
            return load(snapshot)
        self.page._load = slow
        self.page.reload()
        self.assertTrue(started.wait(2))
        self.entries.return_value = [{"rank": 1, "title": "Beta"}]
        gate.set()
        self.wait_for(lambda: not self.page._loading)
        self.assertEqual([card["title"] for card in self.page._loaded_data["cards"]], ["Alpha"])
        self.assertEqual([card["title"] for card in self.page._loaded_data["starred"]], ["Beta"])

        # Opening the picker captures Beta; later global changes cannot change its scan.
        gate, started = threading.Event(), threading.Event()
        self.addCleanup(gate.set)
        scan = self.page._unranked_titles
        def slow_scan(snapshot):
            started.set()
            gate.wait(4)
            return scan(snapshot)
        self.page._unranked_titles = slow_scan
        self.page._fill_add_list(self.page.add_popover)
        self.assertTrue(started.wait(2))
        self.entries.return_value = [{"rank": 1, "title": "Alpha"}]
        gate.set()
        self.wait_for(lambda: self.page.add_list.get_first_child() is not None)
        self.assertEqual(self.page.add_list.get_first_child().favorite_title, "Alpha")
        self.page._load = load
        self.entries.return_value = [{"rank": 1, "title": "Beta"}]
        self.page.reload()
        self.wait_for(lambda: not self.page._loading)
        self.assertEqual([card["title"] for card in self.page._loaded_data["cards"]], ["Beta"])
        self.assertEqual(self.page._loaded_data["starred"], [])


if __name__ == "__main__":
    unittest.main()

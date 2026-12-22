"""Display-backed checks of populated title cards; all fixtures stay temporary."""
import gc
import time
from types import SimpleNamespace
import unittest

from test_ui_m2 import HAS_DISPLAY

if HAS_DISPLAY:
    from gi.repository import Gdk, GLib, Gtk
    from seru.ui.library_cards import poster_card, personal_favorite_card
    from seru.ui.watched_library import WatchedLibraryPage
    from seru.ui.downloads_library import wide_card
    from seru.ui.personal_favorites import _ranked_tile, _missing_tile, _PlacementDialog, PersonalFavoritesPage
    from seru.ui.home import HomePage
    from seru.favorites import Placement
    from seru.presentation.waiting import waiting_for_files


def children(widget):
    yield widget
    child = widget.get_first_child()
    while child is not None:
        yield from children(child)
        child = child.get_next_sibling()


@unittest.skipUnless(HAS_DISPLAY, "M3 UI checks require a GTK display")
class M3CardTests(unittest.TestCase):
    def record(self, **updates):
        record = dict(anime_id=7, title_id=7, library_type="movies", title_key="sample",
                      title="A Very Long Title With 日本語 and Enough Words to Wrap Across Several Lines",
                      kind="movie", year=2014, episode_count=0, movie_count=1,
                      total_size=1024, collection="downloads")
        record.update(updates)
        return record

    def labels(self, widget):
        return [node.get_text() for node in children(widget) if isinstance(node, Gtk.Label)]

    def test_removed_cards_are_released(self):
        grid = Gtk.FlowBox()
        record = self.record()
        refs = []
        for card in (poster_card(record, lambda _: None),
                     wide_card(record, [], lambda _: None),
                     _ranked_tile(1, record, {}, lambda: None)):
            grid.append(card)
            refs.append(next(node for node in children(card) if isinstance(node, Gtk.Button)).weak_ref())
            grid.remove(card.get_parent())
        del card
        gc.collect()
        self.assertEqual([ref() for ref in refs], [None] * len(refs))

    def test_watching_menu_actions_and_removal(self):
        window = Gtk.Window()
        self.addCleanup(window.destroy)
        calls = []
        window.watching_action_label = lambda _: "Remove" if calls else "Add"
        window.toggle_title_watching = lambda *args: calls.append(args)
        card = poster_card(self.record(), lambda _: None)
        window.set_child(card)
        window.present()
        controllers = list(card.observe_controllers())
        keys = next(c for c in controllers if isinstance(c, Gtk.EventControllerKey))
        click = next(c for c in controllers if isinstance(c, Gtk.GestureClick)
                     and c.get_button() == 3)
        self.assertTrue(keys.emit("key-pressed", Gdk.KEY_F10, 0, Gdk.ModifierType.SHIFT_MASK))
        self.assertEqual(card.get_last_child().get_child().get_label(), "Add")
        card.get_last_child().get_child().emit("clicked")
        click.emit("pressed", 1, 0.0, 0.0)
        self.assertEqual(card.get_last_child().get_child().get_label(), "Remove")
        card.get_last_child().get_child().emit("clicked")
        self.assertEqual(calls, [(7, ("movies", "sample"))] * 2)
        self.assertTrue(keys.emit("key-pressed", Gdk.KEY_Menu, 0, 0))
        ref = card.weak_ref()
        menu = card.get_last_child().weak_ref()
        window.set_focus(None)
        window.set_child(None)
        del card, controllers, keys, click
        # Let GTK finish pending focus changes and popover animations.
        deadline = time.monotonic() + 2
        while (ref() is not None or menu() is not None) and time.monotonic() < deadline:
            GLib.MainContext.default().iteration(False)
            time.sleep(0.01)
        gc.collect()
        self.assertIsNone(ref())
        self.assertIsNone(menu())

    def test_poster_watched_and_favorite_cards_show_year_and_movie(self):
        record = self.record()
        page = SimpleNamespace(on_open_anime=lambda _: None, on_open_personal_favorites=None)
        widgets = [poster_card(record, lambda _: None),
                   WatchedLibraryPage._watched_poster_card(page, record),
                   personal_favorite_card(record, lambda _: None, width=150, inset=8),
                   _ranked_tile(1, record, {}, lambda: None)]
        for widget in widgets:
            with self.subTest(widget=widget):
                labels = self.labels(widget)
                self.assertIn("2014", labels)
                self.assertTrue(any("Movie" in text for text in labels))
                self.assertFalse(any("1 Movie" in text or "1 movie" in text for text in labels))

    def test_storage_only_appears_when_the_surface_requests_it(self):
        record = self.record()
        browsing = poster_card(record, lambda _: None)
        storage = poster_card(record, lambda _: None, include_size=True)
        self.assertFalse(any("KiB" in text for text in self.labels(browsing)))
        self.assertTrue(any("KiB" in text for text in self.labels(storage)))

    def test_unknown_year_mixed_counts_and_equal_image_insets(self):
        record = self.record(year=None, episode_count=12, movie_count=2, kind="series")
        widget = personal_favorite_card(record, lambda _: None, inset=8)
        labels = self.labels(widget)
        self.assertIn("Year Unknown", labels)
        self.assertTrue(any("12 episodes · 2 movies" in text for text in labels))
        margins = [(node.get_margin_top(), node.get_margin_end(), node.get_margin_bottom(), node.get_margin_start())
                   for node in children(widget) if isinstance(node, Gtk.Overlay)]
        self.assertIn((8, 8, 8, 8), margins)
        self.assertIn("Year Unknown", self.labels(_missing_tile(2, "Unavailable")))

    def test_favorite_badge_matches_ranked_tile_and_does_not_widen_card(self):
        rows = [dict(unwatched=True, relative_path="Title/Season 01/Episode 01.mkv",
                     episode_id=1, season_number=1, episode_number=1,
                     episode_end_number=None, movie_id=None)]
        waiting = waiting_for_files(rows)
        record = self.record()
        home = personal_favorite_card(record, lambda _: None, width=148, inset=5, waiting=waiting)
        ranked = _ranked_tile(1, record, {"waiting": waiting}, lambda: None)
        self.assertIn("New episodes", self.labels(home))
        self.assertIn("New episodes", self.labels(ranked))
        self.assertIn("In Downloads: S1 · Episode 1", home.get_tooltip_text())
        without = personal_favorite_card(record, lambda _: None, width=148, inset=5)
        self.assertNotIn("New episodes", self.labels(without))
        self.assertEqual(home.measure(Gtk.Orientation.HORIZONTAL, -1)[:2],
                         without.measure(Gtk.Orientation.HORIZONTAL, -1)[:2])

    def test_ranked_tile_marks_ambiguous_titles_and_names_both_libraries(self):
        record = self.record()
        record['personal_rank_matches'] = (
            {'title': 'Example', 'library_type': 'movies', 'title_id': 7},
            {'title': 'Example', 'library_type': 'anime', 'title_id': 8})
        tile = _ranked_tile(2, record, {}, lambda: None)
        self.assertIn('Multiple matches', self.labels(tile))
        self.assertIn('Movies', self.labels(tile))
        button = next(node for node in children(tile)
                      if isinstance(node, Gtk.Button) and node.has_css_class('favorites-tile'))
        self.assertIn('Example · Movies', button.get_tooltip_text())
        self.assertIn('Example · Anime', button.get_tooltip_text())
        unambiguous = _ranked_tile(2, self.record(), {}, lambda: None)
        self.assertNotIn('Multiple matches', self.labels(unambiguous))

    def test_unwatched_retains_quality_and_availability_with_shared_facts(self):
        files = [dict(unwatched=True, episode_id=None, movie_id=1, movie_year=1999,
                      width=1920, height=1080), dict(unwatched=False, episode_id=None,
                      movie_id=1, movie_year=1999, width=1280, height=720)]
        widget = wide_card(self.record(), files, lambda _: None)
        labels = self.labels(widget)
        self.assertIn("2014 · Movie", labels)
        self.assertIn("1080p", labels)
        self.assertIn("Also in Watched", labels)
        self.assertNotIn("1999", " ".join(labels))

    def test_naruto_canon_cards_show_title_year_summary_and_size_separately(self):
        cases = (
            ("Naruto", "naruto", 2002, 130, 49.9),
            ("Naruto: Shippuden", "naruto shippuden", 2007, 297, 64.0),
        )
        files = [dict(unwatched=True, relative_path="Naruto/Season 01/Episode 001.mkv",
                      episode_id=1, season_number=1, episode_number=1,
                      episode_end_number=None, movie_id=None, width=None, height=None)]
        for title, key, year, canon_count, size_gib in cases:
            with self.subTest(title=title):
                record = self.record(
                    library_type="anime", title=title, title_key=key, kind="series",
                    year=year, episode_count=canon_count, movie_count=0,
                    canon_episode_count=canon_count,
                    canon_episodes_present=canon_count,
                    total_size=int(size_gib * 1024 ** 3),
                )
                card = wide_card(record, files, lambda _: None)
                self.assertEqual(self.labels(card), [
                    title, str(year),
                    f"{canon_count} episodes | Complete canon run",
                    f"{size_gib:.1f} GiB",
                ])

    def test_comparisons_and_unavailable_faces_have_years(self):
        page = SimpleNamespace(_card_faces={}, _available_cards=[self.record()])
        face = PersonalFavoritesPage._face_for_title(page, "sample")
        self.assertIn("2014 · Movie", face[1])
        missing = PersonalFavoritesPage._face(page, 2, "Unavailable")
        self.assertIn("Year Unknown", missing[1])
        dialog = _PlacementDialog(face, [missing], Placement(["Unavailable"]), lambda _: None)
        labels = self.labels(dialog.get_child())
        self.assertTrue(any("2014 · Movie" in text for text in labels))
        self.assertTrue(any("Year Unknown" in text for text in labels))

    def test_home_random_pick_shows_unknown_year_and_single_movie(self):
        box = Gtk.Box()
        page = SimpleNamespace(_pick_result=box, _pick=self.record(year=None), _pick_facts={},
                               _opener=lambda _: lambda _: None, _on_open_personal_favorites=None,
                               _pick_action=None, _pick_reason=None, _on_toggle_watching=None,
                               _on_resume_title=None)
        HomePage._render_pick(page)
        labels = self.labels(box)
        self.assertTrue(any("Year Unknown" in text for text in labels))
        self.assertIn("Movie", labels)

    def test_large_text_keeps_card_width_and_visible_year(self):
        settings = Gtk.Settings.get_default()
        old = settings.get_property("gtk-xft-dpi")
        window = Gtk.Window(default_width=220, default_height=750)
        self.addCleanup(window.destroy)
        self.addCleanup(settings.set_property, "gtk-xft-dpi", old)
        settings.set_property("gtk-xft-dpi", 96 * 1024 * 3 // 2)
        card = poster_card(self.record(year=None), lambda _: None)
        window.set_child(card)
        window.present()
        deadline = time.monotonic() + 0.3
        while time.monotonic() < deadline:
            while GLib.MainContext.default().pending():
                GLib.MainContext.default().iteration(False)
            time.sleep(0.005)
        self.assertLessEqual(card.get_width(), 180)
        year = next(node for node in children(card) if isinstance(node, Gtk.Label) and node.get_text() == "Year Unknown")
        self.assertGreater(year.get_height(), 0)
        self.assertGreaterEqual(year.get_height(), year.measure(Gtk.Orientation.VERTICAL, year.get_width())[0])

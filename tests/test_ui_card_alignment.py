"""Display-backed card grid alignment checks using only in-memory fixtures."""
from pathlib import Path
from collections import Counter
import time
import unittest
from unittest.mock import patch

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


@unittest.skipUnless(HAS_DISPLAY, "Card allocation checks require a GTK display")
class CardAlignmentTests(unittest.TestCase):
    @staticmethod
    def record(number):
        title = (f"Movie {number}" if number != 2 else
                 "A much longer movie title that wraps to a second line")
        return dict(anime_id=number, title_id=number, library_type="movies",
                    title_key=f"movie-{number}", title=title, kind="movie",
                    year=2023, movie_count=1, watch_state="Watched")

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
        self.assertTrue(condition(), "Card grid did not settle")

    def show(self, page, width):
        window = Gtk.Window(default_width=width, default_height=700)
        self.addCleanup(window.destroy)
        window.set_child(page)
        window.present()
        self.wait_for(lambda: page.get_mapped() and page.get_width() > 0)
        return window

    def assert_fills_cell(self, grid):
        self.assertEqual(grid.get_selection_mode(), Gtk.SelectionMode.NONE)
        child = grid.get_first_child()
        self.assertIsNotNone(child)
        while child is not None:
            card = child.get_child()
            self.wait_for(lambda: card.get_mapped() and card.get_width() > 0)
            padding = child.get_style_context().get_padding()
            self.assertEqual((padding.left, padding.right, padding.top, padding.bottom), (0, 0, 0, 0))
            card_style = card.get_style_context()
            card_padding = card_style.get_padding()
            card_border = card_style.get_border()
            painted_width = (card.get_width() + card_padding.left + card_padding.right
                             + card_border.left + card_border.right)
            self.assertEqual(painted_width, child.get_width(),
                             f"{type(card).__name__} leaves part of its hover cell uncovered")
            painted_height = (card.get_height() + card_padding.top + card_padding.bottom
                              + card_border.top + card_border.bottom)
            self.assertEqual(painted_height, child.get_height(),
                             f"{type(card).__name__} leaves part of its hover cell uncovered vertically")
            child = child.get_next_sibling()

    @staticmethod
    def descendants(widget):
        yield widget
        child = widget.get_first_child()
        while child is not None:
            yield from CardAlignmentTests.descendants(child)
            child = child.get_next_sibling()

    def assert_poster_ratio(self, widget):
        frames = [item for item in self.descendants(widget)
                  if isinstance(item, Gtk.AspectFrame) and item.has_css_class("poster-art")]
        self.assertTrue(frames, "Card has no poster frame")
        for frame in frames:
            self.wait_for(lambda: frame.get_width() > 0 and frame.get_height() > 0)
            self.assertAlmostEqual(frame.get_width() / frame.get_height(), 2 / 3, delta=.02)

    def test_collection_overview_cards_fill_their_cells(self):
        from seru.ui.collections import CollectionsPage
        for width in (520, 820):
            with self.subTest(width=width):
                page = CollectionsPage(Path('/unused'), on_open_title=lambda _id: None,
                                       on_continue=lambda _film: None)
                values = [dict(name=f"Collection {n}", ref=f"tmdb:{n}", kind="automatic",
                               films=[self.record(n)], watched_count=1) for n in range(1, 5)]
                page._show_catalog(0, dict(collections=values), None)
                window = self.show(page, width)
                self.assert_fills_cell(page.grid)
                button = page.grid.get_first_child().get_child().get_child()
                self.assert_poster_ratio(button)
                self.assertTrue(button.grab_focus())
                window.destroy()

    def test_collection_film_cards_fill_their_cells_and_open_the_title(self):
        from seru.ui.collections import CollectionsPage
        for width in (520, 820):
            with self.subTest(width=width):
                opened = []
                page = CollectionsPage(Path('/unused'), on_open_title=opened.append,
                                       on_continue=lambda _film: None)
                page._show_detail(dict(ref="tmdb:1", name="Collection", kind="automatic",
                                       films=[self.record(n) for n in range(1, 5)], watched_count=4))
                window = self.show(page, width)
                detail = page.content.get_child_by_name("detail")
                grid = next(item for item in self.descendants(detail) if isinstance(item, Gtk.FlowBox))
                self.assert_fills_cell(grid)
                button = grid.get_first_child().get_child()
                self.assert_poster_ratio(button)
                self.assertTrue(button.grab_focus())
                button.emit("clicked")
                self.assertEqual(opened, [1])
                window.destroy()

    def test_global_search_cards_fill_their_cells_and_open_the_title(self):
        from seru.ui.global_search import GlobalSearchPage
        for width in (520, 820):
            with self.subTest(width=width):
                opened = []
                page = GlobalSearchPage(Path('/unused'), opened.append)
                with patch("seru.ui.global_search.run_search",
                           side_effect=lambda _work, done: done(([self.record(n) for n in range(1, 5)], None))):
                    page.reload("Movie")
                window = self.show(page, width)
                self.assert_fills_cell(page.grid)
                button = page.grid.get_first_child().get_child()
                self.assert_poster_ratio(button)
                self.assertTrue(button.grab_focus())
                button.emit("clicked")
                self.assertEqual(opened, [1])
                window.destroy()

    def test_watching_available_and_unavailable_cards_fill_their_cells(self):
        from seru.ui.watching import WatchingPage
        for width in (520, 820):
            with self.subTest(width=width):
                opened = []
                page = WatchingPage(Path('/unused'), lambda title_id, side: opened.append(title_id))
                first, second = self.record(1), self.record(2)
                page.records = [dict(snapshot=first, card=first, available=True, watching_id="one"),
                                dict(snapshot=second, card=None, available=False, watching_id="two",
                                     reason="Missing")]
                page._fill()
                window = self.show(page, width)
                self.assert_fills_cell(page.grid)
                children = [page.grid.get_child_at_index(n).get_child() for n in range(2)]
                available = next(item for item in children if isinstance(item, Gtk.Overlay))
                button = available.get_child()
                self.assertEqual(button.get_width(), available.get_width())
                self.assertEqual(button.layout, "grid")
                unavailable = next(item for item in children if not isinstance(item, Gtk.Overlay))
                self.assertTrue(unavailable.has_css_class("missing-title"))
                self.assertTrue(button.open_button.grab_focus())
                button.open_button.emit("clicked")
                self.assertEqual(opened, [1])
                page.stop()
                window.destroy()

    def test_genre_year_and_studio_cards_cover_their_hover_cells(self):
        from seru.ui.genres import GenresPage
        from seru.ui.years import YearsPage
        from seru.ui.studios import ProductionStudiosPage

        opened = []
        genre = GenresPage(lambda kind, name: opened.append((kind, name)))
        genre_window = self.show(genre, 820)
        self.assert_fills_cell(genre.grid)
        first = genre.grid.get_first_child().get_child()
        self.assertTrue(first.grab_focus())
        first.emit("clicked")
        self.assertEqual(opened[0][0], "genre")
        genre_window.destroy()

        with patch.object(YearsPage, "reload"):
            years = YearsPage(Path('/unused'), lambda kind, name: opened.append((kind, name)))
        years._show_years(0, Counter({'2023': 2, '2022': 1}), None)
        year_window = self.show(years, 820)
        self.assert_fills_cell(years.grid)
        years.grid.get_first_child().get_child().emit("clicked")
        self.assertEqual(opened[-1], ("year", "2023"))
        years.stop()
        year_window.destroy()

        studios = ProductionStudiosPage(Path('/unused'), lambda kind, name: opened.append((kind, name)))
        repository = unittest.mock.Mock()
        repository.production_studios.return_value = [
            {'name': 'Studio One', 'title_count': 2}, {'name': 'Studio Two', 'title_count': 3}]
        with patch('seru.ui.studios.LibraryRepository', return_value=repository):
            studios.reload()
        studio_window = self.show(studios, 820)
        self.assert_fills_cell(studios.grid)
        studios.grid.get_first_child().get_child().emit("clicked")
        self.assertEqual(opened[-1][0], "studio")
        studio_window.destroy()

    def test_people_wrap_and_open_a_scoped_aligned_filmography(self):
        from seru.ui.people import PeoplePage
        from seru.ui.tag_results import TagResultsPage

        opened = []
        tags = TagResultsPage(Path("/unused"), opened.append, lambda: None)
        people = PeoplePage(Path("/unused"), tags.show_tag)
        name = "An Especially Long Contributor Name"
        job = "Supervising Sound Re-Recording Mixer"
        people._append_card(dict(person_id=1, display_name=name, role_name=job,
                                 titles=2, profiles=[]), False, "cartoons")
        people_window = self.show(people, 820)
        button = people.grid.get_first_child().get_child()
        labels = [w for w in self.descendants(button)
                  if isinstance(w, Gtk.Label) and w.get_text() in (name, job)]
        self.assertEqual(len(labels), 2)
        for label in labels:
            self.assertTrue(label.get_wrap())
            self.assertFalse(label.get_layout().is_ellipsized())
        rows = [dict(self.record(n), library_type="cartoons" if n < 3 else "movies",
                     credit_roles=("director",), credit_notes={"director": []}) for n in (1, 2, 3)]
        rows[1].update(credit_roles=("director", "writer", "producer"),
                       credit_notes={"director": [], "writer": [], "producer": []})
        with patch("seru.ui.tag_results.run_in_pool",
                   side_effect=lambda load, apply, description: apply(([], rows))):
            button.emit("clicked")
        people_window.destroy()
        self.assertEqual(tags.library_filter.get_selected_item().get_string(), "Cartoons")
        self.assertIsNone(tags.poster_grid.get_child_at_index(2))
        self.show(tags, 920)
        self.assert_fills_cell(tags.poster_grid)
        cards = [tags.poster_grid.get_child_at_index(i).get_child() for i in (0, 1)]
        self.assertEqual(cards[0].get_height(), cards[1].get_height())
        self.assertIn(rows[1]["title"], cards[1].get_tooltip_text())
        self.assertIn("Producer", cards[1].get_tooltip_text())
        positions = []
        for card in cards:
            text = card.get_child().get_last_child().get_child()
            self.assertEqual(text.get_margin_bottom(), 10)
            facts = text.get_first_child().get_next_sibling()
            positions.append(facts.compute_bounds(card)[1].get_y())
        self.assertEqual(*positions)
        cards[0].emit("clicked")
        self.assertEqual(opened, [1])
        tags.library_filter.set_selected(0)
        self.assertIsNotNone(tags.poster_grid.get_child_at_index(2))

    def test_tag_results_and_episode_tiles_align_without_losing_actions(self):
        from seru.ui.tag_results import TagResultsPage
        from seru.ui.library_detail import AnimeDetailPage, EpisodeTile
        opened = []
        tags = TagResultsPage(Path('/unused'), opened.append, lambda: None)
        tags._show_rows([self.record(n) for n in range(1, 5)])
        tag_window = self.show(tags, 820)
        self.assert_fills_cell(tags.poster_grid)
        tags.poster_grid.get_first_child().get_child().emit("clicked")
        self.assertEqual(opened, [1])
        tag_window.destroy()

        detail = AnimeDetailPage(Path('/unused'), Path('/unused'), lambda: None)
        grid = detail.episodes
        grid.get_parent().remove(grid)
        played = []
        tiles = []
        for n in range(2):
            tile = EpisodeTile(dict(media_file_id=n + 1, root_path='/unused', relative_path=f'{n}.mkv',
                                    duration_seconds=None, needs_review=False,
                                    is_movie=False, episode_end_number=None,
                                    episode_number=n + 1), None, [], lambda n=n: played.append(n))
            grid.append(tile.widget)
            tile.flow_child = grid.get_last_child()
            tiles.append(tile)
        detail._episode_tiles = tiles
        episode_window = self.show(grid, 820)
        self.assert_fills_cell(grid)
        self.assertEqual(tiles[0].widget.get_height(), tiles[0].flow_child.get_height())
        grid.emit("child-activated", tiles[0].flow_child)
        self.assertEqual(played, [0])
        episode_window.destroy()

    def test_top_rated_cards_remain_aligned_and_open(self):
        from seru.ui.rankings import RankingsPage
        opened = []
        with patch('seru.ui.rankings.open_repository') as repository:
            repository.return_value.__enter__.return_value.ranked_titles.return_value = [
                self.record(n) for n in range(1, 5)]
            page = RankingsPage(Path('/unused'), opened.append)
        window = self.show(page, 820)
        self.assert_fills_cell(page.grid)
        page.grid.get_first_child().get_child().emit("clicked")
        self.assertEqual(opened, [1])
        window.destroy()

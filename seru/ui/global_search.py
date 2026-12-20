"""All-library search for destinations without their own filter."""
from __future__ import annotations

from pathlib import Path
from concurrent.futures import ThreadPoolExecutor

from ..database.search import search_title_cards
from .card_grid import align_card_grid
from .library_cards import poster_card
from .library_data import open_repository
from .library_gi import Adw, GLib, Gtk
from .page_header import PageHeader

_SEARCH_WORKERS = ThreadPoolExecutor(max_workers=1, thread_name_prefix="SeruSearch")


def run_search(work, on_done) -> None:
    # Cached title queries must not queue behind optional network artwork jobs.
    def deliver(result):
        on_done(result)
        return GLib.SOURCE_REMOVE

    def run():
        GLib.idle_add(deliver, work())

    _SEARCH_WORKERS.submit(run)


class GlobalSearchPage(Gtk.Box):
    def __init__(self, database_path: Path, on_open: object, on_favorites: object = None) -> None:
        super().__init__(orientation=Gtk.Orientation.VERTICAL)
        self.database_path, self.on_open, self.on_favorites = database_path, on_open, on_favorites
        self._generation = 0
        self.header = PageHeader("Search All Libraries")
        self.append(self.header)
        self.grid = Gtk.FlowBox(selection_mode=Gtk.SelectionMode.NONE, min_children_per_line=1,
                                max_children_per_line=30, row_spacing=12, column_spacing=12,
                                homogeneous=True, valign=Gtk.Align.START, margin_start=18,
                                margin_end=18, margin_bottom=18)
        align_card_grid(self.grid)
        scroll = Gtk.ScrolledWindow(vexpand=True, hscrollbar_policy=Gtk.PolicyType.NEVER, child=self.grid)
        self.empty = Adw.StatusPage(icon_name="system-search-symbolic", title="No matching titles",
                                    description="Search by title, genre, studio, or release year.")
        self.content = Gtk.Stack(vexpand=True)
        self.content.add_named(scroll, "results")
        self.content.add_named(self.empty, "empty")
        self.append(self.content)

    def reload(self, search: str) -> None:
        self._generation += 1
        generation = self._generation
        needle = search.strip().casefold()
        self.header.subtitle.set_label("Searching…")

        def work():
            try:
                with open_repository(self.database_path) as repository:
                    rows = search_title_cards(repository, needle)
                return (rows, None)
            except Exception as error:
                return ([], str(error))

        def done(result):
            if generation != self._generation:
                return
            rows, error = result
            while child := self.grid.get_first_child():
                self.grid.remove(child)
            if error:
                self.header.subtitle.set_label("Search failed")
                self.empty.set_title("Could not search titles")
                self.empty.set_description(error)
                self.content.set_visible_child_name("empty")
                return
            self.header.subtitle.set_label(f"{len(rows)} title{'s' if len(rows) != 1 else ''}")
            self.empty.set_title("No matching titles")
            self.empty.set_description("Search by title, genre, studio, or release year.")
            for row in rows:
                self.grid.append(poster_card(row, self.on_open, self.on_favorites, fill=True))
            self.content.set_visible_child_name("results" if rows else "empty")

        run_search(work, done)

    def cancel(self) -> None:
        self._generation += 1

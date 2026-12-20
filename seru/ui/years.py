"""Searchable year directory, using the same resolved year as title cards."""
from __future__ import annotations

from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Callable

import gi
gi.require_version("Adw", "1")
gi.require_version("Gtk", "4.0")
from gi.repository import Adw, GLib, Gtk

from ..database.repository import LIBRARY_TYPES, LibraryRepository
from ..presentation.wording import UNKNOWN_YEAR
from .card_grid import align_card_grid
from .page_header import PageHeader

_YEAR_WORKERS = ThreadPoolExecutor(max_workers=1, thread_name_prefix="SeruYears")


def _year_counts(database_path: Path) -> Counter[str]:
    counts: Counter[str] = Counter()
    repository = LibraryRepository(database_path)
    try:
        seen: set[tuple[str, str]] = set()
        for library_type in LIBRARY_TYPES:
            for item in repository.list_anime(library_type, folder_filter="preferred", sort_by="title"):
                identity = (library_type, str(item["title_key"]))
                if identity in seen:
                    continue
                seen.add(identity)
                counts[item["release_year"].label] += 1
    finally:
        repository.close()
    return counts


class YearsPage(Gtk.Box):
    """Show available release years and an explicit Unknown group."""

    def __init__(self, database_path: Path, on_open_year: Callable[[str, str], None]) -> None:
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        self.database_path = database_path
        self.on_open_year = on_open_year
        self._generation = 0
        self._search = ""

        header = PageHeader("Years")
        self.count_label = header.subtitle
        self.append(header)

        self.grid = Gtk.FlowBox(
            selection_mode=Gtk.SelectionMode.NONE,
            min_children_per_line=2,
            max_children_per_line=10,
            row_spacing=12,
            column_spacing=12,
            homogeneous=True,
            margin_start=20,
            margin_end=20,
            margin_bottom=24,
        )
        align_card_grid(self.grid)
        self.scroll = Gtk.ScrolledWindow(vexpand=True, hscrollbar_policy=Gtk.PolicyType.NEVER)
        self.scroll.set_child(self.grid)
        self.empty = Adw.StatusPage(
            icon_name="x-office-calendar-symbolic",
            title="No release years yet",
            description="Years appear when titles are indexed and their dates can be resolved.",
        )
        self.error = Adw.StatusPage(
            icon_name="dialog-warning-symbolic",
            title="Years could not be loaded",
            description="Try opening Years again after the library is available.",
        )
        self.content = Gtk.Stack(vexpand=True)
        self.content.add_named(self.scroll, "results")
        self.content.add_named(self.empty, "empty")
        self.content.add_named(self.error, "error")
        self.append(self.content)
        self.reload()

    def reload(self, search: str = "") -> None:
        self._search = search
        self._generation += 1
        generation = self._generation
        self.content.set_visible_child_name("results")
        self.count_label.set_label("Loading release years…")

        def work() -> None:
            try:
                counts, error = _year_counts(self.database_path), None
            except Exception as caught:
                counts, error = Counter(), str(caught)
            GLib.idle_add(self._show_years, generation, counts, error)

        _YEAR_WORKERS.submit(work)

    def _show_years(self, generation: int, counts: Counter[str], error: str | None) -> bool:
        if generation != self._generation:
            return GLib.SOURCE_REMOVE
        while child := self.grid.get_first_child():
            self.grid.remove(child)
        if error:
            self.error.set_description(error)
            self.count_label.set_label("Unable to load release years")
            self.content.set_visible_child_name("error")
            return GLib.SOURCE_REMOVE

        needle = self._search.strip().casefold()
        labels = sorted((label for label in counts if label != UNKNOWN_YEAR), reverse=True)
        if UNKNOWN_YEAR in counts:
            labels.append(UNKNOWN_YEAR)
        labels = [label for label in labels if needle in label.casefold()]
        self.count_label.set_label(f"{len(labels)} year groups")
        if not labels:
            self.content.set_visible_child_name("empty")
            return GLib.SOURCE_REMOVE

        self.content.set_visible_child_name("results")
        for year in labels:
            count = counts[year]
            body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6,
                           halign=Gtk.Align.CENTER, valign=Gtk.Align.CENTER)
            title = Gtk.Label(label=year, xalign=0.5)
            title.add_css_class("title-2")
            total = Gtk.Label(label=f"{count} title{'s' if count != 1 else ''}")
            total.add_css_class("dim-label")
            body.append(title)
            body.append(total)
            button = Gtk.Button(child=body, hexpand=True)
            button.add_css_class("card")
            button.set_size_request(112, 88)
            button.set_tooltip_text(f"Show {count} titles from {year}")
            button.connect("clicked", lambda _button, value=year:
                           self.on_open_year("year", value))
            self.grid.append(button)
        return GLib.SOURCE_REMOVE

    def stop(self) -> None:
        self._generation += 1

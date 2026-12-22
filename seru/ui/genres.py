"""Searchable directory of genres with their matching titles."""
from __future__ import annotations

from collections import Counter
import json
from pathlib import Path
from typing import Callable

import gi
gi.require_version("Adw", "1")
gi.require_version("Gtk", "4.0")
from gi.repository import Adw, GdkPixbuf, GLib, Gtk

from ..database.repository import LIBRARY_TYPES, LibraryRepository
from ..metadata.genre_aliases import genre_search_names, normalize_genres
from .card_grid import align_card_grid
from .page_header import PageHeader
from .theme import recolor_symbolic_svg


_GENRES = (
    "Action", "Adventure", "Animation", "Comedy", "Crime",
    "Drama", "Ecchi", "Family", "Fantasy", "History", "Horror", "Mecha",
    "Military", "Music", "Mystery", "Political", "Psychological", "Romance",
    "School", "Sci-Fi", "Slice of Life", "Sports", "Super Power", "Supernatural",
    "Thriller", "War",
)


def _icon_filename(genre: str) -> Path:
    slug = "-".join("".join(char.lower() if char.isalnum() else " " for char in genre).split())
    return Path(__file__).resolve().parents[2] / "assets" / "genres" / f"{slug}.svg"


def _genre_counts(repository: LibraryRepository) -> Counter[str]:
    """Count titles with each cached genre, matching the tag-results semantics."""
    counts: Counter[str] = Counter()
    for library_type in LIBRARY_TYPES:
        for item in repository.list_anime(library_type, folder_filter="preferred", sort_by="title"):
            identity = (library_type, str(item["title_key"]))
            source = repository.metadata_override(*identity) or repository.metadata_match(*identity)
            if source is None:
                continue
            cached = repository.cached_metadata(str(source["provider"]), str(source["provider_id"]))
            if cached is None or not cached["payload_json"]:
                continue
            try:
                payload = json.loads(cached["payload_json"])
            except (TypeError, ValueError):
                continue
            raw = payload.get("genres") if isinstance(payload, dict) else None
            counts.update(name.casefold() for name in normalize_genres(raw))
    return counts


def _icon_for_theme(path: Path, dark: bool) -> GdkPixbuf.Pixbuf | None:
    """Tint the bundled stroke SVGs for the active theme."""
    try:
        data = recolor_symbolic_svg(path.read_text(encoding="utf-8"), dark=dark)
        loader = GdkPixbuf.PixbufLoader.new_with_type("svg")
        loader.set_size(56, 56)
        loader.write(data.encode("utf-8"))
        loader.close()
        return loader.get_pixbuf()
    except (OSError, GLib.Error, ValueError):
        return None


class GenresPage(Gtk.Box):
    """Show the genre icon set as clickable tiles."""

    def __init__(self, on_open_genre: Callable[[str, str], None],
                 database_path: Path | None = None) -> None:
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        self.on_open_genre = on_open_genre
        self.database_path = database_path
        self._search: str | None = None
        self.sort_key = "count"
        self._css_provider: Gtk.CssProvider | None = None
        self._install_css()

        header = PageHeader("Genres")
        self.count_label = header.subtitle
        header.actions.append(Gtk.Label(label="Sort"))
        self.sort_dropdown = Gtk.DropDown(model=Gtk.StringList.new(["Title Count", "Name"]))
        self.sort_dropdown.connect("notify::selected", self._on_sort_changed)
        header.actions.append(self.sort_dropdown)
        self.append(header)

        self.grid = Gtk.FlowBox(
            selection_mode=Gtk.SelectionMode.NONE,
            min_children_per_line=3,
            max_children_per_line=12,
            row_spacing=16,
            column_spacing=16,
            homogeneous=True,
            halign=Gtk.Align.FILL,
            hexpand=True,
            valign=Gtk.Align.START,
            margin_start=20,
            margin_end=20,
            margin_bottom=24,
        )
        align_card_grid(self.grid)
        scroll = Gtk.ScrolledWindow(vexpand=True, hscrollbar_policy=Gtk.PolicyType.NEVER)
        scroll.set_child(self.grid)
        self.empty = Adw.StatusPage(
            icon_name="system-search-symbolic",
            title="No matching genres",
            description="Try a different search.",
        )
        self.content = Gtk.Stack(vexpand=True)
        self.content.add_named(scroll, "results")
        self.content.add_named(self.empty, "empty")
        self.append(self.content)
        self._style_manager = Adw.StyleManager.get_default()

    def _on_sort_changed(self, dropdown: Gtk.DropDown, _pspec: object) -> None:
        self.sort_key = "name" if dropdown.get_selected() == 1 else "count"
        if self._search is not None:
            self.reload(self._search)

    def _on_theme_changed(self, _manager: Adw.StyleManager, _pspec: object) -> None:
        if self._search is not None:
            self.reload(self._search)

    def _install_css(self) -> None:
        display = Gtk.Widget.get_display(self)
        if display is None:
            return
        provider = Gtk.CssProvider()
        provider.load_from_data(b"""
            button.genre-card { min-width: 128px; min-height: 100px; padding: 16px; }
            .genre-icon { min-width: 56px; min-height: 56px; }
            .genre-name { font-size: 15px; font-weight: 600; }
        """)
        Gtk.StyleContext.add_provider_for_display(
            display, provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION
        )
        self._css_provider = provider

    def reload(self, search: str = "") -> None:
        if self._search is None:
            self._style_manager.connect("notify::dark", self._on_theme_changed)
        self._search = search
        while child := self.grid.get_first_child():
            self.grid.remove(child)

        needle = search.strip().casefold()
        genres = [genre for genre in _GENRES
                  if any(needle in alias.casefold() for alias in genre_search_names(genre))]
        counts: Counter[str] = Counter()
        if self.database_path is not None:
            repository = LibraryRepository(self.database_path)
            try:
                counts = _genre_counts(repository)
            finally:
                repository.close()
        if self.sort_key == "count":
            genres.sort(key=lambda name: (-counts[name.casefold()], name.casefold()))
        else:
            genres.sort(key=str.casefold)
        self.count_label.set_label(f"{len(genres)} genre{'s' if len(genres) != 1 else ''}")
        if not genres:
            self.content.set_visible_child_name("empty")
            return

        self.content.set_visible_child_name("results")
        for genre in genres:
            icon = Gtk.Image(pixel_size=56, halign=Gtk.Align.CENTER,
                             valign=Gtk.Align.CENTER)
            icon.add_css_class("genre-icon")
            icon_path = _icon_filename(genre)
            pixbuf = _icon_for_theme(icon_path, self._style_manager.get_dark())
            if pixbuf is not None:
                icon.set_from_pixbuf(pixbuf)

            label = Gtk.Label(label=genre, justify=Gtk.Justification.CENTER,
                              wrap=True, xalign=0.5)
            label.add_css_class("genre-name")
            body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=14,
                           halign=Gtk.Align.CENTER, valign=Gtk.Align.CENTER)
            body.append(icon)
            body.append(label)
            count = counts[genre.casefold()]
            count_label = Gtk.Label(label=f"{count} title{'s' if count != 1 else ''}")
            count_label.add_css_class("dim-label")
            body.append(count_label)

            button = Gtk.Button(child=body, halign=Gtk.Align.FILL, hexpand=True)
            button.add_css_class("card")
            button.add_css_class("genre-card")
            button.set_tooltip_text(f"Show titles tagged {genre}")
            button.connect("clicked", lambda _button, value=genre:
                           self.on_open_genre("genre", value))
            self.grid.append(button)
            flow_child = self.grid.get_last_child()
            if isinstance(flow_child, Gtk.FlowBoxChild):
                flow_child.set_halign(Gtk.Align.FILL)
                flow_child.set_hexpand(True)

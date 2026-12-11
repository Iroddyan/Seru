"""Searchable directory of genres with their matching titles."""
from __future__ import annotations

from pathlib import Path
from typing import Callable

import gi
gi.require_version("Adw", "1")
gi.require_version("Gtk", "4.0")
from gi.repository import Adw, Gtk


_GENRES = (
    "Action", "Action & Adventure", "Adventure", "Animation", "Comedy", "Crime",
    "Drama", "Ecchi", "Family", "Fantasy", "History", "Horror", "Mecha",
    "Military", "Music", "Mystery", "Political", "Psychological", "Romance",
    "School", "Sci-Fi", "Sci-Fi & Fantasy", "Science Fiction", "Slice of Life",
    "Sports", "Super Power", "Supernatural", "Thriller", "War", "War & Politics",
)


def _icon_filename(genre: str) -> Path:
    slug = "-".join("".join(char.lower() if char.isalnum() else " " for char in genre).split())
    return Path(__file__).resolve().parents[2] / "assets" / "genres" / f"{slug}.svg"


class GenresPage(Gtk.Box):
    """Show the genre icon set as clickable tiles."""

    def __init__(self, on_open_genre: Callable[[str, str], None]) -> None:
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        self.on_open_genre = on_open_genre
        self._search = ""
        self._css_provider: Gtk.CssProvider | None = None
        self._install_css()

        header = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL,
                         margin_top=18, margin_start=20, margin_end=20)
        self.count_label = Gtk.Label(xalign=0)
        self.count_label.add_css_class("dim-label")
        header.append(self.count_label)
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
        self.reload()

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
        self._search = search
        while child := self.grid.get_first_child():
            self.grid.remove(child)

        needle = search.strip().casefold()
        genres = [genre for genre in _GENRES if needle in genre.casefold()]
        self.count_label.set_label(f"{len(genres)} genres")
        if not genres:
            self.content.set_visible_child_name("empty")
            return

        self.content.set_visible_child_name("results")
        for genre in genres:
            icon = Gtk.Image(pixel_size=56, halign=Gtk.Align.CENTER,
                             valign=Gtk.Align.CENTER)
            icon.add_css_class("genre-icon")
            icon_path = _icon_filename(genre)
            if icon_path.is_file():
                icon.set_from_file(str(icon_path))

            label = Gtk.Label(label=genre, justify=Gtk.Justification.CENTER,
                              wrap=True, xalign=0.5)
            label.add_css_class("genre-name")
            body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=14,
                           halign=Gtk.Align.CENTER, valign=Gtk.Align.CENTER)
            body.append(icon)
            body.append(label)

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

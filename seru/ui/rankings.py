"""Library-wide title rankings by cached metadata rating."""
from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

from ..config.settings import LIBRARY_LABELS, LIBRARY_TYPES
from ..presentation.wording import DESTINATIONS
from .library_cards import poster_card
from .library_data import open_repository
from .library_gi import Adw, Gdk, Gtk


_RANKINGS_CSS = b"""
flowbox.rankings-grid > flowboxchild { padding: 0; }
"""
_css_provider: Gtk.CssProvider | None = None


def _install_css() -> None:
    global _css_provider
    if _css_provider is not None:
        return
    display = Gdk.Display.get_default()
    if display is None:
        return
    provider = Gtk.CssProvider()
    provider.load_from_data(_RANKINGS_CSS)
    Gtk.StyleContext.add_provider_for_display(
        display, provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION
    )
    _css_provider = provider


class RankingsPage(Gtk.Box):
    """Show all indexed titles with cached provider ratings, highest rated first."""

    def __init__(self, database_path: Path, on_open_title: Callable[[int], None],
                 on_open_personal_favorites: Callable[[], None] | None = None) -> None:
        super().__init__(orientation=Gtk.Orientation.VERTICAL)
        _install_css()
        self.database_path = database_path
        self.on_open_title = on_open_title
        self.on_open_personal_favorites = on_open_personal_favorites

        controls = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12,
                           margin_top=12, margin_bottom=8, margin_start=18, margin_end=18)
        heading = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2, hexpand=True)
        title = Gtk.Label(label=DESTINATIONS["rankings"], xalign=0)
        title.add_css_class("tag-results-title")
        heading.append(title)
        self.count_label = Gtk.Label(xalign=0)
        self.count_label.add_css_class("dim-label")
        heading.append(self.count_label)
        controls.append(heading)
        controls.append(Gtk.Label(label="Library"))
        self.library_filter = Gtk.DropDown(
            model=Gtk.StringList.new(["All Libraries", *(LIBRARY_LABELS[kind]
                                                          for kind in LIBRARY_TYPES)])
        )
        self.library_filter.connect("notify::selected", self._on_filter_changed)
        controls.append(self.library_filter)
        self.append(controls)

        self.grid = Gtk.FlowBox(
            selection_mode=Gtk.SelectionMode.NONE,
            min_children_per_line=1,
            max_children_per_line=30,
            row_spacing=12,
            column_spacing=12,
            homogeneous=True,
            halign=Gtk.Align.FILL,
            hexpand=True,
            valign=Gtk.Align.START,
            margin_start=18,
            margin_end=18,
            margin_bottom=18,
        )
        self.grid.add_css_class("rankings-grid")
        scroll = Gtk.ScrolledWindow(vexpand=True, hscrollbar_policy=Gtk.PolicyType.NEVER)
        scroll.set_child(self.grid)

        self.empty = Adw.StatusPage(
            icon_name="view-list-symbolic",
            title="No ratings available",
            description="Titles appear here after Seru matches metadata that includes ratings.",
        )
        self.content = Gtk.Stack(vexpand=True)
        self.content.add_named(scroll, "results")
        self.content.add_named(self.empty, "empty")
        self.append(self.content)
        self.reload()

    def _on_filter_changed(self, _dropdown: Gtk.DropDown, _pspec: object) -> None:
        self.reload()

    def reload(self) -> None:
        while child := self.grid.get_first_child():
            self.grid.remove(child)
        selected = self.library_filter.get_selected()
        library_type = LIBRARY_TYPES[selected - 1] if selected > 0 else None
        with open_repository(self.database_path) as repository:
            rows = repository.ranked_titles(library_type=library_type)
        count = len(rows)
        self.count_label.set_label(
            f"{count} rated title{'s' if count != 1 else ''} · highest first"
        )
        if not rows:
            self.content.set_visible_child_name("empty")
            return

        for position, row in enumerate(rows, start=1):
            card = poster_card(
                row,
                self.on_open_title,
                self.on_open_personal_favorites,
                ranking_position=position,
            )
            self.grid.append(card)
            child = self.grid.get_last_child()
            if isinstance(child, Gtk.FlowBoxChild):
                child.set_halign(Gtk.Align.START)
        self.content.set_visible_child_name("results")

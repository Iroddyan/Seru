"""The Watched Library page and its poster-grid renderer."""
from __future__ import annotations

from collections.abc import Mapping, Sequence

from .library_format import title_count
from .library_gi import Gdk, Gtk
from .library_cards import poster_card
from .library_pages import LibraryPageBase

# Watched-library page inset.
GRID_MARGIN = 18

# GTK pads every flowboxchild by default, which silently widens the gaps beyond
# row_spacing/column_spacing. Zero it so the spacing values are the real gaps.
_GRID_CSS = b"flowbox.watched-grid > flowboxchild { padding: 0; }"
_grid_css_provider: Gtk.CssProvider | None = None


def _install_grid_css() -> None:
    global _grid_css_provider
    if _grid_css_provider is not None:
        return
    display = Gdk.Display.get_default()
    if display is None:
        return
    provider = Gtk.CssProvider()
    provider.load_from_data(_GRID_CSS)
    Gtk.StyleContext.add_provider_for_display(
        display, provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION
    )
    _grid_css_provider = provider


class WatchedLibraryPage(LibraryPageBase):
    """Render the Watched Library page as a poster grid."""

    def reload(self, search: str = "", folder_filter: str | None = None,
               favorites_only: bool = False) -> None:
        # This page always reads watched files, regardless of which page was last open.
        super().reload(search, "watched", favorites_only)

    def _create_poster_grid(self) -> Gtk.FlowBox:
        """Own the Watched Library grid spacing, bounds, and child sizing."""
        _install_grid_css()
        grid = Gtk.FlowBox(
            selection_mode=Gtk.SelectionMode.NONE,
            min_children_per_line=6,
            max_children_per_line=30,
            row_spacing=12,
            column_spacing=12,
            homogeneous=True,
            halign=Gtk.Align.FILL,
            hexpand=True,
            valign=Gtk.Align.START,
            margin_start=GRID_MARGIN,
            margin_end=GRID_MARGIN,
            margin_top=0,
            margin_bottom=0,
        )
        grid.add_css_class("watched-grid")
        return grid

    def _append_card(self, card: Gtk.Button) -> Gtk.FlowBoxChild | None:
        """Let each card fill its grid slot so every gap equals the grid spacing.

        The flowbox is homogeneous and spreads leftover width across its slots. A
        card left-aligned at natural width leaves that spare width as extra gap on
        the horizontal axis only, so the card fills the slot and the poster spans
        its width.
        """
        self.poster_grid.append(card)
        flow_child = self.poster_grid.get_last_child()
        if not isinstance(flow_child, Gtk.FlowBoxChild):
            return None
        flow_child.set_halign(Gtk.Align.FILL)
        flow_child.set_hexpand(False)
        return flow_child

    def _show_rows(self, rows: Sequence[Mapping[str, object]], **_kwargs: object) -> None:
        self.content.set_visible_child_name("results")
        self.count_label.set_label(title_count(len(rows)))
        for row in rows:
            self._append_card(self._watched_poster_card(row))

    def _watched_poster_card(self, anime: Mapping[str, object]) -> Gtk.Button:
        """Use the shared card while allowing the poster to fill its grid slot."""
        return poster_card(anime, self.on_open_anime, self.on_open_personal_favorites, fill=True)

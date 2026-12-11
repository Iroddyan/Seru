"""The Watched Library page and its poster-grid renderer."""
from __future__ import annotations

from collections.abc import Mapping, Sequence

from .library_format import count_line, format_size, title_count
from .library_gi import Gdk, Gtk, Pango
from .library_cards import poster_picture
from .library_cards import personal_rank_link
from .library_style import GRID_POSTER_H, GRID_POSTER_W, install_detail_css
from .library_pages import LibraryPageBase
from .library_widgets import AspectBin, FixedWidthBin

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
        """Build a Watched Library poster card with its width and alignment defined here."""
        install_detail_css()
        title = str(anime["title"])
        details_line = count_line(
            int(anime["episode_count"] or 0), int(anime["movie_count"] or 0),
            format_size(int(anime["total_size"] or 0)),
        )

        art = Gtk.AspectFrame(
            ratio=GRID_POSTER_W / GRID_POSTER_H,
            obey_child=False,
            xalign=0.5,
            yalign=0.5,
            hexpand=True,
            overflow=Gtk.Overflow.HIDDEN,
        )
        art.set_size_request(GRID_POSTER_W, GRID_POSTER_H)
        art.add_css_class("poster-art")
        art.set_child(poster_picture(anime.get("artwork_path")))
        # Poster size depends only on the card's width, not on how much text is under it.
        poster = AspectBin(GRID_POSTER_W, GRID_POSTER_H)
        poster.set_child(art)

        text_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        title_label = Gtk.Label(label=title, wrap=True, xalign=0, yalign=0)
        title_label.set_wrap_mode(Pango.WrapMode.WORD_CHAR)
        title_label.set_lines(2)
        title_label.set_ellipsize(Pango.EllipsizeMode.END)
        title_label.add_css_class("poster-title")
        text_box.append(title_label)
        rank_label = personal_rank_link(anime.get("personal_rank"),
                                        self.on_open_personal_favorites)
        if rank_label is not None:
            text_box.append(rank_label)
        details = Gtk.Label(label=details_line, xalign=0)
        details.set_lines(1)
        details.set_ellipsize(Pango.EllipsizeMode.END)
        details.add_css_class("dim-label")
        details.add_css_class("poster-details")
        text_box.append(details)
        rating = anime.get("rating")
        if isinstance(rating, (int, float)):
            rating_label = Gtk.Label(label=f"★ {float(rating):.1f}", xalign=0)
            rating_label.add_css_class("accent")
            rating_label.add_css_class("poster-details")
            text_box.append(rating_label)
        text_width = FixedWidthBin(GRID_POSTER_W)
        text_width.set_child(text_box)

        content = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        content.set_size_request(GRID_POSTER_W, -1)
        content.append(poster)
        content.append(text_width)
        button = Gtk.Button(child=content, halign=Gtk.Align.FILL, hexpand=False)
        button.add_css_class("poster-card")
        button.set_tooltip_text(f"{title}\n{details_line}")
        title_id = int(anime["anime_id"])
        button.connect("clicked", lambda _button: self.on_open_anime(title_id))
        return button

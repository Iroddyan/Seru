"""Poster-grid page for results filtered by a metadata tag."""
from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from pathlib import Path

from .library_background import load_studio_logo, run_in_pool
from .library_cards import poster_card
from .library_data import open_repository
from .library_format import title_count
from .library_gi import Gdk, GdkPixbuf, GLib, Gtk
from .library_pages import LibraryPageBase

_HIGHLIGHT_SCROLL_ATTEMPTS = 10


class TagResultsPage(LibraryPageBase):
    """Poster grid containing every library title with a selected metadata tag."""

    def __init__(self, database_path: Path, on_open_anime: Callable[[int], None],
                 on_back: Callable[[], None],
                 on_open_personal_favorites: Callable[[], None] | None = None) -> None:
        super().__init__(database_path, on_open_anime,
                         on_open_personal_favorites=on_open_personal_favorites)
        self.tag_type = "genre"
        self.tag_value = ""
        self.highlight_title_id: int | None = None
        self._logo_generation = 0
        self._highlight_source = 0
        self._highlight_scroll_retries = 0
        self.sort_label.set_visible(False)
        self.sort_dropdown.set_visible(False)
        self.favorites_toggle.set_visible(False)
        self._build_heading(on_back)

    def _build_heading(self, on_back: Callable[[], None]) -> None:
        row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12,
                      margin_top=16, margin_start=18, margin_end=18)
        back_button = Gtk.Button(icon_name="go-previous-symbolic", tooltip_text="Back to show")
        back_button.add_css_class("circular")
        back_button.connect("clicked", lambda _button: on_back())
        row.append(back_button)
        self.tag_heading = Gtk.Label(xalign=0, hexpand=True)
        self.tag_heading.add_css_class("tag-results-title")
        row.append(self.tag_heading)
        self.tag_logo = Gtk.Picture(valign=Gtk.Align.CENTER, halign=Gtk.Align.CENTER,
                                    content_fit=Gtk.ContentFit.CONTAIN, can_shrink=False)
        self.tag_logo_well = Gtk.Box(valign=Gtk.Align.CENTER, margin_end=2)
        self.tag_logo_well.add_css_class("tag-logo-well")
        self.tag_logo_well.append(self.tag_logo)
        self.tag_logo_well.set_visible(False)
        row.append(self.tag_logo_well)
        self.prepend(row)

    def _load_studio_logo(self, name: str, generation: int) -> None:
        database_path = self.database_path

        def apply(pixbuf: GdkPixbuf.Pixbuf) -> None:
            if (self.tag_type == "studio" and self.tag_value == name
                    and self._logo_generation == generation):
                self.tag_logo.set_paintable(Gdk.Texture.new_for_pixbuf(pixbuf))
                self.tag_logo.set_size_request(pixbuf.get_width(), pixbuf.get_height())
                self.tag_logo_well.set_visible(True)

        run_in_pool(lambda: load_studio_logo(database_path, name), apply, "Studio logo lookup")

    def show_tag(self, tag_type: str, tag_value: str,
                 highlight_title_id: int | None = None) -> None:
        self.tag_type = tag_type
        self.tag_value = tag_value
        self.highlight_title_id = highlight_title_id
        self.tag_heading.set_label(
            "Ratings · Highest first" if tag_type == "rating"
            else f"{tag_type.title()}: {tag_value}"
        )
        self._logo_generation += 1
        self.tag_logo_well.set_visible(False)
        if tag_type == "studio":
            self._load_studio_logo(tag_value, self._logo_generation)
        self.scroll.get_vadjustment().set_value(0)
        self.reload_tag()

    def reload_tag(self) -> None:
        self._cancel_highlight_scroll()
        self._clear_grid()
        with open_repository(self.database_path) as repository:
            rows = repository.titles_with_metadata_tag(self.tag_type, self.tag_value)
        if not rows:
            self._show_empty(title_count(0), "No matching titles",
                             "No other titles have this tag in their cached metadata yet.")
            return
        self.content.set_visible_child_name("results")
        self.count_label.set_label(title_count(len(rows)))
        highlighted = None
        for row in rows:
            card = poster_card(row, self.on_open_anime, self.on_open_personal_favorites)
            is_highlight = (self.tag_type == "rating" and self.highlight_title_id is not None
                            and int(row["title_id"]) == self.highlight_title_id)
            if is_highlight:
                self._mark_selected(card)
            flow_child = self._append_card(card)
            if is_highlight:
                highlighted = flow_child
        if highlighted is not None:
            self._highlight_scroll_retries = 0
            self._highlight_source = GLib.timeout_add(100, self._scroll_to_highlight, highlighted)

    def _show_rows(self, rows: Sequence[Mapping[str, object]]) -> None:
        self.content.set_visible_child_name("results")
        self.count_label.set_label(title_count(len(rows)))
        for row in rows:
            self._append_card(poster_card(row, self.on_open_anime,
                                          self.on_open_personal_favorites))

    @staticmethod
    def _mark_selected(card: Gtk.Button) -> None:
        card.add_css_class("rating-highlight")
        body = card.get_child()
        if isinstance(body, Gtk.Box):
            selected = Gtk.Label(label="Selected", xalign=0)
            selected.add_css_class("rating-selected-label")
            body.append(selected)

    def _cancel_highlight_scroll(self) -> None:
        if self._highlight_source:
            GLib.source_remove(self._highlight_source)
            self._highlight_source = 0

    def _scroll_to_highlight(self, child: Gtk.Widget) -> bool:
        has_bounds, bounds = child.compute_bounds(self.poster_grid)
        adjustment = self.scroll.get_vadjustment()
        if not has_bounds or adjustment.get_page_size() <= 0:
            self._highlight_scroll_retries += 1
            if self._highlight_scroll_retries < _HIGHLIGHT_SCROLL_ATTEMPTS:
                return GLib.SOURCE_CONTINUE
        else:
            target = max(0.0, bounds.get_y() - adjustment.get_page_size() * 0.25)
            adjustment.set_value(min(target, adjustment.get_upper() - adjustment.get_page_size()))
        self._highlight_source = 0
        return GLib.SOURCE_REMOVE

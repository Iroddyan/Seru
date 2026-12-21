"""Downloads & Unwatched library page and its page-specific result layout."""
from __future__ import annotations

from collections.abc import Callable, Mapping
from pathlib import Path

from ..library.summary import movie_line, show_line
from ..config.settings import Settings, UNWATCHED_SUBFOLDERS
from .library_cards import add_gap_badge, attach_watching_menu, artwork_inset, personal_rank_link, poster_picture
from ..presentation.cards import TitleCardData
from ..presentation.wording import ALSO_IN_WATCHED
from .library_data import open_repository
from .library_format import format_size
from .library_gi import Adw, Gdk, GLib, Gtk, Pango
from .library_filter import LibraryFilterControl, filter_library_rows
from .library_style import WIDE_CARD_WIDTH, WIDE_POSTER_H, WIDE_POSTER_W
from .library_pages import _SORT_OPTIONS
from .page_header import PageHeader

_CARD_CSS = b"""
button.wide-card { border-radius: 12px; padding: 0; }
flowbox.wide-grid > flowboxchild { padding: 0; }
.wide-title { font-size: 1.15em; font-weight: 600; }
.wide-line { font-size: 1em; font-weight: 400; }
.wide-size { font-size: 0.92em; font-weight: 400; }
.in-library { background-color: alpha(@accent_bg_color, 0.35); border-radius: 999px; padding: 1px 9px; font-size: 11px; font-weight: 700; }
"""
_css_provider: Gtk.CssProvider | None = None
_AVAILABILITY_UNSET = object()


def _install_css() -> None:
    global _css_provider
    if _css_provider is not None:
        return
    display = Gdk.Display.get_default()
    if display is None:
        return
    provider = Gtk.CssProvider()
    provider.load_from_data(_CARD_CSS)
    Gtk.StyleContext.add_provider_for_display(
        display, provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION
    )
    _css_provider = provider


def wide_card(anime: Mapping[str, object], files: list[Mapping[str, object]],
              on_open: Callable[[int], None],
              on_open_personal_favorites: Callable[[], None] | None = None) -> Gtk.Button:
    """Build one horizontal poster card for a Downloads & Unwatched title."""
    _install_css()
    data = TitleCardData.from_record(anime)
    title = data.title
    unwatched = [row for row in files if row["unwatched"]]
    line = movie_line(None, files) if data.kind == "movie" else show_line(files, displayed_count=data.episode_count)
    in_library = len(unwatched) < len(files)
    size = format_size(int(anime["total_size"]))
    has_curated_anime_canon = (
        data.library_type == "anime" and data.canon_episode_count is not None
    )

    content = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=16)
    content.set_size_request(WIDE_CARD_WIDTH, -1)
    art = Gtk.AspectFrame(ratio=WIDE_POSTER_W / WIDE_POSTER_H, obey_child=False,
                          xalign=0.5, yalign=0.5, overflow=Gtk.Overflow.HIDDEN)
    art.add_css_class("poster-art")
    art.set_child(poster_picture(anime.get("artwork_path")))
    spacer = Gtk.Box()
    spacer.set_size_request(WIDE_POSTER_W, WIDE_POSTER_H)
    poster = Gtk.Overlay(halign=Gtk.Align.START, valign=Gtk.Align.START, hexpand=False)
    poster.set_child(spacer)
    poster.add_overlay(art)
    report = anime.get("coverage")
    add_gap_badge(poster, report)
    artwork_inset(poster, "poster", 8)
    content.append(poster)

    text = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8,
                   hexpand=True, valign=Gtk.Align.CENTER, margin_top=8, margin_bottom=8, margin_end=8)
    details = ((data.release_year.label, data.content_summary)
               if has_curated_anime_canon else (data.facts, line))
    for value, style in ((title, "wide-title"), *((item, "wide-line") for item in details)):
        if not value:
            continue
        char_width = 20 if style == "wide-title" else 1
        label = Gtk.Label(label=value, xalign=0, wrap=True, lines=2,
                          width_chars=char_width, max_width_chars=char_width,
                          ellipsize=Pango.EllipsizeMode.END,
                          wrap_mode=Pango.WrapMode.WORD_CHAR)
        label.add_css_class(style)
        text.append(label)
        if style == "wide-title":
            rank_label = personal_rank_link(anime.get("personal_rank"),
                                            on_open_personal_favorites)
            if rank_label is not None:
                text.append(rank_label)
    footer = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
    footer.set_size_request(-1, 20)
    size_label = Gtk.Label(label=size, xalign=0)
    size_label.add_css_class("dim-label")
    size_label.add_css_class("wide-size")
    footer.append(size_label)
    if in_library:
        tag = Gtk.Label(label=ALSO_IN_WATCHED, valign=Gtk.Align.CENTER)
        tag.add_css_class("in-library")
        footer.append(tag)
    text.append(footer)
    content.append(text)

    button = Gtk.Button(child=content, hexpand=True)
    button.add_css_class("wide-card")
    button.set_tooltip_text("\n".join(filter(None, (
        title, data.facts, line, size, report.tooltip if report else "", "Also in your watched library" if in_library else ""))))
    title_id = int(anime["anime_id"])
    button.connect("clicked", lambda _button: on_open(title_id))
    attach_watching_menu(button, title_id, (data.library_type, data.title_key))
    return button


def empty_description(settings: Settings, library_type: str,
                      available: bool | None | object = _AVAILABILITY_UNSET) -> str:
    """Explain why this library's downloads view has no matching titles."""
    folder = settings.unwatched_folder()
    if folder is None:
        return "Set an Unwatched folder in Settings to see new downloads here."
    if available is False or (available is _AVAILABILITY_UNSET and not folder.is_dir()):
        return "The unwatched folder is unavailable. Connect its drive and scan again."
    if available is None:
        return "Checking the unwatched folder…"
    names = " or ".join(UNWATCHED_SUBFOLDERS[library_type])
    return f"Nothing unwatched here. New files in the {names} subfolder appear after a scan."


class DownloadsLibraryPage(Gtk.Box):
    """Render Downloads & Unwatched results with wide poster cards."""

    def __init__(self, database_path: Path, on_open_anime: Callable[[int], None],
                 on_favorites_changed: Callable[[bool], None] | None = None,
                 on_open_personal_favorites: Callable[[], None] | None = None,
                 settings: Settings | None = None) -> None:
        super().__init__(orientation=Gtk.Orientation.VERTICAL)
        self.database_path = database_path
        self.settings = settings
        self.on_open_anime = on_open_anime
        self.on_favorites_changed = on_favorites_changed
        self.on_open_personal_favorites = on_open_personal_favorites
        self.location_id = "default"
        self.empty_description = "Set an Unwatched folder in Settings to see new downloads here."
        self.sort_key = "title"
        self.sort_direction = "asc"
        self._sort_library_id = ""
        self._filter_library_id = "default"
        self.favorites_only = False
        self._syncing_controls = False
        self._last_search = ""
        self._scroll_positions: dict[str, float] = {}
        self._last_location_id = self.location_id

        self.header = PageHeader("Library")
        controls = self.header.actions
        self.count_label = self.header.subtitle
        controls.append(Gtk.Label(label="Sort"))
        self.sort_dropdown = Gtk.DropDown(model=Gtk.StringList.new(
            [label for label, _key in _SORT_OPTIONS]
        ))
        self.sort_dropdown.update_property([Gtk.AccessibleProperty.LABEL], ["Sort titles"])
        self.sort_dropdown.connect("notify::selected", self._on_sort_changed)
        controls.append(self.sort_dropdown)
        self.direction_button = Gtk.Button(icon_name="view-sort-ascending-symbolic")
        self.direction_button.set_tooltip_text("Sort ascending")
        self.direction_button.update_property([Gtk.AccessibleProperty.LABEL], ["Sort ascending"])
        self.direction_button.connect("clicked", self._on_direction_clicked)
        controls.append(self.direction_button)
        self.filter_control = LibraryFilterControl(self._on_filters_changed)
        controls.append(self.filter_control.button)
        self.favorites_toggle = Gtk.ToggleButton(label="Favorites")
        self.favorites_toggle.set_tooltip_text("Show favorites only")
        self.favorites_toggle.connect("toggled", self._on_favorites_toggled)
        controls.append(self.favorites_toggle)
        self.append(self.header)

        self.poster_grid = Gtk.FlowBox(
            selection_mode=Gtk.SelectionMode.NONE,
            min_children_per_line=1,
            max_children_per_line=30,
            row_spacing=8,
            column_spacing=8,
            homogeneous=True,
            halign=Gtk.Align.FILL,
            hexpand=True,
            valign=Gtk.Align.START,
            margin_start=18,
            margin_end=18,
            margin_bottom=12,
        )
        self.poster_grid.add_css_class("wide-grid")
        self.scroll = Gtk.ScrolledWindow(vexpand=True, hscrollbar_policy=Gtk.PolicyType.NEVER)
        self.scroll.set_child(self.poster_grid)
        self.content = Gtk.Stack(vexpand=True)
        self.content.add_named(self.scroll, "results")
        self.empty_title = Adw.StatusPage(
            icon_name="folder-symbolic",
            title="No titles to show",
            description=self.empty_description,
        )
        self.content.add_named(self.empty_title, "empty")
        self.append(self.content)

    def reload(self, search: str = "", favorites_only: bool = False) -> None:
        """Reload this page's downloads side, preserving its scroll by library."""
        self._sync_library_preferences()
        old_location = self._last_location_id
        self._scroll_positions[old_location] = self.scroll.get_vadjustment().get_value()
        new_location = f"{self.location_id}:downloads"
        self._last_search = search
        self._clear_grid()
        self._sync_favorites_toggle(favorites_only)
        with open_repository(self.database_path) as repository:
            all_rows = repository.list_anime(
                self.location_id, "", "downloads", False, self.sort_key, self.sort_direction
            )
            self.filter_control.set_available(all_rows)
            rows = filter_library_rows(all_rows, self.filter_control.filters(), search, favorites_only)
            files = repository.card_files([int(row["anime_id"]) for row in rows])
        self._last_location_id = new_location
        if old_location != new_location:
            GLib.idle_add(self._restore_scroll_position, new_location)
        if not rows:
            filtered = bool(search.strip() or favorites_only or self.filter_control.active_facets())
            self.count_label.set_label("No matching titles" if filtered
                                        else "No titles indexed")
            if filtered:
                self.empty_title.set_title("No matching titles")
                self.empty_title.set_description(
                    "Try a different search, clear Favorites, or adjust the active filters."
                )
            else:
                self.empty_title.set_title("No titles to show")
                self.empty_title.set_description(self.empty_description)
            self.content.set_visible_child_name("empty")
            return

        self.content.set_visible_child_name("results")
        self.count_label.set_label(f"{len(rows)} title{'s' if len(rows) != 1 else ''}")
        for row in rows:
            title_id = int(row["anime_id"])
            card = wide_card(row, files.get(title_id, []), self.on_open_anime,
                             self.on_open_personal_favorites)
            self._append_card(card)

    def _clear_grid(self) -> None:
        while child := self.poster_grid.get_first_child():
            self.poster_grid.remove(child)

    def _append_card(self, card: Gtk.Button) -> Gtk.FlowBoxChild | None:
        self.poster_grid.append(card)
        child = self.poster_grid.get_last_child()
        if not isinstance(child, Gtk.FlowBoxChild):
            return None
        child.set_halign(Gtk.Align.FILL)
        child.set_hexpand(True)
        return child

    def _sync_favorites_toggle(self, active: bool) -> None:
        self._syncing_controls = True
        self.favorites_only = active
        self.favorites_toggle.set_active(active)
        self.favorites_toggle.set_label("Favorites · On" if active else "Favorites")
        self._syncing_controls = False

    def _on_sort_changed(self, dropdown: Gtk.DropDown, _pspec: object) -> None:
        if self._syncing_controls:
            return
        self.sort_key = _SORT_OPTIONS[dropdown.get_selected()][1]
        self.sort_direction = "asc" if self.sort_key == "title" else "desc"
        self._sync_direction_button()
        self._save_sort_preference()
        self.reload(self._last_search, favorites_only=self.favorites_only)

    def _on_direction_clicked(self, _button: Gtk.Button) -> None:
        self.sort_direction = "desc" if self.sort_direction == "asc" else "asc"
        self._sync_direction_button()
        self._save_sort_preference()
        self.reload(self._last_search, favorites_only=self.favorites_only)

    def _sync_direction_button(self) -> None:
        ascending = self.sort_direction == "asc"
        label = "Sort ascending" if ascending else "Sort descending"
        self.direction_button.set_icon_name(
            "view-sort-ascending-symbolic" if ascending else "view-sort-descending-symbolic"
        )
        self.direction_button.set_tooltip_text(label)
        self.direction_button.update_property([Gtk.AccessibleProperty.LABEL], [label])

    def _sync_library_preferences(self) -> None:
        library_id = self.location_id
        if library_id != self._sort_library_id:
            if self.settings is not None:
                self.sort_key, self.sort_direction = self.settings.library_sort(library_id)
            self._syncing_controls = True
            self.sort_dropdown.set_selected(next(
                (index for index, (_label, key) in enumerate(_SORT_OPTIONS) if key == self.sort_key), 0
            ))
            self._syncing_controls = False
            self._sync_direction_button()
            self._sort_library_id = library_id
        if library_id != self._filter_library_id:
            self.filter_control.reset_for_library()
            self._filter_library_id = library_id

    def _save_sort_preference(self) -> None:
        if self.settings is not None:
            self.settings.set_library_sort(self.location_id, self.sort_key, self.sort_direction)

    def _on_filters_changed(self) -> None:
        self.reload(self._last_search, favorites_only=self.favorites_only)

    def _on_favorites_toggled(self, button: Gtk.ToggleButton) -> None:
        if self._syncing_controls:
            return
        active = button.get_active()
        self.favorites_only = active
        button.set_label("Favorites · On" if active else "Favorites")
        if self.on_favorites_changed:
            self.on_favorites_changed(active)
        else:
            self.reload(self._last_search, favorites_only=active)

    def _restore_scroll_position(self, location_id: str) -> bool:
        if self._last_location_id == location_id:
            adjustment = self.scroll.get_vadjustment()
            adjustment.set_value(min(self._scroll_positions.get(location_id, 0.0),
                                     adjustment.get_upper() - adjustment.get_page_size()))
        return GLib.SOURCE_REMOVE

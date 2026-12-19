"""Shared controls and data loading for watched-library result pages."""
from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from pathlib import Path

from ..config.settings import Settings
from .library_data import open_repository
from .library_gi import Adw, GLib, Gtk
from .library_filter import LibraryFilterControl, filter_library_rows
from .page_header import PageHeader

_SORT_OPTIONS = (("Title", "title"), ("Recently Added", "recent"),
                 ("Most Episodes", "episodes"), ("Largest", "size"),
                 ("Release Year", "year"), ("Rating", "rating"),
                 ("Total Runtime", "runtime"), ("Recently Watched", "recently_watched"))


class LibraryPageBase(Gtk.Box):
    """Shared controls, query handling, and scrolling for library result pages."""

    def __init__(self, database_path: Path, on_open_anime: Callable[[int], None],
                 on_favorites_changed: Callable[[bool], None] | None = None,
                 on_open_personal_favorites: Callable[[], None] | None = None,
                 settings: Settings | None = None) -> None:
        super().__init__(orientation=Gtk.Orientation.VERTICAL)
        self.database_path, self.on_open_anime = database_path, on_open_anime
        self.settings = settings
        self.on_favorites_changed = on_favorites_changed
        self.on_open_personal_favorites = on_open_personal_favorites
        self.location_id = "default"
        self._last_location_id = self.location_id
        self._scroll_positions: dict[str, float] = {}
        self._last_search = ""
        self._last_folder_filter: str | None = None
        self._syncing_controls = False
        self.sort_key = "title"
        self.sort_direction = "asc"
        self._sort_library_id = ""
        self._filter_library_id = "default"
        self.favorites_only = False
        self.empty_description = "Choose a library folder in Settings to get started."
        self._build_controls()
        self._build_results()

    def _build_controls(self) -> None:
        self.header = PageHeader("Library")
        controls = self.header.actions
        self.controls = controls
        self.count_label = self.header.subtitle
        self.sort_label = Gtk.Label(label="Sort")
        controls.append(self.sort_label)
        self.sort_model = Gtk.StringList.new([label for label, _key in _SORT_OPTIONS])
        self.sort_dropdown = Gtk.DropDown(model=self.sort_model)
        self.sort_dropdown.update_property([Gtk.AccessibleProperty.LABEL], ["Sort titles"])
        self.sort_dropdown.set_selected(0)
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

    def _build_results(self) -> None:
        self.poster_grid = self._create_poster_grid()
        self.scroll = Gtk.ScrolledWindow(vexpand=True, hscrollbar_policy=Gtk.PolicyType.NEVER)
        self.scroll.set_child(self.poster_grid)
        self.content = Gtk.Stack(vexpand=True)
        self.content.add_named(self.scroll, "results")
        self.empty_title = Adw.StatusPage(
            icon_name="folder-symbolic",
            title="No titles to show",
            description="Rescan the library after choosing a folder with anime files.",
        )
        self.content.add_named(self.empty_title, "empty")
        self.append(self.content)

    def _create_poster_grid(self) -> Gtk.FlowBox:
        return Gtk.FlowBox(
            selection_mode=Gtk.SelectionMode.NONE,
            min_children_per_line=1,
            max_children_per_line=30,
            row_spacing=12,
            column_spacing=12,
            homogeneous=True,
            halign=Gtk.Align.FILL,
            hexpand=True,
            valign=Gtk.Align.START,
        )

    def reload(self, search: str = "", folder_filter: str | None = None,
               favorites_only: bool = False) -> None:
        self._sync_library_preferences()
        old_location = self._last_location_id
        self._scroll_positions[old_location] = self.scroll.get_vadjustment().get_value()
        # Each side of a library keeps its own scroll position.
        new_location = f"{self.location_id}:{folder_filter}"
        self._last_search = search
        self._last_folder_filter = folder_filter
        self._clear_grid()
        self._sync_favorites_toggle(favorites_only)
        with open_repository(self.database_path) as repository:
            all_rows = repository.list_anime(
                self.location_id, "", folder_filter, False, self.sort_key, self.sort_direction
            )
        self.filter_control.set_available(all_rows)
        rows = filter_library_rows(all_rows, self.filter_control.filters(), search, favorites_only)
        self._last_location_id = new_location
        if old_location != new_location:
            GLib.idle_add(self._restore_scroll_position, new_location)
        if rows:
            self._show_rows(rows)
        elif search.strip() or favorites_only or self.filter_control.active_facets():
            self._show_empty("No matching titles", "No matching titles",
                             "Try a different search, clear Favorites, or adjust the active filters.")
        else:
            self._show_empty("No titles indexed", "No titles to show", self.empty_description)

    def _clear_grid(self) -> None:
        while child := self.poster_grid.get_first_child():
            self.poster_grid.remove(child)

    def _show_rows(self, rows: Sequence[Mapping[str, object]]) -> None:
        raise NotImplementedError("Library result pages must render their own cards")

    def _show_empty(self, count_text: str, title: str, description: str) -> None:
        self.count_label.set_label(count_text)
        self.empty_title.set_title(title)
        self.empty_title.set_description(description)
        self.content.set_visible_child_name("empty")

    def _append_card(self, card: Gtk.Button) -> Gtk.FlowBoxChild | None:
        self.poster_grid.append(card)
        flow_child = self.poster_grid.get_last_child()
        if not isinstance(flow_child, Gtk.FlowBoxChild):
            return None
        flow_child.set_halign(Gtk.Align.START)
        flow_child.set_hexpand(False)
        return flow_child

    def _sync_favorites_toggle(self, active: bool) -> None:
        """Match the button to the filter without treating that as a click."""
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
        self.reload(self._last_search, self._last_folder_filter, self.favorites_only)

    def _on_direction_clicked(self, _button: Gtk.Button) -> None:
        self.sort_direction = "desc" if self.sort_direction == "asc" else "asc"
        self._sync_direction_button()
        self._save_sort_preference()
        self.reload(self._last_search, self._last_folder_filter, self.favorites_only)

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
        self.reload(self._last_search, self._last_folder_filter, self.favorites_only)

    def _on_favorites_toggled(self, button: Gtk.ToggleButton) -> None:
        if self._syncing_controls:
            return
        active = button.get_active()
        self.favorites_only = active
        button.set_label("Favorites · On" if active else "Favorites")
        if self.on_favorites_changed:
            self.on_favorites_changed(active)
        else:
            self.reload(self._last_search, self._last_folder_filter, active)

    def _restore_scroll_position(self, location_id: str) -> bool:
        if self._last_location_id == location_id:
            adjustment = self.scroll.get_vadjustment()
            adjustment.set_value(min(self._scroll_positions.get(location_id, 0.0),
                                     adjustment.get_upper() - adjustment.get_page_size()))
        return GLib.SOURCE_REMOVE

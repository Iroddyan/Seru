"""In-memory facets shared by the Watched and Downloads library pages."""
from __future__ import annotations

from collections.abc import Mapping, Sequence

from ..metadata.genre_aliases import canonical_genre, genre_key
from .library_gi import Gtk


COVERAGE = ("", "Incomplete", "Complete", "Up to date", "Unverified", "Needs review")


def _values(row: Mapping[str, object], key: str) -> list[str]:
    value = row.get(key, ())
    return [str(item) for item in value] if isinstance(value, (list, tuple, set)) else []


def filter_library_rows(rows: Sequence[Mapping[str, object]], filters: Mapping[str, object],
                        search: str = "", favorites_only: bool = False
                        ) -> list[Mapping[str, object]]:
    """Apply independent facets, search and Favorites to already loaded title rows."""
    needle = search.strip().casefold()
    genres = {genre_key(canonical_genre(value)) for value in filters.get("genres", set())}
    studios = {str(value).casefold() for value in filters.get("studios", set())}
    resolutions = {str(value).casefold() for value in filters.get("resolutions", set())}
    year_from = filters.get("year_from")
    year_to = filters.get("year_to")
    result = []
    for row in rows:
        title = str(row.get("title", ""))
        if needle and needle not in title.casefold() and needle not in str(row.get("title_key", "")).casefold():
            continue
        if favorites_only and not row.get("favorite"):
            continue
        if filters.get("coverage") and getattr(row.get("coverage"), "status", None) != filters["coverage"]:
            continue
        year_info = row.get("release_year")
        year = getattr(year_info, "value", None)
        if (year_from is not None or year_to is not None) and year is None:
            continue
        if year is not None and ((year_from is not None and int(year) < int(year_from))
                                 or (year_to is not None and int(year) > int(year_to))):
            continue
        if genres and genres.isdisjoint(genre_key(canonical_genre(value))
                                       for value in _values(row, "_filter_genres")):
            continue
        if studios and studios.isdisjoint(value.casefold() for value in _values(row, "_filter_studios")):
            continue
        if resolutions and resolutions.isdisjoint(value.casefold() for value in _values(row, "_filter_resolutions")):
            continue
        result.append(row)
    return result


class LibraryFilterControl:
    """A popover whose option search and facet matching never issue database queries."""

    _STUDIO_LIMIT = 60

    def __init__(self, on_changed) -> None:
        self.on_changed = on_changed
        self.selected_genres: set[str] = set()
        self.selected_studios: set[str] = set()
        self.selected_resolutions: set[str] = set()
        self._genre_names: dict[str, str] = {}
        self._studio_names: dict[str, str] = {}
        self._resolution_names: dict[str, str] = {}
        self._updating = False

        self.button = Gtk.MenuButton(label="Filter")
        self.button.set_tooltip_text("Filter this library")
        self.button.update_property([Gtk.AccessibleProperty.LABEL], ["Filter titles"])
        self.popover = Gtk.Popover()
        self.popover.connect("show", self._render_options)
        self.button.set_popover(self.popover)
        body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8,
                       margin_start=12, margin_end=12, margin_top=10, margin_bottom=10)
        body.set_size_request(280, -1)
        self.popover.set_child(Gtk.ScrolledWindow(
            child=body, propagate_natural_height=True, max_content_height=530,
            hscrollbar_policy=Gtk.PolicyType.NEVER))
        heading = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        heading.append(Gtk.Label(label="Filters", xalign=0, hexpand=True))
        self.clear_button = Gtk.Button(label="Clear all")
        self.clear_button.connect("clicked", lambda *_: self.clear_all())
        heading.append(self.clear_button)
        body.append(heading)

        self.coverage = Gtk.DropDown.new_from_strings(
            ["All episode coverage", "Missing episodes", *COVERAGE[2:]])
        self.coverage.update_property([Gtk.AccessibleProperty.LABEL], ["Episode coverage"])
        self.coverage.connect("notify::selected", lambda *_: self._changed())
        body.append(self.coverage)
        self._facet_box(body, "Genre")
        self.genre_options = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        body.append(self._scroller(self.genre_options, 110))

        self._facet_box(body, "Release year")
        year_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        self.year_from = self._year_entry("From")
        self.year_to = self._year_entry("To")
        year_row.append(self.year_from)
        year_row.append(Gtk.Label(label="to"))
        year_row.append(self.year_to)
        body.append(year_row)

        self._facet_box(body, "Studio")
        self.studio_search = Gtk.SearchEntry(placeholder_text="Search studios")
        self.studio_search.connect("search-changed", lambda *_: self._render_studios())
        body.append(self.studio_search)
        self.studio_status = Gtk.Label(xalign=0)
        self.studio_status.add_css_class("dim-label")
        body.append(self.studio_status)
        self.studio_options = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        studio_list = Gtk.ScrolledWindow(min_content_height=90, max_content_height=140,
                                         hscrollbar_policy=Gtk.PolicyType.NEVER,
                                         child=self.studio_options)
        body.append(studio_list)
        self._facet_box(body, "Resolution")
        self.resolution_options = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        body.append(self.resolution_options)
        self._sync_count()

    @staticmethod
    def _facet_box(parent, title: str) -> None:
        label = Gtk.Label(label=title, xalign=0)
        label.add_css_class("heading")
        parent.append(label)

    @staticmethod
    def _scroller(child, height: int) -> Gtk.ScrolledWindow:
        return Gtk.ScrolledWindow(min_content_height=height, max_content_height=height,
                                  hscrollbar_policy=Gtk.PolicyType.NEVER, child=child)

    def _year_entry(self, placeholder: str) -> Gtk.Entry:
        entry = Gtk.Entry(placeholder_text=placeholder, max_length=4, input_purpose=Gtk.InputPurpose.DIGITS)
        entry.set_width_chars(7)
        entry.connect("changed", lambda *_: self._changed())
        return entry

    @staticmethod
    def _clear(box) -> None:
        while child := box.get_first_child():
            box.remove(child)

    def _checkboxes(self, box, options: dict[str, str], selected: set[str], facet: str) -> None:
        self._clear(box)
        if not options:
            label = Gtk.Label(label="No values in this library", xalign=0)
            label.add_css_class("dim-label")
            box.append(label)
            return
        for key, label in sorted(options.items(), key=lambda pair: pair[1].casefold()):
            check = Gtk.CheckButton(label=label)
            check.set_active(key in selected)
            check.connect("toggled", self._on_option_toggled, facet, key)
            box.append(check)

    def _on_option_toggled(self, button, facet: str, key: str) -> None:
        if self._updating:
            return
        selected = getattr(self, f"selected_{facet}")
        if button.get_active():
            selected.add(key)
        else:
            selected.discard(key)
        self._changed()

    def _render_studios(self) -> None:
        # SearchEntry can deliver a delayed change after the popover closes.
        if not self.popover.get_visible():
            return
        needle = self.studio_search.get_text().strip().casefold()
        matches = {key: label for key, label in self._studio_names.items()
                   if not needle or needle in label.casefold()}
        shown = dict(list(sorted(matches.items(), key=lambda pair: pair[1].casefold()))[:self._STUDIO_LIMIT])
        # Keep selected values visible even if a search term hides them, so they can be removed.
        for key in self.selected_studios:
            if key in self._studio_names:
                shown.setdefault(key, self._studio_names[key])
        self._checkboxes(self.studio_options, shown, self.selected_studios, "studios")
        self.studio_status.set_label(
            f"Showing {len(shown)} of {len(matches)} studios" if len(matches) > self._STUDIO_LIMIT
            else f"{len(matches)} studios"
        )

    def set_available(self, rows: Sequence[Mapping[str, object]]) -> None:
        genres: dict[str, str] = {}
        studios: dict[str, str] = {}
        resolutions: dict[str, str] = {}
        for row in rows:
            for name in _values(row, "_filter_genres"):
                if name.strip():
                    canonical = canonical_genre(name)
                    genres.setdefault(genre_key(canonical), canonical)
            for name in _values(row, "_filter_studios"):
                if name.strip():
                    studios.setdefault(name.strip().casefold(), name.strip())
            for name in _values(row, "_filter_resolutions"):
                if name.strip():
                    resolutions.setdefault(name.strip().casefold(), name.strip())
        self.selected_genres = {
            genre_key(canonical_genre(name)) for name in self.selected_genres if name.strip()
        }
        self._genre_names, self._studio_names, self._resolution_names = genres, studios, resolutions
        self._genre_names.update({key: key for key in self.selected_genres if key not in self._genre_names})
        self._studio_names.update({key: key for key in self.selected_studios if key not in self._studio_names})
        self._resolution_names.update({key: key for key in self.selected_resolutions if key not in self._resolution_names})
        self._refresh_options()

    def _refresh_options(self) -> None:
        self._sync_count()
        if self.popover.get_visible():
            self._render_options(self.popover)
        else:
            # Drop outdated controls without constructing hundreds of hidden
            # checkboxes during grid reloads. Keep only the current option names.
            for box in (self.genre_options, self.resolution_options, self.studio_options):
                self._clear(box)

    def _render_options(self, _popover: Gtk.Popover) -> None:
        self._checkboxes(self.genre_options, self._genre_names, self.selected_genres, "genres")
        self._checkboxes(self.resolution_options, self._resolution_names,
                         self.selected_resolutions, "resolutions")
        self._render_studios()

    def filters(self) -> dict[str, object]:
        def year(entry):
            value = entry.get_text().strip()
            return int(value) if value.isdigit() else None
        return {"coverage": COVERAGE[self.coverage.get_selected()],
                "genres": set(self.selected_genres), "studios": set(self.selected_studios),
                "resolutions": set(self.selected_resolutions), "year_from": year(self.year_from),
                "year_to": year(self.year_to)}

    def active_facets(self) -> int:
        filters = self.filters()
        return sum((bool(filters["genres"]), filters["year_from"] is not None or filters["year_to"] is not None,
                    bool(filters["studios"]), bool(filters["resolutions"]), bool(filters["coverage"])))

    def _sync_count(self) -> None:
        count = self.active_facets()
        self.button.set_label(f"Filter · {count}" if count else "Filter")
        self.clear_button.set_sensitive(count > 0)

    def _changed(self) -> None:
        if self._updating:
            return
        self._sync_count()
        self.on_changed()

    def clear_all(self, *, notify: bool = True) -> None:
        self._updating = True
        self.coverage.set_selected(0)
        self.selected_genres.clear()
        self.selected_studios.clear()
        self.selected_resolutions.clear()
        self.year_from.set_text("")
        self.year_to.set_text("")
        self.studio_search.set_text("")
        self._updating = False
        self._refresh_options()
        if notify:
            self._changed()

    def reset_for_library(self) -> None:
        self._genre_names.clear()
        self._studio_names.clear()
        self._resolution_names.clear()
        self.clear_all(notify=False)

"""Poster-grid page for results filtered by a metadata tag."""
from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from textwrap import shorten

from ..config.settings import LIBRARY_LABELS
from ..presentation.filmography import filter_filmography, role_label
from .credits import ProfileLinks
from .library_background import load_studio_logo, run_in_daemon_thread, run_in_pool
from .card_grid import align_card_grid
from .library_cards import filmography_card, poster_card
from .library_data import open_repository
from .library_format import title_count
from .library_gi import Adw, Gdk, GdkPixbuf, GLib, Gtk
from .library_pages import LibraryPageBase
from .portraits import load_portrait, portrait_urls

_HIGHLIGHT_SCROLL_ATTEMPTS = 10
_LIBRARIES = ("", *LIBRARY_LABELS)


class TagResultsPage(LibraryPageBase):
    """Poster grid containing every library title with a selected metadata tag."""

    def __init__(self, database_path: Path, on_open_anime: Callable[[int], None],
                 on_back: Callable[[], None],
                 on_open_personal_favorites: Callable[[], None] | None = None, *,
                 on_profiles_changed: Callable[[], None] | None = None) -> None:
        super().__init__(database_path, on_open_anime,
                         on_open_personal_favorites=on_open_personal_favorites)
        self._on_profiles_changed = on_profiles_changed
        align_card_grid(self.poster_grid)
        self.poster_grid.set_margin_start(self.header.get_margin_start())
        self.poster_grid.set_margin_end(self.header.get_margin_end())
        self.tag_type = "genre"
        self.tag_value = ""
        self.highlight_title_id: int | None = None
        self._logo_generation = 0
        self._highlight_source = 0
        self._highlight_scroll_retries = 0
        self.sort_label.set_visible(False)
        self.sort_dropdown.set_visible(False)
        self.favorites_toggle.set_visible(False)
        self._person_generation = 0
        self._person_rows = []
        self._roles = []
        self._role = None
        self._build_heading(on_back)

    def _build_heading(self, on_back: Callable[[], None]) -> None:
        back_button = Gtk.Button(icon_name="go-previous-symbolic", tooltip_text="Back")
        back_button.add_css_class("circular")
        back_button.connect("clicked", lambda _button: on_back())
        self.library_filter = Gtk.DropDown.new_from_strings(["All Libraries", *LIBRARY_LABELS.values()])
        self.library_filter.set_visible(False)
        self.library_filter.update_property([Gtk.AccessibleProperty.LABEL], ["Filter by library"])
        self.library_filter.connect("notify::selected", self._filter_person)
        self.header.actions.append(self.library_filter)
        self.role_filter = Gtk.DropDown.new_from_strings(["All roles"])
        self.role_filter.set_visible(False)
        self.role_filter.update_property([Gtk.AccessibleProperty.LABEL], ["Filter by role"])
        self.role_filter.connect("notify::selected", self._filter_person)
        self.header.actions.append(self.role_filter)
        self.profiles_button = Gtk.Button(label="Linked Profiles", visible=False)
        self.profiles_button.connect("clicked", self._profiles)
        self.header.actions.append(self.profiles_button)
        self.header.actions.append(back_button)
        self.tag_heading = self.header.title
        self.portrait = Adw.Avatar(size=64, show_initials=True, visible=False,
                                   valign=Gtk.Align.CENTER, accessible_role=Gtk.AccessibleRole.PRESENTATION)
        self.header.prepend(self.portrait)
        self.tag_logo = Gtk.Picture(valign=Gtk.Align.CENTER, halign=Gtk.Align.CENTER,
                                    content_fit=Gtk.ContentFit.CONTAIN, can_shrink=False)
        self.tag_logo_well = Gtk.Box(valign=Gtk.Align.CENTER, margin_end=2)
        self.tag_logo_well.add_css_class("tag-logo-well")
        self.tag_logo_well.append(self.tag_logo)
        self.tag_logo_well.set_visible(False)
        self.header.actions.append(self.tag_logo_well)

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
                 highlight_title_id: int | None = None, *, library: str = "") -> None:
        self._role = None
        person = tag_type == "person"
        self._roles = []
        self.library_filter.set_visible(person)
        self.library_filter.set_selected(_LIBRARIES.index(library) if library in _LIBRARIES else 0)
        self.portrait.set_visible(person)
        self.portrait.set_custom_image(None)
        self.portrait.set_text("")
        self.profiles_button.set_visible(person)
        self.role_filter.set_visible(False)
        self.direction_button.set_visible(not person)
        self.filter_control.button.set_visible(not person)
        self.tag_type = tag_type
        self.tag_value = tag_value
        self.highlight_title_id = highlight_title_id
        self.tag_heading.set_label(
            "Filmography" if person else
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
        self._person_generation += 1
        self._cancel_highlight_scroll()
        self._clear_grid()
        if self.tag_type == "person":
            self._load_person()
            return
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

    def _profiles(self, *_args):
        def changed():
            if self._on_profiles_changed:
                self._on_profiles_changed()
            self.reload_tag()

        ProfileLinks(self.database_path, int(self.tag_value), changed).present(self)

    def _show_portrait(self, profiles, generation):
        self.portrait.set_custom_image(None)
        self.portrait.set_text(profiles[0]["display_name"] if profiles else "")
        urls = tuple(portrait_urls(profiles))
        if not urls:
            return

        def apply(texture):
            if generation == self._person_generation and self.tag_type == "person":
                self.portrait.set_custom_image(texture)

        run_in_daemon_thread(lambda: load_portrait(urls), apply, "Staff portrait")

    def _load_person(self):
        path, pid, generation = self.database_path, int(self.tag_value), self._person_generation
        self._roles = []
        self.profiles_button.set_sensitive(False)
        self.role_filter.set_visible(False)
        self.content.set_visible_child_name("results")
        self.count_label.set_label("Loading filmography…")

        def load():
            with open_repository(path) as repo:
                return repo.person_profiles(pid), repo.filmography(pid)

        def apply(result):
            if generation != self._person_generation:
                return
            profiles, self._person_rows = result
            self.profiles_button.set_sensitive(bool(profiles))
            self._show_portrait(profiles, generation)
            if profiles:
                self.tag_heading.set_label(profiles[0]["display_name"])
            self._sources = " · ".join("AniList" if p["provider"] == "anilist" else "TMDB"
                                       for p in profiles)
            roles = {role for row in self._person_rows for role in row["credit_roles"]}
            choices = [None, *sorted(roles, key=role_label)]
            labels = [shorten(role_label(role), width=36, placeholder="…") for role in choices[1:]]
            self.role_filter.set_model(Gtk.StringList.new(["All roles", *labels]))
            self.role_filter.set_selected(choices.index(self._role) if self._role in choices else 0)
            self._roles = choices
            self.role_filter.set_visible(len(roles) > 1)
            self._filter_person()

        run_in_pool(load, apply, "Local filmography")

    def _filter_person(self, *_args):
        index = self.role_filter.get_selected()
        if self.tag_type != "person" or index >= len(self._roles):
            return
        self._role = self._roles[index]
        library = _LIBRARIES[self.library_filter.get_selected()]
        rows = filter_filmography(self._person_rows, library, self._role)
        self._clear_grid()
        self.scroll.get_vadjustment().set_value(0)
        if not rows:
            if self._person_rows:
                self._show_empty(title_count(0), "No matching titles",
                                 "Try All Libraries or change the role filter.")
            else:
                self._show_empty(title_count(0), "No local titles",
                                 "Run Update Details to find credits on matched titles.")
            return
        self.content.set_visible_child_name("results")
        self.count_label.set_label(f"{title_count(len(rows))} · {self._sources}")
        for row in rows:
            self._append_card(filmography_card(row, self.on_open_anime, self._role))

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

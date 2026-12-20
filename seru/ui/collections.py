"""Cached movie collections and durable user-created collection editing."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
from typing import Callable

import gi
gi.require_version("Adw", "1")
gi.require_version("Gtk", "4.0")
from gi.repository import Adw, GLib, Gtk, Pango

from ..database.collections import collection_member_ref, title_member_ref
from ..database.repository import LibraryRepository
from .card_grid import align_card_grid
from .collection_cover import collection_cover, collection_facts
from .library_cards import artwork_inset, poster_card
from .library_style import GRID_POSTER_H, GRID_POSTER_W, install_detail_css
from .page_header import PageHeader

_WORKERS = ThreadPoolExecutor(max_workers=1, thread_name_prefix="SeruCollections")


class CollectionsPage(Gtk.Box):
    def __init__(self, database_path: Path, *, on_open_title: Callable[[int], None],
                 on_continue: Callable[[dict[str, object]], None]) -> None:
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        self.database_path = database_path
        self.on_open_title = on_open_title
        self.on_continue = on_continue
        self._generation = 0
        self._search = ""
        self._show_hidden = False
        self._catalog: dict[str, object] = {"collections": [], "manual": [], "automatic": []}
        self._detail_ref: str | None = None
        self._catalog_loaded = False
        self._pending_add_identity: tuple[str, str] | None = None
        self._session_state: object | None = None
        self._window_active = True

        self.header = PageHeader("Collections")
        self.count_label = self.header.subtitle
        self.new_button = Gtk.Button(label="New Collection", icon_name="list-add-symbolic")
        self.new_button.connect("clicked", self._new_collection)
        self.header.actions.append(self.new_button)
        self.hidden_toggle = Gtk.CheckButton(label="Show hidden")
        self.hidden_toggle.connect("toggled", self._on_hidden_toggled)
        self.header.actions.append(self.hidden_toggle)
        self.append(self.header)

        self.grid = Gtk.FlowBox(selection_mode=Gtk.SelectionMode.NONE,
                                min_children_per_line=1, max_children_per_line=30,
                                row_spacing=12, column_spacing=12, homogeneous=True,
                                margin_start=20, margin_end=20, margin_bottom=24,
                                halign=Gtk.Align.FILL, hexpand=True, valign=Gtk.Align.START)
        align_card_grid(self.grid)
        self.results_scroll = Gtk.ScrolledWindow(vexpand=True, hscrollbar_policy=Gtk.PolicyType.NEVER)
        self.results_scroll.set_child(self.grid)
        self.empty = Adw.StatusPage(icon_name="folder-symbolic", title="No collections yet",
                                    description="Cached movie groups appear here. Create a collection to organize titles.")
        self.error = Adw.StatusPage(icon_name="dialog-warning-symbolic",
                                    title="Collections could not be loaded")
        self.content = Gtk.Stack(vexpand=True)
        self.content.add_named(self.results_scroll, "results")
        self.content.add_named(self.empty, "empty")
        self.content.add_named(self.error, "error")
        self.append(self.content)

    def set_playback_snapshot(self, snapshot: object | None, *, window_active: bool) -> None:
        self._session_state = snapshot
        self._window_active = window_active

    def set_search(self, search: str) -> None:
        self._search = search
        if self._catalog_loaded and self._detail_ref is None:
            self._show_catalog(self._generation, self._catalog, None)

    def reload(self, search: str = "") -> None:
        self._search = search
        self._generation += 1
        generation = self._generation
        session_state = self._session_state
        window_active = self._window_active
        self.count_label.set_label("Loading collections…")

        def work() -> None:
            repository = LibraryRepository(self.database_path)
            try:
                catalog, error = repository.collection_catalog(
                    session_state=session_state, window_active=window_active), None
            except Exception as caught:  # show recoverable database or cache errors in the page
                catalog, error = {}, str(caught)
            finally:
                repository.close()
            GLib.idle_add(self._show_catalog, generation, catalog, error)

        _WORKERS.submit(work)

    def _show_catalog(self, generation: int, catalog: dict[str, object],
                      error: str | None) -> bool:
        if generation != self._generation:
            return GLib.SOURCE_REMOVE
        if error:
            self._restore_main_stack()
            self.error.set_description(error)
            self.count_label.set_label("Unable to load collections")
            self.content.set_visible_child_name("error")
            return GLib.SOURCE_REMOVE
        self._catalog = catalog
        self._catalog_loaded = True
        if self._pending_add_identity is not None:
            identity, self._pending_add_identity = self._pending_add_identity, None
            self.open_add_title_dialog(identity)
        if self._detail_ref is not None:
            detail = self._find_collection(self._detail_ref)
            if detail is not None:
                self._show_detail(detail)
                return GLib.SOURCE_REMOVE
            self._detail_ref = None
        self._restore_main_stack()
        while child := self.grid.get_first_child():
            self.grid.remove(child)
        needle = self._search.strip().casefold()
        values = [value for value in catalog["collections"]
                  if (self._show_hidden or not value.get("hidden"))
                  and (not needle or needle in str(value["name"]).casefold())]
        values.sort(key=lambda value: str(value["name"]).casefold())
        self.count_label.set_label(f"{len(values)} collections")
        if not values:
            self.empty.set_title("No matching collections" if needle else "No collections yet")
            self.content.set_visible_child_name("empty")
            return GLib.SOURCE_REMOVE
        self.content.set_visible_child_name("results")
        for value in values:
            self.grid.append(self._collection_card(value))
        return GLib.SOURCE_REMOVE

    def _find_collection(self, ref: str) -> dict[str, object] | None:
        return next((value for value in self._catalog.get("collections", [])
                     if value.get("ref") == ref), None)

    def _collection_card(self, value: dict[str, object]) -> Gtk.Widget:
        """A cover-only card (title and facts sit on the art); options float over the corner on hover."""
        install_detail_css()
        cover = collection_cover(value, GRID_POSTER_W, GRID_POSTER_H)
        artwork_inset(cover, "poster")
        card_content = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        card_content.append(cover)
        button = Gtk.Button(child=card_content, halign=Gtk.Align.FILL, hexpand=False)
        button.add_css_class("poster-card")
        # Long names are cut to two lines on the cover; the tooltip always carries the whole name.
        button.set_tooltip_text(f"{value['name']}\n" + " · ".join(collection_facts(value)))
        button.connect("clicked", lambda _button, ref=value["ref"]: self.open_collection(str(ref)))

        # The menu is a sibling overlay, not a child of the card button: nested buttons
        # would fight over clicks. Same hover-reveal pattern as the Watching page.
        menu = Gtk.MenuButton(icon_name="view-more-symbolic", halign=Gtk.Align.END,
                              valign=Gtk.Align.START, margin_top=14, margin_end=14,
                              tooltip_text="Collection options")
        menu.add_css_class("watching-menu")
        menu.add_css_class("osd")
        menu.add_css_class("circular")
        menu.update_property([Gtk.AccessibleProperty.LABEL], ["Collection options"])
        popover = Gtk.Popover()
        actions = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4, margin_top=6,
                          margin_bottom=6, margin_start=6, margin_end=6)
        rename = Gtk.Button(label="Rename")
        rename.add_css_class("flat")
        rename.connect("clicked", lambda _b, item=value: (popover.popdown(), self._rename(item)))
        actions.append(rename)
        hide = Gtk.Button(label="Show" if value.get("hidden") else "Hide")
        hide.add_css_class("flat")
        hide.connect("clicked", lambda _b, item=value: (popover.popdown(), self._set_hidden(item)))
        actions.append(hide)
        popover.set_child(actions)
        menu.set_popover(popover)

        container = Gtk.Overlay(child=button, halign=Gtk.Align.FILL, valign=Gtk.Align.FILL,
                                hexpand=True)
        container.add_css_class("watching-card")  # reveals .watching-menu on hover or focus
        container.add_overlay(menu)
        return container

    def open_collection(self, ref: str) -> None:
        self._detail_ref = ref
        value = self._find_collection(ref)
        if value is not None:
            self._show_detail(value)

    def _show_detail(self, value: dict[str, object]) -> None:
        self._detail_ref = str(value["ref"])
        self.count_label.set_label(f"{len(self._catalog.get('collections', []))} collections")
        while child := self.content.get_first_child():
            self.content.remove(child)
        page = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        toolbar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10,
                          margin_top=16, margin_start=20, margin_end=20, margin_bottom=8)
        back = Gtk.Button(icon_name="go-previous-symbolic", tooltip_text="Back to Collections")
        back.connect("clicked", self._back_to_grid)
        toolbar.append(back)
        labels = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2, hexpand=True)
        name = Gtk.Label(label=str(value["name"]), xalign=0, ellipsize=Pango.EllipsizeMode.END)
        name.add_css_class("title-2")
        films = list(value.get("films", []))
        subtitle = Gtk.Label(label=f"{len(films)} films · {value.get('watched_count', 0)} of {len(films)} watched",
                             xalign=0)
        subtitle.add_css_class("dim-label")
        labels.append(name)
        labels.append(subtitle)
        toolbar.append(labels)
        ordered_films = ([film for section in value.get("sections", []) for film in section["films"]]
                         + list(value.get("loose", []))) if value["kind"] == "manual" else films
        next_film = next((film for film in ordered_films
                          if film.get("watch_state") != "Watched"
                          and getattr(film.get("next_action"), "primary", None) is not None), None)
        continue_button = Gtk.Button(label="Continue", icon_name="media-playback-start-symbolic")
        continue_button.set_sensitive(next_film is not None)
        if next_film:
            continue_button.connect("clicked", lambda _b, film=next_film: self.on_continue(film))
        toolbar.append(continue_button)
        if value["kind"] == "manual":
            manage = Gtk.Button(label="Add Titles…", icon_name="list-add-symbolic")
            manage.connect("clicked", lambda _b, collection=value: self._edit_members(collection))
            toolbar.append(manage)
        page.append(toolbar)

        body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12,
                       margin_bottom=24)

        def append_films(items: list[dict[str, object]]) -> None:
            if not items:
                return
            grid = Gtk.FlowBox(selection_mode=Gtk.SelectionMode.NONE, min_children_per_line=2,
                               max_children_per_line=8, row_spacing=14, column_spacing=14,
                               homogeneous=True, margin_start=20, margin_end=20,
                               halign=Gtk.Align.FILL, hexpand=True, valign=Gtk.Align.START)
            align_card_grid(grid)
            for film in items:
                grid.append(self._film_card(film))
            body.append(grid)

        if value["kind"] == "manual" and value.get("sections"):
            for section in value["sections"]:
                heading = Gtk.Label(label=f"{section['name']} · {section['count']} films · "
                                    f"{section['watched_count']} watched", xalign=0,
                                    margin_top=12, margin_start=20)
                heading.add_css_class("title-3")
                body.append(heading)
                append_films(section.get("films", []))
            if value.get("loose"):
                heading = Gtk.Label(label="Other films", xalign=0, margin_top=12, margin_start=20)
                heading.add_css_class("title-3")
                body.append(heading)
                append_films(value["loose"])
        else:
            append_films(films)
        if not films:
            empty = Adw.StatusPage(icon_name="video-x-generic-symbolic", title="No available films",
                                   description="Add indexed movie titles or groups to this collection.")
            body.append(empty)
        scroll = Gtk.ScrolledWindow(vexpand=True, hscrollbar_policy=Gtk.PolicyType.NEVER)
        scroll.set_child(body)
        page.append(scroll)
        self.content.add_named(page, "detail")
        self.content.set_visible_child_name("detail")

    def _film_card(self, film: dict[str, object]) -> Gtk.Widget:
        return poster_card(film, self.on_open_title,
                           captions=(str(film.get("watch_state") or "Unwatched"),), fill=True)

    def _back_to_grid(self, _button: Gtk.Button) -> None:
        self._detail_ref = None
        self._restore_main_stack()
        self.reload(self._search)

    def _restore_main_stack(self) -> None:
        if self.content.get_child_by_name("results") is None:
            self.content.add_named(self.results_scroll, "results")
        if self.content.get_child_by_name("empty") is None:
            self.content.add_named(self.empty, "empty")
        if self.content.get_child_by_name("error") is None:
            self.content.add_named(self.error, "error")

    def _new_collection(self, _button: Gtk.Button) -> None:
        self._prompt("New collection", "Collection name", "Create", self._create_collection)

    def _rename(self, value: dict[str, object]) -> None:
        self._prompt("Rename collection", "Collection name", "Save",
                     lambda name: self._save_name(value, name), initial=str(value["name"]))

    def _prompt(self, title: str, placeholder: str, accept: str,
                callback: Callable[[str], None], *, initial: str = "") -> None:
        dialog = Gtk.Window(title=title, transient_for=self.get_root(), modal=True,
                            default_width=380, resizable=False)
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=14,
                      margin_top=18, margin_bottom=18, margin_start=18, margin_end=18)
        entry = Gtk.Entry(placeholder_text=placeholder, text=initial)
        entry.set_activates_default(True)
        box.append(entry)
        error = Gtk.Label(xalign=0, wrap=True)
        error.add_css_class("error")
        box.append(error)
        buttons = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8,
                          halign=Gtk.Align.END)
        cancel = Gtk.Button(label="Cancel")
        cancel.connect("clicked", lambda _b: dialog.close())
        save = Gtk.Button(label=accept)
        save.add_css_class("suggested-action")
        buttons.append(cancel)
        buttons.append(save)
        box.append(buttons)
        dialog.set_child(box)

        def submit(_button: Gtk.Button | None = None) -> None:
            try:
                callback(entry.get_text())
                dialog.close()
            except Exception as caught:
                error.set_label(str(caught))
        save.connect("clicked", submit)
        entry.connect("activate", lambda _entry: submit())
        dialog.present()
        entry.grab_focus()

    def _create_collection(self, name: str) -> None:
        repository = LibraryRepository(self.database_path)
        try:
            collection_id = repository.create_collection(name)
        finally:
            repository.close()
        self._detail_ref = collection_member_ref("manual", collection_id)
        self.reload(self._search)

    def _save_name(self, value: dict[str, object], name: str) -> None:
        repository = LibraryRepository(self.database_path)
        try:
            if value["kind"] == "manual":
                repository.rename_manual_collection(int(value["id"]), name)
            else:
                repository.set_collection_override(str(value["tmdb_id"]), custom_name=name)
        finally:
            repository.close()
        self.reload(self._search)

    def _set_hidden(self, value: dict[str, object]) -> None:
        repository = LibraryRepository(self.database_path)
        try:
            hidden = not bool(value.get("hidden"))
            if value["kind"] == "manual":
                repository.set_manual_collection_hidden(int(value["id"]), hidden)
            else:
                repository.set_collection_override(str(value["tmdb_id"]), hidden=hidden)
        finally:
            repository.close()
        self.reload(self._search)

    def _on_hidden_toggled(self, button: Gtk.CheckButton) -> None:
        self._show_hidden = button.get_active()
        self.reload(self._search)

    def _edit_members(self, collection: dict[str, object]) -> None:
        catalog = self._catalog
        existing = {(member_type, ref) for member_type, ref, _item in collection.get("members", [])}
        candidates: list[tuple[str, str, str]] = []
        for film in catalog.get("title_lookup", {}).values():
            identity = tuple(film["identity"])
            candidates.append(("title", title_member_ref(*identity), str(film["title"])))
        for group in catalog.get("automatic", []):
            candidates.append(("collection", str(group["ref"]),
                               f"Collection · {group['name']} ({group['count']})"))
        for group in catalog.get("manual", []):
            if int(group["id"]) != int(collection["id"]):
                candidates.append(("collection", str(group["ref"]),
                                   f"Collection · {group['name']} ({group['count']})"))
        candidate_keys = {(member_type, ref) for member_type, ref, _label in candidates}
        for member_type, ref in existing - candidate_keys:
            if member_type == "title":
                try:
                    library_type, title_key = json.loads(ref)
                    label = f"Unavailable film · {title_key} ({library_type})"
                except (TypeError, ValueError):
                    label = f"Unavailable film · {ref}"
            else:
                label = f"Unavailable collection · {ref}"
            candidates.append((member_type, ref, label))
        candidates.sort(key=lambda item: item[2].casefold())
        self._multi_select("Edit collection", candidates, existing,
                           lambda selected: self._save_members(collection, selected))

    def _multi_select(self, title: str, candidates: list[tuple[str, str, str]],
                      selected: set[tuple[str, str]],
                      callback: Callable[[set[tuple[str, str]]], None]) -> None:
        dialog = Gtk.Window(title=title, transient_for=self.get_root(), modal=True,
                            default_width=520, default_height=620)
        root = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8,
                       margin_top=12, margin_bottom=12, margin_start=12, margin_end=12)
        search = Gtk.SearchEntry(placeholder_text="Search titles and collections…")
        root.append(search)
        list_box = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE)
        list_box.add_css_class("boxed-list")
        buttons_by_key: dict[tuple[str, str], Gtk.CheckButton] = {}
        labels_by_row: dict[Gtk.ListBoxRow, str] = {}
        for member_type, member_ref, label in candidates:
            row = Gtk.ListBoxRow(activatable=False, selectable=False)
            button = Gtk.CheckButton(label=label, active=(member_type, member_ref) in selected,
                                     hexpand=True, margin_start=8, margin_end=8,
                                     margin_top=6, margin_bottom=6)
            row.set_child(button)
            list_box.append(row)
            buttons_by_key[(member_type, member_ref)] = button
            labels_by_row[row] = label.casefold()
        scroll = Gtk.ScrolledWindow(vexpand=True)
        scroll.set_child(list_box)
        root.append(scroll)
        error = Gtk.Label(xalign=0, wrap=True)
        error.add_css_class("error")
        root.append(error)
        buttons = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8,
                          halign=Gtk.Align.END)
        cancel = Gtk.Button(label="Cancel")
        cancel.connect("clicked", lambda _b: dialog.close())
        save = Gtk.Button(label="Save")
        save.add_css_class("suggested-action")
        buttons.append(cancel)
        buttons.append(save)
        root.append(buttons)
        dialog.set_child(root)

        def filter_rows(entry: Gtk.SearchEntry) -> None:
            needle = entry.get_text().strip().casefold()
            child = list_box.get_first_child()
            while child:
                child.set_visible(needle in labels_by_row.get(child, ""))
                child = child.get_next_sibling()
        search.connect("search-changed", filter_rows)

        def submit(_button: Gtk.Button) -> None:
            values = {key for key, button in buttons_by_key.items() if button.get_active()}
            try:
                callback(values)
                dialog.close()
            except Exception as caught:
                error.set_label(str(caught))
        save.connect("clicked", submit)
        dialog.present()

    def _save_members(self, collection: dict[str, object],
                      selected: set[tuple[str, str]]) -> None:
        collection_id = int(collection["id"])
        repository = LibraryRepository(self.database_path)
        try:
            repository.replace_collection_members(collection_id, sorted(selected))
        finally:
            repository.close()
        self.reload(self._search)

    def open_add_title_dialog(self, identity: tuple[str, str]) -> None:
        if not self._catalog_loaded:
            self._pending_add_identity = identity
            self.reload(self._search)
            return
        manual = list(self._catalog.get("manual", []))
        if not manual:
            self._prompt("Create a collection", "Collection name", "Create",
                         lambda name: self._create_then_add(name, identity))
            return
        ref = title_member_ref(*identity)
        existing: set[tuple[str, str]] = set()
        for collection in manual:
            if any(member_type == "title" and member_ref == ref
                   for member_type, member_ref, _item in collection.get("members", [])):
                existing.add(("collection", str(collection["id"])))
        candidates = [("collection", str(value["id"]), str(value["name"])) for value in manual]
        self._multi_select("Add to collection", candidates, existing,
                           lambda chosen: self._add_title_to_collections(identity, chosen))

    def _add_title_to_collections(self, identity: tuple[str, str],
                                  selected: set[tuple[str, str]]) -> None:
        repository = LibraryRepository(self.database_path)
        try:
            repository.replace_title_collection_memberships(
                identity, [int(value) for _kind, value in selected])
        finally:
            repository.close()
        self.reload(self._search)

    def _create_then_add(self, name: str, identity: tuple[str, str]) -> None:
        repository = LibraryRepository(self.database_path)
        try:
            repository.create_collection_with_title(name, identity)
        finally:
            repository.close()
        self.reload(self._search)

    def stop(self) -> None:
        self._generation += 1

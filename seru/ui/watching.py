"""Playback-based Watching overview and optional Up Next title picker."""
from __future__ import annotations

from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from ..config.settings import LIBRARY_LABELS, LIBRARY_TYPES
from ..presentation.cards import TitleCardData
from ..presentation.watch_state import next_action
from ..presentation.wording import ACTIONS
from .library_gi import Adw, GLib, Gtk, Pango
from .card_grid import align_card_grid
from .library_cards import unavailable_title_card
from .library_data import open_repository
from .playback_progress import progress_caption, in_progress
from .page_header import PageHeader
from .continue_card import ContinueCard, continue_tile_slot


WATCHING_WORKERS = ThreadPoolExecutor(max_workers=2, thread_name_prefix="SeruWatching")


def _recent_progress_key(entry):
    progress = entry.get("progress") or {}
    observed = bool(progress.get("completed") or (progress.get("position_ms") or 0) > 0)
    return observed, progress.get("updated_at", "")


def watching_task(database_path: Path, work: Callable, done: Callable) -> None:
    """Run Watching database reads on a pool separate from metadata and artwork."""
    def run():
        try:
            with open_repository(database_path) as repository:
                result, error = work(repository), None
        except Exception as exc:
            result = None
            error = str(exc)
        try:
            GLib.idle_add(lambda: (done(result, error), GLib.SOURCE_REMOVE)[1])
        except Exception:
            # A closing GTK main loop must not strand the dedicated worker.
            return
    return WATCHING_WORKERS.submit(run)


def _clear(box):
    while child := box.get_first_child():
        box.remove(child)


class WatchingPicker(Adw.Dialog):
    def __init__(self, database_path: Path, on_changed: Callable[[], None],
                 *, watching_id: str | None = None) -> None:
        super().__init__(title="Relink Title" if watching_id else "Save for Up Next", content_width=620, content_height=620)
        self.database_path, self.on_changed, self.watching_id = database_path, on_changed, watching_id
        self.records = []
        self.busy = False
        self._closing = False
        self.connect("closed", lambda *_: setattr(self, "_closing", True))
        body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12,
                       margin_start=18, margin_end=18, margin_top=12, margin_bottom=18)
        self.search = Gtk.SearchEntry(placeholder_text="Search All Libraries")
        self.search.connect("search-changed", lambda *_: self._fill())
        body.append(self.search)
        self.status = Gtk.Label(label="Loading titles…", wrap=True, xalign=0)
        self.status.add_css_class("dim-label")
        body.append(self.status)
        self.rows = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE)
        self.rows.add_css_class("boxed-list")
        scroll = Gtk.ScrolledWindow(vexpand=True, hscrollbar_policy=Gtk.PolicyType.NEVER, child=self.rows)
        body.append(scroll)
        view = Adw.ToolbarView(content=body)
        view.add_top_bar(Adw.HeaderBar())
        self.set_child(view)
        watching_task(database_path, lambda repo: repo._title_cards(), self._loaded)

    def close(self):
        if not self._closing:
            self._closing = True
            super().close()

    def _loaded(self, records, error):
        if self._closing:
            return
        if error:
            self.status.set_label(f"Could not load titles: {error}")
            return
        self.records = records
        self._fill()

    def _fill(self):
        _clear(self.rows)
        needle = self.search.get_text().strip().casefold()
        found = [record for record in self.records
                 if not needle or needle in str(record["title"]).casefold()
                 or needle in str(record["title_key"]).casefold()]
        self.status.set_label("No matching titles" if not found else
                              "All matching titles are already saved for Up Next." if all(record.get("watching") for record in found) else
                              (f"Showing 200 of {len(found)} titles. Refine the search." if len(found) > 200 else
                               "Choose the title to reconnect." if self.watching_id else "Save titles from any library for Up Next."))
        for record in found[:200]:
            data = TitleCardData.from_record(record)
            row = Adw.ActionRow(title=data.title, subtitle=f"{data.facts} · {LIBRARY_LABELS[data.library_type]}")
            row.set_use_markup(False)
            row.set_title_lines(2)
            row.set_subtitle_lines(2)
            button = Gtk.Button(label="Saved" if record.get("watching") else "Relink" if self.watching_id else "Save",
                                valign=Gtk.Align.CENTER)
            button.set_sensitive(not record.get("watching") and not self.busy)
            button.set_tooltip_text(ACTIONS["add_to_watching"] if not self.watching_id else "Relink Title")
            button.connect("clicked", lambda _button, item=record: self._choose(item))
            row.add_suffix(button)
            self.rows.append(row)

    def _choose(self, record):
        if self.busy:
            return
        self.busy = True
        self.search.set_sensitive(False)
        self.rows.set_sensitive(False)
        def done(_result, error):
            self.busy = False
            self.search.set_sensitive(True)
            self.rows.set_sensitive(True)
            if error:
                self.status.set_label(f"Could not update Watching: {error}")
                return
            record["watching"] = True
            self.on_changed()
            if self._closing:
                return
            if self.watching_id:
                self.close()
            else:
                self._fill()
        watching_task(self.database_path,
                      lambda repo: repo.relink_watching(self.watching_id, int(record["title_id"]),
                                                       expected_identity=(record["library_type"], record["title_key"]))
                      if self.watching_id else repo.set_watching(int(record["title_id"]), True,
                                             expected_identity=(record["library_type"], record["title_key"])), done)


class WatchingPage(Gtk.Box):
    def __init__(self, database_path: Path, on_open: Callable, on_open_personal_favorites: Callable | None = None,
                 *, on_resume: Callable | None = None):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        self.database_path, self.on_open = database_path, on_open
        self.on_open_personal_favorites = on_open_personal_favorites
        self.on_resume = on_resume
        self.records, self.search_text = [], ""
        self._generation = 0
        self._closed = False
        self._busy_ids = set()
        self._loading_timeout = 0
        self._session_state = None
        self._window_active = True
        self._visible_tiles = {}
        self.sort_direction = "desc"
        self.header = PageHeader("Watching", "Your playback progress and titles saved for Up Next.")
        refresh = Gtk.Button(icon_name="view-refresh-symbolic", tooltip_text="Refresh Watching")
        refresh.connect("clicked", lambda *_: self.reload())
        self.header.actions.append(refresh)
        self.add_button = Gtk.Button(label="Save for Up Next…")
        self.add_button.add_css_class("suggested-action")
        self.add_button.connect("clicked", lambda *_: self.open_picker())
        self.header.actions.append(self.add_button)
        self.append(self.header)
        controls = Gtk.FlowBox(selection_mode=Gtk.SelectionMode.NONE, homogeneous=False,
                               min_children_per_line=1, max_children_per_line=4,
                               column_spacing=12, row_spacing=8, margin_start=14, margin_end=14)
        self.library_filter = Gtk.DropDown.new_from_strings(["All Libraries", *[LIBRARY_LABELS[key] for key in LIBRARY_TYPES]])
        self.availability_filter = Gtk.DropDown.new_from_strings(["All Titles", "Available", "Unavailable"])
        self.sort = Gtk.DropDown.new_from_strings(["Continue Order", "Title", "Recently Watched"])
        for label, widget in (("Library", self.library_filter), ("Availability", self.availability_filter)):
            box = Gtk.Box(spacing=8)
            box.append(Gtk.Label(label=label))
            box.append(widget)
            widget.update_property([Gtk.AccessibleProperty.LABEL], [label])
            controls.append(box)
            widget.connect("notify::selected", lambda *_: self._fill())
        sort_box = Gtk.Box(spacing=8)
        sort_box.append(Gtk.Label(label="Sort"))
        sort_box.append(self.sort)
        self.sort.update_property([Gtk.AccessibleProperty.LABEL], ["Sort titles"])
        self.sort.connect("notify::selected", self._on_sort_changed)
        self.direction_button = Gtk.Button(icon_name="view-sort-descending-symbolic")
        self.direction_button.set_tooltip_text("Sort descending")
        self.direction_button.update_property([Gtk.AccessibleProperty.LABEL], ["Sort descending"])
        self.direction_button.connect("clicked", self._on_direction_clicked)
        sort_box.append(self.direction_button)
        controls.append(sort_box)
        self.progress_filter = Gtk.ToggleButton(label="In Progress")
        self.progress_filter.set_tooltip_text("Titles with an incomplete saved playback position, including unavailable files")
        self.progress_filter.connect("toggled", lambda *_: self._fill())
        controls.append(self.progress_filter)
        self.append(controls)
        self.status = Gtk.Label(xalign=0, wrap=True, margin_start=18, margin_end=18)
        self.status.add_css_class("dim-label")
        status_row = Gtk.Box(spacing=8, margin_start=18, margin_end=18)
        status_row.append(self.status)
        self.retry_button = Gtk.Button(label="Retry", valign=Gtk.Align.CENTER)
        self.retry_button.set_visible(False)
        self.retry_button.connect("clicked", lambda *_: self.reload())
        status_row.append(self.retry_button)
        self.append(status_row)

        def make_grid():
            grid = Gtk.FlowBox(selection_mode=Gtk.SelectionMode.NONE, homogeneous=True,
                               min_children_per_line=1, max_children_per_line=4,
                               row_spacing=18, column_spacing=18, valign=Gtk.Align.START,
                               margin_start=18, margin_end=18, margin_top=6, margin_bottom=18)
            align_card_grid(grid)
            grid.add_css_class("favorites-flat")
            return grid

        results = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        self.grid = make_grid()
        self.finished_heading = Gtk.Label(label="Finished", xalign=0, margin_start=18)
        self.finished_heading.add_css_class("title-2")
        self.finished_grid = make_grid()
        results.append(self.grid)
        results.append(self.finished_heading)
        results.append(self.finished_grid)
        self.empty = Adw.StatusPage(title="Nothing in Watching", icon_name="view-list-symbolic",
                                   description="Titles you play from Seru appear here automatically. You can also save titles for Up Next.")
        self.content = Gtk.Stack(vexpand=True, hhomogeneous=False, vhomogeneous=False)
        self.content.add_named(self.empty, "empty")
        self.content.add_named(Gtk.ScrolledWindow(child=results, hscrollbar_policy=Gtk.PolicyType.NEVER), "results")
        self.append(self.content)

    def open_picker(self, watching_id: str | None = None):
        self.picker = WatchingPicker(self.database_path, self.reload, watching_id=watching_id)
        self.picker.present(self)

    def set_search(self, text: str):
        self.search_text = text
        self._fill()

    def stop(self):
        self._closed = True
        self._generation += 1
        if self._loading_timeout:
            GLib.source_remove(self._loading_timeout)
            self._loading_timeout = 0
        if hasattr(self, "picker"):
            self.picker.close()

    def set_playback_snapshot(self, snapshot, *, window_active: bool | None = None,
                              refresh: bool = True) -> None:
        def active_identity(state):
            return getattr(state, 'title_ref', None) if getattr(state, 'state', None) in {'playing', 'paused'} else None
        previous_identity = active_identity(self._session_state)
        new_identity = active_identity(snapshot)
        self._session_state = snapshot
        if window_active is not None:
            self._window_active = bool(window_active)
        if refresh and not self._closed:
            if previous_identity != new_identity and getattr(snapshot, 'state', None) != 'ended':
                # A newly started title may not yet have durable progress; one
                # background read adds it without rebuilding on every tick.
                self.reload()
                return
            for entry in self.records:
                data = entry["snapshot"]
                entry["next_action"] = next_action(data, entry.get("watch_files", ()),
                                                   entry.get("progress"), self._session_state,
                                                   window_active=self._window_active)
                identity = (data['library_type'], data['title_key'])
                tile = self._visible_tiles.get(identity)
                if tile is not None:
                    self._update_tile(entry, tile)

    def reload(self):
        if self._closed:
            return
        self._generation += 1
        generation = self._generation
        self.status.set_label("Loading Watching…")
        self.retry_button.set_visible(False)
        if self._loading_timeout:
            GLib.source_remove(self._loading_timeout)
        self._loading_timeout = GLib.timeout_add_seconds(10, self._watching_timed_out, generation)
        def done(records, error):
            if generation != self._generation:
                return
            try:
                if error:
                    self.status.set_label(f"Could not load Watching: {error}")
                    self.retry_button.set_visible(True)
                    return
                self.records = records or []
                if self._session_state is not session_state or self._window_active != window_active:
                    for entry in self.records:
                        data = entry["snapshot"]
                        entry["next_action"] = next_action(data, entry.get("watch_files", ()),
                                                           entry.get("progress"), self._session_state,
                                                           window_active=self._window_active)
                self.retry_button.set_visible(False)
                self._fill()
            except Exception as exc:
                self.status.set_label(f"Could not load Watching: {exc}")
                self.retry_button.set_visible(True)
            finally:
                if self._loading_timeout:
                    GLib.source_remove(self._loading_timeout)
                    self._loading_timeout = 0
                if self.status.get_text() == "Loading Watching…":
                    self.status.set_label("Could not load Watching")
                    self.retry_button.set_visible(True)
        session_state, window_active = self._session_state, self._window_active
        def read_entries(repo):
            return repo.watching_overview(session_state=session_state, window_active=window_active)
        watching_task(self.database_path, read_entries, done)

    def _watching_timed_out(self, generation: int) -> bool:
        if generation == self._generation and self.status.get_text() == "Loading Watching…":
            self.status.set_label("Could not load Watching")
            self.retry_button.set_visible(True)
        self._loading_timeout = 0
        return GLib.SOURCE_REMOVE

    def _fill(self):
        _clear(self.grid)
        _clear(self.finished_grid)
        self.finished_heading.set_visible(False)
        self._visible_tiles = {}
        library_index = self.library_filter.get_selected()
        library = LIBRARY_TYPES[library_index - 1] if library_index else None
        availability = self.availability_filter.get_selected()
        needle = self.search_text.strip().casefold()
        records = [entry for entry in self.records
                   if (not library or entry["snapshot"]["library_type"] == library)
                   and (not availability or entry["available"] == (availability == 1))
                   and (not self.progress_filter.get_active() or in_progress(entry.get("progress")))
                   and (not needle or needle in entry["snapshot"]["title"].casefold()
                        or needle in entry["snapshot"]["title_key"].casefold())]
        sort_key = self.sort.get_selected()
        if sort_key == 1:
            records.sort(key=lambda entry: entry["snapshot"]["title"].casefold(),
                         reverse=self.sort_direction == "desc")
        elif sort_key == 2:
            known = [entry for entry in records if _recent_progress_key(entry)[0]]
            unknown = [entry for entry in records if not _recent_progress_key(entry)[0]]
            known.sort(key=lambda entry: (_recent_progress_key(entry)[1],
                                          entry["snapshot"]["title"].casefold()),
                       reverse=self.sort_direction == "desc")
            unknown.sort(key=lambda entry: entry["snapshot"]["title"].casefold())
            records = [*known, *unknown]
        elif self.sort_direction == "asc":
            records.reverse()
        self.status.set_label(f"{len(records)} title{'s' if len(records) != 1 else ''}" +
                              (f" · {len(self.records)} in Watching" if len(records) != len(self.records) else ""))
        if not records:
            self.empty.set_title("No Matching Titles" if self.records else "Nothing in Watching")
            self.empty.set_description("Try another filter or clear the search." if self.records else
                                       "Titles you play from Seru appear here automatically. You can also save titles for Up Next.")
            self.content.set_visible_child_name("empty")
            return
        self.content.set_visible_child_name("results")
        for entry in records:
            card = entry["card"]
            progress = entry.get("progress")
            action = entry.get("next_action")
            grid = self.finished_grid if action and action.kind == "finished" else self.grid
            progress_matches = bool(progress and (action is None or action.progress_matches_current))
            progress_needs_caption = bool(progress and (progress_matches or not progress.get("available", True)))
            action_status = action.status if action is not None else None
            if card:
                def open_title(item):
                    self.on_open(int(item['title_id']), item.get('collection'))
                tile = ContinueCard(card, self.on_resume or open_title, on_open=open_title)
                self._update_tile(entry, tile)
                identity = (entry['snapshot']['library_type'], entry['snapshot']['title_key'])
                self._visible_tiles[identity] = tile
                container = Gtk.Overlay(child=continue_tile_slot(tile), halign=Gtk.Align.FILL, valign=Gtk.Align.FILL)
                container.add_css_class("watching-card")
                if entry['watching_id']:
                    menu = Gtk.MenuButton(icon_name="view-more-symbolic", halign=Gtk.Align.START,
                                          valign=Gtk.Align.START, margin_top=6, margin_start=6,
                                          tooltip_text="Up Next actions")
                    menu.add_css_class("watching-menu")
                    menu.update_property([Gtk.AccessibleProperty.LABEL], ["Up Next actions"])
                    popover = Gtk.Popover()
                    remove = Gtk.Button(label="Remove from Up Next")
                    remove.set_sensitive(entry["watching_id"] not in self._busy_ids)
                    remove.connect("clicked", lambda _button, item=entry, pop=popover: (pop.popdown(), self.remove(item)))
                    popover.set_child(remove)
                    menu.set_popover(popover)
                    container.add_overlay(menu)
                grid.append(container)
            else:
                box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6,
                              halign=Gtk.Align.FILL, valign=Gtk.Align.FILL)
                box.add_css_class("card")
                box.append(unavailable_title_card(entry["snapshot"], entry["reason"], fill=True))
                unavailable_captions = [LIBRARY_LABELS[entry["snapshot"]["library_type"]], "Saved for Up Next"]
                if progress_needs_caption \
                        and not (action is not None and action.kind.startswith("finished")):
                    label = action.current_label if action and progress_matches else None
                    unavailable_captions.append(progress_caption(progress, label))
                if action_status:
                    unavailable_captions.append(action_status)
                for text in unavailable_captions:
                    label = Gtk.Label(label=text, xalign=0, wrap=True, margin_start=6, margin_end=6)
                    label.add_css_class("dim-label")
                    label.add_css_class("caption")
                    box.append(label)
                relink = Gtk.Button(label="Relink Title…", tooltip_text="Choose the library title that belongs to this Watching entry")
                relink.get_child().set_wrap(True)
                relink.get_child().set_wrap_mode(Pango.WrapMode.WORD_CHAR)
                relink.get_child().set_width_chars(1)
                relink.get_child().set_max_width_chars(1)
                relink.connect("clicked", lambda *_args, item=entry: self.open_picker(item["watching_id"]))
                box.append(relink)
                remove = Gtk.Button(label="Remove", tooltip_text=ACTIONS["remove_from_watching"])
                remove.set_sensitive(entry["watching_id"] not in self._busy_ids)
                remove.connect("clicked", lambda _button, item=entry: self.remove(item))
                box.append(remove)
                grid.append(box)
        self.grid.set_visible(self.grid.get_first_child() is not None)
        has_finished = self.finished_grid.get_first_child() is not None
        self.finished_grid.set_visible(has_finished)
        self.finished_heading.set_visible(has_finished)

    def _update_tile(self, entry, tile):
        card = entry['card']
        card['next_action'] = entry.get('next_action')
        tile.update_action(card, snapshot=self._session_state)

    def _on_sort_changed(self, *_args) -> None:
        self.sort_direction = "asc" if self.sort.get_selected() == 1 else "desc"
        self._sync_direction_button()
        self._fill()

    def _on_direction_clicked(self, _button) -> None:
        self.sort_direction = "desc" if self.sort_direction == "asc" else "asc"
        self._sync_direction_button()
        self._fill()

    def _sync_direction_button(self) -> None:
        ascending = self.sort_direction == "asc"
        label = "Sort ascending" if ascending else "Sort descending"
        self.direction_button.set_icon_name(
            "view-sort-ascending-symbolic" if ascending else "view-sort-descending-symbolic"
        )
        self.direction_button.set_tooltip_text(label)
        self.direction_button.update_property([Gtk.AccessibleProperty.LABEL], [label])

    def remove(self, entry):
        watching_id = entry["watching_id"]
        if watching_id in self._busy_ids:
            return
        self._busy_ids.add(watching_id)
        self._fill()
        def done(_result, error):
            self._busy_ids.discard(watching_id)
            if error:
                self._fill()
                self.status.set_label(f"Could not update Watching: {error}")
                return
            self.reload()
        watching_task(self.database_path, lambda repo: repo.remove_watching(watching_id), done)

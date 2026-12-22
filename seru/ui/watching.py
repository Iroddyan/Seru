"""Playback-based Watching overview and optional Up Next title picker."""
from __future__ import annotations

from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from ..config.settings import LIBRARY_LABELS, LIBRARY_TYPES
from ..presentation.cards import TitleCardData
from ..presentation.watch_state import next_action
from ..presentation.wording import ACTIONS, UNKNOWN_YEAR
from .library_gi import Adw, GLib, Gtk, Pango
from .card_grid import align_card_grid
from .library_cards import poster_picture
from .library_data import open_repository
from .playback_progress import progress_caption, in_progress
from .page_header import PageHeader
from .continue_card import ContinueCard
from .library_style import install_detail_css


WATCHING_WORKERS = ThreadPoolExecutor(max_workers=2, thread_name_prefix="SeruWatching")


TABS = ("In Progress", "Up Next", "Caught Up", "Finished", "All")


def watching_groups(records):
    """A saved title stays in its queue independently of playback state."""
    groups = {name: [] for name in TABS}
    for entry in records:
        groups["All"].append(entry)
        if entry.get("watching_id"):
            groups["Up Next"].append(entry)
        action = entry.get("next_action")
        series = (entry.get("card") or {}).get("series")
        if series and series.status and action and action.kind not in {"playing", "paused", "continue"}:
            groups[series.status].append(entry)
        elif not series and action and action.kind == "finished":
            groups["Finished"].append(entry)
        elif entry.get("automatic") or (action and action.kind in
                                        {"playing", "paused", "continue", "finished_next"}):
            groups["In Progress"].append(entry)
    return groups


def _progress_fraction(entry):
    series = (entry.get("card") or {}).get("series")
    if series:
        return series.fraction
    progress = entry.get("progress") or {}
    if progress.get("completed"):
        return 1.0
    duration = progress.get("duration_ms") or 0
    return min(1.0, max(0, progress.get("position_ms") or 0) / duration) if duration > 0 else 0.0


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
        install_detail_css()
        self.add_css_class("media-page")
        self.header = PageHeader("Watching")
        self.header.title.add_css_class("media-page-title")
        self.header.subtitle.set_visible(False)
        self.header.set_margin_start(28)
        self.header.set_margin_end(28)
        self.add_button = Gtk.Button(label="Save for Up Next…")
        self.add_button.add_css_class("playback-action")
        self.add_button.connect("clicked", lambda *_: self.open_picker())
        self.header.actions.append(self.add_button)
        self.append(self.header)
        controls = Gtk.FlowBox(selection_mode=Gtk.SelectionMode.NONE, homogeneous=False,
                               min_children_per_line=1, max_children_per_line=4,
                               column_spacing=10, row_spacing=8, margin_start=28, margin_end=28)
        align_card_grid(controls)
        tabs = Gtk.FlowBox(selection_mode=Gtk.SelectionMode.NONE, homogeneous=True,
                           min_children_per_line=1, max_children_per_line=len(TABS),
                           margin_start=28, margin_end=28, column_spacing=4, row_spacing=4)
        align_card_grid(tabs)
        self.append(tabs)
        self.tabs, self.counts = {}, {}
        self._selected_tab = None
        self._resetting = False
        for name in TABS:
            button = Gtk.ToggleButton()
            button.add_css_class("watch-tab")
            if self.tabs:
                button.set_group(self.tabs[TABS[0]])
            label = Gtk.Box(spacing=7, halign=Gtk.Align.CENTER)
            label.append(Gtk.Label(label=name))
            count = Gtk.Label(label="0")
            count.add_css_class("watch-count")
            label.append(count)
            button.set_child(label)
            if name == "In Progress":
                button.set_active(True)
            button.connect("toggled", self._tab_changed, name)
            self.tabs[name], self.counts[name] = button, count
            tabs.append(button)
        self.library_filter = Gtk.DropDown.new_from_strings(["All Libraries", *[LIBRARY_LABELS[key] for key in LIBRARY_TYPES]])
        self.library_filter.update_property([Gtk.AccessibleProperty.LABEL], ["Library"])
        self.library_filter.connect("notify::selected", lambda *_: self._fill())
        controls.append(self.library_filter)
        self.sort = Gtk.DropDown.new_from_strings(["Continue Order", "Title", "Recently Watched", "Progress"])
        sort_box = Gtk.Box()
        sort_box.add_css_class("linked")
        sort_box.append(self.sort)
        self.sort.update_property([Gtk.AccessibleProperty.LABEL], ["Sort titles"])
        self.sort.connect("notify::selected", self._on_sort_changed)
        self.direction_button = Gtk.Button(icon_name="view-sort-descending-symbolic")
        self._sync_direction_button()
        self.direction_button.connect("clicked", self._on_direction_clicked)
        sort_box.append(self.direction_button)
        controls.append(sort_box)
        extra = Gtk.Box(spacing=10, halign=Gtk.Align.END)
        filters = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10,
                          margin_top=10, margin_bottom=10, margin_start=10, margin_end=10)
        filters.append(Gtk.Label(label="Availability", xalign=0))
        self.availability_filter = Gtk.DropDown.new_from_strings(["All Titles", "Available", "Unavailable"])
        self.availability_filter.update_property([Gtk.AccessibleProperty.LABEL], ["Availability"])
        self.availability_filter.connect("notify::selected", lambda *_: self._fill())
        filters.append(self.availability_filter)
        self.progress_filter = Gtk.CheckButton(label="Incomplete positions only")
        self.progress_filter.set_tooltip_text("Include unavailable files with a saved position. Exclude completed episodes.")
        self.progress_filter.connect("toggled", lambda *_: self._fill())
        filters.append(self.progress_filter)
        self.filter_menu = Gtk.MenuButton(icon_name="preferences-system-symbolic", tooltip_text="More filters",
                                          popover=Gtk.Popover(child=filters))
        extra.append(self.filter_menu)
        views = Gtk.Box()
        views.add_css_class("linked")
        self.grid_button = Gtk.ToggleButton(icon_name="view-grid-symbolic", tooltip_text="Grid view")
        self.list_button = Gtk.ToggleButton(icon_name="view-list-symbolic", tooltip_text="List view")
        self.list_button.set_group(self.grid_button)
        self.grid_button.set_active(True)
        self.list_button.connect("toggled", lambda *_: self._fill())
        views.append(self.grid_button)
        views.append(self.list_button)
        extra.append(views)
        controls.append(extra)
        self.append(controls)
        self.append(Gtk.Separator(margin_start=28, margin_end=28))
        self.status = Gtk.Label(xalign=0, wrap=True)
        self.status.add_css_class("dim-label")
        status_row = Gtk.Box(spacing=8, margin_start=28, margin_end=28)
        status_row.append(self.status)
        self.retry_button = Gtk.Button(label="Retry", valign=Gtk.Align.CENTER)
        self.retry_button.set_visible(False)
        self.retry_button.connect("clicked", lambda *_: self.reload())
        status_row.append(self.retry_button)
        self.append(status_row)
        # Tab counts already describe the results. Reserve this line for
        # loading, recovery and errors instead of repeating the count.
        self.status_row = status_row
        self.retry_button.bind_property("visible", status_row, "visible")

        self.grid = Gtk.FlowBox(selection_mode=Gtk.SelectionMode.NONE, homogeneous=True,
                                min_children_per_line=1, max_children_per_line=4,
                                row_spacing=20, column_spacing=20, valign=Gtk.Align.START,
                                margin_start=28, margin_end=28, margin_top=6, margin_bottom=24)
        align_card_grid(self.grid)
        self.empty = Adw.StatusPage(title="Nothing in Watching", icon_name="view-list-symbolic",
                                   description="Titles you play from Seru appear here automatically. You can also save titles for Up Next.")
        self.content = Gtk.Stack(vexpand=True, hhomogeneous=False, vhomogeneous=False)
        self.content.add_named(self.empty, "empty")
        self.scroll = Gtk.ScrolledWindow(child=self.grid, hscrollbar_policy=Gtk.PolicyType.NEVER)
        self.content.add_named(self.scroll, "results")
        self.append(self.content)

    def _tab_changed(self, button, name):
        if button.get_active() and self._selected_tab != name:
            self._selected_tab = name
            self.scroll.get_vadjustment().set_value(0)
            self._fill()

    def show_continue(self):
        """Home's See all always opens the complete, unfiltered playback view."""
        self.show_tab("In Progress")

    def show_tab(self, name):
        """Start a clean view when following a dashboard shortcut."""
        self._resetting = True
        try:
            self._selected_tab = name
            self.search_text = ""
            self.tabs[name].set_active(True)
            self.library_filter.set_selected(0)
            self.availability_filter.set_selected(0)
            self.progress_filter.set_active(False)
            self.sort.set_selected(0)
            self.sort_direction = "desc"
            self._sync_direction_button()
        finally:
            self._resetting = False
        self._fill()
        self.scroll.get_vadjustment().set_value(0)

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
        # Before the first visit, retain the snapshot for reload() without
        # starting an overview query when playback starts in a different view.
        if refresh and not self._closed and self._generation > 0:
            if previous_identity != new_identity and getattr(snapshot, 'state', None) != 'ended':
                # A newly started title may not yet have durable progress; one
                # background read adds it without rebuilding on every tick.
                self.reload()
                return
            for entry in self.records:
                data = entry["snapshot"]
                entry["next_action"] = next_action(entry.get("card") or data, entry.get("watch_files", ()),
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
        self.retry_button.set_visible(False)
        self.status_row.set_visible(True)
        self.status.set_label("Loading Watching…")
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
                        entry["next_action"] = next_action(entry.get("card") or data, entry.get("watch_files", ()),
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
        if self._resetting:
            return
        _clear(self.grid)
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
        groups = watching_groups(records)
        for name, items in groups.items():
            self.counts[name].set_label(str(len(items)))
        if self._selected_tab is None and self.records:
            self._selected_tab = next((name for name in TABS if groups[name]), "All")
            self.tabs[self._selected_tab].set_active(True)
        records = groups[self._selected_tab or "In Progress"]
        if availability or self.progress_filter.get_active():
            self.filter_menu.add_css_class("active-filter")
        else:
            self.filter_menu.remove_css_class("active-filter")
        listing = self.list_button.get_active()
        self.grid.set_max_children_per_line(1 if listing else 4)
        self.grid.set_row_spacing(10 if listing else 20)
        self.grid.set_homogeneous(not listing)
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
        elif sort_key == 3:
            records.sort(key=_progress_fraction, reverse=self.sort_direction == "desc")
        elif self.sort_direction == "asc":
            records.reverse()
        if not self.retry_button.get_visible():
            self.status_row.set_visible(False)
            self.status.set_label(f"{len(records)} title{'s' if len(records) != 1 else ''}" +
                                  (f" · {len(self.records)} in Watching" if len(records) != len(self.records) else ""))
        if not records:
            filtered = bool(needle or library or availability or self.progress_filter.get_active())
            if not self.records:
                title = "Nothing in Watching"
                description = "Titles you play from Seru appear here automatically. You can also save titles for Up Next."
            elif filtered:
                title, description = "No Matching Titles", "Try another tab or filter, or clear the search."
            elif self._selected_tab == "Up Next":
                title, description = "Nothing saved yet", "Use Save for Up Next to build your queue."
            elif self._selected_tab == "Caught Up":
                title = "Nothing caught up yet"
                description = "Ongoing series appear here once you’ve watched every confirmed release."
            elif self._selected_tab == "Finished":
                title, description = "Nothing finished yet", "Completed movies and series appear here."
            else:
                title, description = "Nothing in progress", "Start a title in Seru or choose one from Up Next."
            self.empty.set_title(title)
            self.empty.set_description(description)
            self.content.set_visible_child_name("empty")
            return
        self.content.set_visible_child_name("results")
        for entry in records:
            self.grid.append(self._watching_card(entry, listing))

    def _watching_card(self, entry, listing):
        card = entry["card"]
        if not card:
            return self._missing_card(entry)

        def open_title(item):
            self.on_open(int(item['title_id']), item.get('collection'))

        tile = ContinueCard(card, self.on_resume or open_title, on_open=open_title,
                            layout="listing" if listing else "grid")
        self._update_tile(entry, tile)
        identity = (entry['snapshot']['library_type'], entry['snapshot']['title_key'])
        self._visible_tiles[identity] = tile
        container = Gtk.Overlay(child=tile, halign=Gtk.Align.FILL, valign=Gtk.Align.FILL)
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
        return container

    def _missing_card(self, entry):
        progress = entry.get("progress")
        action = entry.get("next_action")
        progress_matches = bool(progress and (action is None or action.progress_matches_current))
        progress_needs_caption = bool(progress and (progress_matches or not progress.get("available", True)))
        action_status = action.status if action is not None else None
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        box.add_css_class("card")
        box.add_css_class("missing-title")
        snapshot = entry["snapshot"]
        body = Gtk.Box(spacing=12)
        # Never let a portrait poster determine an entire grid row's height.
        frame = Gtk.Overlay(child=Gtk.Box(width_request=68, height_request=96))
        frame.add_overlay(poster_picture(snapshot.get("artwork_path")))
        body.append(frame)
        facts = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4, hexpand=True)
        name = Gtk.Label(label=snapshot["title"], xalign=0, wrap=True, lines=2,
                         ellipsize=Pango.EllipsizeMode.END)
        name.add_css_class("heading")
        facts.append(name)
        facts.append(Gtk.Label(label="Unavailable", xalign=0))
        facts.append(Gtk.Label(label=snapshot.get("facts") or str(snapshot.get("year") or UNKNOWN_YEAR),
                               xalign=0, wrap=True, ellipsize=Pango.EllipsizeMode.END, lines=2))
        body.append(facts)
        box.append(body)
        box.set_tooltip_text(entry["reason"])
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
            facts.append(label)
        relink = Gtk.Button(label="Relink Title…", tooltip_text="Choose the library title that belongs to this Watching entry")
        relink.connect("clicked", lambda *_args, item=entry: self.open_picker(item["watching_id"]))
        actions = Gtk.Box(spacing=8)
        actions.append(relink)
        remove = Gtk.Button(label="Remove", tooltip_text=ACTIONS["remove_from_watching"])
        remove.set_sensitive(entry["watching_id"] not in self._busy_ids)
        remove.connect("clicked", lambda _button, item=entry: self.remove(item))
        actions.append(remove)
        box.append(actions)
        return box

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
                self.status_row.set_visible(True)
                self.status.set_label(f"Could not update Watching: {error}")
                return
            self.reload()
        watching_task(self.database_path, lambda repo: repo.remove_watching(watching_id), done)

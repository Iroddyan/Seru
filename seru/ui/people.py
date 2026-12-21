"""Searchable, paged directory of people credited on local titles."""
from __future__ import annotations

from ..config.settings import LIBRARY_LABELS
from ..database.people import PeopleQuery, directory
from ..metadata.credits import ROLE_LABELS
from ..presentation.wording import DESTINATIONS
from .card_grid import align_card_grid
from .dashboard_tasks import dashboard_task
from .library_background import run_in_daemon_thread
from .library_format import title_count
from .library_gi import Adw, GLib, Gtk, Pango
from .page_header import PageHeader
from .portraits import load_portrait, portrait_urls

_LIBRARIES = ("", *LIBRARY_LABELS)
_ROLES = ("", "director", "writer", "creator", "producer", "composer",
          "original_story", "series_composition")
_SORTS = ("count", "name", "rating")


def _choice(label, options):
    dropdown = Gtk.DropDown.new_from_strings(options)
    dropdown.update_property([Gtk.AccessibleProperty.LABEL], [label])
    return dropdown


class PeoplePage(Gtk.Box):
    def __init__(self, database_path, on_open):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        self.database_path, self.on_open = database_path, on_open
        self.search = ""
        self.dirty = True
        self._generation = self._page = self._running = 0
        self._pending = []
        self._future = None
        self._idle = 0
        self._build_header()
        self.grid = Gtk.FlowBox(selection_mode=Gtk.SelectionMode.NONE, homogeneous=True,
                                min_children_per_line=1, max_children_per_line=12,
                                margin_start=18, margin_end=18, margin_bottom=20,
                                column_spacing=14, row_spacing=14, valign=Gtk.Align.START)
        align_card_grid(self.grid)
        self.scroll = Gtk.ScrolledWindow(child=self.grid, hscrollbar_policy=Gtk.PolicyType.NEVER)
        self.status = Adw.StatusPage(icon_name="system-users-symbolic")
        self.content = Gtk.Stack(vexpand=True)
        self.content.add_named(self.scroll, "results")
        self.content.add_named(self.status, "status")
        self.append(self.content)
        self.connect("map", self._schedule_portraits)
        adjustment = self.scroll.get_vadjustment()
        for signal in ("changed", "value-changed"):
            adjustment.connect(signal, self._schedule_portraits)

    def _build_header(self):
        self.header = PageHeader(DESTINATIONS["people"])
        self.append(self.header)
        actions = self.header.actions
        self.filters = Gtk.MenuButton(label="Filters")
        actions.append(self.filters)
        body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10, margin_top=12,
                       margin_bottom=12, margin_start=12, margin_end=12)
        self.filters.set_popover(Gtk.Popover(child=body))
        self.library = _choice("Library", ["All Libraries", *LIBRARY_LABELS.values()])
        self.role = _choice("Role", ["All roles", *("Composers" if r == "composer" else ROLE_LABELS[r]
                                                   for r in _ROLES[1:])])
        body.append(self.library)
        body.append(self.role)
        self.all_staff = Gtk.CheckButton(label="Show All Staff")
        self.hide_singles = Gtk.CheckButton(label="Hide single-title contributors", active=True)
        body.append(self.all_staff)
        body.append(self.hide_singles)
        hint = Gtk.Label(label="Name searches include all staff within the selected library and role.",
                         xalign=0, wrap=True, max_width_chars=32)
        hint.add_css_class("dim-label")
        body.append(hint)
        self.sort = _choice("Sort people", ["Most titles", "Name", "Highest average rating"])
        actions.append(self.sort)
        self.previous = Gtk.Button(icon_name="go-previous-symbolic", tooltip_text="Previous page")
        self.next_page = Gtk.Button(icon_name="go-next-symbolic", tooltip_text="Next page")
        self.position = Gtk.Label()
        for item in (self.previous, self.position, self.next_page):
            actions.append(item)
        self.previous.connect("clicked", lambda _: self._load(self._page - 1))
        self.next_page.connect("clicked", lambda _: self._load(self._page + 1))
        for dropdown in (self.library, self.role, self.sort):
            dropdown.connect("notify::selected", self._changed)
        for toggle in (self.all_staff, self.hide_singles):
            toggle.connect("toggled", self._changed)

    def _changed(self, *_):
        self._load(0)

    def set_search(self, text):
        if text != self.search:
            self.search = text
            self._load(0)

    def invalidate(self):
        self.dirty = True
        if self.get_mapped():
            self.reload()

    def reload(self):
        self._load(self._page)

    def _load(self, page):
        self.stop()
        self.dirty = False
        generation = self._generation
        query = PeopleQuery(self.search, _LIBRARIES[self.library.get_selected()],
                            _ROLES[self.role.get_selected()], _SORTS[self.sort.get_selected()],
                            self.all_staff.get_active(), self.hide_singles.get_active(), page)
        searching = bool(query.search.strip())
        expanded = searching or query.all_staff
        self.all_staff.set_sensitive(not searching)
        self.hide_singles.set_sensitive(not expanded)
        self.previous.set_sensitive(False)
        self.next_page.set_sensitive(False)
        self.header.subtitle.set_label("Loading people…")
        self.grid.set_sensitive(False)

        def done(result, error):
            if generation != self._generation:
                return
            self.grid.set_sensitive(True)
            self._page = result.page if result else 0
            pages = result.pages if result else 0
            self.position.set_label(f"{self._page + 1} / {pages}" if pages else "")
            self.previous.set_sensitive(self._page > 0)
            self.next_page.set_sensitive(self._page + 1 < pages)
            scope = [LIBRARY_LABELS.get(query.library),
                     self.role.get_selected_item().get_string() if query.role else None,
                     "All staff" if expanded else "Creative leads",
                     "2+ titles" if not expanded and query.hide_singles else None]
            total = result.total if result else 0
            count = "1 person" if total == 1 else f"{total:,} people"
            self.header.subtitle.set_label(" · ".join(filter(None, [count, *scope])))
            while child := self.grid.get_first_child():
                self.grid.remove(child)
            if not total:
                self.status.set_title("Could not load People" if error else "No matching people")
                self.status.set_description(error or
                    "Try another name, adjust Filters or run Update Details in Settings.")
                self.content.set_visible_child_name("status")
                return
            for card in result.cards:
                self._append_card(card, query.sort == "rating", query.library)
            self.content.set_visible_child_name("results")
            self.scroll.get_vadjustment().set_value(0)
            self._schedule_portraits()

        self._future = dashboard_task(self.database_path, lambda repo: directory(repo, query), done)

    def _append_card(self, person, show_rating, library):
        name, role = person["display_name"], person["role_name"]
        body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4, margin_top=14,
                       margin_bottom=12, margin_start=8, margin_end=8, width_request=168)
        portrait = Adw.Avatar(size=88, text=name, show_initials=True, halign=Gtk.Align.CENTER,
                              margin_bottom=6, accessible_role=Gtk.AccessibleRole.PRESENTATION)
        body.append(portrait)
        summary = title_count(person["titles"])
        if show_rating and person["rating"] is not None:
            summary += f' · ★ {person["rating"]:.1f}'
        for text, style in ((name, "heading"), (role, "dim-label"), (summary, "caption")):
            label = Gtk.Label(label=text, wrap=True, wrap_mode=Pango.WrapMode.WORD_CHAR,
                              justify=Gtk.Justification.CENTER, max_width_chars=22)
            if style == "caption":
                label.set_vexpand(True)
                label.set_valign(Gtk.Align.END)
            label.add_css_class(style)
            body.append(label)
        button = Gtk.Button(child=body, hexpand=True, tooltip_text=f"{name}\n{role} · {summary}")
        button.add_css_class("card")
        button.connect("clicked", lambda _: self.on_open("person", str(person["person_id"]), library=library))
        self.grid.append(button)
        urls = tuple(portrait_urls(person["profiles"]))
        if urls:
            self._pending.append((button, portrait, urls))

    def _schedule_portraits(self, *_):
        if self._pending and not self._idle:
            self._idle = GLib.timeout_add(40, self._load_visible)

    def _load_visible(self):
        self._idle = 0
        if not self.get_mapped():
            return GLib.SOURCE_REMOVE
        adjustment = self.scroll.get_vadjustment()
        top = adjustment.get_value()
        bottom = top + adjustment.get_page_size()
        for entry in self._pending.copy():
            if self._running >= 3:
                break
            button, portrait, urls = entry
            ok, bounds = button.compute_bounds(self.grid)
            if not ok or bounds.get_y() >= bottom or bounds.get_y() + bounds.get_height() <= top:
                continue
            self._pending.remove(entry)
            self._running += 1

            def ready(result, image=portrait, generation=self._generation):
                self._running -= 1
                if generation == self._generation and result[0] is not None:
                    image.set_custom_image(result[0])
                self._schedule_portraits()

            # Always deliver a result, even on an offline miss, to free a slot.
            run_in_daemon_thread(lambda paths=urls: (load_portrait(paths),), ready, "People portrait")
        return GLib.SOURCE_REMOVE

    def stop(self):
        self._generation += 1
        if self._idle:
            GLib.source_remove(self._idle)
            self._idle = 0
        self._pending.clear()
        if self._future:
            self._future.cancel()

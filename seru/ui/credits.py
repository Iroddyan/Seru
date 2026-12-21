"""Compact title credits, the complete staff list, and explicit profile linking."""
from __future__ import annotations

from ..metadata.credits import ROLE_LABELS, hero_rows
from .library_data import open_repository
from .library_gi import Adw, GLib, Gtk, Pango


def role_label(role):
    return ROLE_LABELS.get(role, role.removeprefix("other:"))


def visible_names(widths, total, available, more_width, spacing=12, separator_width=0):
    """Reserve the overflow button before fitting up to three names."""
    for count in range(min(3, len(widths)), 0, -1):
        hidden = total - count
        needed = sum(widths[:count]) + (spacing + separator_width) * (count - 1)
        if hidden:
            needed += spacing + more_width(hidden)
        if needed <= available:
            return count
    return 1 if widths else 0


class HeroCredits(Gtk.Overlay):
    """Fit links in the existing expanding spacer, leaving playback controls anchored."""

    def __init__(self, open_person, open_all, headings, *, row_spacing):
        super().__init__(vexpand=True, hexpand=True)
        self._rows = []
        self._open_person, self._open_all = open_person, open_all
        self._headings = headings
        self._pending = 0
        self._spacer = Gtk.DrawingArea()
        self.set_child(self._spacer)
        self._links = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=row_spacing,
                              valign=Gtk.Align.START)
        self.add_overlay(self._links)
        self.set_clip_overlay(self._links, True)
        self._spacer.connect("resize", self._schedule)
        self.connect("map", self._schedule)

    def _schedule(self, *_args):
        if not self._pending:
            self._pending = GLib.idle_add(self._fit)

    def set_credits(self, library, credits):
        for row, label, *_ in self._rows:
            self._headings.remove_widget(label)
            self._links.remove(row)
        self._rows.clear()
        if not credits:
            return
        for caption, people in hero_rows(library, credits):
            row = Gtk.Box(spacing=12)
            row.add_css_class("hero-tag-row")
            label = Gtk.Label(label=caption, xalign=0)
            label.add_css_class("hero-tag-heading")
            self._headings.add_widget(label)
            row.append(label)
            names = Gtk.Box(spacing=6)
            row.append(names)
            buttons, separators = [], []
            for person in people[:3]:
                if buttons:
                    separator = Gtk.Label(label="⦁", accessible_role=Gtk.AccessibleRole.PRESENTATION)
                    separator.add_css_class("hero-fact-separator")
                    names.append(separator)
                    separators.append(separator)
                button = Gtk.Button(label=person["display_name"], tooltip_text=person["display_name"])
                button.get_child().set_ellipsize(Pango.EllipsizeMode.END)
                button.add_css_class("flat")
                button.add_css_class("show-tag-link")
                button.connect("clicked", lambda _, pid=person["person_id"]: self._open_person(pid))
                names.append(button)
                buttons.append(button)
            more = Gtk.Button(tooltip_text="Full Credits")
            more.add_css_class("flat")
            more.add_css_class("show-tag-link")
            more.connect("clicked", lambda _: self._open_all())
            row.append(more)
            self._links.append(row)
            self._rows.append((row, label, buttons, more, len(people), separators))
        self._schedule()

    def _fit(self):
        self._pending = 0
        width, height = self._spacer.get_width(), self._spacer.get_height()
        for row, label, buttons, more, total, separators in self._rows:
            row.set_visible(True)
            more.set_visible(True)
            for widget in (*buttons, *separators):
                widget.set_visible(True)

            def natural(widget):
                return widget.measure(Gtk.Orientation.HORIZONTAL, -1).natural

            def more_width(hidden):
                more.set_label(f"+{hidden} more")
                return natural(more)

            available = width - natural(label) - 12
            widths = [natural(button) for button in buttons]
            separator_width = natural(separators[0]) if separators else 0
            count = visible_names(widths, total, available, more_width, separator_width=separator_width)
            for index, button in enumerate(buttons):
                button.set_visible(index < count)
            for index, separator in enumerate(separators, start=1):
                separator.set_visible(index < count)
            more.set_label(f"+{total - count} more")
            more.set_visible(total > count)
            row_height = row.measure(Gtk.Orientation.VERTICAL, width).minimum
            fits = height >= row_height and available >= 65 + (natural(more) + 12 if total > count else 0)
            row.set_visible(fits)
            height = height - row_height - self._links.get_spacing() if fits else 0
        return GLib.SOURCE_REMOVE


def _body(dialog):
    body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12, margin_top=12,
                   margin_bottom=18, margin_start=18, margin_end=18)
    toolbar = Adw.ToolbarView(content=body)
    toolbar.add_top_bar(Adw.HeaderBar())
    dialog.set_child(toolbar)
    return body


def _list(body):
    rows = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE)
    rows.add_css_class("boxed-list")
    body.append(Gtk.ScrolledWindow(child=rows, vexpand=True, hscrollbar_policy=Gtk.PolicyType.NEVER))
    return rows


def _action(title, subtitle, callback):
    row = Adw.ActionRow(activatable=True, use_markup=False)
    row.set_title(title)
    row.set_subtitle(subtitle)
    row.add_suffix(Gtk.Image(icon_name="go-next-symbolic"))
    row.connect("activated", lambda *_: callback())
    return row


class FullCredits(Adw.Dialog):
    def __init__(self, title, open_person):
        super().__init__(title="Full Credits", content_width=580, content_height=610)
        self._open_person = open_person
        self._credits = []
        body = _body(self)
        name = Gtk.Label(xalign=0, wrap=True)
        name.set_label(title)
        name.add_css_class("title-3")
        body.append(name)
        self.status = Gtk.Label(xalign=0, wrap=True)
        self.status.add_css_class("dim-label")
        body.append(self.status)
        self.search = Gtk.SearchEntry(placeholder_text="Find a name or role")
        self.search.connect("search-changed", self._filter)
        body.append(self.search)
        self.rows = _list(body)

    def update(self, credits, state):
        self._credits = credits
        self.status.set_label({
            "pending": "Fetching credits…",
            "unsupported": "No supported credit source for this title.",
            "empty": "The provider lists no staff for this title.",
            "failed": "Credits could not be refreshed. Saved credits are still available." if credits
                      else "Credits unavailable. Try Update Details later.",
            "partial": "Showing the staff credits available so far.",
            "credential": "Add a TMDB credential to refresh credits.",
        }.get(state, "1 credit" if len(credits) == 1 else f"{len(credits)} credits"))
        self._filter()

    def _filter(self, *_args):
        query = self.search.get_text().strip().casefold()
        while child := self.rows.get_first_child():
            self.rows.remove(child)
        self._matches = []
        for c in self._credits:
            role = c["raw_role"]
            if c["episode_count"]:
                n = c["episode_count"]
                role += f" · {n} episode{'s' if n != 1 else ''}"
            fields = (c["display_name"], c["provider_name"], role, c["department"],
                      ROLE_LABELS.get(c["role_type"], ""))
            if query in " ".join(fields).casefold():
                self._matches.append((c, role))
        if query and not self._matches:
            self.rows.append(Gtk.Label(label="No matching credits", margin_top=16, margin_bottom=16))
        self._append(0)

    def _append(self, start):
        for c, role in self._matches[start:start + 60]:
            self.rows.append(_action(c["display_name"], role, lambda pid=c["person_id"]: self._select(pid)))
        if len(self._matches) > start + 60:
            more = Gtk.Button(label="Show more credits")

            def reveal(_):
                self.rows.remove(more.get_parent())
                self._append(start + 60)
            more.connect("clicked", reveal)
            self.rows.append(more)

    def _select(self, person_id):
        self.close()
        self._open_person(person_id)


def _profile(profile):
    source = "AniList" if profile["provider"] == "anilist" else "TMDB"
    return f'{profile["name"]} · {source} #{profile["provider_person_id"]}'


class ProfileLinks(Adw.Dialog):
    """Link a reviewed pair, or split it again without rewriting any title credits."""

    def __init__(self, database_path, person_id, changed):
        super().__init__(title="Linked Profiles", content_width=540, content_height=480)
        self._database_path, self._id, self._changed = database_path, person_id, changed
        body = _body(self)
        with open_repository(database_path) as repo:
            self._profiles = repo.person_profiles(person_id)
        for profile in self._profiles:
            body.append(Gtk.Label(label=_profile(profile), xalign=0, wrap=True))
        self._notice = Gtk.Label(xalign=0, wrap=True)
        body.append(self._notice)
        if len(self._profiles) == 2:
            self._notice.set_label("These profiles share one filmography. Separate them to restore individual pages.")
            button = Gtk.Button(label="Separate profiles")
            button.connect("clicked", lambda _: self._save(None))
            body.append(button)
        elif self._profiles:
            self._notice.set_label("Search the other provider’s saved staff. Link only if both profiles belong to the same person.")
            self.search = Gtk.SearchEntry(placeholder_text="Search by name")
            body.append(self.search)
            self.rows = _list(body)
            self.search.set_text(self._profiles[0]["name"])
            self.search.connect("search-changed", self._search)
            self._search()

    def _search(self, *_args):
        while child := self.rows.get_first_child():
            self.rows.remove(child)
        with open_repository(self._database_path) as repo:
            candidates = repo.profile_candidates(self._profiles[0]["provider"], self.search.get_text())
        for profile in candidates:
            self.rows.append(_action(_profile(profile), profile["example"] or "",
                                     lambda p=profile: self._confirm(p)))
        if not candidates:
            self.rows.append(Gtk.Label(label="No matching profiles", margin_top=16, margin_bottom=16))

    def _confirm(self, profile):
        confirm = Adw.AlertDialog(heading="Link these profiles?",
                                  body=_profile(self._profiles[0]) + "\n" + _profile(profile))
        confirm.add_response("cancel", "Cancel")
        confirm.add_response("link", "Link profiles")
        confirm.set_close_response("cancel")
        confirm.connect("response", lambda _, value: self._save(profile) if value == "link" else None)
        confirm.present(self)

    def _save(self, profile):
        try:
            with open_repository(self._database_path) as repo:
                if profile:
                    repo.link_profiles(self._id, profile["person_id"])
                else:
                    repo.unlink_profile(self._id, self._profiles[1]["provider"])
        except ValueError as exc:
            self._notice.set_label(str(exc))
            return
        self.close()
        self._changed()

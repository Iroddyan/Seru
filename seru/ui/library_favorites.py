"""Editor for independent per-library Top 20 lists."""
from __future__ import annotations

from collections.abc import Mapping, Sequence

from ..config.settings import LIBRARY_LABELS, LIBRARY_TYPES
from ..favorites import MAX_RANKED
from ..library_favorites import library_lists, save_library_list
from .library_gi import Adw, Gtk


class LibraryFavoritesDialog(Adw.Dialog):
    def __init__(self, cards: Sequence[Mapping[str, object]]) -> None:
        super().__init__(title="Top 20 by Library", content_width=600, content_height=600)
        self.cards = list(cards)
        self.lists = library_lists()
        self.library = LIBRARY_TYPES[0]
        body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12,
                       margin_top=18, margin_bottom=18, margin_start=18, margin_end=18)
        body.append(Gtk.Label(label="Each library has its own ranking, separate from your overall Top 20.",
                              xalign=0, wrap=True))
        self.selector = Gtk.DropDown.new_from_strings([LIBRARY_LABELS[key] for key in LIBRARY_TYPES])
        self.selector.update_property([Gtk.AccessibleProperty.LABEL], ["Library"])
        self.selector.connect("notify::selected", self._select_library)
        body.append(self.selector)
        self.error = Gtk.Label(xalign=0, wrap=True)
        self.error.add_css_class("error")
        body.append(self.error)
        self.rows = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        body.append(self.rows)
        self.available = Gtk.DropDown(hexpand=True)
        self.available.update_property([Gtk.AccessibleProperty.LABEL], ["Title to add"])
        self.add = Gtk.Button(label="Add to ranking")
        self.add.connect("clicked", self._add)
        controls = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        controls.append(self.available)
        controls.append(self.add)
        body.append(controls)
        scroll = Gtk.ScrolledWindow(hscrollbar_policy=Gtk.PolicyType.NEVER,
                                    vscrollbar_policy=Gtk.PolicyType.AUTOMATIC, child=body)
        toolbar = Adw.ToolbarView(content=scroll)
        toolbar.add_top_bar(Adw.HeaderBar())
        self.set_child(toolbar)
        self._render()

    def _select_library(self, selector: Gtk.DropDown, _property: object) -> None:
        self.library = LIBRARY_TYPES[selector.get_selected()]
        self._render()

    def _render(self) -> None:
        while child := self.rows.get_first_child():
            self.rows.remove(child)
        entries = self.lists[self.library]
        available_keys = {str(card.get("title_key", "")) for card in self.cards
                          if card.get("library_type") == self.library}
        for index, entry in enumerate(entries):
            row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
            suffix = " (not in library)" if entry["title_key"] not in available_keys else ""
            row.append(Gtk.Label(label=f"{index + 1}. {entry['title']}{suffix}", xalign=0, hexpand=True, wrap=True))
            for icon, label, offset in (("go-up-symbolic", "Move up", -1),
                                        ("go-down-symbolic", "Move down", 1)):
                button = Gtk.Button(icon_name=icon, tooltip_text=f"{label}: {entry['title']}",
                                    sensitive=0 <= index + offset < len(entries))
                button.connect("clicked", self._move, index, offset)
                row.append(button)
            remove = Gtk.Button(icon_name="user-trash-symbolic", tooltip_text=f"Remove {entry['title']}")
            remove.connect("clicked", self._remove, index)
            row.append(remove)
            self.rows.append(row)
        keys = {entry["title_key"] for entry in entries}
        self.choices = sorted((card for card in self.cards
                               if card.get("library_type") == self.library
                               and str(card.get("title_key", "")) not in keys),
                              key=lambda card: str(card.get("title", "")).casefold())
        self.available.set_model(Gtk.StringList.new([str(card["title"]) for card in self.choices]))
        self.add.set_sensitive(bool(self.choices) and len(entries) < MAX_RANKED)

    def _save(self, updated: list[dict[str, str]]) -> None:
        try:
            save_library_list(self.library, updated, self.lists[self.library])
        except Exception as error:
            self.error.set_label(str(error))
            return
        self.lists[self.library] = updated
        self.error.set_label("")
        self._render()

    def _add(self, *_args: object) -> None:
        index = self.available.get_selected()
        if index >= len(self.choices):
            return
        card = self.choices[index]
        entry = {"title": str(card["title"]), "title_key": str(card["title_key"])}
        self._save([*self.lists[self.library], entry])

    def _move(self, _button: Gtk.Button, index: int, offset: int) -> None:
        updated = list(self.lists[self.library])
        target = index + offset
        if 0 <= target < len(updated):
            updated[index], updated[target] = updated[target], updated[index]
            self._save(updated)

    def _remove(self, _button: Gtk.Button, index: int) -> None:
        updated = list(self.lists[self.library])
        updated.pop(index)
        self._save(updated)

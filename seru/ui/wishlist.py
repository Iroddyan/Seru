"""Offline wishlist for titles the user wants to add to the library."""
from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

from ..config.settings import LIBRARY_LABELS, LIBRARY_TYPES
from .library_gi import Adw, Gtk
from .page_header import PageHeader
from .watching import watching_task


def _clear(container: Gtk.ListBox) -> None:
    while child := container.get_first_child():
        container.remove(child)


class WishlistAddDialog(Adw.Dialog):
    """Add a typed title without requiring a metadata provider or network."""

    def __init__(self, database_path: Path, on_added: Callable[[str, bool], None],
                 title: str = "") -> None:
        super().__init__(title="Add to Wishlist", content_width=440)
        self.database_path = database_path
        self.on_added = on_added
        self._closed = False
        self._busy = False
        self.connect("closed", lambda *_: setattr(self, "_closed", True))
        self.title_entry = Gtk.Entry(text=title, placeholder_text="Title")
        title_label = Gtk.Label(label="_Title", use_underline=True, xalign=0)
        title_label.set_mnemonic_widget(self.title_entry)
        self.library = Gtk.DropDown.new_from_strings([LIBRARY_LABELS[key] for key in LIBRARY_TYPES])
        self.library.update_property([Gtk.AccessibleProperty.LABEL], ["Library"])
        library_label = Gtk.Label(label="Library", xalign=0)
        self.status = Gtk.Label(xalign=0, wrap=True)
        self.status.add_css_class("error")
        self.save_button = Gtk.Button(label="Add to Wishlist", halign=Gtk.Align.END)
        self.save_button.add_css_class("suggested-action")
        self.save_button.connect("clicked", self._save)
        self.title_entry.connect("activate", self._save)
        body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10,
                       margin_start=18, margin_end=18, margin_top=18, margin_bottom=18)
        for child in (title_label, self.title_entry, library_label, self.library,
                      self.status, self.save_button):
            body.append(child)
        toolbar = Adw.ToolbarView(content=body)
        toolbar.add_top_bar(Adw.HeaderBar())
        self.set_child(toolbar)

    def _save(self, *_args: object) -> None:
        if self._busy:
            return
        title = self.title_entry.get_text().strip()
        if not title:
            self.status.set_label("Enter a title.")
            return
        selected = self.library.get_selected()
        if selected >= len(LIBRARY_TYPES):
            self.status.set_label("Choose a library.")
            return
        library = LIBRARY_TYPES[selected]
        self._busy = True
        self.save_button.set_sensitive(False)
        self.title_entry.set_sensitive(False)
        self.library.set_sensitive(False)
        self.status.set_label("")

        def done(added: object, error: str | None) -> None:
            self._busy = False
            if error:
                if not self._closed:
                    self.status.set_label(f"Could not add title: {error}")
                    self.save_button.set_sensitive(True)
                    self.title_entry.set_sensitive(True)
                    self.library.set_sensitive(True)
                return
            self.on_added(title, bool(added))
            if not self._closed and self.get_parent() is not None:
                self.close()

        watching_task(self.database_path, lambda repo: repo.add_wishlist(title, library), done)


class WishlistPage(Gtk.Box):
    """A durable typed list, with availability resolved from the current index."""

    def __init__(self, database_path: Path, on_open_title: Callable[..., None]) -> None:
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        self.database_path = database_path
        self.on_open_title = on_open_title
        self._generation = 0
        self._closed = False
        self._busy: set[tuple[str, str]] = set()
        self._toast: Adw.Toast | None = None
        self.header = PageHeader("Wishlist", "Titles you want to add to your library.")
        refresh = Gtk.Button(icon_name="view-refresh-symbolic", tooltip_text="Refresh Wishlist")
        refresh.connect("clicked", lambda *_: self.reload())
        self.header.actions.append(refresh)
        self.add_button = Gtk.Button(label="Add Title…")
        self.add_button.add_css_class("suggested-action")
        self.add_button.connect("clicked", lambda *_: self.open_add_dialog())
        self.header.actions.append(self.add_button)
        self.append(self.header)

        self.status = Gtk.Label(xalign=0, wrap=True, margin_start=18, margin_end=18)
        self.status.add_css_class("dim-label")
        self.append(self.status)
        self.retry = Gtk.Button(label="Retry", halign=Gtk.Align.START, margin_start=18,
                                visible=False)
        self.retry.connect("clicked", lambda *_: self.reload())
        self.append(self.retry)
        self.rows = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE,
                                margin_start=18, margin_end=18, margin_bottom=18)
        self.rows.add_css_class("boxed-list")
        self.empty = Adw.StatusPage(icon_name="starred-symbolic", title="Your Wishlist is empty",
                                    description="Add a title and library to remember it. Seru will show when it appears in your library.")
        self.content = Gtk.Stack(vexpand=True, hhomogeneous=False, vhomogeneous=False)
        self.content.add_named(self.empty, "empty")
        scroll = Gtk.ScrolledWindow(child=self.rows, hscrollbar_policy=Gtk.PolicyType.NEVER)
        self.content.add_named(scroll, "results")
        self.toasts = Adw.ToastOverlay(child=self.content)
        self.append(self.toasts)

    def open_add_dialog(self, title: str = "") -> None:
        self.add_dialog = WishlistAddDialog(self.database_path, self._added, title)
        self.add_dialog.present(self)

    def _added(self, title: str, added: bool) -> None:
        if self._closed:
            return
        self.reload()
        self._notify(f"Added {title} to Wishlist" if added else f"{title} is already in Wishlist")

    def stop(self) -> None:
        self._closed = True
        self._generation += 1

    def reload(self) -> None:
        self._generation += 1
        generation = self._generation
        self.status.set_label("Loading Wishlist…")
        self.retry.set_visible(False)

        def done(records: object, error: str | None) -> None:
            if self._closed or generation != self._generation:
                return
            if error:
                self.status.set_label(f"Could not load Wishlist: {error}")
                self.retry.set_visible(True)
                return
            self._render(records or [])

        watching_task(self.database_path, lambda repo: repo.wishlist_entries(), done)

    def _render(self, records: list[dict]) -> None:
        _clear(self.rows)
        self.status.set_label(f"{len(records)} {'title' if len(records) == 1 else 'titles'}")
        self.content.set_visible_child_name("results" if records else "empty")
        for entry in records:
            library = str(entry["library_type"])
            available = bool(entry["in_library"])
            subtitle = f"{LIBRARY_LABELS.get(library, library)} · " + ("In library" if available else "Not in library")
            row = Adw.ActionRow(title=str(entry["title"]), subtitle=subtitle)
            row.set_use_markup(False)
            row.set_title_lines(2)
            row.set_subtitle_lines(2)
            identity = (library, str(entry["title_key"]))
            remove = Gtk.Button(label="Dismiss" if available else "Remove", valign=Gtk.Align.CENTER,
                                sensitive=identity not in self._busy)
            remove.set_tooltip_text("Remove from Wishlist")
            remove.connect("clicked", lambda _button, item=entry: self._remove(item))
            row.add_suffix(remove)
            if available and entry.get("title_id") is not None:
                row.set_activatable(True)
                row.connect("activated", lambda _row, item=entry:
                            self.on_open_title(int(item["title_id"])))
            self.rows.append(row)

    def _remove(self, entry: dict) -> None:
        identity = (str(entry["library_type"]), str(entry["title_key"]))
        if identity in self._busy:
            return
        self._busy.add(identity)

        def done(removed: object, error: str | None) -> None:
            self._busy.discard(identity)
            if self._closed:
                return
            self.reload()
            if error:
                self._notify(f"Could not remove title: {error}")
            elif removed:
                self._notify("Removed from Wishlist", lambda: self._undo(removed))
            else:
                self._notify("This title is no longer in Wishlist")

        watching_task(self.database_path, lambda repo: repo.remove_wishlist(*identity), done)

    def _undo(self, entry: dict) -> None:
        def done(restored: object, error: str | None) -> None:
            if self._closed:
                return
            self.reload()
            if error:
                self._notify(f"Could not restore title: {error}")
            elif not restored:
                self._notify("This title is already in Wishlist")
        watching_task(self.database_path, lambda repo: repo.restore_wishlist(entry), done)

    def _notify(self, message: str, undo: Callable[[], None] | None = None) -> None:
        if self._toast is not None:
            self._toast.dismiss()
        toast = Adw.Toast(title=message, timeout=8)
        if undo is not None:
            toast.set_button_label("Undo")
            toast.connect("button-clicked", lambda *_: undo())
        self._toast = toast
        self.toasts.add_toast(toast)

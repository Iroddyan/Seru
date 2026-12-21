"""Home section visibility and ordering preferences."""
from __future__ import annotations

from collections.abc import Callable

from ..config.settings import HOME_SECTION_LABELS, HOME_SECTION_ORDER, LIBRARY_LABELS
from .library_gi import Adw, Gtk


class HomeSectionsDialog(Adw.Dialog):
    """Edit a draft; apply only after saving preferences successfully."""

    def __init__(self, order: list[str], hidden: set[str],
                 on_save: Callable[..., None], *,
                 hidden_titles: dict[tuple[str, str], str] | None = None) -> None:
        super().__init__(title="Customize Home", content_width=500, content_height=600)
        self.order, self.hidden = list(order), set(hidden)
        self.on_save = on_save
        self.rows = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        self.error = Gtk.Label(xalign=0, wrap=True)
        self.error.add_css_class("error")
        self.save_button = Gtk.Button(label="Save", halign=Gtk.Align.END)
        self.save_button.add_css_class("suggested-action")
        self.save_button.connect("clicked", self._save)
        reset = Gtk.Button(label="Restore Defaults")
        reset.connect("clicked", self._reset)
        cancel = Gtk.Button(label="Cancel")
        cancel.connect("clicked", lambda *_: self.close())
        actions = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8, halign=Gtk.Align.END)
        actions.append(cancel)
        actions.append(self.save_button)
        body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12,
                       margin_top=18, margin_bottom=18, margin_start=18, margin_end=18)
        body.append(Gtk.Label(label="Choose which sections appear and their order.", xalign=0, wrap=True))
        body.append(self.rows)
        body.append(reset)
        self.restore = {}
        if hidden_titles:
            label = Gtk.Label(label="Restore hidden Continue titles", xalign=0)
            label.add_css_class("heading")
            body.append(label)
            for identity, title in sorted(hidden_titles.items(), key=lambda item: item[1].casefold()):
                check = Gtk.CheckButton(label=f"{title} · {LIBRARY_LABELS[identity[0]]}")
                self.restore[identity] = check
                body.append(check)
        body.append(self.error)
        body.append(actions)
        scroll = Gtk.ScrolledWindow(hscrollbar_policy=Gtk.PolicyType.NEVER,
                                    vscrollbar_policy=Gtk.PolicyType.AUTOMATIC, child=body)
        toolbar = Adw.ToolbarView(content=scroll)
        toolbar.add_top_bar(Adw.HeaderBar())
        self.set_child(toolbar)
        self._render()

    def _render(self, focus_key: str | None = None, direction: int = 0) -> None:
        while child := self.rows.get_first_child():
            self.rows.remove(child)
        for index, key in enumerate(self.order):
            label = HOME_SECTION_LABELS[key]
            row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
            switch = Gtk.Switch(active=key not in self.hidden, valign=Gtk.Align.CENTER)
            switch.update_property([Gtk.AccessibleProperty.LABEL], [f"Show {label}"])
            switch.connect("notify::active", self._visibility_changed, key)
            name = Gtk.Label(label=label, xalign=0, hexpand=True, wrap=True)
            up = Gtk.Button(icon_name="go-up-symbolic", tooltip_text=f"Move {label} up",
                            sensitive=index > 0)
            down = Gtk.Button(icon_name="go-down-symbolic", tooltip_text=f"Move {label} down",
                              sensitive=index < len(self.order) - 1)
            up.update_property([Gtk.AccessibleProperty.LABEL], [f"Move {label} up"])
            down.update_property([Gtk.AccessibleProperty.LABEL], [f"Move {label} down"])
            up.connect("clicked", self._move, key, -1)
            down.connect("clicked", self._move, key, 1)
            for child in (switch, name, up, down):
                row.append(child)
            self.rows.append(row)
            if key == focus_key:
                button = up if direction < 0 else down
                if not button.get_sensitive():
                    button = down if direction < 0 else up
                button.grab_focus()

    def _visibility_changed(self, switch: Gtk.Switch, _property: object, key: str) -> None:
        if switch.get_active():
            self.hidden.discard(key)
        else:
            self.hidden.add(key)

    def _move(self, _button: Gtk.Button, key: str, direction: int) -> None:
        index = self.order.index(key)
        target = index + direction
        if 0 <= target < len(self.order):
            self.order[index], self.order[target] = self.order[target], self.order[index]
            self._render(key, direction)

    def _reset(self, *_args: object) -> None:
        self.order, self.hidden = list(HOME_SECTION_ORDER), set()
        self._render()

    def _save(self, *_args: object) -> None:
        try:
            restore = [key for key, check in self.restore.items() if check.get_active()]
            if restore:
                self.on_save(list(self.order), set(self.hidden), restore=restore)
            else:
                self.on_save(list(self.order), set(self.hidden))
        except OSError as error:
            self.error.set_label(f"Could not save Home preferences: {error}")
            return
        self.close()

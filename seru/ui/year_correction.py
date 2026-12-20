"""Small editor for a title's locally saved release-year correction."""
from __future__ import annotations

from collections.abc import Callable
from .library_gi import Adw, Gtk


class YearCorrectionDialog(Adw.Dialog):
    def __init__(self, title: str, correction: int | None,
                 on_save: Callable[[int | None], None]) -> None:
        super().__init__(title="Correct Release Year", content_width=440)
        self.on_save = on_save
        body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12,
                       margin_top=18, margin_bottom=18, margin_start=18, margin_end=18)
        body.append(Gtk.Label(label=title, xalign=0, wrap=True))
        body.append(Gtk.Label(label="Enter a year from 1800 to 2199. Leave blank to use the automatic year.",
                              xalign=0, wrap=True))
        self.entry = Gtk.Entry(text=str(correction) if correction is not None else "",
                               input_purpose=Gtk.InputPurpose.DIGITS, placeholder_text="Automatic")
        self.entry.update_property([Gtk.AccessibleProperty.LABEL], ["Release year"])
        body.append(self.entry)
        self.error = Gtk.Label(xalign=0, wrap=True)
        self.error.add_css_class("error")
        body.append(self.error)
        buttons = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8, halign=Gtk.Align.END)
        cancel = Gtk.Button(label="Cancel")
        cancel.connect("clicked", lambda *_: self.close())
        save = Gtk.Button(label="Save")
        save.add_css_class("suggested-action")
        save.connect("clicked", self._save)
        buttons.append(cancel)
        buttons.append(save)
        body.append(buttons)
        toolbar = Adw.ToolbarView(content=body)
        toolbar.add_top_bar(Adw.HeaderBar())
        self.set_child(toolbar)

    def _save(self, *_args: object) -> None:
        value = self.entry.get_text().strip()
        if value and (len(value) != 4 or not value.isascii() or not value.isdigit()
                      or not 1800 <= int(value) <= 2199):
            self.error.set_label("Enter a year from 1800 to 2199, or leave it blank.")
            return
        try:
            self.on_save(int(value) if value else None)
        except Exception as error:
            self.error.set_label(f"Could not save the year: {error}")
            return
        self.close()

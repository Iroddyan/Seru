"""Shared title, optional context and actions for destination pages."""
from __future__ import annotations

from .library_gi import Gtk, Pango


class PageHeader(Gtk.Box):
    def __init__(self, title: str, subtitle: str = "", *, inset: bool = True) -> None:
        super().__init__(orientation=Gtk.Orientation.HORIZONTAL, spacing=12,
                         margin_top=18 if inset else 0,
                         margin_bottom=8 if inset else 0,
                         margin_start=18 if inset else 0,
                         margin_end=18 if inset else 0)
        labels = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2, hexpand=True)
        self.title = Gtk.Label(label=title, xalign=0, ellipsize=Pango.EllipsizeMode.END)
        self.title.add_css_class("title-1")
        labels.append(self.title)
        self.subtitle = Gtk.Label(label=subtitle, xalign=0, wrap=True)
        self.subtitle.add_css_class("dim-label")
        labels.append(self.subtitle)
        self.append(labels)
        self.actions = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8,
                               valign=Gtk.Align.CENTER)
        self.append(self.actions)

    def set_title(self, title: str) -> None:
        self.title.set_label(title)

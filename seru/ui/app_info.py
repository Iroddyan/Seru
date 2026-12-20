"""Read-only, asynchronously loaded App Info settings page."""
from __future__ import annotations

import threading
import weakref

import gi
gi.require_version("Adw", "1")
from gi.repository import Adw, GLib, Gtk

from ..app_info import AppInfo, read_app_info


def _fact_row(title: str, value: str) -> Adw.ActionRow:
    row = Adw.ActionRow(use_markup=False)
    row.set_title(title)
    row.set_subtitle(value)
    row.set_subtitle_lines(0)
    return row


class AppInfoPage(Adw.PreferencesPage):
    """Display current facts without blocking GTK or requiring package support."""

    def __init__(self, loader=read_app_info, clipboard_writer=None) -> None:
        super().__init__(title="App Info", icon_name="dialog-information-symbolic")
        self.info: AppInfo | None = None
        self._clipboard_writer = clipboard_writer
        self.running_group = Adw.PreferencesGroup(title="Running App")
        self.add(self.running_group)
        self.package_group = Adw.PreferencesGroup(title="Installed RPM")
        self.status_row = _fact_row("Package Information", "Loading local package information…")
        self.package_group.add(self.status_row)
        self.add(self.package_group)

        copy_group = Adw.PreferencesGroup(title="Copy Information", description=(
            "The default copy omits the install date and build host. No information is sent automatically."))
        self.include_private = Gtk.CheckButton(label="Include install date and build host")
        private_row = Adw.ActionRow(title="Optional Details", use_markup=False)
        private_row.add_suffix(self.include_private)
        private_row.set_activatable_widget(self.include_private)
        copy_group.add(private_row)
        self.copy_button = Gtk.Button(label="Copy Information", valign=Gtk.Align.CENTER,
                                      sensitive=False)
        self.copy_button.connect("clicked", self._copy)
        copy_row = Adw.ActionRow(title="Copy to Clipboard", use_markup=False)
        copy_row.add_suffix(self.copy_button)
        copy_row.set_activatable_widget(self.copy_button)
        copy_group.add(copy_row)
        self.add(copy_group)

        page_ref = weakref.ref(self)

        def load() -> None:
            try:
                info = loader()
            except Exception:
                # A failed optional probe must never prevent Settings from opening.
                from .. import __version__
                info = AppInfo(__version__, "Not available", (),
                               "RPM package information is not available.")
            GLib.idle_add(deliver, info)

        def deliver(info: AppInfo) -> bool:
            page = page_ref()
            if page is not None:
                page._show_info(info)
            return GLib.SOURCE_REMOVE

        threading.Thread(target=load, name="seru-app-info", daemon=True).start()

    def _show_info(self, info: AppInfo) -> None:
        self.info = info
        self.running_group.add(_fact_row("Version", info.running_version))
        self.running_group.add(_fact_row("Installation", info.ownership))
        self.status_row.set_subtitle(info.package_status)
        for field in info.package:
            self.package_group.add(_fact_row(field.label, field.value))
        self.copy_button.set_sensitive(True)

    def _copy(self, _button: Gtk.Button) -> None:
        if self.info is not None:
            report = self.info.report(self.include_private.get_active())
            if self._clipboard_writer is not None:
                self._clipboard_writer(report)
            else:
                self.get_clipboard().set(report)

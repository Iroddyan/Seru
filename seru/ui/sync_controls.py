"""Compact top-bar control for one background sync: manual button, progress, last result."""
from __future__ import annotations

import gi

gi.require_version("Adw", "1")
gi.require_version("Gtk", "4.0")
from gi.repository import Adw, Gtk, Pango


class SyncControl(Gtk.Box):
    """[ Refresh · Label ]  [progress bar]  short status text."""

    def __init__(self, label: str, tooltip: str, on_run: object) -> None:
        super().__init__(orientation=Gtk.Orientation.HORIZONTAL, spacing=6, valign=Gtk.Align.CENTER)
        self.button = Gtk.Button(tooltip_text=tooltip)
        self.button.add_css_class("flat")
        self.button.set_child(Adw.ButtonContent(label=label, icon_name="view-refresh-symbolic"))
        self.button.connect("clicked", lambda _button: on_run())
        self.append(self.button)

        self.progress = Gtk.ProgressBar(valign=Gtk.Align.CENTER, width_request=64, visible=False)
        self.progress.set_pulse_step(0.12)
        self.append(self.progress)

        # Fixed width so the bar does not jump around while the text changes.
        self.status = Gtk.Label(xalign=0, width_chars=16, max_width_chars=16,
                                ellipsize=Pango.EllipsizeMode.END)
        self.status.add_css_class("dim-label")
        self.status.add_css_class("caption")
        self.append(self.status)

    def set_running(self, text: str, tooltip: str | None = None) -> None:
        self.button.set_sensitive(False)
        self.progress.set_visible(True)
        self.progress.set_fraction(0.0)
        self.status.set_label(text)
        self.status.set_tooltip_text(tooltip)

    def set_progress(self, text: str, fraction: float | None = None,
                     tooltip: str | None = None) -> None:
        """Show progress; a fraction fills the bar, None just pulses it."""
        self.progress.set_visible(True)
        if fraction is None:
            self.progress.pulse()
        else:
            self.progress.set_fraction(max(0.0, min(1.0, fraction)))
        self.status.set_label(text)
        if tooltip is not None:
            self.status.set_tooltip_text(tooltip)

    def set_idle(self, text: str, tooltip: str | None = None) -> None:
        self.button.set_sensitive(True)
        self.progress.set_visible(False)
        self.status.set_label(text)
        self.status.set_tooltip_text(tooltip)

"""Consistent grid-cell bounds for interactive card grids."""
from __future__ import annotations

from .library_gi import Gdk, Gtk

_provider: Gtk.CssProvider | None = None


def align_card_grid(grid: Gtk.FlowBox) -> None:
    """Remove the default FlowBoxChild inset so hover and focus match each card."""
    global _provider
    grid.add_css_class("aligned-card-grid")
    display = Gdk.Display.get_default()
    if display is None or _provider is not None:
        return
    provider = Gtk.CssProvider()
    provider.load_from_data(b"flowbox.aligned-card-grid > flowboxchild { padding: 0; }")
    Gtk.StyleContext.add_provider_for_display(display, provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
    _provider = provider

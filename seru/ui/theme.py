"""Shared application color tokens, respecting the current light/dark theme."""
from __future__ import annotations

from .library_gi import Adw, Gdk, Gtk

_provider = None
_style_manager = None


def install_theme() -> None:
    global _provider, _style_manager
    if _provider is not None:
        return
    display = Gdk.Display.get_default()
    if display is None:
        return
    _provider = Gtk.CssProvider()
    _style_manager = Adw.StyleManager.get_default()

    def update(*_args):
        # Darker gold on light backgrounds preserves readable rating text.
        gold = '#e5b73b' if _style_manager.get_dark() else '#805600'
        _provider.load_from_string(f'''
            @define-color seru_gold {gold};
            @define-color seru_gold_fill #e5b73b;
            @define-color seru_gold_fg #241900;
            @define-color seru_scrim_dark rgba(16, 19, 24, 0.72);
            @define-color seru_scrim_mid rgba(16, 19, 24, 0.46);
        ''')

    _style_manager.connect('notify::dark', update)
    update()
    Gtk.StyleContext.add_provider_for_display(display, _provider,
                                               Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)

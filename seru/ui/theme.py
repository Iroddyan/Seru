"""Shared application color tokens, respecting the current light/dark theme."""
from __future__ import annotations

from .library_gi import Adw, Gdk, Gtk

# Stable library colours, with stronger contrast on light backgrounds.
STATS_DARK = ("#a5acff", "#5cdeca", "#ffb477", "#f58eb7", "#70c6ff", "#9a9cab")
STATS_LIGHT = ("#5562c4", "#128274", "#b25a10", "#bd3b75", "#1876aa", "#717480")

_provider = None
_style_manager = None

_SYMBOLIC_INK_DARK = "#f2f2f2"
_SYMBOLIC_INK_LIGHT = "#202024"


def recolor_symbolic_svg(markup: str, *, dark: bool) -> str:
    """Apply the theme's foreground token to bundled monochrome SVG artwork.

    The genre set contains both explicit black strokes and currentColor fills.
    Recolor both through the same token so their contrast stays consistent.
    """
    ink = _SYMBOLIC_INK_DARK if dark else _SYMBOLIC_INK_LIGHT
    return markup.replace("#000000", ink).replace("currentColor", ink)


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
        media_bg = '#101116' if _style_manager.get_dark() else '@window_bg_color'
        media_link = '#abb6ff' if _style_manager.get_dark() else '#424f96'
        stats_surface = '#191a22' if _style_manager.get_dark() else '@card_bg_color'
        _provider.load_from_string(f'''
            @define-color seru_stats_surface {stats_surface};
            @define-color seru_media_bg {media_bg};
            @define-color seru_media_link {media_link};
            @define-color seru_playback #abb6ff;
            @define-color seru_playback_fg #10121c;
            @define-color seru_playback_well #14151c;
            @define-color seru_progress #99a7ff;
            @define-color seru_gold {gold};
            @define-color seru_gold_fill #e5b73b;
            @define-color seru_gold_fg #241900;
            @define-color seru_scrim_dark rgba(16, 19, 24, 0.72);
            @define-color seru_scrim_mid rgba(16, 19, 24, 0.46);
            @define-color seru_logo_plate_light #f4f4f4;
            @define-color seru_logo_plate_dark #202024;
        ''')

    _style_manager.connect('notify::dark', update)
    update()
    Gtk.StyleContext.add_provider_for_display(display, _provider,
                                               Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)

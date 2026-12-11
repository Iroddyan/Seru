"""Process-local bundled fonts and one display-wide appearance provider."""
from __future__ import annotations

import logging
import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
gi.require_version("PangoCairo", "1.0")
from gi.repository import Adw, Gdk, GLib, Gtk, PangoCairo

from ..presentation.fonts import DEFAULT_FONT_KEY, bundled_fonts

logger = logging.getLogger(__name__)
_registered: set[str] = set()
_provider: Gtk.CssProvider | None = None


def register_fonts() -> tuple[str, ...]:
    """Load font files into Pango's app font map without installing them globally.

    Pango 1.56+ supports application font files directly. Preserve system fonts
    in the map so Japanese titles and other missing glyphs still have fallback.
    """
    font_map = PangoCairo.FontMap.get_default()
    errors = []
    for family in bundled_fonts():
        for face in family.faces:
            path = str(face.path)
            if path in _registered:
                continue
            try:
                if not hasattr(font_map, "add_font_file"):
                    raise RuntimeError("Bundled fonts require Pango 1.56 or newer.")
                if not font_map.add_font_file(path):
                    raise RuntimeError(f"Could not load {face.path.name}.")
                _registered.add(path)
            except (GLib.Error, OSError, RuntimeError) as error:
                errors.append(str(error))
    return tuple(dict.fromkeys(errors))


def apply_appearance(data: dict) -> tuple[str, ...]:
    """Apply only typography/theme, leaving library work and preferences alone."""
    global _provider
    errors = register_fonts()
    families = {family.key: family for family in bundled_fonts()}
    family = families.get(data.get("font"), families[DEFAULT_FONT_KEY]).family
    display = Gdk.Display.get_default()
    if display is not None:
        if _provider is None:
            _provider = Gtk.CssProvider()
            Gtk.StyleContext.add_provider_for_display(
                display, _provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION + 50)
        # Font size is intentionally inherited: preserve system text scaling.
        _provider.load_from_string(f'* {{ font-family: "{family}", sans-serif; }}')
    Adw.StyleManager.get_default().set_color_scheme({
        "system": Adw.ColorScheme.DEFAULT, "light": Adw.ColorScheme.FORCE_LIGHT,
        "dark": Adw.ColorScheme.FORCE_DARK,
    }.get(data.get("theme"), Adw.ColorScheme.DEFAULT))
    for error in errors:
        logger.warning("Bundled font unavailable: %s", error)
    return errors

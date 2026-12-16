"""Shared sizes and the stylesheet for the library and detail views."""
from __future__ import annotations

from .library_gi import Gdk, Gtk

POSTER_W, POSTER_H = 168, 252  # cached texture size (also used by the hero poster)
# Library grid posters and the detail-page hero poster share one size (2:3).
GRID_POSTER_W, GRID_POSTER_H = 160, 240
HERO_POSTER_W, HERO_POSTER_H = GRID_POSTER_W, GRID_POSTER_H
EPISODE_THUMB_WIDTH, EPISODE_THUMB_HEIGHT = 120, 104
WIDE_POSTER_W, WIDE_POSTER_H = 100, 150
WIDE_CARD_WIDTH = 364

_DETAIL_CSS = b"""
.show-banner-frame { border-radius: 18px; }
button.show-more-link,
button.show-more-link:hover,
button.show-more-link:active { padding: 0; min-height: 0; background: transparent; box-shadow: none; }
.detail-page { background-color: @window_bg_color; }
.hero-left-scrim { background-image: linear-gradient(to right, @seru_scrim_dark 0%, @seru_scrim_mid 24%, rgba(16, 19, 24, 0) 45%); }
.hero-bottom-scrim { background-image: linear-gradient(to bottom, alpha(@window_bg_color, 0) 0%, alpha(@window_bg_color, 0) 55%, alpha(@window_bg_color, 0.78) 78%, @window_bg_color 100%); }
.hero-info { padding: 20px 32px 20px 24px; }
.hero-poster { border-radius: 12px; box-shadow: 0 8px 24px rgba(0, 0, 0, 0.55); background-color: alpha(@headerbar_bg_color, 0.75); }
.hero-title { font-size: 32px; font-weight: 800; }
.hero-meta { opacity: 0.92; }
.hero-on-art .hero-title { color: white; text-shadow: 0 2px 10px rgba(0, 0, 0, 0.6); }
.hero-on-art label.hero-meta { color: white; background-color: alpha(black, 0.65); border-radius: 5px; padding: 2px 6px; }
.hero-watch-button { background-color: @accent_bg_color; color: @accent_fg_color; font-weight: 700; }
.hero-watch-button:hover { background-color: @accent_bg_color; color: @accent_fg_color; }
.show-detail-control,
.show-detail-control:hover,
.show-detail-control:active { background-color: alpha(@window_bg_color, 0.86); color: @window_fg_color; }
.show-title-label { font-size: 30px; font-weight: 700; }
.show-original-title { font-size: 17px; }
.show-meta-line { font-size: 17px; }
.watch-tag { background-color: alpha(@headerbar_bg_color, 0.9); border-radius: 999px; padding: 3px 12px; font-size: 12px; font-weight: 700; }
.show-tag-bar { background-color: @headerbar_bg_color; border-radius: 999px; padding: 6px 12px; }
.show-tag-bar > link { color: @window_fg_color; text-decoration: none; }
.show-tag-bar > link:hover { color: @accent_color; }
button.metadata-link,
button.metadata-link:hover,
button.metadata-link:active { min-height: 0; padding: 0; background: transparent; box-shadow: none; }
button.metadata-link { color: @accent_color; }
.hero-on-art button.metadata-link,
.hero-on-art button.metadata-link:hover,
.hero-on-art button.metadata-link:active { color: white; background-color: alpha(black, 0.65); border-radius: 5px; padding: 2px 6px; }
button.metadata-link.rating-link { color: @seru_gold; }
.hero-on-art button.metadata-link.rating-link { color: @seru_gold_fill; }
.poster-card.rating-highlight { border: 3px solid @accent_bg_color; box-shadow: 0 0 0 3px alpha(@accent_bg_color, 0.45); }
.rating-selected-label { color: @accent_color; font-size: 12px; font-weight: 700; }
.tag-results-title { font-size: 24px; font-weight: 700; }
.tag-logo-well { padding: 10px 18px; border-radius: 10px; background-color: alpha(@window_fg_color, 0.06); }
.poster-art { border-radius: 12px; }
.favorite-backdrop, .favorite-backdrop .poster-art { border-radius: 12px; }
button.personal-favorite-card { min-width: 0; padding: 0; border-radius: 12px; }
button.poster-card { border-radius: 12px; padding: 0; }
.watching-card .watching-menu { opacity: 0; }
.watching-card:hover .watching-menu, .watching-card:focus-within .watching-menu { opacity: 1; }
.poster-title { font-size: 1em; font-weight: 600; }
.personal-rank { font-size: 0.85em; font-weight: 700; }
.ranking-position { color: @seru_gold; font-size: 0.92em; font-weight: 800; }
.personal-rank > link { color: @seru_gold; text-decoration: none; }
.personal-rank > link:hover { text-decoration: underline; }
.poster-rating { color: @seru_gold; }
.poster-details { font-size: 0.85em; }
.show-section-title { font-size: 20px; font-weight: 700; margin-top: 8px; }
.episode-season-selector { font-size: 20px; font-weight: 700; }
.episode-grid { margin-top: 4px; }
.episode-tile { background-color: @card_bg_color; border-radius: 12px; }
.episode-thumbnail, .episode-thumbnail-placeholder { border-radius: 12px 12px 0 0; }
.episode-tile-body { padding: 4px 6px 2px 6px; }
.episode-title { font-size: 14px; font-weight: 600; min-height: 36px; }
.episode-play { min-width: 26px; min-height: 26px; padding: 0; }
.episode-thumbnail-placeholder { background-color: alpha(@headerbar_bg_color, 0.75); color: alpha(@window_fg_color, 0.55); }
.episode-chip { background-color: alpha(@headerbar_bg_color, 0.9); border-radius: 999px; padding: 1px 4px; font-size: 11px; }
.episode-state { font-size: 11px; color: alpha(@window_fg_color, 0.72); }
.episode-progress trough { min-height: 3px; border-radius: 99px; }
.episode-progress progress { min-height: 3px; border-radius: 99px; background-color: @accent_bg_color; }
"""
_css_provider: Gtk.CssProvider | None = None


def install_detail_css() -> None:
    """Add the stylesheet to the default display, once."""
    from .theme import install_theme
    install_theme()
    global _css_provider
    if _css_provider is not None:
        return
    display = Gdk.Display.get_default()
    if display is None:
        return
    provider = Gtk.CssProvider()
    provider.load_from_data(_DETAIL_CSS)
    Gtk.StyleContext.add_provider_for_display(display, provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
    _css_provider = provider

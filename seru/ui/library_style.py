"""Shared sizes and the stylesheet for the library and detail views."""
from __future__ import annotations

from .library_gi import Gdk, Gtk

POSTER_W, POSTER_H = 168, 252  # cached texture size
# Library grid posters share a compact size; the detail hero uses a taller 2:3 frame.
GRID_POSTER_W, GRID_POSTER_H = 160, 240
HERO_POSTER_W, HERO_POSTER_H = 216, 324
EPISODE_THUMB_WIDTH, EPISODE_THUMB_HEIGHT = 120, 104
WIDE_POSTER_W, WIDE_POSTER_H = 100, 150
WIDE_CARD_WIDTH = 364

_DETAIL_CSS = b"""
.show-banner-frame { border-radius: 18px; }
button.show-more-link,
button.show-more-link:hover,
button.show-more-link:active { padding: 0; min-height: 0; background: transparent; box-shadow: none; }
.detail-page { background-color: @window_bg_color; }
.hero-left-scrim { background-image: linear-gradient(45deg, rgba(10, 12, 16, 0.92) 0%, rgba(10, 12, 16, 0.82) 32%, rgba(10, 12, 16, 0.48) 68%, rgba(10, 12, 16, 0.08) 100%); }
.hero-info { padding: 18px 32px 18px 0; }
.hero-poster { border-radius: 12px; box-shadow: 0 8px 24px rgba(0, 0, 0, 0.55); background-color: alpha(@headerbar_bg_color, 0.75); }
.hero-title { font-size: 34px; font-weight: 800; color: @window_fg_color; }
.hero-meta, .hero-secondary, .hero-watch-state, .hero-status { color: @window_fg_color; }
.hero-meta, .hero-secondary, .hero-watch-state, .hero-status { font-size: 16px; }
.hero-synopsis { font-size: 15px; color: alpha(@window_fg_color, 0.86); }
.hero-on-art .hero-synopsis { color: alpha(white, 0.90); text-shadow: 0 1px 5px rgba(0, 0, 0, 0.90); }
.hero-watch-state { font-weight: 700; }
.hero-status { font-weight: 600; }
.hero-fact-separator, .hero-tag-separator { color: alpha(@window_fg_color, 0.68); }
.hero-info label { min-width: 0; }
.hero-info .personal-rank { font-size: 15px; font-weight: 700; }
.hero-tag-row { min-height: 0; }
button.show-tag-link,
button.show-tag-link:hover,
button.show-tag-link:active { min-height: 0; padding: 0; border-radius: 0; color: @window_fg_color; background: transparent; box-shadow: none; }
.hero-on-art button.show-tag-link,
.hero-on-art button.show-tag-link:hover,
.hero-on-art button.show-tag-link:active { color: white; }
.hero-on-art .hero-title,
.hero-on-art .hero-meta,
.hero-on-art .hero-secondary,
.hero-on-art .hero-watch-state,
.hero-on-art .hero-status,
.hero-on-art .hero-fact-separator,
.hero-on-art .hero-tag-separator { color: white; text-shadow: 0 1px 5px rgba(0, 0, 0, 0.90); }
.hero-on-art .hero-fact-separator,
.hero-on-art .hero-tag-separator { color: alpha(white, 0.72); }
.hero-watch-button { background-color: @accent_bg_color; color: @accent_fg_color; font-weight: 700; }
.hero-watch-button:hover { background-color: @accent_bg_color; color: @accent_fg_color; }
.hero-playback-actions.linked { margin-top: 0; }
.hero-playback-more { min-width: 38px; }
.hero-playback-menu { padding: 6px; }
.show-detail-control,
.show-detail-control:hover,
.show-detail-control:active { background-color: alpha(@window_bg_color, 0.86); color: @window_fg_color; }
menubutton.show-detail-control,
menubutton.show-detail-control > button { border-radius: 9999px; }
.show-title-label { font-size: 30px; font-weight: 700; }
.show-original-title { font-size: 15px; }
.show-meta-line { font-size: 17px; }
button.metadata-link,
button.metadata-link:hover,
button.metadata-link:active { min-height: 0; padding: 0; background: transparent; box-shadow: none; }
button.metadata-link,
button.metadata-link:hover,
button.metadata-link:active { color: @window_fg_color; }
button.metadata-link.rating-link { color: @seru_gold; }
.hero-on-art button.metadata-link,
.hero-on-art button.metadata-link:hover,
.hero-on-art button.metadata-link:active { color: white; text-shadow: 0 1px 5px rgba(0, 0, 0, 0.90); }
.hero-on-art button.metadata-link.rating-link,
.hero-on-art button.metadata-link.rating-link:hover { color: @seru_gold_fill; }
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
.continue-time { font-feature-settings: "tnum"; }
button.continue-action { color: white; font-weight: 800; min-height: 26px; padding: 0 4px; }
button.continue-action:hover { background-color: @accent_bg_color; color: @accent_fg_color; }
.episode-progress.continue-progress trough { min-height: 6px; background-color: alpha(white, 0.35); }
.episode-progress.continue-progress progress { min-height: 6px; }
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

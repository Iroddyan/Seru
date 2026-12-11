"""SQLite-backed library and anime-detail views.

The code lives in the library_*.py modules next to this file. This module re-exports the
names it has always defined, so existing ``from .library import ...`` lines keep working.
"""
from __future__ import annotations

from ..database.repository import LibraryRepository, is_unwatched_location
from ..media.player import CelluloidBackend, PlayerBackend
from ..metadata.titles import preferred_display_title
from .library_background import METADATA_DETAIL_WORKERS as _METADATA_DETAIL_WORKERS
from .library_cards import poster_card, subtitle_markup
from .library_detail import (AnimeDetailPage,
                             episode_story_group as _episode_story_group,
                             season_kinds as _season_kinds)
from .library_format import count_line as _count_line
from .library_format import format_size
from .library_images import EPISODE_THUMBNAIL_DIR as _EPISODE_THUMBNAIL_DIR
from .library_images import EPISODE_THUMBNAIL_WORKERS as _EPISODE_THUMBNAIL_WORKERS
from .library_images import episode_thumbnail_path as _episode_thumbnail_path
from .library_images import generate_episode_thumbnail as _generate_episode_thumbnail
from .library_images import poster_texture
from .library_pages import LibraryPageBase
from .library_style import (
    _DETAIL_CSS,
    EPISODE_THUMB_HEIGHT,
    GRID_POSTER_H,
    GRID_POSTER_W,
    HERO_POSTER_H,
    HERO_POSTER_W,
    POSTER_H,
    POSTER_W,
)
from .library_style import install_detail_css as _install_detail_css
from .library_widgets import FixedWidthBin, HeroBackdrop
from .watched_library import WatchedLibraryPage
from .tag_results import TagResultsPage

__all__ = [
    "EPISODE_THUMB_HEIGHT", "GRID_POSTER_H", "GRID_POSTER_W", "HERO_POSTER_H", "HERO_POSTER_W",
    "POSTER_H", "POSTER_W", "_DETAIL_CSS", "_EPISODE_THUMBNAIL_DIR",
    "_EPISODE_THUMBNAIL_WORKERS", "_METADATA_DETAIL_WORKERS", "AnimeDetailPage",
    "CelluloidBackend", "FixedWidthBin", "HeroBackdrop", "LibraryPageBase",
    "LibraryRepository",
    "PlayerBackend", "TagResultsPage", "WatchedLibraryPage", "_count_line", "_episode_story_group",
    "_episode_thumbnail_path", "_generate_episode_thumbnail", "_install_detail_css",
    "_season_kinds", "format_size", "is_unwatched_location", "poster_card", "poster_texture",
    "preferred_display_title", "subtitle_markup",
]

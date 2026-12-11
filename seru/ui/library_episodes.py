"""Compatibility re-exports for episode grouping helpers now owned by library_detail."""
from __future__ import annotations

from .library_detail import (
    Episode,
    EpisodeLayout,
    GroupKey,
    MOVIES_KEY,
    _CODEC_NAMES,
    _STORY_WORD,
    _find_story_folder,
    _repeated_story_keys,
    build_episode_layout,
    codec_badge,
    episode_chips,
    episode_story_group,
    episode_title,
    resolution_badge,
    season_kinds,
    season_number,
    title_season,
)

__all__ = [
    "Episode", "EpisodeLayout", "GroupKey", "MOVIES_KEY", "_CODEC_NAMES",
    "_STORY_WORD", "_find_story_folder", "_repeated_story_keys", "build_episode_layout",
    "codec_badge", "episode_chips", "episode_story_group", "episode_title",
    "resolution_badge",
    "season_kinds", "season_number", "title_season",
]

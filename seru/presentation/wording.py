"""Canonical interface vocabulary. Keys are stable; labels are presentation only."""
from types import MappingProxyType

DESTINATIONS = MappingProxyType({
    "home": "Home",
    "watching": "Watching",
    "wishlist": "Wishlist",
    "watched": "Watched",
    "downloads": "Unwatched",
    "anime": "Anime",
    "tv": "TV Shows",
    "movies": "Movies",
    "cartoons": "Cartoons",
    "animated_movies": "Animated Movies",
    "favorites": "Favorites",
    "personal-favorites": "Personal Favorites",
    "studio": "Studios",
    "genres": "Genres",
    "people": "People",
    "years": "Years",
    "rankings": "Top Rated",
    "review": "Review",
    "statistics": "Statistics",
    "settings": "Settings",
})

ACTIONS = MappingProxyType({
    "scan_library": "Scan Library",
    "match_titles": "Match Titles",
    "update_details": "Update Details",
    "organize_files": "Organize Files…",
    "undo_organization": "Undo Organization…",
    "add_to_watching": "Save for Up Next",
    "remove_from_watching": "Remove from Up Next",
    "add_to_wishlist": "Add to Wishlist",
    "mark_as_watched": "Mark as Watched…",
    "add_to_favorites": "Add to Favorites",
    "remove_from_favorites": "Remove from Favorites",
    "compare_titles": "Compare Titles…",
    "edit_ranking": "Edit Ranking…",
    "play": "Play",
    "apply": "Apply",
    "reset": "Reset to Defaults",
    "cancel": "Cancel",
    "continue": "Continue",
    "done": "Done",
})

SETTINGS_GROUPS = MappingProxyType({
    "profile": "Profile",
    "libraries": "Libraries",
    "appearance": "Appearance",
    "maintenance": "Library Maintenance",
    "organization": "Organization",
    "scanning": "Scanning",
})

UNKNOWN_YEAR = "Year Unknown"
ALSO_IN_WATCHED = "Also in Watched"
UP_NEXT = "Up Next"


def home_unwatched_status(count: int, library: str) -> str:
    return f"{count:,} unwatched {library} {'title' if count == 1 else 'titles'}"


def home_review_status(count: int) -> str:
    return f"{count:,} {'file needs' if count == 1 else 'files need'} review"

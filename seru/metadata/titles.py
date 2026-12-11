"""Curated canonical display titles for provider title variants."""
from __future__ import annotations

import re


_TITLE_ALIASES = {
    "tengokudaimakyo": "Heavenly Delusion",
    "tengokudaimakyou": "Heavenly Delusion",
}


def preferred_display_title(candidate: object, fallback: str) -> str:
    """Prefer a known English display title for provider-specific title variants."""
    value = str(candidate or "").strip()
    if not value:
        return fallback
    key = re.sub(r"[^a-z0-9]", "", value.casefold())
    return _TITLE_ALIASES.get(key, value)

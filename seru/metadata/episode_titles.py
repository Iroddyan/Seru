"""Fetch and cache TMDB episode names for a show's detail page."""
from __future__ import annotations

import json
import os
from pathlib import Path
import tempfile
import time

from .backdrops import _get_json

_CACHE_TTL = 90 * 24 * 60 * 60


def _cache_path(tmdb_id: int) -> Path:
    root = Path(os.environ.get("XDG_CACHE_HOME", Path.home() / ".cache"))
    return root / "seru" / "episode-titles" / f"tv-{tmdb_id}.json"


def load_episode_titles(tmdb_id: int, seasons: set[int], credential: str) -> dict[tuple[int, int], str]:
    """Return season/episode names, fetching missing or expired seasons from TMDB."""
    path = _cache_path(tmdb_id)
    now = time.time()
    try:
        saved = json.loads(path.read_text(encoding="utf-8"))
        cached = saved.get("seasons", {}) if isinstance(saved, dict) else {}
        fresh = now - float(saved.get("fetched_at", 0)) < _CACHE_TTL
    except (OSError, ValueError, TypeError):
        cached, fresh = {}, False

    wanted = {int(season) for season in seasons}
    if not fresh:
        cached = {}
    for season in sorted(wanted - {int(value) for value in cached}):
        data = _get_json(f"/tv/{int(tmdb_id)}/season/{season}", credential,
                         {"language": "en-US"}, timeout=20)
        episodes = data.get("episodes", [])
        cached[str(season)] = {
            str(int(ep["episode_number"])): str(ep.get("name") or "").strip()
            for ep in episodes
            if isinstance(ep, dict) and ep.get("episode_number") is not None and ep.get("name")
        }

    if wanted:
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary: Path | None = None
        try:
            with tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=path.parent,
                                             delete=False) as stream:
                temporary = Path(stream.name)
                json.dump({"fetched_at": now, "seasons": cached}, stream, ensure_ascii=False)
                stream.write("\n")
            temporary.replace(path)
        finally:
            if temporary is not None and temporary.exists():
                temporary.unlink(missing_ok=True)

    result: dict[tuple[int, int], str] = {}
    for season, episodes in cached.items():
        if not isinstance(episodes, dict):
            continue
        for number, title in episodes.items():
            try:
                result[(int(season), int(number))] = str(title)
            except (TypeError, ValueError):
                continue
    return result

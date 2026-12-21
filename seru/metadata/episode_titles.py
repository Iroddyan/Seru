"""Fetch optional TMDB episode names without losing local or cached fallbacks."""
from __future__ import annotations

import json
import logging
import math
import os
from pathlib import Path
import tempfile
import time

from .backdrops import TmdbError, _get_json

_CACHE_TTL = 90 * 24 * 60 * 60
_MISSING_TTL = 24 * 60 * 60
logger = logging.getLogger(__name__)


def _cache_path(tmdb_id: int) -> Path:
    root = Path(os.environ.get("XDG_CACHE_HOME", Path.home() / ".cache"))
    return root / "seru" / "episode-titles" / f"tv-{tmdb_id}.json"


def _timestamp(value: object) -> float:
    try:
        number = float(value)
        return number if math.isfinite(number) else 0
    except (TypeError, ValueError, OverflowError):
        return 0


def _names(value: object) -> dict[str, str]:
    if not isinstance(value, dict):
        return {}
    return {str(int(number)): title.strip() for number, title in value.items()
            if str(number).isdigit() and isinstance(title, str) and title.strip()}


def _read_cache(path: Path) -> dict[str, dict]:
    try:
        saved = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if not isinstance(saved, dict) or not isinstance(saved.get("seasons"), dict):
        return {}
    result = {}
    for season, entry in saved["seasons"].items():
        if not str(season).isdigit() or not isinstance(entry, dict):
            continue
        if saved.get("version") == 2:
            result[str(int(season))] = {
                "episodes": _names(entry.get("episodes")),
                "fetched_at": _timestamp(entry.get("fetched_at")),
                "missing": entry.get("missing") is True,
            }
        else:  # Migrate the original single-timestamp cache in memory.
            result[str(int(season))] = {
                "episodes": _names(entry), "fetched_at": _timestamp(saved.get("fetched_at")),
                "missing": False,
            }
    return result


def _write_cache(path: Path, cached: dict[str, dict]) -> None:
    temporary: Path | None = None
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=path.parent,
                                         delete=False) as stream:
            temporary = Path(stream.name)
            json.dump({"version": 2, "seasons": cached}, stream, ensure_ascii=False)
            stream.write("\n")
        temporary.replace(path)
    except OSError:
        # Names can still be displayed when the optional disk cache is unavailable.
        logger.warning("Episode titles could not be cached; using fetched names for this page")
    finally:
        if temporary is not None:
            try:
                temporary.unlink(missing_ok=True)
            except OSError:
                pass  # Cleanup failure must not prevent displaying fetched names.


def load_episode_titles(tmdb_id: int, seasons: set[int], credential: str) -> dict[tuple[int, int], str]:
    """Return names per season, retaining stale names when optional lookups fail.

    Without a credential, use the local cache even when stale.
    Successful seasons are fresh for 90 days. A 404 is a missing resource, not a
    failed page: remember it for one day and continue other seasons. Authentication
    errors and outages are not saved as missing seasons and can be retried later.
    """
    path = _cache_path(tmdb_id)
    now = time.time()
    cached = _read_cache(path)
    wanted = {int(season) for season in seasons}
    changed = False
    for season in sorted(wanted):
        key = str(season)
        previous = cached.get(key, {})
        age = now - previous.get("fetched_at", 0)
        ttl = _MISSING_TTL if previous.get("missing") else _CACHE_TTL
        if not credential or (previous and 0 <= age < ttl):
            continue
        try:
            data = _get_json(f"/tv/{int(tmdb_id)}/season/{season}", credential,
                             {"language": "en-US"}, timeout=20)
            episodes = data.get("episodes")
            if not isinstance(episodes, list):
                raise TmdbError("Invalid TMDB episode response")
        except TmdbError as error:
            if error.status_code == 404:
                cached[key] = {"episodes": previous.get("episodes", {}),
                               "fetched_at": now, "missing": True}
                changed = True
                logger.info("No TMDB episode titles for TV %s, season %s; keeping local or cached names",
                            tmdb_id, season)
            else:
                # Do not print exception URLs or credentials in routine network diagnostics.
                logger.warning("Episode titles unavailable for TMDB TV %s, season %s (%s); keeping local or cached names",
                               tmdb_id, season, f"HTTP {error.status_code}" if error.status_code else "network or response error")
            continue
        names = {}
        for episode in episodes:
            if not isinstance(episode, dict):
                continue
            number, name = episode.get("episode_number"), episode.get("name")
            if (isinstance(number, int) and not isinstance(number, bool) and number >= 0
                    and isinstance(name, str) and name.strip()):
                names[str(number)] = name.strip()
        cached[key] = {"episodes": names, "fetched_at": now, "missing": False}
        changed = True

    if changed:
        _write_cache(path, cached)
    return {(season, int(number)): name
            for season in wanted for number, name in cached.get(str(season), {}).get("episodes", {}).items()}

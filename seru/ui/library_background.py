"""Slow lookups that run off the UI thread and report back through the GLib main loop."""
from __future__ import annotations

import json
import logging
import threading
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import TypeVar

from .library_data import open_repository
from .library_gi import GdkPixbuf, GLib

logger = logging.getLogger(__name__)
Result = TypeVar("Result")

METADATA_DETAIL_WORKERS = ThreadPoolExecutor(max_workers=2, thread_name_prefix="SeruMetadataDetail")


def _task(work: Callable[[], Result | None], on_done: Callable[[Result], None],
          description: str) -> Callable[[], None]:
    """Wrap work() so a non-None result reaches on_done() on the UI thread."""

    def deliver(result: Result) -> bool:
        on_done(result)
        return GLib.SOURCE_REMOVE

    def run() -> None:
        try:
            result = work()
        except Exception:  # these lookups are optional extras; the page works without them
            logger.warning("%s failed", description, exc_info=True)
            return
        if result is not None:
            GLib.idle_add(deliver, result)

    return run


def run_in_pool(work: Callable[[], Result | None], on_done: Callable[[Result], None],
                description: str) -> None:
    METADATA_DETAIL_WORKERS.submit(_task(work, on_done, description))


def run_in_daemon_thread(work: Callable[[], Result | None], on_done: Callable[[Result], None],
                         description: str) -> None:
    """For network calls that must not queue behind the pool or delay quitting."""
    threading.Thread(target=_task(work, on_done, description), name="SeruBackground",
                     daemon=True).start()


def load_studio_logo(database_path: Path, name: str) -> GdkPixbuf.Pixbuf | None:
    """Find the studio's cached TMDB logo."""
    from .studios import _cached_logo  # imported late: studios builds on the library views

    with open_repository(database_path) as repository:
        studios = repository.production_studios()
    needle = name.casefold()
    studio = next((item for item in studios if str(item["name"]).casefold() == needle), None)
    if studio is None or not studio.get("logo_path"):
        return None
    company_id = studio.get("company_id")
    path = _cached_logo(int(company_id) if company_id is not None else None,
                        str(studio["logo_path"]))
    if path is None:
        return None
    return GdkPixbuf.Pixbuf.new_from_file_at_scale(str(path), 260, 76, True)


def fetch_and_cache_details(database_path: Path, provider: str, provider_id: str,
                            kind: str) -> dict[str, object]:
    """Fetch full detail data and cache it for every title view."""
    from ..metadata.details import fetch_metadata_details
    from ..metadata.sync import load_tmdb_credential

    details = fetch_metadata_details(
        provider, provider_id, kind=kind,
        credential=load_tmdb_credential() if provider == "tmdb" else "",
    )
    details["seru_details_cached"] = True
    with open_repository(database_path) as repository:
        cached = repository.cached_metadata(provider, provider_id)
        repository.cache_metadata(
            provider, provider_id, json.dumps(details, ensure_ascii=False),
            cached["artwork_path"] if cached else None,
        )
    return details


def fetch_episode_titles(tmdb_id: int, seasons: set[int], season_one: int = 1) -> dict[tuple[int, int], str]:
    """Request provider seasons but return keys in the library's own numbering."""
    from ..metadata.episode_titles import load_episode_titles
    from ..metadata.sync import load_tmdb_credential

    credential = load_tmdb_credential()
    if season_one == 1 or 1 not in seasons:
        return load_episode_titles(tmdb_id, seasons, credential)
    names = load_episode_titles(tmdb_id, (seasons - {1}) | {season_one}, credential)
    local = {key: name for key, name in names.items() if key[0] in seasons}
    local.update({(1, number): name for (season, number), name in names.items() if season == season_one})
    return local

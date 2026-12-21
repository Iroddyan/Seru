"""Fetch full metadata details for every matched title, not just the ones whose page was opened.

Genres and studios live in a provider's *detail* record. Matching only stores a search result,
and the detail record used to be fetched (and cached with `seru_details_cached`) the first time a
title's page was opened, so the Genres and Studio pages could only list titles already visited.
This runner fills in the rest in the background.

  * Skip cached detail records. The separate credit pass checks its own freshness
    markers even if all the genre and studio data was already present.
  * A provider error stores nothing, so that title is retried on the next run. Several errors in
    a row (rate limiting, offline) stop the run early instead of hammering the provider.
  * AniList is rate limited to roughly 90 requests a minute, so calls are spaced out.

Use it through BackgroundSync(..., credential=..., runner=backfill_details).
"""
from __future__ import annotations

import json
import time
from dataclasses import dataclass
from pathlib import Path
from types import SimpleNamespace
from typing import Callable

from .details import SUPPORTED_PROVIDERS, fetch_metadata_details

_PAUSE_SECONDS = {"anilist": 0.8, "kitsu": 0.3, "tmdb": 0.1}
_MAX_CONSECUTIVE_ERRORS = 5


@dataclass
class DetailBackfillReport:
    fetched: int = 0     # a full detail record is now cached
    failed: int = 0      # provider error; retried next run
    skipped: int = 0     # already had details (or provider unavailable)
    unsupported: int = 0  # manual/local matches: there is no provider record to fetch
    stopped: bool = False
    credits: int = 0
    deferred: int = 0
    credits_unsupported: int = 0
    missing_credential: int = 0

    def summary(self) -> str:
        return (f"{self.fetched} detail records, {self.credits} credit updates, {self.deferred} deferred, "
                f"{self.failed} failed (will retry), "
                f"{self.credits_unsupported} without a credit source, "
                f"{self.missing_credential} waiting for a TMDB credential, "
                f"{self.skipped} already cached, {self.unsupported} manual/local (nothing to fetch)"
                + (", stopped early" if self.stopped else ""))


def _pending(repository, credential: str) -> tuple[list[tuple[str, str, str, str]], int, int]:
    """Return (jobs, skipped, unsupported); jobs are (provider, provider_id, kind, title)."""
    from ..database.repository import LIBRARY_TYPES

    jobs: dict[tuple[str, str], tuple[str, str, str, str]] = {}
    skipped = 0
    unsupported = 0
    seen: set[tuple[str, str]] = set()
    for library_type in LIBRARY_TYPES:
        for item in repository.list_anime(library_type, sort_by="title"):
            identity = (library_type, str(item["title_key"]))
            source = repository.metadata_override(*identity) or repository.metadata_match(*identity)
            if source is None:
                continue
            key = (str(source["provider"]), str(source["provider_id"]))
            if key in seen:
                continue
            seen.add(key)
            if key[0] not in SUPPORTED_PROVIDERS:
                unsupported += 1          # e.g. "local": a manual entry with no provider record
                continue
            if key[0] == "tmdb" and not credential:
                skipped += 1
                continue
            cached = repository.cached_metadata(*key)
            if cached is not None and cached["payload_json"]:
                try:
                    payload = json.loads(cached["payload_json"])
                except (TypeError, ValueError):
                    payload = None
                if isinstance(payload, dict) and payload.get("seru_details_cached"):
                    skipped += 1
                    continue
            jobs[key] = (key[0], key[1], str(item.get("kind") or "series"), str(item["title"]))
    return list(jobs.values()), skipped, unsupported


def backfill_details(database_path: Path, providers_for, artwork_dir: Path, *, credential: str = "",
                     should_stop: Callable[[], bool] | None = None,
                     on_result: Callable[[object, str, str], None] | None = None,
                     **_options) -> DetailBackfillReport:
    """BackgroundSync-compatible runner."""
    from ..database.repository import LibraryRepository   # imported late: needs Seru

    report = DetailBackfillReport()
    repository = LibraryRepository(database_path)
    try:
        jobs, report.skipped, report.unsupported = _pending(repository, credential)
        consecutive_errors = 0
        for index, (provider, provider_id, kind, title) in enumerate(jobs, start=1):
            if should_stop and should_stop():
                report.stopped = True
                break
            label = SimpleNamespace(title=title)
            try:
                details = fetch_metadata_details(provider, provider_id, kind=kind,
                                                 credential=credential if provider == "tmdb" else "")
            except Exception as error:
                report.failed += 1
                consecutive_errors += 1
                if on_result:
                    on_result(label, "failed", f"{index}/{len(jobs)} · {error}")
                if consecutive_errors >= _MAX_CONSECUTIVE_ERRORS:
                    report.stopped = True
                    break
                time.sleep(_PAUSE_SECONDS.get(provider, 0.5))
                continue
            consecutive_errors = 0
            details["seru_details_cached"] = True
            cached = repository.cached_metadata(provider, provider_id)
            repository.cache_metadata(provider, provider_id,
                                      json.dumps(details, ensure_ascii=False),
                                      cached["artwork_path"] if cached else None)
            report.fetched += 1
            if on_result:
                on_result(label, "fetched", f"{index}/{len(jobs)}")
            time.sleep(_PAUSE_SECONDS.get(provider, 0.5))
    finally:
        repository.close()
    if not (should_stop and should_stop()):
        from .credit_sync import backfill_credits
        backfill_credits(database_path, report, credential, should_stop or (lambda: False), on_result)
    return report

"""On-demand and bulk credit refresh. Only call from worker threads."""
from __future__ import annotations

from contextlib import closing
from types import SimpleNamespace

from .credits import fetch_credits
from .sync import load_tmdb_credential
from ..database.repository import LibraryRepository


def refresh_credits(repo, job, credential, stop=lambda: False, on_preview=None):
    if not job:
        return "skipped"
    if job.provider == "tmdb" and not credential:
        return "credential"
    token = repo.claim_credits(job)
    if not token:
        return "skipped"
    if job.provider not in ("anilist", "tmdb"):
        return repo.save_credits(job, token, unsupported=True)

    def preview(batch):
        if repo.save_credits(job, token, batch, preview=True) == "partial" and on_preview:
            on_preview()

    try:
        batch = fetch_credits(job.provider, job.provider_id, job.kind, credential, stop, preview)
    except InterruptedError:
        repo.release_credit_claim(job, token)
        return "cancelled"
    except (OSError, ValueError, TypeError, AttributeError):
        # Provider URLs can contain credentials. Never surface raw network exceptions.
        batch = None
    return repo.save_credits(job, token, batch)


def refresh_title(path, job, on_preview):
    with closing(LibraryRepository(path)) as repo:
        credential = load_tmdb_credential() if job.provider == "tmdb" else ""
        return refresh_credits(repo, job, credential, on_preview=on_preview)


def backfill_credits(path, report, credential, stop, on_result):
    with closing(LibraryRepository(path)) as repo:
        jobs = []
        for row in repo.connection.execute(repo._CARD_SELECT + " WHERE t.needs_review=0 GROUP BY t.title_id"):
            if stop():
                report.stopped = True
                return
            job = repo.credit_job(row["library_type"], row["title_key"], row["kind"])
            if not repo.credits_due(job):
                continue
            if not credential and job.provider == "tmdb":
                report.missing_credential += 1
                continue
            jobs.append((job, row["title"]))
        # Complete single-request titles before the paged AniList staff lists.
        jobs.sort(key=lambda entry: entry[0].provider == "anilist")
        # An outage on one service must not block the other libraries.
        failures = {}
        for i, (job, title) in enumerate(jobs, 1):
            if stop():
                report.stopped = True
                break
            if failures.get(job.provider, 0) >= 3:
                report.deferred += 1
                continue
            label = SimpleNamespace(title=title, credit_job=job)

            def preview():
                if on_result:
                    on_result(label, "preview", f"{i}/{len(jobs)} · Credits · Fetching staff")

            outcome = refresh_credits(repo, job, credential, stop, preview)
            if outcome == "cancelled":
                report.stopped = True
                break
            if outcome == "failed":
                failures[job.provider] = failures.get(job.provider, 0) + 1
                report.failed += 1
            elif outcome in ("complete", "partial", "empty"):
                failures[job.provider] = 0
                report.credits += 1
                report.deferred += int(outcome == "partial")
            elif outcome == "unsupported":
                report.credits_unsupported += 1
            if on_result:
                on_result(label, outcome, f"{i}/{len(jobs)} · Credits · {outcome}")

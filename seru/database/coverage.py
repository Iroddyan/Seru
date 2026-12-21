"""Read-only coverage of the current index, with durable per-title policies."""
from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import dataclass
import json

from ..metadata.canon_runs import canon_run
from ..metadata.episode_coverage import MODES, Policy, episode_coverage, number_ranges, parse_ranges
from ..models import TitleIdentity


def coverage_policy(repo, library, key):
    row = repo.user_connection.execute(
        "SELECT mode,ranges,ongoing FROM episode_coverage_policies WHERE library_type=? AND title_key=?",
        (library, key)).fetchone()
    return Policy(*row) if row else Policy()


def save_policy(repo, title_id, identity, policy):
    row = repo.connection.execute(
        "SELECT library_type,title_key FROM titles WHERE title_id=?", (title_id,)).fetchone()
    if not row or tuple(row) != identity:
        raise ValueError("The title has changed. Reopen the editor.")
    if policy.mode not in MODES or (policy.mode == "canon" and identity[0] != "anime"):
        raise ValueError("Choose a valid coverage policy.")
    custom = policy.mode == "custom"
    if custom:
        parse_ranges(policy.ranges)
    with repo.user_connection as db:
        if policy.mode == "default":
            db.execute("DELETE FROM episode_coverage_policies WHERE library_type=? AND title_key=?", identity)
        else:
            db.execute("""INSERT INTO episode_coverage_policies VALUES(?,?,?,?,?)
                       ON CONFLICT(library_type,title_key) DO UPDATE SET
                       mode=excluded.mode,ranges=excluded.ranges,ongoing=excluded.ongoing""",
                       (*identity, policy.mode, policy.ranges if custom else "", custom and policy.ongoing))


def attach_coverage(repo, titles):
    """Batch the cross-side file query, including titles visible on just one side."""
    series = {r["title_id"]: r for r in titles if r.get("kind") == "series"}
    if not series:
        return
    policies = {(r[0], r[1]): Policy(*r[2:]) for r in repo.user_connection.execute(
        "SELECT library_type,title_key,mode,ranges,ongoing FROM episode_coverage_policies")}
    ids = list(series)
    for start in range(0, len(ids), 500):
        batch = ids[start:start + 500]
        placeholders = ",".join("?" for _ in batch)
        files = defaultdict(list)
        for row in repo.connection.execute(
                f"""SELECT e.title_id,e.season_number,e.episode_number,e.episode_end_number,
                           e.needs_review,m.relative_path
                    FROM media_files m JOIN episodes e USING(episode_id)
                    WHERE e.title_id IN ({placeholders})""", batch):
            files[row[0]].append(dict(row))
        for title_id, rows in files.items():
            item = series[title_id]
            identity = item["library_type"], item["title_key"]
            policy = policies.get(identity, Policy())
            payload = {}
            if "_coverage_payload" in item:
                payload = item.pop("_coverage_payload")
            elif policy.mode != "custom" and (policy.effective(*identity) == "all" or canon_run(*identity)):
                source = repo.metadata_override(*identity) or repo.metadata_match(*identity)
                if source:
                    cache = repo.cached_metadata(source["provider"], source["provider_id"])
                    if cache:
                        try:
                            decoded = json.loads(cache["payload_json"])
                            if isinstance(decoded, dict):
                                payload = decoded
                        except (ValueError, TypeError):
                            pass
            report = episode_coverage(*identity, rows, policy, payload)
            item["coverage"] = report
            if report.mode == "canon" and report.verified and report.final:
                item["canon_episode_count"] = report.total
                item["canon_episodes_present"] = report.total - report.missing


def coverage_statistics(repo):
    titles = [dict(r) for r in repo.connection.execute(
        """SELECT DISTINCT t.title_id,t.library_type,t.title_key,'series' AS kind
           FROM titles t JOIN episodes e USING(title_id) JOIN media_files m USING(episode_id)""")]
    attach_coverage(repo, titles)
    counts = Counter()
    for title in titles:
        report = title.get("coverage")
        if not report or (not report.units and not report.uncertain):
            continue
        counts[report.status] += 1
        counts["missing"] += report.missing
        if report.verified:
            counts["required"] += report.total
            counts["present"] += report.total - report.missing
            counts["excluded"] += report.excluded
    return counts


@dataclass(frozen=True)
class FileCoverage:
    identity: TitleIdentity
    present: frozenset[int]
    missing: frozenset[int]
    uncertain_files: int


def library_file_coverage(repository, title_id: int) -> FileCoverage | None:
    """Compatibility view for callers requesting only a curated absolute run."""
    row = repository.connection.execute(
        "SELECT library_type,title_key FROM titles WHERE title_id=?", (title_id,)).fetchone()
    if not row or not canon_run(*row):
        return None
    title = dict(row, title_id=title_id, kind="series")
    attach_coverage(repository, [title])
    report = title.get("coverage")
    if not report or not report.units or report.mode != "canon":
        return None
    unit = report.units[0]
    return FileCoverage(TitleIdentity(*row), unit.present, unit.missing, report.uncertain)

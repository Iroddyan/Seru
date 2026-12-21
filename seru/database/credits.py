"""Durable staff credits. Provider IDs are scoped, person links are user-confirmed."""
from __future__ import annotations

import time
from typing import NamedTuple
import uuid

from ..presentation.filmography import credit_parts


class CreditJob(NamedTuple):
    library: str
    key: str
    provider: str
    provider_id: str
    kind: str


_SCOPE = "library_type=? AND title_key=? AND provider=? AND provider_id=? AND kind=?"
_DAY = 86400


class CreditsRepositoryMixin:
    def credit_job(self, library, key, kind):
        source = self.metadata_override(library, key) or self.metadata_match(library, key)
        # Kitsu details do not contain staff. Reuse a confident existing TMDB
        # match of the same kind, without a new name search or overriding local art.
        if source and source["provider"] == "kitsu":
            backdrop = self.user_connection.execute("""
                SELECT tmdb_id FROM metadata_backdrops WHERE library_type=? AND title_key=?
                AND status IN ('ok','none') AND tmdb_kind=? AND tmdb_id>0""",
                (library, key, "movie" if kind == "movie" else "tv")).fetchone()
            if backdrop:
                return CreditJob(library, key, "tmdb", str(backdrop[0]), kind)
        if source:
            return CreditJob(library, key, source["provider"], str(source["provider_id"]), kind)
        return None

    def credit_state(self, job):
        if not job:
            return {"status": "unsupported"}
        row = self.user_connection.execute(
            f"SELECT * FROM credit_fetch_state WHERE {_SCOPE}", job).fetchone()
        return dict(row) if row else {"status": "pending", "retry_at": 0, "lease_until": 0}

    def credits_due(self, job, now=None):
        if not job:
            return False
        state = self.credit_state(job)
        now = time.time() if now is None else now
        return state["status"] != "unsupported" and max(state["retry_at"], state["lease_until"]) <= now

    def claim_credits(self, job):
        """Serialize concurrent opens and backfills without holding a lock during I/O."""
        db = self.user_connection
        with db:
            db.execute("BEGIN IMMEDIATE")
            if self.credit_job(job.library, job.key, job.kind) != job or not self.credits_due(job):
                return None
            token = uuid.uuid4().hex
            db.execute(f"DELETE FROM credit_fetch_state WHERE library_type=? AND title_key=? AND NOT ({_SCOPE})",
                       (*job[:2], *job))
            db.execute("""INSERT INTO credit_fetch_state
                (library_type,title_key,provider,provider_id,kind,status,lease,lease_until)
                VALUES (?,?,?,?,?,'pending',?,?) ON CONFLICT(library_type,title_key)
                DO UPDATE SET lease=excluded.lease, lease_until=excluded.lease_until""",
                       (*job, token, int(time.time()) + 900))
            return token

    def _save_person(self, provider, credit):
        db = self.user_connection
        key = (provider, credit.person_id)
        row = db.execute("SELECT person_id FROM person_provider_ids WHERE provider=? AND provider_person_id=?",
                         key).fetchone()
        if row:
            db.execute("""UPDATE person_provider_ids SET name=?,portrait=COALESCE(NULLIF(?,''),portrait)
                       WHERE provider=? AND provider_person_id=?""", (credit.name, credit.portrait, *key))
            db.execute("""UPDATE people SET display_name=? WHERE person_id=? AND
                       (SELECT count(*) FROM person_provider_ids WHERE person_id=?)=1""",
                       (credit.name, row[0], row[0]))
        else:
            pid = db.execute("INSERT INTO people(display_name) VALUES (?)", (credit.name,)).lastrowid
            db.execute("""INSERT INTO person_provider_ids(provider,provider_person_id,person_id,name,portrait)
                          VALUES (?,?,?,?,?)""", (*key, pid, credit.name, credit.portrait))

    def release_credit_claim(self, job, token):
        """Cancellation must allow an immediate retry, including after a preview."""
        with self.user_connection as db:
            db.execute(f"""UPDATE credit_fetch_state SET lease=NULL,lease_until=0,retry_at=0
                       WHERE {_SCOPE} AND lease=?""", (*job, token))

    def save_credits(self, job, token, batch=None, *, preview=False, unsupported=False):
        """Replace only a complete response. Partial pages and outages preserve cached credits."""
        now = int(time.time())
        db = self.user_connection
        with db:
            db.execute("BEGIN IMMEDIATE")
            state = self.credit_state(job)
            if not token or state.get("lease") != token or self.credit_job(job.library, job.key, job.kind) != job:
                return "obsolete"
            if unsupported:
                status = "unsupported"
            elif batch is None:
                status = "failed"
            elif batch.partial:
                status = "partial"
            else:
                status = "complete" if batch.credits else "empty"
                db.execute("DELETE FROM media_credits WHERE library_type=? AND title_key=?", job[:2])
            if batch:
                people = set()
                for pos, c in enumerate(batch.credits):
                    if c.person_id not in people:
                        self._save_person(job.provider, c)
                        people.add(c.person_id)
                    primary = not c.episode_only and c.role not in ("episode_director", "other")
                    db.execute("""INSERT INTO media_credits
                        (library_type,title_key,provider,provider_id,kind,provider_person_id,role_type,
                         raw_role,department,is_primary,display_order,episode_count)
                        VALUES (?,?,?,?,?,?,?,?,?,?,?,?) ON CONFLICT DO UPDATE SET
                        role_type=excluded.role_type, is_primary=excluded.is_primary,
                        display_order=excluded.display_order, episode_count=excluded.episode_count""",
                               (*job, c.person_id, c.role, c.raw_role, c.department, primary, pos, c.episodes))
            attempts = state["attempts"] + 1 if status in ("failed", "partial") else 0
            if preview:
                attempts = state["attempts"]
            delay = {"empty": 90 * _DAY, "complete": 30 * _DAY, "unsupported": 0}.get(
                status, min(_DAY, 900 * 2 ** min(7, max(0, attempts - 1))))
            db.execute(f"""UPDATE credit_fetch_state SET status=?, attempts=?, fetched_at=?,
                       retry_at=?, lease=?, lease_until=? WHERE {_SCOPE}""",
                       (status, attempts, now if batch else state["fetched_at"], now + delay,
                        token if preview else None, now + 900 if preview else 0, *job))
        return status

    def title_credits(self, job):
        if not job:
            return []
        return [dict(row) for row in self.user_connection.execute(f"""
            SELECT c.*,p.person_id,p.display_name,x.name AS provider_name FROM
            (SELECT * FROM media_credits WHERE {_SCOPE}) c
            JOIN person_provider_ids x USING(provider,provider_person_id)
            JOIN people p USING(person_id)
            ORDER BY c.display_order,p.display_name""", job)]

    def person_profiles(self, person_id):
        return [dict(r) for r in self.user_connection.execute("""
            SELECT x.*,p.display_name FROM person_provider_ids x JOIN people p USING(person_id)
            WHERE x.person_id=? ORDER BY provider""", (person_id,))]

    def profile_candidates(self, provider, search):
        """Offer only unlinked profiles from the other service. Never join by name."""
        if not search.strip():
            return []
        return [dict(row) for row in self.user_connection.execute("""
            SELECT x.*, (SELECT c.title_key FROM media_credits c WHERE c.provider=x.provider
                AND c.provider_person_id=x.provider_person_id LIMIT 1) AS example
            FROM person_provider_ids x WHERE provider<>? AND
            instr(lower(name),lower(?))>0 AND NOT EXISTS
            (SELECT 1 FROM person_provider_ids y WHERE x.person_id=y.person_id AND x.provider<>y.provider)
            ORDER BY name COLLATE NOCASE LIMIT 25""", (provider, search.strip()))]

    def link_profiles(self, person_id, other):
        db = self.user_connection
        with db:
            db.execute("BEGIN IMMEDIATE")
            first, second = self.person_profiles(person_id), self.person_profiles(other)
            if len(first) != 1 or len(second) != 1 or first[0]["provider"] == second[0]["provider"]:
                raise ValueError("Select two unlinked profiles from different providers.")
            db.execute("UPDATE person_provider_ids SET person_id=? WHERE person_id=?", (person_id, other))
            db.execute("DELETE FROM people WHERE person_id=?", (other,))

    def unlink_profile(self, person_id, provider):
        db = self.user_connection
        with db:
            db.execute("BEGIN IMMEDIATE")
            names = {r["provider"]: r["name"] for r in self.person_profiles(person_id)}
            if len(names) != 2 or provider not in names:
                raise ValueError("This pair of profiles is no longer linked.")
            new = db.execute("INSERT INTO people(display_name) VALUES (?)", (names.pop(provider),)).lastrowid
            db.execute("UPDATE person_provider_ids SET person_id=? WHERE provider=? AND person_id=?",
                       (new, provider, person_id))
            db.execute("UPDATE people SET display_name=? WHERE person_id=?", (next(iter(names.values())), person_id))
            return new

    def filmography(self, person_id):
        """Resolve current index IDs only at read time. Ignore removed titles and stale matches."""
        roles = {}
        for row in self.user_connection.execute("""
                SELECT c.* FROM person_provider_ids x JOIN media_credits c USING(provider,provider_person_id)
                WHERE x.person_id=? ORDER BY c.display_order""", (person_id,)):
            job = CreditJob(*(row[k] for k in ("library_type", "title_key", "provider", "provider_id", "kind")))
            role = row["role_type"] if row["role_type"] != "other" else "other:" + row["raw_role"]
            if role == "screenplay" and job.library != "anime":
                role = "writer"
            role, note = credit_parts(role, row["raw_role"], row["episode_count"])
            notes = roles.setdefault(job, {}).setdefault(role, [])
            if note and note not in notes:
                notes.append(note)
        ids = {}
        for job, labels in roles.items():
            if self.credit_job(job.library, job.key, job.kind) != job:
                continue
            row = self.connection.execute("SELECT title_id FROM titles WHERE library_type=? AND title_key=?",
                                          job[:2]).fetchone()
            if row:
                ids[row[0], job.kind] = labels
        if not ids:
            return []
        title_ids = tuple(title_id for title_id, _ in ids)
        placeholders = ",".join("?" for _ in title_ids)
        cards = self._title_cards(f"WHERE t.title_id IN ({placeholders})", title_ids, side=None)
        self._count_filmography_episodes(cards)
        return [dict(card, credit_roles=tuple(ids[key]), credit_notes=ids[key]) for card in cards
                if (key := (card["title_id"], card["kind"])) in ids]

    def _count_filmography_episodes(self, cards):
        """Count each numbered episode once across both sides, including multi-episode files."""
        series = {card["title_id"]: card for card in cards if card["episode_count"]}
        if not series:
            return
        for card in series.values():
            card["episode_count"] = 0
        placeholders = ",".join("?" for _ in series)
        rows = self.connection.execute(f"""
            SELECT DISTINCT e.title_id, e.season_number, e.episode_number, e.episode_end_number,
                            e.episode_id
            FROM episodes e JOIN media_files m USING(episode_id)
            WHERE e.title_id IN ({placeholders})
            ORDER BY e.title_id, e.season_number, e.episode_number""", tuple(series))
        # Merge sorted intervals without expanding very large episode ranges.
        last_seen = {}
        for title_id, season, first, end, _ in rows:
            if first is None:
                series[title_id]["episode_count"] += 1
                continue
            last = max(first, end or first)
            previous = last_seen.get((title_id, season), first - 1)
            if last > previous:
                series[title_id]["episode_count"] += last - max(previous, first - 1)
                last_seen[title_id, season] = last

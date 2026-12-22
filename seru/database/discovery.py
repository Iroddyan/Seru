"""Durable local arrivals. Scans write history, Home reads current availability."""
from __future__ import annotations

from collections import defaultdict
from datetime import datetime, timedelta, timezone

from ..presentation.discovery import arrival_text, episode_summary

WINDOW = timedelta(days=14)


def _numbers(row):
    first = row["episode_number"]
    if first is None:
        return ()
    last = row["episode_end_number"] or first
    # Reject malformed ranges instead of creating thousands of phantom records.
    if not first <= last < first + 1000:
        return ()
    return range(first, last + 1)


def _stamp(now):
    return now.astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")


class DiscoveryRepositoryMixin:
    def _record_discovery(self, batch, title_ids=None):
        """Seed legacy rows together, then insert only previously unseen identities."""
        where = ""
        if title_ids:
            where = "AND t.title_id IN (" + ",".join("?" for _ in title_ids) + ")"
        rows = self.connection.execute(f"""
            SELECT t.library_type,t.title_key,e.season_number,e.episode_number,
                   e.episode_end_number,m.discovered_at
            FROM media_files m LEFT JOIN episodes e USING(episode_id)
            LEFT JOIN movies v USING(movie_id)
            JOIN titles t ON t.title_id=COALESCE(e.title_id,v.title_id)
            WHERE COALESCE(e.needs_review,v.needs_review)=0 {where}
            ORDER BY m.discovered_at,m.media_file_id""", tuple(title_ids or ()))
        titles, episodes = {}, {}
        for row in rows:
            identity = row["library_type"], row["title_key"]
            titles.setdefault(identity, row["discovered_at"])
            for number in _numbers(row):
                episodes.setdefault((*identity, row["season_number"] or 0, number), row["discovered_at"])
        if not titles:
            return
        with self.user_connection as db:
            db.executemany("INSERT OR IGNORE INTO discovery_titles VALUES (?,?,?,?)",
                           ((*key, date, batch) for key, date in titles.items()))
            db.executemany("INSERT OR IGNORE INTO discovery_episodes VALUES (?,?,?,?,?,?)",
                           ((*key, date, batch) for key, date in episodes.items()))

    def home_recent_titles(self, library_type=None, limit=15, side="watched", *, offset=0, now=None):
        """Rank by the first import across both sides, even when one side is selected."""
        now = now or datetime.now(timezone.utc)
        dates = {(r[0], r[1]): (r[2], r[3]) for r in self.user_connection.execute(
            "SELECT library_type,title_key,first_seen,rowid FROM discovery_titles")}
        sql, args = self._collection_filter(side)
        if library_type:
            sql += " AND t.library_type=?"
            args += (library_type,)
        rows = self.connection.execute(f"""
            {self._CARD_SELECT} WHERE t.needs_review=0 {sql}
            GROUP BY t.title_id,m.location_id GLOB 'unwatched:*'
            ORDER BY MAX(m.discovered_at) DESC,MAX(m.media_file_id) DESC""", args)
        # Preserve the existing Any filter's choice of side, independently of rank.
        cards = {}
        for row in rows:
            if row["title_id"] in cards:
                continue
            key = row["library_type"], row["title_key"]
            if key in dates:
                cards[row["title_id"]] = (dates[key], row)
        ordered = sorted(cards.values(), reverse=True, key=lambda item: item[0])
        selected = ordered[offset:offset + limit]
        result = self._decorate_titles([row for _, row in selected])
        for card in result:
            date = dates[card["library_type"], card["title_key"]][0]
            card.update(first_seen=date, added_label=arrival_text(date, now),
                        is_new=_stamp(now - WINDOW) < date <= _stamp(now))
        return result

    def home_new_episodes(self, library_type=None, limit=15, side="downloads", scope=None, *, now=None):
        """Group recent, still indexed episode numbers. A title's first batch never qualifies."""
        if limit <= 0:
            return []
        now = now or datetime.now(timezone.utc)
        recent = defaultdict(dict)
        for row in self.user_connection.execute("""
                SELECT e.* FROM discovery_episodes e JOIN discovery_titles t USING(library_type,title_key)
                WHERE e.batch<>t.batch AND e.first_seen>? AND e.first_seen<=?
                ORDER BY e.first_seen DESC,e.rowid DESC""", (_stamp(now - WINDOW), _stamp(now))):
            if not library_type or row["library_type"] == library_type:
                recent[row["library_type"], row["title_key"]][row["season"], row["episode"]] = row["first_seen"]
        if not recent:
            return []
        sql, args = self._collection_filter(side)
        files = defaultdict(list)
        for row in self.connection.execute(f"""
                SELECT t.library_type,t.title_key,t.title_id,m.media_file_id,m.location_id,l.root_path,
                       m.relative_path,m.device_id,m.inode,m.file_size,m.modified_ns,m.duration_seconds,
                       e.season_number,e.episode_number,e.episode_end_number
                FROM media_files m JOIN episodes e USING(episode_id) JOIN titles t USING(title_id)
                JOIN library_locations l USING(location_id)
                WHERE e.needs_review=0 AND e.episode_number IS NOT NULL {sql}
                ORDER BY e.season_number,e.episode_number,m.media_file_id""", args):
            identity = row["library_type"], row["title_key"]
            if identity in recent:
                files[identity].append(dict(row))
        candidates = []
        for identity, dates in recent.items():
            arrivals = {}
            for file in files[identity]:
                for number in _numbers(file):
                    key = file["season_number"] or 0, number
                    if key in dates:
                        arrivals.setdefault(key, file)
            if arrivals:
                candidates.append((max(dates[key] for key in arrivals), arrivals))
        cards = []
        for date, arrivals in sorted(candidates, key=lambda item: item[0], reverse=True):
            target = arrivals[min(arrivals)]
            collection = "downloads" if target["location_id"].startswith("unwatched:") else "watched"
            card = self.home_title_card(target["title_id"], collection)
            if not card or (scope == "watching" and not card["watching"]):
                continue
            if scope == "favorites" and card.get("personal_rank") is None:
                continue
            card.update(arrival_file=target, new_count=len(arrivals), episode_label=episode_summary(arrivals),
                        added_label=arrival_text(date, now), newest_episode_at=date)
            cards.append(card)
            if len(cards) >= limit:
                break
        self._add_card_backdrops(cards)
        return cards

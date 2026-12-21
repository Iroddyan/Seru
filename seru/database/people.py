"""Local People directory. Resolve matches before counting a person's titles."""
from __future__ import annotations

from dataclasses import dataclass
import unicodedata

PAGE_SIZE = 48
ROLE_NAMES = {
    "director": "Director", "writer": "Writer", "creator": "Creator",
    "producer": "Producer", "composer": "Composer", "original_story": "Original Story",
    "series_composition": "Series Composition", "executive_producer": "Executive Producer",
    "episode_director": "Episode Director",
}
_SORT = {
    "count": "titles DESC, sort_name, person_id",
    "name": "sort_name, person_id",
    "rating": "rating DESC NULLS LAST, titles DESC, sort_name, person_id",
}


@dataclass(frozen=True)
class PeopleQuery:
    search: str = ""
    library: str = ""
    role: str = ""
    sort: str = "count"
    all_staff: bool = False
    hide_singles: bool = True
    page: int = 0


@dataclass(frozen=True)
class PeopleResult:
    cards: list[dict]
    total: int
    page: int
    pages: int


def _fold(value):
    return " ".join(unicodedata.normalize("NFKC", value).casefold().split())


def _titles(repo, library, rated):
    # Read both Watched and Unwatched together. A rescan may have reassigned IDs.
    sql = repo._CARD_SELECT + " WHERE t.needs_review=0"
    if library:
        sql += " AND t.library_type=?"
    for row in repo.connection.execute(sql + " GROUP BY t.title_id", (library,) if library else ()):
        job = repo.credit_job(row["library_type"], row["title_key"], row["kind"])
        if job:
            rating = repo.home_title_rating(row["title_id"]) if rated else None
            yield (*job, row["title_id"], rating)


def directory(repo, query: PeopleQuery) -> PeopleResult:
    """Return a bounded page. Only the temporary connection-local table is written."""
    db = repo.user_connection
    db.create_function("people_fold", 1, _fold, deterministic=True)
    needle = _fold(query.search)
    expanded = bool(needle or query.all_staff)
    args = {"needle": needle, "role": query.role, "expanded": expanded,
            "minimum": 1 if expanded or not query.hide_singles else 2}
    # Scope the durable credits to active local files and their current provider IDs.
    # Materialize once per query to avoid a repository lookup for every staff member.
    with db:
        db.execute("""CREATE TEMP TABLE IF NOT EXISTS directory_titles(
            library_type, title_key, provider, provider_id, kind, title_id, rating,
            PRIMARY KEY(library_type,title_key))""")
        db.execute("DELETE FROM temp.directory_titles")
        db.executemany("INSERT INTO temp.directory_titles VALUES (?,?,?,?,?,?,?)",
                       _titles(repo, query.library, query.sort == "rating"))
        # Group by title before computing averages. Multiple jobs on one title
        # count once, and two different titles with identical scores both count.
        rows = db.execute(f"""
            WITH jobs AS (
                SELECT x.person_id, t.title_id, t.rating, c.is_primary,
                       CASE c.role_type WHEN 'screenplay' THEN 'writer'
                            WHEN 'other' THEN 'other:' || c.raw_role
                            ELSE c.role_type END AS role
                FROM temp.directory_titles t
                JOIN media_credits c USING(library_type,title_key,provider,provider_id,kind)
                JOIN person_provider_ids x USING(provider,provider_person_id)
                WHERE (:expanded OR (c.is_primary AND c.role_type <> 'executive_producer'))
                  AND (:needle='' OR x.person_id IN (
                      SELECT person_id FROM person_provider_ids
                      WHERE instr(people_fold(name),:needle)>0
                      UNION SELECT person_id FROM people WHERE instr(people_fold(display_name),:needle)>0))
            ), eligible AS (
                SELECT * FROM jobs WHERE (:role='' OR role=:role)
            ), totals AS (
                SELECT person_id, count(*) AS titles, avg(rating) AS rating
                FROM (SELECT DISTINCT person_id,title_id,rating FROM eligible)
                GROUP BY person_id HAVING count(*)>=:minimum
            ), roles AS (
                SELECT person_id, role, row_number() OVER (
                    PARTITION BY person_id ORDER BY max(is_primary) DESC,
                    count(DISTINCT title_id) DESC, role) AS priority
                FROM eligible JOIN totals USING(person_id) GROUP BY person_id,role
            )
            SELECT person_id,display_name,people_fold(display_name) AS sort_name,
                   titles, rating, role
            FROM totals JOIN roles USING(person_id) JOIN people USING(person_id)
            WHERE priority=1 ORDER BY {_SORT[query.sort]}
        """, args).fetchall()
        pages = (len(rows) + PAGE_SIZE - 1) // PAGE_SIZE
        page = min(max(0, query.page), max(0, pages - 1))
        start = page * PAGE_SIZE
        cards = []
        for row in rows[start:start + PAGE_SIZE]:
            role = row["role"]
            cards.append(dict(row, role_name=ROLE_NAMES.get(role, role.removeprefix("other:")),
                              profiles=repo.person_profiles(row["person_id"])))
    return PeopleResult(cards, len(rows), page, pages)

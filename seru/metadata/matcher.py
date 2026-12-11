"""Metadata matching for Seru.

Ranking is pure (no network, no database) so it can be tested. Thin provider
clients fetch candidates. Nothing here writes to Seru's databases: the caller
stores `MatchResult.chosen.candidate` (provider, provider_id, cover_url, raw).
"""
from __future__ import annotations

import json
import re
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field, replace
from difflib import SequenceMatcher

MIN_SIMILARITY = 0.80   # best title similarity required to accept a match
TIE_MARGIN = 0.05       # a rival this close to the best score makes it ambiguous
SEQUEL_PENALTY = 0.12   # "Season 2", "Final Season", "II", trailing "2": not the base entry
PREQUEL_PENALTY = 0.12  # AniList says another entry in this result set is this one's TV prequel
YEAR_EXACT = 0.10       # folder year equals the release year
YEAR_NEAR = 0.02        # one year off (festival vs wide release): only a nudge, never a tie-maker
CONTAINED_SIMILARITY = 0.85   # the whole folder title sits inside a longer candidate title
POPULARITY_MIN_VOTES = 100    # a same-year tie is broken by votes only above this floor ...
POPULARITY_RATIO = 10         # ... and when the leader has this many times the runner-up's votes
PREQUEL_FORMATS = {"TV", "TV_SHORT", "ONA"}
SERIES_REJECTED_FORMATS = {"MOVIE", "MUSIC", "SPECIAL"}


@dataclass(frozen=True)
class Candidate:
    provider: str
    provider_id: str
    titles: tuple[str, ...]
    format: str = "UNKNOWN"          # TV, TV_SHORT, MOVIE, SPECIAL, OVA, ONA, MUSIC, UNKNOWN
    episodes: int | None = None
    # AniList splits seasons into separate entries, so its count is per entry.
    # TMDB reports the whole series, so its count is a total.
    episodes_is_total: bool = False
    year: int | None = None
    cover_url: str | None = None
    raw: dict | None = field(default=None, compare=False, repr=False)
    votes: int | None = None                 # TMDB vote_count; only used to break same-year ties
    prequel_ids: tuple[str, ...] = ()        # AniList ids of this entry's TV prequels


@dataclass(frozen=True)
class Scored:
    candidate: Candidate
    similarity: float
    score: float
    rejected: str | None = None


@dataclass
class Decision:
    chosen: Scored | None
    reason: str
    ranked: list[Scored]
    tied: list[Scored] = field(default_factory=list)
    decided_by: str = ""     # why a heuristic, not a clear title match, picked this one


@dataclass
class MatchResult:
    chosen: Scored | None
    notes: list[str]
    options: list[Scored]   # best few candidates, for a manual "choose match" list
    # "low" means an earlier provider found several equally good candidates and a
    # later one accepted a match anyway. The caller should ask the user to confirm.
    confidence: str = "high"
    errors: int = 0          # provider lookups that raised (outage, bad key); retry later
    ambiguous: bool = False  # some provider found several equally good candidates
    # Non-empty when the match rests on a heuristic worth a glance in a dry run:
    # a partial title match, a vote-count lead, or an exact episode total.
    decided_by: str = ""


def normalize(text: str) -> str:
    """Lowercase, strip accents, season markers, years and punctuation."""
    text = unicodedata.normalize("NFKD", text or "").casefold()
    text = "".join(ch for ch in text if not unicodedata.combining(ch))
    text = text.replace("&", " and ")
    text = re.sub(r"\(\d{4}\)", " ", text)
    text = re.sub(r"\b(?:season|part|cour)\s*\d+\b", " ", text)
    text = re.sub(r"\bs\d+(?:\s+and\s+s?\d+)*\b", " ", text)
    text = re.sub(r"[^\w\s]|_", " ", text)
    return " ".join(text.split())


_SEASON_SUFFIX = re.compile(r"\s*[-–—:]?\s*\bS\d+(?:\s*(?:&|and|,|\+)\s*S?\d+)*\s*$", re.I)
_SEQUEL = re.compile(
    r"\b(?:season|part|cour|series)\s*\d+\b"
    r"|\b\d+(?:st|nd|rd|th)\s+season\b"
    r"|\b(?:second|third|fourth|fifth|final)\s+(?:season|series|part)\b"
    r"|\bs\d+\b"
    r"|\b(?:ii|iii|iv)\s*$"
    r"|\s\d{1,2}\s*$"
)


def search_query(title: str) -> str:
    """What to send to a provider: the folder title without a '(2023)' year or a
    trailing ' - S2 & S3 & S4' season list, which make providers return nothing."""
    query = re.sub(r"\s*\(\d{4}\)\s*$", "", title or "")
    query = _SEASON_SUFFIX.sub("", query).strip()
    return query or (title or "").strip()


def _fold(text: str) -> str:
    """Drop diacritics ('Shōwa' -> 'Showa') without touching '½' or '×'."""
    return "".join(ch for ch in unicodedata.normalize("NFD", text or "") if not unicodedata.combining(ch))


def query_variants(query: str) -> list[str]:
    """The query, then fallbacks for when a provider returns nothing: diacritics
    folded (AniList finds nothing for 'Shōwa'), then punctuation flattened (TMDB
    finds nothing for 'The Witch - Part 1 - The Subversion')."""
    folded = _fold(query)
    flat = " ".join(re.sub(r"[^\w\s]", " ", folded).split())
    variants: list[str] = []
    for variant in (query, folded, flat):
        if variant and variant not in variants:
            variants.append(variant)
    return variants


def _similarity(wanted: str, candidate: str) -> float:
    """Edit-distance similarity, except that a multi-word folder title appearing whole
    inside a longer candidate title ('Code Geass' in 'Code Geass: Hangyaku no Lelouch')
    scores CONTAINED_SIMILARITY instead of a low ratio. One-word titles never get this."""
    ratio = SequenceMatcher(None, wanted, candidate).ratio()
    if ratio < CONTAINED_SIMILARITY and candidate != wanted:
        w, c = wanted.split(), candidate.split()
        if len(w) >= 2 and any(c[i:i + len(w)] == w for i in range(len(c) - len(w) + 1)):
            return CONTAINED_SIMILARITY
    return ratio


def _title_year(title: str) -> int | None:
    found = re.search(r"\((\d{4})\)\s*$", title or "")
    return int(found.group(1)) if found else None


def _sequel_marker(text: str) -> str | None:
    """The season/sequel marker in a title ('season 2', '8', 'ii'), or None."""
    found = _SEQUEL.search((text or "").casefold())
    return " ".join(found.group(0).split()) if found else None


def _reject_reason(c: Candidate, kind: str, episodes: int) -> str | None:
    if kind == "movie" and c.format != "MOVIE":
        return f"{c.format.lower()} format for a movie title"
    if kind == "series" and episodes >= 4:
        if c.format in SERIES_REJECTED_FORMATS:
            return f"{c.format.lower()} format for a {episodes}-episode title"
        if c.episodes is not None and c.episodes <= 1:
            return f"single-episode entry for a {episodes}-episode title"
    return None


def _adjust(c: Candidate, kind: str, episodes: int, year: int | None) -> float:
    adj = 0.0
    if kind == "movie":
        adj += 0.1 if c.format == "MOVIE" else -0.3
    elif episodes <= 1 and c.format == "MOVIE":
        adj += 0.05                      # e.g. a film stored as one "episode"
    if c.format == "OVA":
        adj -= 0.1                       # library policy: canon TV/film only
    if year and c.year:
        gap = abs(year - c.year)
        # An exact year must clearly beat one year off. They used to get the same
        # bonus, which tied "The Killer" 2023 with 2022 and "One More Shot" 2025 with 2024.
        adj += YEAR_EXACT if gap == 0 else (YEAR_NEAR if gap == 1 else (-0.15 if gap > 3 else 0.0))
    # Only a *total* count can contradict the folder. A per-entry count (AniList)
    # is normally smaller than a merged multi-season folder, and a partial folder
    # is normally smaller than the real series, so neither is penalised.
    if c.episodes_is_total and c.episodes and episodes > c.episodes * 1.1 + 2:
        adj -= 0.25
    return adj


def rank(title: str, candidates: list[Candidate], *, kind: str = "series",
         episodes: int = 0, year: int | None = None) -> list[Scored]:
    wanted = normalize(title)
    wanted_marker = _sequel_marker(title)
    result_ids = {c.provider_id for c in candidates}
    scored = []
    for c in candidates:
        sims = [(_similarity(wanted, normalize(t)), t) for t in c.titles if t]
        similarity = max((s for s, _ in sims), default=0.0)
        # normalize() strips "Season 2", so every season entry of a show ties with
        # the base entry at 1.0. Penalise an entry whose best-matching titles all
        # carry a different marker from the folder title's (None counts as a marker
        # value). So "Attack on Titan" prefers the base over "Season 2", "Kaiju No. 8"
        # (marker "8") isn't confused by "Kaiju No. 8 Season 2", and a folder that
        # says "Some Show Season 2" prefers the Season 2 entry over the base.
        best_titles = [t for s, t in sims if s >= similarity - 0.001]
        markers = [_sequel_marker(t) for t in best_titles]
        mismatched = bool(markers) and all(m != wanted_marker for m in markers)
        penalty = -SEQUEL_PENALTY if mismatched else 0.0
        # AniList names an entry's TV prequels. When one of them is also in this
        # result set, this entry is a later season, and a folder with no season
        # marker wants the first one ("Kaguya Sama" S1 over S2, though both read
        # "Kaguya-sama: Love is War"). A prequel that isn't in the results (a
        # first cour whose prequel is an older show) is not penalised.
        if wanted_marker is None and any(p in result_ids for p in c.prequel_ids):
            penalty -= PREQUEL_PENALTY
        scored.append(Scored(c, similarity,
                             similarity + penalty + _adjust(c, kind, episodes, year),
                             _reject_reason(c, kind, episodes)))
    scored.sort(key=lambda s: (s.rejected is not None, -s.score))
    return scored


def _break_tie(tied: list[Scored], episodes: int) -> tuple[Scored | None, str]:
    """Two narrow, evidence-based ways out of a tie. Anything else stays ambiguous."""
    # 1. Exactly one candidate's whole-series episode total equals the folder's, and
    #    every rival's total is known and different. Needs enrichment, so TMDB only.
    if episodes >= 6 and all(s.candidate.episodes_is_total and s.candidate.episodes for s in tied):
        exact = [s for s in tied if s.candidate.episodes == episodes]
        if len(exact) == 1:
            return exact[0], f"episode total {episodes} matches exactly; rivals have " + \
                ", ".join(str(s.candidate.episodes) for s in tied if s is not exact[0])
    # 2. Same title and the same year, but one entry has overwhelmingly more votes
    #    (the film everyone means, against obscure shorts and re-listings).
    years = {s.candidate.year for s in tied}
    if len(years) == 1 and None not in years:
        by_votes = sorted(tied, key=lambda s: -(s.candidate.votes or 0))
        top, second = by_votes[0].candidate.votes or 0, by_votes[1].candidate.votes or 0
        if top >= POPULARITY_MIN_VOTES and top >= POPULARITY_RATIO * max(second, 1):
            return by_votes[0], f"{top} votes against {second} for the next entry"
    return None, ""


def _partial_note(s: Scored) -> str:
    return f"partial title match ({s.similarity:.2f})" if s.similarity < 0.99 else ""


def pick(ranked: list[Scored], episodes: int = 0) -> Decision:
    usable = [s for s in ranked if s.rejected is None]
    if not usable:
        why = "; ".join(f"{s.candidate.provider_id}: {s.rejected}" for s in ranked[:3]) or "no candidates"
        return Decision(None, f"no usable candidate ({why})", ranked)
    best = usable[0]
    if best.similarity < MIN_SIMILARITY:
        return Decision(None, f"best title similarity {best.similarity:.2f} is below {MIN_SIMILARITY:.2f}", ranked)
    rivals = [s for s in usable[1:]
              if best.score - s.score < TIE_MARGIN
              and s.candidate.provider_id != best.candidate.provider_id]
    if rivals:
        tied = [best, *rivals]
        winner, why = _break_tie(tied, episodes)
        if winner is None:
            return Decision(None, "ambiguous between " + ", ".join(s.candidate.provider_id for s in tied),
                            ranked, tied)
        return Decision(winner, "ok", ranked, decided_by="; ".join(p for p in (why, _partial_note(winner)) if p))
    return Decision(best, "ok", ranked, decided_by=_partial_note(best))


def match_title(title: str, providers: list, *, kind: str = "series",
                episodes: int = 0, year: int | None = None) -> MatchResult:
    """Try providers in order; the first confident match wins.

    Never guesses: below the similarity floor, or when two candidates are
    effectively tied, the result has chosen=None and `options` for a manual pick.
    """
    if year is None:
        year = _title_year(title)        # "Rurouni Kenshin (2023)" -> 2023
    query = search_query(title)
    notes: list[str] = []
    options: list[Scored] = []
    ambiguous_earlier = False
    errors = 0
    for provider in providers:
        candidates: list[Candidate] = []
        try:
            for variant in query_variants(query):
                candidates = provider.search(variant, year=year, kind=kind)
                if candidates:
                    break
        except Exception as error:   # an API failure must not abort a whole scan
            errors += 1
            notes.append(f"{provider.name}: lookup failed ({error})")
            continue
        decision = pick(rank(query, candidates, kind=kind, episodes=episodes, year=year), episodes)
        if decision.chosen is None and decision.tied and hasattr(provider, "enrich"):
            tied_ids = {s.candidate.provider_id for s in decision.tied}
            try:
                candidates = [provider.enrich(c) if c.provider_id in tied_ids else c
                              for c in candidates]
            except Exception as error:
                notes.append(f"{provider.name}: detail lookup failed ({error})")
            else:
                decision = pick(rank(query, candidates, kind=kind, episodes=episodes, year=year), episodes)
        if decision.chosen is not None:
            verified = _verify(provider, decision.chosen, query, kind, episodes, year, notes)
            if verified is not None:
                # options keep the earlier providers' tied candidates, so a
                # confirm-match list can offer them next to the accepted one.
                return MatchResult(verified, notes, decision.ranked[:5] + options,
                                   "low" if ambiguous_earlier else "high",
                                   errors, ambiguous_earlier, decision.decided_by)
            options.extend(decision.ranked[:3])
            continue
        if decision.tied:
            ambiguous_earlier = True
            notes.append(f"{provider.name}: ambiguous between "
                         + "; ".join(_brief(s) for s in decision.tied))
        else:
            notes.append(f"{provider.name}: {decision.reason}")
        options.extend(decision.ranked[:3])
    options.sort(key=lambda s: (s.rejected is not None, -s.score))
    return MatchResult(None, notes, options[:5], "high", errors, ambiguous_earlier)


def _brief(s: Scored) -> str:
    c = s.candidate
    eps = "?" if c.episodes is None else c.episodes
    votes = "" if c.votes is None else f", {c.votes} votes"
    return f"{c.provider_id} ({c.titles[0]}, {c.format}, {c.year or '?'}, {eps} eps{votes})"


def _verify(provider, scored: Scored, query: str, kind: str, episodes: int,
            year: int | None, notes: list[str]) -> Scored | None:
    """Fetch the whole-series episode count for the chosen candidate when it is
    unknown. Returns the re-scored candidate, or None if the provider's total is
    smaller than the folder (the folder can't hold more episodes than exist)."""
    c = scored.candidate
    if c.episodes is not None or not hasattr(provider, "enrich"):
        return scored
    try:
        enriched = provider.enrich(c)
    except Exception as error:
        notes.append(f"{provider.name}: could not verify episode count ({error})")
        return scored
    if enriched.episodes_is_total and enriched.episodes and episodes > enriched.episodes * 1.1 + 2:
        notes.append(f"{provider.name}: {_brief(scored)} rejected: it has "
                     f"{enriched.episodes} episodes in total but the folder has {episodes}")
        return None
    return rank(query, [enriched], kind=kind, episodes=episodes, year=year)[0]


# --- provider clients -------------------------------------------------------

def _year(value) -> int | None:
    try:
        return int(str(value)[:4])
    except (TypeError, ValueError):
        return None


def _http_json(url: str, payload: dict | None = None, headers: dict | None = None) -> dict:
    data = json.dumps(payload).encode() if payload is not None else None
    base = {"Accept": "application/json", "User-Agent": "Seru/0.1"}
    if data:
        base["Content-Type"] = "application/json"
    request = urllib.request.Request(url, data=data, headers={**base, **(headers or {})})
    with urllib.request.urlopen(request, timeout=20) as response:
        return json.load(response)


ANILIST_URL = "https://graphql.anilist.co"
def _anilist_query(with_relations: bool) -> str:
    # `relations` tells us which entries are later seasons. It is the one field here
    # not yet confirmed against the live API, so the provider falls back to the plain
    # query if AniList rejects it (see AniListProvider.search).
    relations = " relations { edges { relationType node { id format } } }" if with_relations else ""
    return ("query($search: String, $perPage: Int) { Page(perPage: $perPage) { "
            "media(search: $search, type: ANIME, sort: SEARCH_MATCH) { "
            "id format episodes seasonYear synonyms title { romaji english native } "
            "coverImage { extraLarge }" + relations + " } } }")


def _prequel_ids(media: dict) -> tuple[str, ...]:
    edges = (media.get("relations") or {}).get("edges") or []
    return tuple(str(e["node"]["id"]) for e in edges
                 if e and e.get("relationType") == "PREQUEL" and e.get("node")
                 and e["node"].get("id") is not None
                 and e["node"].get("format") in PREQUEL_FORMATS)


SLOW_DELAY = 2.1   # seconds between calls that stays under AniList's reduced 30/min limit


def _retry_after(error, default: float = 60.0, cap: float = 65.0) -> float:
    try:
        value = float(error.headers.get("Retry-After"))
    except (AttributeError, TypeError, ValueError):
        value = default
    return max(1.0, min(value, cap))


class AniListProvider:
    name = "anilist"

    def __init__(self, fetch=_http_json, delay: float = SLOW_DELAY, per_page: int = 10,
                 sleep=time.sleep, max_retries: int = 2) -> None:
        self._fetch, self._delay, self._per_page = fetch, delay, per_page
        self._sleep, self._max_retries = sleep, max_retries
        self._relations = True

    def _post(self, title: str) -> dict:
        payload = {"query": _anilist_query(self._relations),
                   "variables": {"search": title, "perPage": self._per_page}}
        for attempt in range(self._max_retries + 1):
            if self._delay:
                self._sleep(self._delay)      # stay under AniList's request limit
            try:
                return self._fetch(ANILIST_URL, payload, None)
            except urllib.error.HTTPError as error:
                if error.code != 429 or attempt == self._max_retries:
                    raise                      # the caller records a failed lookup and retries later
                self._delay = max(self._delay, SLOW_DELAY)
                self._sleep(_retry_after(error))
        raise AssertionError("unreachable")

    def search(self, title: str, *, year: int | None = None, kind: str = "series") -> list[Candidate]:
        try:
            data = self._post(title)
        except urllib.error.HTTPError as error:
            if error.code != 400 or not self._relations:
                raise
            self._relations = False            # AniList rejected the relations field: go without it
            data = self._post(title)
        out = []
        for m in data["data"]["Page"]["media"]:
            t = m.get("title") or {}
            names = tuple(n for n in (t.get("romaji"), t.get("english"), t.get("native"),
                                      *(m.get("synonyms") or [])) if n)
            raw = {k: v for k, v in m.items() if k != "relations"}   # keep the stored payload small
            out.append(Candidate("anilist", str(m["id"]), names, m.get("format") or "UNKNOWN",
                                 m.get("episodes"), False, m.get("seasonYear"),
                                 (m.get("coverImage") or {}).get("extraLarge"), raw,
                                 None, _prequel_ids(m)))
        return out


class TMDBProvider:
    name = "tmdb"
    BASE = "https://api.themoviedb.org/3"
    IMAGE = "https://image.tmdb.org/t/p/w500"

    def __init__(self, credential: str, fetch=_http_json) -> None:
        self._credential, self._fetch = credential, fetch

    def _request(self, path: str, params: dict) -> dict:
        headers = None
        if len(self._credential) > 40:   # v4 read token (JWT); v3 keys are 32 chars
            headers = {"Authorization": f"Bearer {self._credential}"}
        else:
            params = {**params, "api_key": self._credential}
        return self._fetch(f"{self.BASE}{path}?{urllib.parse.urlencode(params)}", None, headers)

    def search(self, title: str, *, year: int | None = None, kind: str = "series") -> list[Candidate]:
        movie = kind == "movie"
        params = {"query": title}
        if year:
            params["year" if movie else "first_air_date_year"] = year
        data = self._request("/search/movie" if movie else "/search/tv", params)
        out = []
        for r in (data.get("results") or [])[:10]:
            names = (r.get("title"), r.get("original_title")) if movie else (r.get("name"), r.get("original_name"))
            poster = r.get("poster_path")
            out.append(Candidate("tmdb", str(r["id"]), tuple(n for n in names if n),
                                 "MOVIE" if movie else "TV", None, False,
                                 _year(r.get("release_date" if movie else "first_air_date")),
                                 f"{self.IMAGE}{poster}" if poster else None, r,
                                 r.get("vote_count")))
        return out

    def enrich(self, c: Candidate) -> Candidate:
        """Fetch the whole-series episode count; used only to break ties."""
        if c.format != "TV":
            return c
        total = self._request(f"/tv/{c.provider_id}", {}).get("number_of_episodes")
        return replace(c, episodes=total, episodes_is_total=bool(total))

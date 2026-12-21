"""Provider staff credits, normalized without guessing identities from names."""
from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
import re
import threading
import time
import unicodedata
from urllib.error import HTTPError

from .matcher import ANILIST_URL, SLOW_DELAY, TMDBProvider, _http_json


@dataclass(frozen=True)
class Credit:
    person_id: str  # Provider-local, never a display name.
    name: str
    role: str
    raw_role: str
    department: str = ""
    portrait: str = ""
    episodes: int = 0
    episode_only: bool = False


@dataclass(frozen=True)
class CreditBatch:
    credits: tuple[Credit, ...]
    partial: bool = False


ROLE_LABELS = {
    "director": "Directors", "writer": "Writers", "creator": "Creators",
    "screenplay": "Screenplay", "series_composition": "Series Composition",
    "original_story": "Original Story", "composer": "Music", "producer": "Producers",
    "executive_producer": "Executive Producers", "episode_director": "Episode Directors",
}
# Ordered slots. Adaptations use series composition when available.
HERO_ROLES = {
    "anime": (("director",), ("original_story",), ("series_composition", "screenplay"), ("composer",)),
    "tv": (("creator",), ("writer",), ("director",), ("composer",)),
    "movies": (("director",), ("writer",), ("producer",), ("composer",)),
    "cartoons": (("director",), ("creator",), ("writer",), ("composer",)),
}
_ALIASES = {
    "director": ("director", "series director", "chief director", "監督", "総監督", "kantoku"),
    "episode_director": ("episode director", "episode direction", "演出"),
    "screenplay": ("script", "screenplay", "scriptwriter", "screenwriter", "脚本", "kyakuhon"),
    "writer": ("writer", "written by", "teleplay", "story"),
    "series_composition": ("series composition", "series structure", "シリーズ構成",
                           "series kousei", "series kōsei"),
    "original_story": ("original creator", "original work", "original story", "original author",
                       "original manga", "original novel", "novel", "原作", "gensaku"),
    "composer": ("music", "composer", "music composer", "original music", "original music composer",
                 "original score", "音楽", "ongaku"),
    "creator": ("creator", "created by"),
    "producer": ("producer", "プロデューサー"),
    "executive_producer": ("executive producer", "executive production"),
}
_ROLES = {name: key for key, names in _ALIASES.items() for name in names}


def normalize_role(raw: str) -> str:
    """Exact aliases only. Keep episode, animation, sound and unit work separate."""
    key = " ".join(unicodedata.normalize("NFKC", raw).casefold().split())
    key = re.sub(r"^co[-‐‑– ]+", "", key)
    base = re.split(r"\s*\(", key, maxsplit=1)[0]
    if re.search(r"\b(?:eps?|episodes?)\.?\s*\d", key):
        return "episode_director" if base in ("director", "episode director") else "other"
    # Accept explicit shared credits and translations, never arbitrary qualifiers.
    key = re.sub(r"\s*\((?:co|joint|shared|共同)\)$", "", key)
    return _ROLES.get(key, "other")


def hero_rows(library: str, credits: Sequence[dict]) -> list[tuple[str, list[dict]]]:
    """One row per slot, suppress repeated creators on the writing line only."""
    rows, creators = [], set()
    for slot in HERO_ROLES[library]:
        for role in slot:
            people = {}
            for item in credits:
                actual = item["role_type"]
                if library != "anime" and actual == "screenplay":
                    actual = "writer"
                if actual != role or not item["is_primary"]:
                    continue
                if role == "writer" and item["person_id"] in creators:
                    continue
                people.setdefault(item["person_id"], item)
            if people:
                if role == "creator":
                    creators.update(people)
                rows.append((ROLE_LABELS[role], list(people.values())))
                break
    return rows


_STAFF = """query($id: Int!, $page: Int!) {
  Media(id: $id, type: ANIME) {
    id
    staff(page: $page, perPage: 50, sort: [RELEVANCE]) {
      pageInfo { hasNextPage }
      edges { role node { id name { full native } image { medium } } }
    }
  }
}"""


def _text(value):
    return value.strip() if isinstance(value, str) else ""


def _credit(person, raw, department="", episodes=0, anime=False, series_total=None):
    if not isinstance(person, dict) or not _text(raw):
        return None
    pid, name = person.get("id"), person.get("name")
    portrait = _text(person.get("profile_path"))
    if anime:
        image = person.get("image")
        portrait = _text(image.get("medium")) if isinstance(image, dict) else ""
        name = (name.get("full") or name.get("native")) if isinstance(name, dict) else ""
    if type(pid) is not int or pid <= 0 or not _text(name):
        return None
    count = episodes if type(episodes) is int and episodes > 0 else 0
    episode_only = count == 1 and type(series_total) is int and series_total > 1
    return Credit(str(pid), name.strip(), normalize_role(raw), raw.strip(), _text(department),
                  portrait, count, episode_only)


def tmdb_credits(data: dict, movie: bool) -> CreditBatch:
    """Aggregate series jobs retain episode counts. Movie crews have a flat job field."""
    credits = []
    block = data.get("credits" if movie else "aggregate_credits")
    crew = block.get("crew") if isinstance(block, dict) else None
    creators = [] if movie else data.get("created_by")
    partial = not isinstance(crew, list) or not isinstance(creators, list)
    if isinstance(creators, list):
        credits.extend(_credit(person, "Creator", "Writing") for person in creators)
    for person in crew if isinstance(crew, list) else ():
        if not isinstance(person, dict):
            partial = True
            continue
        jobs = [person] if movie else person.get("jobs")
        if not isinstance(jobs, list) or not jobs:
            partial = True
            continue
        for job in jobs:
            if not isinstance(job, dict):
                partial = True
                continue
            credits.append(_credit(person, job.get("job"), person.get("department"),
                                   job.get("episode_count"), series_total=data.get("number_of_episodes")))
    if partial and not any(credits):
        raise ValueError("Missing TMDB credit data")
    # Frequent contributors lead their role, with provider order as the tie breaker.
    return CreditBatch(tuple(sorted(filter(None, credits), key=lambda c: -c.episodes)),
                       partial or None in credits)


# Shared by a foreground title request and a background Update Details pass.
_lock = threading.Lock()
_next_call = {}


def _request(provider, call, stop):
    while True:
        if stop():
            raise InterruptedError
        with _lock:
            now = time.monotonic()
            wait = _next_call.get(provider, 0) - now
            if wait <= 0:
                _next_call[provider] = now + (SLOW_DELAY if provider == "anilist" else 0.15)
                break
        time.sleep(min(wait, 0.15))
    try:
        return call()
    except HTTPError as error:
        if error.code == 429:
            retry = (error.headers or {}).get("Retry-After", "")
            seconds = int(retry) if retry.isdigit() else 60
            with _lock:
                _next_call[provider] = time.monotonic() + max(60, seconds)
        raise


def fetch_credits(provider, provider_id, kind, credential, stop=lambda: False, preview=None):
    if provider == "tmdb":
        movie = kind == "movie"
        path = f"/{'movie' if movie else 'tv'}/{int(provider_id)}"
        params = {"append_to_response": "credits" if movie else "aggregate_credits"}
        client = TMDBProvider(credential)
        data = _request(provider, lambda: client._request(path, params), stop)
        if data.get("id") != int(provider_id):
            raise ValueError("Unexpected TMDB title")
        return tmdb_credits(data, movie)
    if provider != "anilist":
        raise ValueError("Unsupported credits provider")
    credits, partial = [], False
    for page in range(1, 201):
        query = {"query": _STAFF, "variables": {"id": int(provider_id), "page": page}}
        try:
            response = _request(provider, lambda: _http_json(ANILIST_URL, query), stop)
            media = (response.get("data") or {}).get("Media") or {}
            staff = media.get("staff") or {}
            edges = staff.get("edges")
            more = (staff.get("pageInfo") or {}).get("hasNextPage")
            if media.get("id") != int(provider_id) or not isinstance(edges, list):
                raise ValueError("Missing AniList staff data")
        except InterruptedError:
            raise
        except (OSError, ValueError, AttributeError):
            if credits:
                return CreditBatch(tuple(credits), True)
            raise
        partial |= bool(response.get("errors")) or not isinstance(more, bool)
        for edge in edges:
            item = _credit(edge.get("node"), edge.get("role"), anime=True) if isinstance(edge, dict) else None
            if item:
                credits.append(item)
            else:
                partial = True
        if not more or not edges:
            return CreditBatch(tuple(credits), partial or bool(more))
        if page == 1 and preview and credits:
            preview(CreditBatch(tuple(credits), True))
    return CreditBatch(tuple(credits), True)

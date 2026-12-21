"""Fetch full metadata payloads for a previously matched title."""
from __future__ import annotations

try:
    from .matcher import ANILIST_URL, AniListProvider, TMDBProvider
except ImportError:  # pragma: no cover - flat test imports
    from matcher import ANILIST_URL, AniListProvider, TMDBProvider


_ANILIST_DETAILS_QUERY = """query($id: Int) {
  Media(id: $id, type: ANIME) {
    id title { romaji english native }
    description(asHtml: false) genres averageScore seasonYear format status episodes
    nextAiringEpisode { episode }
    studios(isMain: true) { nodes { name isAnimationStudio } }
  }
}"""


SUPPORTED_PROVIDERS = frozenset({"anilist", "tmdb", "kitsu"})
_KITSU_URL = ("https://kitsu.io/api/edge/anime/{id}"
              "?include=genres,animeProductions.producer")
_KITSU_FORMATS = {"tv": "TV", "movie": "MOVIE", "ova": "OVA", "ona": "ONA",
                  "special": "SPECIAL", "music": "MUSIC"}


def kitsu_to_details(response: dict) -> dict:
    """Map a Kitsu (JSON:API) anime record onto the AniList-shaped record the UI reads."""
    data = response.get("data")
    if not isinstance(data, dict):
        raise ValueError("Kitsu returned no detail record")
    attributes = data.get("attributes") or {}
    included = [item for item in response.get("included") or [] if isinstance(item, dict)]
    genres = [str((item.get("attributes") or {}).get("name"))
              for item in included
              if item.get("type") == "genres" and (item.get("attributes") or {}).get("name")]
    producers = {str(item.get("id")): str((item.get("attributes") or {}).get("name"))
                 for item in included
                 if item.get("type") == "producers" and (item.get("attributes") or {}).get("name")}
    nodes = []
    for item in included:
        if item.get("type") != "animeProductions":
            continue
        role = (item.get("attributes") or {}).get("role")
        if role not in {"studio", "producer"}:      # licensors are not production companies
            continue
        producer = ((item.get("relationships") or {}).get("producer") or {}).get("data") or {}
        name = producers.get(str(producer.get("id")))
        if name and not any(node["name"] == name for node in nodes):
            nodes.append({"name": name, "isAnimationStudio": role == "studio"})
    titles = attributes.get("titles") or {}
    try:
        score = float(attributes.get("averageRating"))
    except (TypeError, ValueError):
        score = None
    start = str(attributes.get("startDate") or "")
    status = str(attributes.get("status") or "").upper().replace("-", "_")
    return {
        "id": int(data.get("id")),
        "title": {"romaji": titles.get("en_jp") or attributes.get("canonicalTitle"),
                  "english": titles.get("en") or titles.get("en_us"),
                  "native": titles.get("ja_jp")},
        "description": attributes.get("synopsis"),
        "genres": genres,
        "averageScore": score,
        "seasonYear": int(start[:4]) if start[:4].isdigit() else None,
        "format": _KITSU_FORMATS.get(str(attributes.get("subtype") or "").lower()),
        "status": status or None,
        "episodes": attributes.get("episodeCount"),
        "studios": {"nodes": nodes},
    }


def fetch_metadata_details(provider: str, provider_id: str, *, kind: str = "series",
                           credential: str = "") -> dict:
    """Return the provider's full detail record for a known match."""
    if provider == "kitsu":
        from .matcher import _http_json
        return kitsu_to_details(_http_json(
            _KITSU_URL.format(id=int(provider_id)),
            headers={"Accept": "application/vnd.api+json"}))
    if provider == "anilist":
        response = AniListProvider(delay=0)._fetch(
            ANILIST_URL,
            {"query": _ANILIST_DETAILS_QUERY,
             "variables": {"id": int(provider_id)}},
            None,
        )
        media = (response.get("data") or {}).get("Media")
        if not isinstance(media, dict):
            raise ValueError("AniList returned no detail record")
        return media
    if provider == "tmdb":
        if not credential:
            raise ValueError("TMDB credential is unavailable")
        endpoint = "movie" if kind == "movie" else "tv"
        return TMDBProvider(credential)._request(f"/{endpoint}/{int(provider_id)}", {})
    raise ValueError(f"Unsupported metadata provider: {provider}")

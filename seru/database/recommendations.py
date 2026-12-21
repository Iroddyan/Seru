"""Offline Home picks based on indexed titles and locally saved Favorites."""
from __future__ import annotations

from collections import Counter
from collections.abc import Iterable
import random

from ..metadata.genre_aliases import genre_key


def playable_on_side(repository, card, side: str) -> bool:
    """Worker-only check. Stop at the first unchanged file on the requested side."""
    identity = (card["library_type"], card["title_key"])
    for file in repository._progress_index_files(identity):
        unwatched = file["location_id"].startswith("unwatched:")
        if side in ("watched", "downloads") and unwatched != (side == "downloads"):
            continue
        if repository._indexed_file_available(file):
            return True
    return False


def home_pick(repository, library_type: str | None = None, side: str = "preferred", *,
              recent: Iterable[tuple[str, str]] = (),
              use_favorites: bool = False) -> tuple[dict | None, str | None, bool]:
    """Choose an eligible title, an explanation, and whether to reset session history.

    ``recent`` contains stable library/title identities, oldest first. Exhaust the
    eligible pool before repeating; after exhaustion avoid the last pick when possible.
    Favorites signals and genres come from local card data, not a metadata fetch.
    """
    where, args = (("WHERE t.library_type=?", (library_type,)) if library_type
                   else ("", ()))
    candidates = repository._title_cards(where, args, side=side)
    if not candidates:
        return None, None, False
    history = list(recent)
    seen = set(history)
    last = history[-1] if history else None
    weights: Counter[str] = Counter()
    if use_favorites:
        # Seed across libraries and sides independently of the candidate filters.
        seeds = (candidates if library_type is None and side == "preferred"
                 else repository._title_cards(side="preferred"))
        for card in seeds:
            weight = int(card.get("personal_rank") is not None) + int(bool(card.get("favorite")))
            if weight:
                weights.update({genre_key(g): weight for g in card.get("_filter_genres", [])})

    def priority(card):
        identity = (card["library_type"], card["title_key"])
        matches = [(weights[genre_key(g)], str(g)) for g in card.get("_filter_genres", [])
                   if weights and weights[genre_key(g)]]
        score = sum(weight for weight, _ in matches)
        genre = min(matches, key=lambda m: (-m[0], m[1].casefold()))[1] if matches else None
        return (identity in seen, identity == last, -score), card, genre

    # Shuffle ties, then try unseen titles, older picks, and finally the last pick.
    # Checking lazily avoids a filesystem walk across the entire eligible library.
    ranked = [priority(card) for card in candidates]
    random.shuffle(ranked)
    ranked.sort(key=lambda item: item[0])
    for (reset, _, _score), card, genre in ranked:
        if not playable_on_side(repository, card, side):
            continue
        reason = None
        if genre:
            reason = f"Matches {genre} from your ranked or starred Favorites"
        elif use_favorites:
            reason = ("Random pick: no cached genres found in your Favorites"
                      if not weights else "Random pick: no remaining titles match your Favorites")
        return card, reason, reset
    return None, None, False


class RankedTasteRepositoryMixin:
    """Local recommendations derived from one stable Personal Favorites ranking."""

    def home_playable_matches(self) -> list[dict]:
        """Check only the small ranked shortlist in the Home worker."""
        return [match for match in self.home_ranked_recommendations()
                if playable_on_side(self, match["card"], "downloads")]

    def home_ranked_recommendations(self, limit: int = 12) -> list[dict]:
        """Return unwatched matches, labelled with the ranked title they resemble.

        The side, metadata and saved progress all come from local databases; this
        read does not reconcile progress or alter any records. A repository-local
        ranking snapshot keeps the seed and candidate exclusions consistent.
        """
        from copy import deepcopy
        from ..favorites import favorites
        from ..presentation.favorites_snapshot import FavoriteSnapshot
        from ..presentation.taste import _genres, _payload, _studios, ranked_recommendations

        # Read directly for this generation. The shared cache can be stale after a
        # hand edit, or repopulated by an older concurrent read after an edit.
        snapshot = FavoriteSnapshot.from_entries(deepcopy(favorites.__wrapped__()))
        previous = self._favorites_snapshot
        self.set_favorites_snapshot(snapshot)
        try:
            seeds = self.home_personal_favorites()
            if not seeds:
                return []

            def add_features(card):
                payload = _payload(self, str(card['library_type']), str(card['title_key']))
                return {**card, '_taste_genres': _genres(payload), '_taste_studios': _studios(payload)}

            seeds = [add_features(card) for card in seeds]
            if not any(card['_taste_genres'] or card['_taste_studios'] for card in seeds):
                return []
            candidates = self._title_cards(side='downloads')
            excluded = {(str(row['library_type']), str(row['title_key']))
                        for row in self.user_connection.execute(
                            """SELECT library_type,title_key FROM title_progress
                               WHERE completed=1 OR position_ms>0
                               UNION
                               SELECT a.library_type,a.title_key FROM title_progress_aliases a
                               JOIN title_progress p USING(progress_id)
                               WHERE p.completed=1 OR p.position_ms>0""")}
            # A scanned move may not have an alias until a progress page later
            # reconciles it. Match the persisted fingerprints conservatively,
            # without touching files or changing durable aliases in a Home read.
            fingerprints = {tuple(row) for row in self.user_connection.execute(
                """SELECT f.device_id,f.inode,f.file_size,f.modified_ns
                   FROM title_progress_files f JOIN title_progress p USING(progress_id)
                   WHERE p.completed=1 OR p.position_ms>0
                   UNION
                   SELECT item_device_id,item_inode,item_file_size,item_modified_ns
                   FROM title_progress WHERE completed=1 OR position_ms>0""")
                            if all(value is not None for value in row)}
            if fingerprints:
                for row in self.connection.execute(
                        """SELECT t.library_type,t.title_key,m.device_id,m.inode,m.file_size,m.modified_ns
                           FROM media_files m LEFT JOIN episodes e ON e.episode_id=m.episode_id
                           LEFT JOIN movies mv ON mv.movie_id=m.movie_id
                           JOIN titles t ON t.title_id=COALESCE(e.title_id,mv.title_id)
                           WHERE m.device_id IS NOT NULL AND m.inode IS NOT NULL
                             AND m.file_size IS NOT NULL AND m.modified_ns IS NOT NULL"""):
                    if tuple(row[2:]) in fingerprints:
                        excluded.add((str(row['library_type']), str(row['title_key'])))
            candidates = [add_features(card) for card in candidates
                          if card.get('personal_rank') is None
                          and (str(card['library_type']), str(card['title_key'])) not in excluded]
            return ranked_recommendations(seeds, candidates, excluded=excluded, limit=limit)
        finally:
            self.set_favorites_snapshot(previous)

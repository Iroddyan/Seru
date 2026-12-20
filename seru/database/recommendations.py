"""Offline Home picks based on indexed titles and locally saved Favorites."""
from __future__ import annotations

from collections import Counter
from collections.abc import Iterable
import random

from ..metadata.genre_aliases import genre_key


def home_pick(repository, library_type: str | None = None, side: str = "preferred", *,
              recent: Iterable[tuple[str, str]] = (),
              use_favorites: bool = False,
              prefer_available: bool = False) -> tuple[dict | None, str | None, bool]:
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
    all_candidates = candidates
    if prefer_available:
        available = [card for card in candidates if any(
            file.get('available') for file in repository.watch_state_data(
                str(card['library_type']), str(card['title_key']))[0])]
        if available:
            candidates = available

    history = list(recent)
    seen = set(history)

    def identity(card):
        return str(card["library_type"]), str(card["title_key"])

    unseen = [card for card in candidates if identity(card) not in seen]
    reset_history = not unseen
    if reset_history:
        unseen = candidates
        if len(candidates) > 1 and history:
            alternatives = [card for card in candidates if identity(card) != history[-1]]
            if alternatives:
                unseen = alternatives

    if not use_favorites:
        return random.choice(unseen), None, reset_history

    # Seed from every library and both sides, independently of candidate filters.
    # A title that is both ranked and starred contributes both local signals.
    seeds = (all_candidates if library_type is None and side == "preferred"
             else repository._title_cards(side="preferred"))
    weights: Counter[str] = Counter()
    for card in seeds:
        weight = int(card.get("personal_rank") is not None) + int(bool(card.get("favorite")))
        if weight:
            weights.update({genre_key(genre): weight for genre in card.get("_filter_genres", [])})

    scored = []
    for card in unseen:
        matching = [(weights[genre_key(genre)], str(genre))
                    for genre in card.get("_filter_genres", []) if weights[genre_key(genre)]]
        if matching:
            score = sum(weight for weight, _genre in matching)
            best_genre = sorted(matching, key=lambda item: (-item[0], item[1].casefold()))[0][1]
            scored.append((score, card, best_genre))
    if scored:
        best_score = max(item[0] for item in scored)
        _score, card, genre = random.choice([item for item in scored if item[0] == best_score])
        return card, f"Matches {genre} from your ranked or starred Favorites", reset_history

    reason = ("Random pick: no cached genres found in your Favorites"
              if not weights else "Random pick: no remaining titles match your Favorites")
    return random.choice(unseen), reason, reset_history

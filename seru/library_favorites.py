"""Independent per-library rankings stored alongside the existing global Top 20."""
from __future__ import annotations

from copy import deepcopy
import json
from collections.abc import Mapping, Sequence

from .config.settings import LIBRARY_TYPES
from .favorites import MAX_RANKED, FavoritesEditError, _backup, _read_document, _write_text


def _read_lists(document: Mapping[str, object]) -> dict[str, list[dict[str, str]]]:
    value = document.get("library_lists", {})
    if not isinstance(value, dict):
        raise FavoritesEditError("The saved library rankings are invalid; they were left unchanged.")
    result = {}
    for library in LIBRARY_TYPES:
        entries = value.get(library, [])
        if (not isinstance(entries, list) or len(entries) > MAX_RANKED
                or any(not isinstance(entry, dict) or not isinstance(entry.get("title"), str)
                       or not entry["title"].strip() or not isinstance(entry.get("title_key"), str)
                       or not entry["title_key"].strip() for entry in entries)):
            raise FavoritesEditError(f"The saved {library} ranking is invalid; it was left unchanged.")
        keys = [entry["title_key"] for entry in entries]
        if len(keys) != len(set(keys)):
            raise FavoritesEditError(f"The saved {library} ranking contains duplicate identities.")
        result[library] = deepcopy(entries)
    return result


def library_lists() -> dict[str, list[dict[str, str]]]:
    _text, document = _read_document()
    return _read_lists(document)


def save_library_list(library: str, entries: Sequence[Mapping[str, str]],
                      expected: Sequence[Mapping[str, str]]) -> None:
    """Save one complete list only if it still matches the displayed version."""
    if library not in LIBRARY_TYPES:
        raise FavoritesEditError("Choose a valid library.")
    _before, document = _read_document()
    current = _read_lists(document)
    if current[library] != list(expected):
        raise FavoritesEditError("This list changed elsewhere. Close and reopen it to continue.")
    candidate = deepcopy(document.get("library_lists", {}))
    candidate[library] = [dict(entry) for entry in entries]
    _read_lists({"library_lists": candidate})
    document["library_lists"] = candidate
    _backup()
    _write_text(json.dumps(document, indent=2, ensure_ascii=False) + "\n")

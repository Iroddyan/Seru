"""Prepare a recoverable preview of a previous Personal Favorites ranking."""
from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass
from datetime import date
import json
from pathlib import Path
from typing import Any
import uuid

from seru import favorites as store


@dataclass(frozen=True)
class RestorePreview:
    """The proposed entries and the exact source files on which they depend."""

    entries: list[dict[str, Any]]
    warnings: list[dict[str, Any]]
    legacy: bool
    favorites_path: Path
    favorites_bytes: bytes | None
    history_path: Path
    history_bytes: bytes
    session_index: int  # index in the file's oldest-first order


def _chosen_path(user: Path, legacy: Path) -> Path:
    return user if user.exists() else legacy


def _read(path: Path) -> bytes | None:
    try:
        return path.read_bytes()
    except FileNotFoundError:
        return None
    except OSError as error:
        raise store.FavoritesEditError(f"Could not read {path.name}: {error}") from error


def _document(content: bytes | None, kind: str) -> dict[str, Any]:
    if content is None and kind == "favorites":
        return {"favorites": []}
    try:
        result = json.loads(content.decode("utf-8")) if content is not None else None
    except (UnicodeError, ValueError) as error:
        raise store.FavoritesEditError(f"Could not read {kind}: {error}") from error
    if not isinstance(result, dict):
        raise store.FavoritesEditError(f"The {kind} file is invalid.")
    return result


def prepare_restore(session_index: int, expected_record: dict[str, Any] | None = None) -> RestorePreview:
    """Build a preview for an oldest-first session index without modifying any files.

    Legacy snapshots can lose metadata. Missing or ambiguous titles remain in order as
    title-only placeholders and are individually named in warnings for confirmation.
    Pass the displayed session as expected_record to reject a shifted or changed record.
    """
    favorite_path = _chosen_path(store._user_favorites_path(), store._LEGACY_FAVORITES_PATH)
    history_path = _chosen_path(store._history_path(), store._LEGACY_HISTORY_PATH)
    favorite_bytes, history_bytes = _read(favorite_path), _read(history_path)
    favorite_doc = _document(favorite_bytes, "favorites")
    history_doc = _document(history_bytes, "history")
    entries = favorite_doc.get("favorites", [])
    sessions = history_doc.get("sessions", [])
    dropped = history_doc.get("dropped", [])
    if not isinstance(entries, list) or not isinstance(sessions, list) or not isinstance(dropped, list):
        raise store.FavoritesEditError("The favorites or history file is invalid.")
    if not all(isinstance(item, dict) and isinstance(item.get("entry"), dict)
               and item["entry"].get("title") for item in dropped):
        raise store.FavoritesEditError("The dropped entries in history are invalid.")
    if not 0 <= session_index < len(sessions) or not isinstance(sessions[session_index], dict):
        raise store.FavoritesEditError("That history session is no longer available.")
    selected = sessions[session_index]
    if expected_record is not None:
        fields = ("id", "date", "before", "after", "before_entries", "after_entries")
        if any((key in selected) != (key in expected_record)
               or selected.get(key) != expected_record.get(key) for key in fields):
            raise store.FavoritesEditError("This history session changed. Open History again.")
    titles = selected.get("after")
    if not isinstance(titles, list) or not all(isinstance(title, str) and store.name_key(title)
                                                for title in titles):
        raise store.FavoritesEditError("This session has no complete ranking to restore.")
    saved = selected.get("after_entries")
    warnings: list[dict[str, Any]] = []
    if saved is not None:
        if (not isinstance(saved, list) or len(saved) != len(titles)
                or any(not isinstance(entry, dict) or not isinstance(entry.get("title"), str)
                       or store.name_key(entry["title"]) != store.name_key(title)
                       for entry, title in zip(saved, titles))):
            raise store.FavoritesEditError("This session's saved entries are invalid.")
        restored = deepcopy(saved)
        legacy = False
    else:
        candidates = [entry for entry in entries if store._is_entry(entry)]
        candidates += [item["entry"] for item in dropped]
        restored = []
        used: set[int] = set()
        for rank, title in enumerate(titles, 1):
            matches = [(index, entry) for index, entry in enumerate(candidates)
                       if index not in used and store.name_key(title) in store._names(entry)]
            # Identical entries occurring in both sources are not ambiguous.
            unique: list[tuple[int, dict[str, Any]]] = []
            for index, entry in matches:
                without_rank = {key: value for key, value in entry.items() if key != "rank"}
                if not any(without_rank == {key: value for key, value in old.items() if key != "rank"}
                           for _, old in unique):
                    unique.append((index, entry))
            if len(unique) == 1:
                index, entry = unique[0]
                used.add(index)
                restored.append(deepcopy(entry))
            else:
                restored.append({"title": title})
                warnings.append({"rank": rank, "title": title,
                                 "reason": "missing" if not unique else "ambiguous"})
        legacy = True
    for rank, entry in enumerate(restored, 1):
        entry["rank"] = rank
    assert history_bytes is not None
    return RestorePreview(restored, warnings, legacy, favorite_path, favorite_bytes,
                          history_path, history_bytes, session_index)


def verify_preview(preview: RestorePreview) -> None:
    """Reject a preview if either source file or its selected location has changed."""
    favorite_path = _chosen_path(store._user_favorites_path(), store._LEGACY_FAVORITES_PATH)
    history_path = _chosen_path(store._history_path(), store._LEGACY_HISTORY_PATH)
    if (favorite_path != preview.favorites_path or history_path != preview.history_path
            or _read(favorite_path) != preview.favorites_bytes
            or _read(history_path) != preview.history_bytes):
        raise store.FavoritesEditError("The ranking or history changed. Open the preview again.")


def restore_preview(preview: RestorePreview) -> store.Snapshot:
    """Save a confirmed preview as a new recoverable session and return its Undo snapshot.

    The two files are individually atomically replaced. If the history write fails after
    the ranking write, the ranking is rolled back and a failure is reported. As with the
    existing editor, independent concurrent processes and power loss between replacements
    require a separate cross-file lock/journal to provide a stronger transaction.
    """
    verify_preview(preview)
    # Normal legacy migration occurs before any edits. Check the copies again afterwards,
    # since a competing writer may have created or changed one during migration.
    favorite_path = store._editable_favorites_path()
    store._migrate_legacy_data()
    history_path = store._history_path()
    def migrated_bytes(path: Path, original_path: Path, original: bytes | None) -> bool:
        actual = _read(path)
        if path == original_path:
            return actual == original
        # The existing legacy migration reads in universal-newline text mode.
        # Check both the original and the expected copied bytes before writing.
        if _read(original_path) != original:
            return False
        copied = (original.decode("utf-8").replace("\r\n", "\n").replace("\r", "\n")
                  .encode("utf-8")) if original is not None else None
        return actual == copied
    if (not migrated_bytes(favorite_path, preview.favorites_path, preview.favorites_bytes)
            or not migrated_bytes(history_path, preview.history_path, preview.history_bytes)):
        raise store.FavoritesEditError("The ranking or history changed. Open the preview again.")
    favorite_doc = _document(preview.favorites_bytes, "favorites")
    history_doc = _document(preview.history_bytes, "history")
    if not isinstance(favorite_doc.get("favorites", []), list):
        raise store.FavoritesEditError("The favorites file is invalid.")
    sessions, dropped = history_doc.get("sessions", []), history_doc.get("dropped", [])
    if not isinstance(sessions, list) or not isinstance(dropped, list):
        raise store.FavoritesEditError("The history file is invalid.")
    favorite_doc.setdefault("favorites", [])
    history_doc.setdefault("sessions", sessions)
    history_doc.setdefault("dropped", dropped)
    previous, stray = store._split(favorite_doc)
    before_entries = deepcopy(previous)
    restored = deepcopy(preview.entries)
    favorite_doc["favorites"] = [*restored, *stray]
    sessions.append({"id": uuid.uuid4().hex, "date": date.today().isoformat(),
                     "before": store._order(before_entries), "after": store._order(restored),
                     "before_entries": before_entries, "after_entries": deepcopy(restored)})
    del sessions[:-store.MAX_SESSIONS]
    favorites_text = json.dumps(favorite_doc, indent=2, ensure_ascii=False) + "\n"
    history_text = json.dumps(history_doc, indent=2, ensure_ascii=False) + "\n"
    before_text = preview.favorites_bytes.decode("utf-8") if preview.favorites_bytes is not None else None
    before_history = preview.history_bytes.decode("utf-8")
    store._backup()
    store._write_text(favorites_text, favorite_path)
    try:
        store._write_text(history_text, history_path)
    except store.FavoritesEditError as error:
        try:
            store._restore_file(favorite_path, before_text)
        except store.FavoritesEditError as rollback_error:
            raise store.FavoritesEditError(
                f"History could not be saved ({error}); ranking rollback also failed: {rollback_error}") from error
        raise store.FavoritesEditError(f"History could not be saved; the ranking was restored: {error}") from error
    if store._session is not None:
        store._session = uuid.uuid4().hex
    return store.Snapshot(before_text, history=before_history, history_saved=True)

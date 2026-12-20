"""Load, match and edit Seru's ordered Personal Favorites list."""
from __future__ import annotations

from datetime import date
from functools import lru_cache
from collections import defaultdict, deque
from copy import deepcopy
import json
import os
from pathlib import Path
import re
import shutil
import tempfile
from typing import Any, NamedTuple
import uuid
import logging

_LEGACY_FAVORITES_PATH = Path(__file__).with_name("personal_favorites.json")
_LEGACY_HISTORY_PATH = Path(__file__).with_name("personal_favorites_history.json")
_logger = logging.getLogger(__name__)
MAX_RANKED = 20  # adding a title past this many drops whatever falls off the bottom
MAX_SESSIONS = 200  # editing sessions kept in the history file
MAX_NOTE_LENGTH = 500
_ANY_NOTE = object()
_session: str | None = None  # the editing session that edits are currently counted under


def _title_key(value: object) -> str:
    return re.sub(r"[^a-z0-9]+", " ", str(value).casefold()).strip()


def _is_entry(entry: object) -> bool:
    return (isinstance(entry, dict) and isinstance(entry.get("rank"), int)
            and bool(entry.get("title")))


@lru_cache(maxsize=1)
def favorites() -> list[dict[str, Any]]:
    """Return ranked favorites from per-user data, migrating a valid bundled list once."""
    path = _readable_favorites_path()
    try:
        with path.open(encoding="utf-8") as source:
            payload = json.load(source)
    except (OSError, json.JSONDecodeError):
        return []

    entries = payload.get("favorites", []) if isinstance(payload, dict) else []
    if not isinstance(entries, list):
        return []
    return sorted((entry for entry in entries if _is_entry(entry)),
                  key=lambda entry: int(entry["rank"]))


def name_key(value: object) -> str:
    """A title reduced to what matching compares: letters and digits, any punctuation aside."""
    return _title_key(value)


def _names(entry: dict[str, Any]) -> set[str]:
    """Every normalized name an entry answers to: its title and any aliases."""
    aliases = entry.get("aliases", [])
    names = [entry.get("title", ""), *(aliases if isinstance(aliases, list) else [])]
    return {_title_key(name) for name in names} - {""}


def _same_saved_entry(first: dict[str, Any], second: dict[str, Any]) -> bool:
    """Match a stored entry only when its complete recoverable data is identical."""
    return ({key: value for key, value in first.items() if key != "rank"}
            == {key: value for key, value in second.items() if key != "rank"})


def rank_for(title: object, title_key: object = "") -> int | None:
    """Find a favorite rank by title or normalized title key, including aliases."""
    candidates = {_title_key(title), _title_key(title_key)} - {""}
    for entry in favorites():
        if candidates.intersection(_names(entry)):
            return int(entry["rank"])
    return None


# -- history ----------------------------------------------------------------------------
#
# personal_favorites_history.json sits beside the ranking. It is the only record of past
# rankings, so unlike Seru's index it cannot be rebuilt. It holds one before/after pair per
# editing session, and the entries that adding a title pushed off the bottom.


def _user_data_dir() -> Path:
    base = Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local" / "share"))
    return base / "seru"


def _user_favorites_path() -> Path:
    return _user_data_dir() / _LEGACY_FAVORITES_PATH.name


def _history_path() -> Path:
    return _user_data_dir() / _LEGACY_HISTORY_PATH.name


def _readable_history_path() -> Path:
    _migrate_legacy_data()
    destination = _history_path()
    return destination if destination.exists() else _LEGACY_HISTORY_PATH


def _valid_legacy_document(path: Path, text: str) -> bool:
    """Refuse to migrate malformed legacy data; the original remains untouched."""
    try:
        document = json.loads(text)
    except (ValueError, TypeError):
        return False
    if not isinstance(document, dict):
        return False
    if path == _LEGACY_FAVORITES_PATH:
        return isinstance(document.get("favorites", []), list)
    sessions, dropped = document.get("sessions", []), document.get("dropped", [])
    return (isinstance(sessions, list) and isinstance(dropped, list)
            and all(isinstance(item, dict) and isinstance(item.get("before"), list)
                    for item in sessions)
            and all(isinstance(item, dict) and isinstance(item.get("entry"), dict)
                    and item["entry"].get("title") for item in dropped))


def _install_without_overwrite(source: Path, destination: Path) -> None:
    """Copy one legacy file and a durable backup without replacing existing user data."""
    if destination.exists() or not source.is_file():
        return
    text = source.read_text(encoding="utf-8")
    if not _valid_legacy_document(source, text):
        _logger.warning("Leaving invalid legacy Personal Favorites data in place: %s", source.name)
        return
    destination.parent.mkdir(parents=True, exist_ok=True)
    backup = destination.with_name(destination.name + ".legacy.bak")
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=destination.parent,
                                     prefix=f".{destination.name}.", delete=False) as temporary:
        backup_temp = Path(temporary.name)
        temporary.write(text)
        temporary.flush()
        os.fsync(temporary.fileno())
    try:
        shutil.copymode(source, backup_temp)
        # Link gives us atomic no-replace semantics if another process starts Seru at once.
        if not backup.exists():
            try:
                os.link(backup_temp, backup)
            except FileExistsError:
                pass
        try:
            os.link(backup_temp, destination)
        except FileExistsError:
            pass
    finally:
        backup_temp.unlink(missing_ok=True)


def _migrate_legacy_data() -> None:
    """Copy valid bundled favorites/history into XDG data once, preserving both originals."""
    for source in (_LEGACY_FAVORITES_PATH, _LEGACY_HISTORY_PATH):
        try:
            _install_without_overwrite(source, _user_data_dir() / source.name)
        except (OSError, UnicodeError) as error:
            _logger.warning("Could not migrate %s to Seru user data: %s", source.name, error)


def _readable_favorites_path() -> Path:
    _migrate_legacy_data()
    destination = _user_favorites_path()
    return destination if destination.exists() else _LEGACY_FAVORITES_PATH


def _editable_favorites_path() -> Path:
    _migrate_legacy_data()
    destination = _user_favorites_path()
    if destination.exists() or not _LEGACY_FAVORITES_PATH.exists():
        return destination
    raise FavoritesEditError(
        "Personal Favorites could not be copied to Seru's user data folder. "
        "Check that the folder is writable; the original list was left unchanged.")


def _read_history() -> tuple[str | None, dict[str, list[Any]]]:
    """The history file's text and contents. Raises if it exists but cannot be understood."""
    try:
        with _readable_history_path().open(encoding="utf-8", newline="") as source:
            text = source.read()
    except FileNotFoundError:
        return None, {"sessions": [], "dropped": []}
    document = json.loads(text)
    if not isinstance(document, dict):
        raise ValueError("it is not a history file")
    sessions = document.setdefault("sessions", [])
    dropped = document.setdefault("dropped", [])
    if not (isinstance(sessions, list) and isinstance(dropped, list)
            and all(isinstance(item, dict) and isinstance(item.get("before"), list)
                    for item in sessions)
            and all(isinstance(item, dict) and isinstance(item.get("entry"), dict)
                    and item["entry"].get("title") for item in dropped)):
        raise ValueError("it is not a history file")
    return text, document


def _history_or_empty() -> dict[str, list[Any]]:
    try:
        return _read_history()[1]
    except (OSError, ValueError):
        return {"sessions": [], "dropped": []}


class FavoritesHistoryError(Exception):
    """The history cannot be displayed without misrepresenting its contents."""


def sessions() -> list[dict[str, Any]]:
    """Return newest-first history sessions and their entered, moved and dropped titles.

    This is a read-only operation: in particular it does not trigger legacy migration.
    Each change includes a title, old rank and new rank (either rank can be None).
    Invalid history raises FavoritesHistoryError so the caller can display an error.
    """
    path = _history_path()
    if not path.exists():
        path = _LEGACY_HISTORY_PATH
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return []
    except (OSError, UnicodeError) as error:
        raise FavoritesHistoryError(f"Could not read ranking history: {error}") from error
    try:
        document = json.loads(text)
        if not isinstance(document, dict):
            raise ValueError("expected an object")
        records, dropped_records = document.get("sessions", []), document.get("dropped", [])
        if not isinstance(records, list) or not isinstance(dropped_records, list):
            raise ValueError("sessions or dropped is not a list")
        if not all(isinstance(item, dict) and isinstance(item.get("entry"), dict)
                   and item["entry"].get("title") for item in dropped_records):
            raise ValueError("a dropped entry is invalid")
        result = []
        for record in records:
            if not isinstance(record, dict):
                raise ValueError("a session is not an object")
            before, after = record.get("before"), record.get("after")
            if not (isinstance(before, list)
                    and (after is None and "after" not in record or isinstance(after, list))
                    and all(isinstance(title, str) and _title_key(title)
                            for title in before + (after or []))):
                raise ValueError("a session has invalid ranking titles")
            if after is None:
                # Older accepted files may contain just a before-state. The after-state
                # cannot be inferred, so preserve the session without inventing changes.
                result.append({**deepcopy(record), "after": None, "incomplete": True,
                               "entered": [], "moved": [], "dropped": []})
                continue
            # Match repeated names by occurrence so no historical title disappears.
            old = defaultdict(deque)
            for rank, title in enumerate(before, 1):
                old[_title_key(title)].append((rank, title))
            entered, moved = [], []
            for rank, title in enumerate(after, 1):
                occurrences = old[_title_key(title)]
                previous = occurrences.popleft()[0] if occurrences else None
                change = {"title": title, "before_rank": previous, "after_rank": rank}
                if previous is None:
                    entered.append(change)
                elif previous != rank:
                    moved.append(change)
            dropped = sorted(
                ({"title": title, "before_rank": rank, "after_rank": None}
                 for occurrences in old.values() for rank, title in occurrences),
                key=lambda change: change["before_rank"])
            result.append({**deepcopy(record), "incomplete": False, "entered": entered,
                           "moved": moved, "dropped": dropped})
        return list(reversed(result))
    except (ValueError, TypeError) as error:
        raise FavoritesHistoryError(f"Ranking history is invalid: {error}") from error


def rank_history(title: str, history: list[dict[str, Any]] | None = None) -> list[dict[str, Any]]:
    """Return the title's rank after each session, newest first; None means unranked.

    A previously loaded sessions() result may be provided to avoid reading the file again.
    Historical title-only records cannot distinguish entries with the same name.
    """
    key = _title_key(title)
    if not key:
        return []
    records = sessions() if history is None else history
    return [{"id": record.get("id"), "date": record.get("date", ""),
             "available": record.get("after") is not None,
             "rank": next((rank for rank, candidate in enumerate(record["after"], 1)
                           if _title_key(candidate) == key), None)
             if record.get("after") is not None else None}
            for record in records]


def begin_session() -> None:
    """Count every edit from now until end_session() as one round of changes."""
    global _session
    _session = uuid.uuid4().hex


def end_session() -> None:
    global _session
    _session = None


def movements() -> dict[str, int | None]:
    """What the latest editing session changed, keyed by each entry's title.

    A positive number is places climbed, negative is places fallen, and None is a title that
    was not ranked before the session. Titles that did not move are left out.
    """
    sessions = _history_or_empty()["sessions"]
    if not sessions:
        return {}
    previous = {_title_key(title): place
                for place, title in enumerate(sessions[-1]["before"], start=1)}
    changes: dict[str, int | None] = {}
    for place, entry in enumerate(favorites(), start=1):
        key = _title_key(entry["title"])
        if key not in previous:
            changes[str(entry["title"])] = None
        elif previous[key] != place:
            changes[str(entry["title"])] = previous[key] - place
    return changes


def dropped_off() -> list[dict[str, Any]]:
    """Titles pushed off the bottom and not ranked since, most recent first.

    Each is {"title", "rank" (where it was), "date" (ISO)}.
    """
    ranked = favorites()
    return [{"title": str(item["entry"]["title"]), "rank": item.get("rank"),
             "date": str(item.get("date", ""))}
            for item in _history_or_empty()["dropped"]
            if not any(_same_saved_entry(item["entry"], entry) for entry in ranked)]


def _record(before: list[str], before_entries: list[dict[str, Any]], ranked: list[dict[str, Any]],
            dropped: list[tuple[int, dict[str, Any]]],
            removed: list[tuple[int, dict[str, Any]]] | None = None) -> str | None:
    """Write one edit into the history. Returns the previous text, for Undo."""
    text, history = _read_history()
    after = [str(entry["title"]) for entry in ranked]
    sessions = history["sessions"]
    session = _session or uuid.uuid4().hex
    if sessions and sessions[-1].get("id") == session:
        current = sessions[-1]
    else:
        current = {"id": session, "before": before, "before_entries": deepcopy(before_entries)}
        sessions.append(current)
    current.update(date=date.today().isoformat(), after=after, after_entries=deepcopy(ranked))
    # A session that ends where it began changed nothing, so the one before it still counts.
    if [_title_key(t) for t in current["before"]] == [_title_key(t) for t in after]:
        sessions.pop()
    del sessions[:-MAX_SESSIONS]

    saved = [*dropped, *(removed or [])]
    # Aliases are not unique identities. Only remove an older saved copy when the
    # same complete data is still available in the ranking or the new saved records.
    available = [*ranked, *(entry for _rank, entry in saved)]
    kept = [item for item in history["dropped"]
            if not any(_same_saved_entry(item["entry"], entry) for entry in available)]
    new = [{"entry": {key: value for key, value in entry.items() if key != "rank"},
            "rank": rank, "date": date.today().isoformat()} for rank, entry in saved]
    history["dropped"] = [*new, *kept]
    _write_text(json.dumps(history, indent=2, ensure_ascii=False) + "\n", _history_path())
    return text


# -- head-to-head placement ---------------------------------------------------------------


class Placement:
    """Find where a title belongs by asking "this or that?" against the other ranked titles.

    A binary search over `others` (best first): each answer halves the places still possible.
    """

    def __init__(self, others: list[str]) -> None:
        self.others = list(others)
        self._low, self._high = 0, len(self.others)
        self._earlier: list[tuple[int, int]] = []

    @property
    def opponent(self) -> int | None:
        """Index in `others` to compare against next, or None once the place is settled."""
        return (self._low + self._high) // 2 if self._low < self._high else None

    @property
    def position(self) -> int:
        """The 1-based rank found. Only meaningful once `opponent` is None."""
        return self._low + 1

    @property
    def asked(self) -> int:
        return len(self._earlier)

    @property
    def most_questions(self) -> int:
        return len(self.others).bit_length()

    def choose(self, new_title_wins: bool) -> None:
        middle = self.opponent
        if middle is None:
            return
        self._earlier.append((self._low, self._high))
        if new_title_wins:
            self._high = middle
        else:
            self._low = middle + 1

    def back(self) -> None:
        if self._earlier:
            self._low, self._high = self._earlier.pop()


# -- editing ----------------------------------------------------------------------------
#
# Every edit re-reads the file, changes it, renumbers the usable entries 1..N in their new
# order, and writes it back atomically. Keys Seru does not know about (aliases, notes, a
# different top-level key) are kept, and the previous contents are copied to
# personal_favorites.json.bak first. Entries that are not usable (no integer rank, no title)
# are left in the file after the ranked ones instead of being dropped. Only adding a title
# trims the ranking to MAX_RANKED; moving and removing never drop another entry.


class FavoritesEditError(Exception):
    """The ranking file could not be changed. The message is fit to show to the person."""


class Snapshot(NamedTuple):
    """The file as it was before an edit, so the edit can be undone."""

    text: str | None  # None means the file did not exist yet
    dropped: tuple[str, ...] = ()  # titles this edit pushed off the bottom of the ranking
    history: str | None = None  # the history file before the edit (None: there was none)
    history_saved: bool = False  # whether the edit changed the history, so Undo must too
    warning: str = ""  # set when the ranking was saved but the history was not


def _read_document() -> tuple[str | None, dict[str, Any]]:
    path = _editable_favorites_path()
    name = path.name
    try:
        with path.open(encoding="utf-8", newline="") as source:
            text = source.read()
    except FileNotFoundError:
        return None, {"favorites": []}
    except (OSError, UnicodeDecodeError) as error:
        raise FavoritesEditError(f"Could not read {name}: {error}") from error
    try:
        document = json.loads(text)
    except json.JSONDecodeError as error:
        raise FavoritesEditError(
            f"{name} is not valid JSON ({error}), so it was left alone.") from error
    if not isinstance(document, dict) or not isinstance(document.get("favorites", []), list):
        raise FavoritesEditError(
            f"{name} does not look like a favorites file, so it was left alone.")
    document.setdefault("favorites", [])
    return text, document


def _write_text(text: str, path: Path | None = None) -> None:
    # Resolve first so a symlinked file is updated in place instead of being replaced.
    real = (path or _user_favorites_path()).resolve()
    real.parent.mkdir(parents=True, exist_ok=True)
    temporary = real.with_name(real.name + ".tmp")
    try:
        with temporary.open("w", encoding="utf-8") as target:
            target.write(text)
            target.flush()
            os.fsync(target.fileno())
        if real.exists():
            try:
                shutil.copymode(real, temporary)
            except OSError:
                pass
        os.replace(temporary, real)
    except OSError as error:
        try:
            temporary.unlink(missing_ok=True)
        except OSError:
            pass
        raise FavoritesEditError(f"Could not save {real.name}: {error}") from error
    favorites.cache_clear()


def _backup() -> None:
    real = _user_favorites_path().resolve()
    if real.exists():
        try:
            shutil.copy2(real, real.with_name(real.name + ".bak"))
        except OSError:
            pass  # a failed backup should not block the edit; the Undo snapshot still exists


def _split(document: dict[str, Any]) -> tuple[list[dict[str, Any]], list[Any]]:
    entries = document["favorites"]
    ranked = sorted((entry for entry in entries if _is_entry(entry)),
                    key=lambda entry: int(entry["rank"]))
    return ranked, [entry for entry in entries if not _is_entry(entry)]


def _commit(before: str | None, order: list[str], document: dict[str, Any],
            ranked: list[dict[str, Any]], stray: list[Any],
            dropped: list[tuple[int, dict[str, Any]]] | None = None,
            removed: list[tuple[int, dict[str, Any]]] | None = None) -> Snapshot:
    """Save the new ranking, then log it. `order` is the titles as they were before."""
    dropped = dropped or []
    # `document` and its entries may already have been edited in place. Reconstruct the
    # old full entries from the original text so history keeps aliases and unknown keys.
    old_document = json.loads(before) if before is not None else {"favorites": []}
    before_entries, _old_stray = _split(old_document)
    if removed:
        # A removed entry's only recoverable copy will be in history. Refuse to remove it
        # when that history cannot be read, and roll the ranking back if saving it fails.
        try:
            _read_history()
        except (OSError, ValueError) as error:
            raise FavoritesEditError(f"Could not preserve the removed title in history: {error}") from error
    for position, entry in enumerate(ranked, start=1):
        entry["rank"] = position
    document["favorites"] = [*ranked, *stray]
    _backup()
    _write_text(json.dumps(document, indent=2, ensure_ascii=False) + "\n")
    snapshot = Snapshot(before, tuple(str(entry["title"]) for _rank, entry in dropped))
    try:
        history = _record(order, before_entries, ranked, dropped, removed)
    except (OSError, ValueError, FavoritesEditError) as error:
        if removed:
            try:
                _restore_file(_user_favorites_path(), before)
            except FavoritesEditError as rollback_error:
                raise FavoritesEditError(
                    f"Could not save the removed title in history ({error}); "
                    f"ranking rollback also failed: {rollback_error}") from error
            raise FavoritesEditError(
                f"Could not save the removed title in history; the ranking was restored: {error}") from error
        return snapshot._replace(warning=f"History was not saved: {error}")
    return snapshot._replace(history=history, history_saved=True)


def _order(ranked: list[dict[str, Any]]) -> list[str]:
    return [str(entry["title"]) for entry in ranked]


def _index_of(ranked: list[dict[str, Any]], rank: int, title: str) -> int:
    """Where the entry the page drew as `rank` / `title` is now. Refuses if the file moved on."""
    for index, entry in enumerate(ranked):
        if int(entry["rank"]) == rank:
            if _title_key(entry["title"]) == _title_key(title):
                return index
            break
    raise FavoritesEditError("The ranking file changed since this page was drawn.")


def move_favorite(rank: int, title: str, position: int) -> Snapshot | None:
    """Move the entry drawn at `rank` to the 1-based `position` (clamped to the list).

    Returns None when it is already there.
    """
    before, document = _read_document()
    ranked, stray = _split(document)
    order = _order(ranked)
    index = _index_of(ranked, rank, title)
    target = max(1, min(len(ranked), position)) - 1
    if target == index:
        return None
    ranked.insert(target, ranked.pop(index))
    return _commit(before, order, document, ranked, stray)


def remove_favorite(rank: int, title: str) -> Snapshot:
    before, document = _read_document()
    ranked, stray = _split(document)
    order = _order(ranked)
    index = _index_of(ranked, rank, title)
    removed = dict(ranked.pop(index))
    return _commit(before, order, document, ranked, stray, removed=[(index + 1, removed)])


def set_note(rank: int, title: str, note: str, *, expected_note: object = _ANY_NOTE) -> Snapshot | None:
    """Save or clear a short note without altering the ranking's session history."""
    if not isinstance(note, str):
        raise FavoritesEditError("The note must be text.")
    note = note.strip()
    if len(note) > MAX_NOTE_LENGTH:
        raise FavoritesEditError(f"Notes can be at most {MAX_NOTE_LENGTH} characters.")
    before, document = _read_document()
    ranked, stray = _split(document)
    entry = ranked[_index_of(ranked, rank, title)]
    if expected_note is not _ANY_NOTE and entry.get("note", "") != expected_note:
        raise FavoritesEditError("The note changed since this editor was opened. Open it again to edit.")
    if (note and entry.get("note") == note) or (not note and "note" not in entry):
        return None
    if note:
        entry["note"] = note
    else:
        entry.pop("note", None)
    document["favorites"] = [*ranked, *stray]
    _backup()
    _write_text(json.dumps(document, indent=2, ensure_ascii=False) + "\n")
    return Snapshot(before)


def add_favorite(title: str, position: int | None = None) -> Snapshot:
    """Insert a title at the 1-based `position`, keeping at most MAX_RANKED entries.

    Titles from that position down move one place, and any that end up past MAX_RANKED drop
    off (named in the returned snapshot). With no position the title goes at the end, or takes
    the last place when the ranking is full. The file is created if it does not exist.
    """
    title = str(title).strip()
    if not title:
        raise FavoritesEditError("There is no title to add.")
    before, document = _read_document()
    ranked, stray = _split(document)
    key = _title_key(title)
    # A title that dropped off earlier comes back with its aliases and any other saved keys.
    matches = [item["entry"] for item in _history_or_empty()["dropped"]
               if key in _names(item["entry"])]
    exact = [entry for entry in matches if _title_key(entry["title"]) == key]
    candidates = exact or matches
    unique: list[dict[str, Any]] = []
    for candidate in candidates:
        if not any(_same_saved_entry(candidate, entry) for entry in unique):
            unique.append(candidate)
    if len(unique) > 1:
        raise FavoritesEditError(f"More than one saved entry matches {title}; its details are ambiguous.")
    saved = unique[0] if unique else {"title": title}
    for entry in ranked:
        if _names(saved) & _names(entry) or title.casefold() == str(entry["title"]).casefold():
            raise FavoritesEditError(f"{title} is already ranked at #{entry['rank']}.")
    order = _order(ranked)
    end = len(ranked) + 1
    target = max(1, min(end if position is None else position, end, MAX_RANKED))
    ranked.insert(target - 1, {"rank": target, **{k: v for k, v in saved.items() if k != "rank"}})
    # Their old ranks, read before _commit renumbers anything.
    dropped = [(order.index(str(entry["title"])) + 1, dict(entry))
               for entry in ranked[MAX_RANKED:]]
    del ranked[MAX_RANKED:]
    return _commit(before, order, document, ranked, stray, dropped)


def restore_favorites(snapshot: Snapshot) -> None:
    """Undo a global ranking edit while preserving newer per-library list changes."""
    # The independent library lists may have been edited since this global
    # ranking snapshot. Undoing the global list must never erase those edits.
    _current_text, current = _read_document()
    previous = json.loads(snapshot.text) if snapshot.text is not None else {"favorites": []}
    marker = object()
    current_lists = current.get("library_lists", marker)
    previous_lists = previous.get("library_lists", marker)
    if current_lists != previous_lists:
        if current_lists is marker:
            previous.pop("library_lists", None)
        else:
            previous["library_lists"] = current_lists
        text = json.dumps(previous, indent=2, ensure_ascii=False) + "\n"
    else:
        text = snapshot.text
    _restore_file(_editable_favorites_path(), text)
    if snapshot.history_saved:
        _restore_file(_history_path(), snapshot.history)


def _restore_file(path: Path, text: str | None) -> None:
    if text is not None:
        _write_text(text, path)
        return
    try:
        path.resolve().unlink(missing_ok=True)
    except OSError as error:
        raise FavoritesEditError(f"Could not undo: {error}") from error
    favorites.cache_clear()

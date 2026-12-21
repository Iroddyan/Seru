"""Reviewed, whole-title migration into the unified Cartoons library."""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
import json
import os
from pathlib import Path
import stat
import uuid

from ..config.settings import Settings
from ..database.repository import LibraryRepository, unwatched_location_id
from .organizer import (JournalError, _append, _identity, _mkdir_durable, _move_no_replace,
                        _read_manifest, _within, undo_manifest)
from .scanner import LibraryScanner


@dataclass(frozen=True)
class MigrationFile:
    source_root: Path
    destination_root: Path
    source: Path
    destination: Path
    source_location: str
    destination_location: str
    identity: tuple[int, int, int, int] | None


@dataclass
class MigrationCandidate:
    candidate_id: str
    library_type: str
    title_key: str
    title: str
    kind: str
    genres: tuple[str, ...]
    files: list[MigrationFile] = field(default_factory=list)
    proof: dict | None = None
    eligible: bool = False
    reason: str = ""

    @property
    def destination_identity(self) -> tuple[str, str]:
        return "cartoons", self.title_key


@dataclass
class CartoonMigrationPlan:
    candidates: list[MigrationCandidate]
    unclassified: list[tuple[str, str]]
    watched_root: Path | None
    unwatched_root: Path | None

    @property
    def eligible(self) -> list[MigrationCandidate]:
        return [candidate for candidate in self.candidates if candidate.eligible]


@dataclass
class MarkWatchedPlan:
    identity: tuple[str, str]
    title: str
    files: list[MigrationFile]
    proof: dict | None
    eligible: bool
    reason: str = ""


def _safe_segment(value: str) -> str:
    return value.replace("/", "-").replace("\\", "-").strip().strip(".") or "Unknown"


def _genre_data(repository: LibraryRepository, identity: tuple[str, str]) -> tuple[tuple[str, ...], bool]:
    source = repository.metadata_override(*identity) or repository.metadata_match(*identity)
    if source is None:
        return (), False
    cached = repository.cached_metadata(str(source["provider"]), str(source["provider_id"]))
    if cached is None or not cached["payload_json"]:
        return (), False
    try:
        payload = json.loads(cached["payload_json"])
    except (TypeError, ValueError):
        return (), False
    if not isinstance(payload, dict) or not isinstance(payload.get("genres"), list):
        return (), False
    values = []
    for item in payload["genres"]:
        name = item.get("name") if isinstance(item, dict) else item
        if isinstance(name, str) and name.strip():
            values.append(name.strip())
    unique = tuple(dict.fromkeys(values))
    return unique, bool(unique)


def _fallback_title_relative(relative_path: str, title: str, kind: str) -> Path:
    """Build a readable offline preview when the source root is disconnected."""
    parts = list(Path(relative_path).parts)
    if not parts:
        return Path()
    title_key = " ".join(title.casefold().split())
    first = " ".join(parts[0].casefold().split())
    containers = {"series", "movies", "tv", "tv shows", "library", "complete", "completed",
                  "watching", "collection", "downloads", "animated movies"}
    if first in containers and len(parts) > 1:
        parts = parts[1:]
    if parts and " ".join(parts[0].casefold().split()) == title_key:
        parts = parts[1:]
    if not parts:
        return Path(Path(relative_path).name)
    return Path(*parts)


def _source_roots(settings: Settings, kind: str) -> set[Path]:
    return {path.resolve(strict=False) for path in
            [*settings.library_paths(kind), *settings.unwatched_paths(kind)]}


def _destination_location(root: Path, watched_root: Path | None, unwatched_root: Path | None) -> str:
    if unwatched_root is not None and root.resolve(strict=False) == unwatched_root.resolve(strict=False):
        return unwatched_location_id("cartoons", root.name)
    if watched_root is not None and root.resolve(strict=False) == watched_root.resolve(strict=False):
        return "cartoons"
    raise ValueError("The destination is not a configured Cartoons root.")


def _association_conflict(repository: LibraryRepository, identity: tuple[str, str]) -> str | None:
    connection = repository.user_connection
    for table in ("favorites", "playback_positions", "metadata_overrides", "year_corrections",
                  "episode_coverage_policies", "metadata_matches",
                  "metadata_pending", "metadata_backdrops", "launch_history"):
        if connection.execute(f"SELECT 1 FROM {table} WHERE library_type=? AND title_key=? LIMIT 1",
                              identity).fetchone():
            return f"Cartoons already has saved {table.replace('_', ' ')} for this title."
    for table, key in (("watching_aliases", "watching_id"), ("title_progress_aliases", "progress_id")):
        if connection.execute(f"SELECT 1 FROM {table} WHERE library_type=? AND title_key=? LIMIT 1",
                              identity).fetchone():
            return f"Cartoons already has separate {key.replace('_', ' ')} data for this title."
    return None


def build_cartoon_migration_plan(repository: LibraryRepository, settings: Settings) -> CartoonMigrationPlan:
    """Inventory cached Animation titles and preview exact paths without writing."""
    watched = settings.library_paths("cartoons")
    unwatched = settings.unwatched_paths("cartoons")
    watched_root = watched[0].expanduser() if watched else None
    unwatched_root = unwatched[0].expanduser() if unwatched else None
    roots = {kind: _source_roots(settings, kind) for kind in ("tv", "movies")}
    candidates: list[MigrationCandidate] = []
    unclassified: list[tuple[str, str]] = []

    titles = repository.connection.execute(
        "SELECT library_type,title_key,title,kind,needs_review FROM titles "
        "WHERE library_type IN ('tv','movies') ORDER BY library_type,title COLLATE NOCASE"
    ).fetchall()
    for row in titles:
        identity = (str(row["library_type"]), str(row["title_key"]))
        genres, classified = _genre_data(repository, identity)
        if not classified:
            unclassified.append((identity[0], str(row["title"])))
            continue
        if not any(genre.casefold() == "animation" for genre in genres):
            continue

        candidate = MigrationCandidate(
            candidate_id=f"{identity[0]}:{identity[1]}", library_type=identity[0],
            title_key=identity[1], title=str(row["title"]), kind=str(row["kind"]),
            genres=genres,
        )
        problems: list[str] = []
        if bool(row["needs_review"]):
            problems.append("The title is already marked for review in Seru.")
        if not watched_root or not unwatched_root:
            problems.append("Configure both Cartoons folders before migration.")
        if repository.connection.execute(
                "SELECT 1 FROM titles WHERE library_type='cartoons' AND title_key=?", (identity[1],)
        ).fetchone():
            problems.append("A title with this name already exists in Cartoons.")
        conflict = _association_conflict(repository, candidate.destination_identity)
        if conflict:
            problems.append(conflict)

        indexed_files = repository._progress_index_files(identity)
        if not indexed_files:
            problems.append("There are no indexed media files for this title.")

        seen_destinations: set[Path] = set()
        for file in indexed_files:
            source_root = Path(file["root_path"]).expanduser()
            source = source_root / str(file["relative_path"])
            is_unwatched = str(file["location_id"]).startswith("unwatched:")
            destination_root = unwatched_root if is_unwatched else watched_root
            destination = None
            destination_location = ""
            token = None
            if destination_root is None:
                problems.append("A Watched or Unwatched Cartoons destination is not configured.")
                continue
            try:
                source_resolved = source_root.resolve(strict=True)
                if source_resolved not in roots[identity[0]]:
                    raise ValueError("The indexed source is outside the currently configured library roots.")
                if not source_resolved.is_dir():
                    raise ValueError("The source folder is unavailable.")
                info = source.lstat()
                if not stat.S_ISREG(info.st_mode) or source.is_symlink() or info.st_nlink != 1:
                    raise ValueError("The source is not a uniquely identifiable regular file.")
                token = _identity(source)
                indexed_token = tuple(file[name] for name in ("device_id", "inode", "file_size", "modified_ns"))
                if token != indexed_token:
                    raise ValueError("The source file changed since it was indexed.")
                if not destination_root.is_dir():
                    raise ValueError("The Cartoons destination folder is unavailable.")
                destination_resolved = destination_root.resolve(strict=True)
                if info.st_dev != destination_resolved.stat().st_dev:
                    raise ValueError("Source and destination are on different drives; safe copy transfer is not available.")
                scanner = LibraryScanner(repository, source_resolved, str(file["location_id"]), identity[0],
                                         probe_metadata=False)
                source_title_dir = scanner._title_directory(source)
                if not source_title_dir.is_dir() or not source.is_relative_to(source_title_dir):
                    raise ValueError("Could not resolve the indexed title folder safely.")
                relative = source.relative_to(source_title_dir)
            except (OSError, ValueError) as error:
                problems.append(str(error))
                relative = _fallback_title_relative(str(file["relative_path"]), str(row["title"]), identity[0])
            target_title = destination_root / _safe_segment(str(row["title"]))
            destination = target_title / relative
            try:
                destination_location = _destination_location(destination_root, watched_root, unwatched_root)
            except ValueError as error:
                problems.append(str(error))
            if destination in seen_destinations:
                problems.append("Two source files resolve to the same Cartoons destination path.")
            seen_destinations.add(destination)
            if os.path.lexists(target_title) and not any(
                    str(path.destination_root.resolve(strict=False)) == str(destination_root.resolve(strict=False))
                    and path.destination.parent == target_title for path in candidate.files):
                problems.append("A Cartoons destination folder with this title already exists.")
            if os.path.lexists(destination):
                problems.append("A destination file already exists: " + str(destination))
            candidate.files.append(MigrationFile(
                source_root=source_root, destination_root=destination_root,
                source=source, destination=destination,
                source_location=str(file["location_id"]), destination_location=destination_location,
                identity=token,
            ))

        if not any(reason in problems for reason in (
                "The source folder is unavailable.", "The Cartoons destination folder is unavailable.")):
            try:
                candidate.proof = repository.capture_title_transfer(identity)
            except (OSError, ValueError) as error:
                problems.append(str(error))
        candidate.eligible = not problems and bool(candidate.files) and candidate.proof is not None
        candidate.reason = "; ".join(dict.fromkeys(problems))
        candidates.append(candidate)

    return CartoonMigrationPlan(candidates, unclassified, watched_root, unwatched_root)


def _same_preview(before: dict, current: dict) -> bool:
    def canonical(proof: dict) -> list[tuple]:
        return sorted((tuple(file["token"]), file["location_id"], file["relative_path"],
                       file.get("discovered_at")) for file in proof["files"])
    return (before.get("source") == current.get("source") and
            canonical(before) == canonical(current))


def apply_cartoon_migration_plan(plan: CartoonMigrationPlan, selected_ids: set[str],
                                  database_path: Path) -> tuple[Path, list[str]]:
    """Move explicitly selected complete titles, then rescan and transfer associations."""
    selected = [candidate for candidate in plan.candidates if candidate.candidate_id in selected_ids]
    if not selected or len(selected) != len(selected_ids):
        raise ValueError("Select one or more titles from the current review.")
    if any(not candidate.eligible for candidate in selected):
        raise ValueError("One or more selected titles are not safe to move. Review the updated plan.")

    base = Path(database_path).parent / "operations"
    _mkdir_durable(base)
    manifest = base / f"migration-{datetime.now():%Y%m%d-%H%M%S}-{uuid.uuid4().hex[:8]}.jsonl"
    errors: list[str] = []
    repository = LibraryRepository(database_path)
    try:
        # Re-read every proof and collision immediately before the first move.
        for candidate in selected:
            identity = (candidate.library_type, candidate.title_key)
            if repository.connection.execute(
                    "SELECT 1 FROM titles WHERE library_type='cartoons' AND title_key=?",
                    (candidate.title_key,),
            ).fetchone():
                raise ValueError(f"{candidate.title}: a matching Cartoons title appeared after review.")
            conflict = _association_conflict(repository, candidate.destination_identity)
            if conflict:
                raise ValueError(f"{candidate.title}: {conflict}")
            current = repository.capture_title_transfer(identity)
            if candidate.proof is None or not _same_preview(candidate.proof, current):
                raise ValueError(f"{candidate.title}: its files or added dates changed after review.")
            if len(current["files"]) != len(candidate.files):
                raise ValueError(f"{candidate.title}: its indexed file list changed after review.")
            if any(os.path.lexists(action.destination_root / _safe_segment(candidate.title))
                   for action in candidate.files):
                raise ValueError(f"{candidate.title}: its destination folder appeared after review.")
        with manifest.open("x", encoding="utf-8") as journal:
            _append(journal, {"type": "cartoon_migration", "version": 1,
                              "created_at": datetime.now().isoformat(timespec="seconds")})
            for candidate in selected:
                _append(journal, {"record_type": "title", "candidate_id": candidate.candidate_id,
                                  "source_identity": [candidate.library_type, candidate.title_key],
                                  "destination_identity": list(candidate.destination_identity),
                                  "proof": candidate.proof, "status": "selected"})
                for action in candidate.files:
                    _append(journal, {
                        "record_type": "file", "candidate_id": candidate.candidate_id,
                        "old_path": str(action.source), "new_path": str(action.destination),
                        "source_root": str(action.source_root),
                        "destination_root": str(action.destination_root),
                        "source_location": action.source_location,
                        "destination_location": action.destination_location,
                        "status": "planned",
                    })
            _sync_directory(base)
            stop = False
            for candidate in selected:
                title_failed = False
                for action in candidate.files:
                    row = {"record_type": "file", "candidate_id": candidate.candidate_id,
                           "old_path": str(action.source), "new_path": str(action.destination),
                           "source_root": str(action.source_root),
                           "destination_root": str(action.destination_root),
                           "source_location": action.source_location,
                           "destination_location": action.destination_location}
                    try:
                        source_root = action.source_root.resolve(strict=True)
                        destination_root = action.destination_root.resolve(strict=True)
                        _within(source_root, action.source)
                        _within(destination_root, action.destination)
                        identity = _identity(action.source)
                        if action.identity is None or identity != action.identity:
                            raise ValueError("Source changed after review; no move was made for this file.")
                        if action.source.stat().st_nlink != 1 or action.source.stat().st_dev != destination_root.stat().st_dev:
                            raise ValueError("File identity or drive changed after review.")
                        _mkdir_durable(action.destination.parent)
                        _within(destination_root, action.destination)
                        _append(journal, {**row, **dict(zip(("device", "inode", "size", "mtime_ns"), identity)),
                                          "status": "in_progress"})
                        if _identity(action.source) != identity:
                            raise OSError("Source changed after confirmation")
                        _move_no_replace(action.source, action.destination)
                        _append(journal, {**row, **dict(zip(("device", "inode", "size", "mtime_ns"), identity)),
                                          "status": "complete"})
                    except JournalError:
                        errors.append(f"{action.source}: operation journal could not be saved; stop and review recovery.")
                        title_failed = stop = True
                        break
                    except (OSError, ValueError) as error:
                        errors.append(f"{action.source}: {error}")
                        try:
                            _append(journal, {**row, "status": "failed", "error": str(error)})
                        except OSError as journal_error:
                            errors.append(f"Could not save failure status: {journal_error}")
                        title_failed = True
                        break
                if title_failed:
                    _append(journal, {"record_type": "title_status", "candidate_id": candidate.candidate_id,
                                      "status": "partial", "error": errors[-1] if errors else "File move failed"})
                    if stop:
                        break
                    continue
                _append(journal, {"record_type": "title_status", "candidate_id": candidate.candidate_id,
                                  "status": "moves_complete"})
                try:
                    _refresh_candidate(repository, candidate)
                    repository.preserve_title_added_dates(candidate.proof, candidate.destination_identity)
                    repository.transfer_title_associations(candidate.proof, candidate.destination_identity)
                    for source_file in candidate.proof["files"]:
                        repository.remove_path(source_file["location_id"], source_file["relative_path"])
                    # The destination rescan commits its index rows, but removing
                    # the now-missing source paths happens afterwards. Persist
                    # those removals before reporting the title complete.
                    repository.commit()
                    _append(journal, {"record_type": "title_status", "candidate_id": candidate.candidate_id,
                                      "status": "associations_complete"})
                except Exception as error:
                    errors.append(f"{candidate.title}: files moved, but associated data needs recovery: {error}")
                    _append(journal, {"record_type": "title_status", "candidate_id": candidate.candidate_id,
                                      "status": "associations_pending", "error": str(error)})
        return manifest, errors
    finally:
        repository.close()


def build_mark_watched_plan(repository: LibraryRepository, settings: Settings,
                            identity: tuple[str, str]) -> MarkWatchedPlan:
    """Preview only Unwatched files for one title, retaining its library identity."""
    if not isinstance(identity, (tuple, list)) or len(identity) != 2:
        raise ValueError("A library and title key are required.")
    identity = (str(identity[0]), str(identity[1]))
    title_row = repository.connection.execute(
        "SELECT title FROM titles WHERE library_type=? AND title_key=?", identity
    ).fetchone()
    if title_row is None:
        raise ValueError("This title is no longer in the library index.")
    title = str(title_row["title"])
    files: list[MigrationFile] = []
    problems: list[str] = []
    watched_roots = settings.library_paths(identity[0])
    unwatched_roots = {root.resolve(strict=False) for root in settings.unwatched_paths(identity[0])}
    if not watched_roots:
        problems.append("Choose a watched folder for this library first.")
        watched_root = None
    else:
        watched_root = watched_roots[0].expanduser()
    indexed = repository._progress_index_files(identity)
    unwatched_files = [file for file in indexed if str(file["location_id"]).startswith("unwatched:")]
    if not unwatched_files:
        problems.append("This title has no files in Unwatched.")
    if not indexed:
        problems.append("This title has no indexed files.")
    proof = None
    try:
        proof = repository.capture_title_transfer(identity)
    except (OSError, ValueError) as error:
        problems.append(str(error))
    if watched_root is not None and not watched_root.is_dir():
        problems.append("The watched destination folder is unavailable.")

    destinations: set[Path] = set()
    for file in unwatched_files:
        source_root = Path(file["root_path"]).expanduser()
        source = source_root / str(file["relative_path"])
        destination = watched_root / _safe_segment(title) / Path(str(file["relative_path"]))
        location = "default" if identity[0] == "anime" else identity[0]
        token = None
        try:
            source_resolved = source_root.resolve(strict=True)
            if source_resolved not in unwatched_roots:
                raise ValueError("The indexed source is outside this library's configured Unwatched roots.")
            info = source.lstat()
            if not stat.S_ISREG(info.st_mode) or source.is_symlink() or info.st_nlink != 1:
                raise ValueError("The source is not a uniquely identifiable regular file.")
            token = _identity(source)
            if token != tuple(file[name] for name in ("device_id", "inode", "file_size", "modified_ns")):
                raise ValueError("The source file changed since it was indexed.")
            if watched_root is None or not watched_root.is_dir():
                raise ValueError("The watched destination folder is unavailable.")
            destination_real = watched_root.resolve(strict=True)
            if info.st_dev != destination_real.stat().st_dev:
                raise ValueError("Source and destination are on different drives; safe copy transfer is not available.")
            scanner = LibraryScanner(repository, source_resolved, str(file["location_id"]), identity[0],
                                     probe_metadata=False)
            title_dir = scanner._title_directory(source)
            if not title_dir.is_dir() or not source.is_relative_to(title_dir):
                raise ValueError("Could not resolve the indexed title folder safely.")
            destination = watched_root / _safe_segment(title) / source.relative_to(title_dir)
        except (OSError, ValueError) as error:
            problems.append(str(error))
        if destination in destinations:
            problems.append("Two files resolve to the same watched destination path.")
        destinations.add(destination)
        if os.path.lexists(destination):
            problems.append("A file already exists at the watched destination: " + str(destination))
        files.append(MigrationFile(
            source_root=source_root, destination_root=watched_root or Path("/"),
            source=source, destination=destination, source_location=str(file["location_id"]),
            destination_location=location, identity=token,
        ))
    return MarkWatchedPlan(identity, title, files, proof, not problems and bool(files),
                           "; ".join(dict.fromkeys(problems)))


def apply_mark_watched_plan(plan: MarkWatchedPlan, database_path: Path) -> tuple[Path, list[str]]:
    """Move reviewed Unwatched files to Watched and reconcile paths transactionally."""
    if not plan.eligible or plan.proof is None or not plan.files:
        raise ValueError(plan.reason or "This title has no safe files to move to Watched.")
    base = Path(database_path).parent / "operations"
    _mkdir_durable(base)
    manifest = base / f"mark-watched-{datetime.now():%Y%m%d-%H%M%S}-{uuid.uuid4().hex[:8]}.jsonl"
    errors: list[str] = []
    repository = LibraryRepository(database_path)
    try:
        current = repository.capture_title_transfer(plan.identity)
        if not _same_preview(plan.proof, current):
            raise ValueError(f"{plan.title}: its files or added dates changed after review.")
        for action in plan.files:
            if os.path.lexists(action.destination):
                raise ValueError(f"{plan.title}: a destination file appeared after review: {action.destination}")
        with manifest.open("x", encoding="utf-8") as journal:
            candidate_id = f"{plan.identity[0]}:{plan.identity[1]}"
            _append(journal, {"type": "mark_watched", "version": 1,
                              "created_at": datetime.now().isoformat(timespec="seconds")})
            _append(journal, {"record_type": "title", "candidate_id": candidate_id,
                              "source_identity": list(plan.identity),
                              "destination_identity": list(plan.identity),
                              "proof": plan.proof, "status": "selected"})
            for action in plan.files:
                _append(journal, {"record_type": "file", "candidate_id": candidate_id,
                                  "old_path": str(action.source), "new_path": str(action.destination),
                                  "source_root": str(action.source_root),
                                  "destination_root": str(action.destination_root),
                                  "source_location": action.source_location,
                                  "destination_location": action.destination_location,
                                  "status": "planned"})
            _sync_directory(base)
            for action in plan.files:
                row = {"record_type": "file", "candidate_id": candidate_id,
                       "old_path": str(action.source), "new_path": str(action.destination),
                       "source_root": str(action.source_root),
                       "destination_root": str(action.destination_root),
                       "source_location": action.source_location,
                       "destination_location": action.destination_location}
                try:
                    source_root = action.source_root.resolve(strict=True)
                    destination_root = action.destination_root.resolve(strict=True)
                    _within(source_root, action.source)
                    _within(destination_root, action.destination)
                    identity = _identity(action.source)
                    if action.identity is None or identity != action.identity or action.source.stat().st_nlink != 1:
                        raise ValueError("The source changed after review; no move was made for this file.")
                    if action.source.stat().st_dev != destination_root.stat().st_dev:
                        raise ValueError("The source and destination drives changed after review.")
                    _mkdir_durable(action.destination.parent)
                    _within(destination_root, action.destination)
                    _append(journal, {**row, **dict(zip(("device", "inode", "size", "mtime_ns"), identity)),
                                      "status": "in_progress"})
                    if _identity(action.source) != identity:
                        raise OSError("Source changed after confirmation")
                    _move_no_replace(action.source, action.destination)
                    _append(journal, {**row, **dict(zip(("device", "inode", "size", "mtime_ns"), identity)),
                                      "status": "complete"})
                except Exception as error:
                    errors.append(f"{action.source}: {error}")
                    _append(journal, {**row, "status": "failed", "error": str(error)})
                    break
            if errors:
                _append(journal, {"record_type": "title_status", "candidate_id": candidate_id,
                                  "status": "partial", "error": errors[-1]})
            else:
                grouped: dict[tuple[Path, str], set[Path]] = {}
                for action in plan.files:
                    grouped.setdefault((action.destination_root, action.destination_location), set()).add(
                        action.destination)
                try:
                    for (root, location), paths in grouped.items():
                        result = LibraryScanner(repository, root, location, plan.identity[0],
                                                probe_metadata=False).refresh_paths(paths)
                        if result.errors:
                            raise ValueError(f"Could not index every moved file in {root}.")
                    # Drop only the now-moved old rows; Watched files already in
                    # the title remain indexed and preserve the complete identity.
                    for action in plan.files:
                        repository.remove_path(action.source_location,
                                               action.source.relative_to(action.source_root).as_posix())
                    repository.commit()
                    current_rows = repository._progress_index_files(plan.identity)
                    expected = {tuple(file["token"]) for file in plan.proof["files"]}
                    actual = {tuple(row[name] for name in ("device_id", "inode", "file_size", "modified_ns"))
                              for row in current_rows}
                    if actual != expected:
                        raise ValueError("The indexed title does not match the reviewed files.")
                    repository.preserve_title_added_dates(plan.proof, plan.identity)
                    repository.reconcile_title_file_paths(plan.proof, plan.identity)
                    _append(journal, {"record_type": "title_status", "candidate_id": candidate_id,
                                      "status": "paths_complete"})
                except Exception as error:
                    errors.append(f"{plan.title}: files moved, but library history needs recovery: {error}")
                    _append(journal, {"record_type": "title_status", "candidate_id": candidate_id,
                                      "status": "paths_pending", "error": str(error)})
        return manifest, errors
    finally:
        repository.close()


def _sync_directory(path: Path) -> None:
    from .organizer import _sync_directory as sync_directory
    sync_directory(path)


def _refresh_candidate(repository: LibraryRepository, candidate: MigrationCandidate) -> None:
    grouped: dict[tuple[Path, str], set[Path]] = {}
    for action in candidate.files:
        key = (action.destination_root, action.destination_location)
        grouped.setdefault(key, set()).add(action.destination)
    for (root, location), paths in grouped.items():
        if not root.is_dir():
            raise ValueError(f"Cartoons destination is unavailable after the move: {root}")
        result = LibraryScanner(repository, root, location, "cartoons", probe_metadata=False).refresh_paths(paths)
        if result.errors:
            raise ValueError(f"Could not index every moved file in {root}; use Operation History to recover.")
    rows = repository._progress_index_files(candidate.destination_identity)
    tokens = {tuple(row[name] for name in ("device_id", "inode", "file_size", "modified_ns")) for row in rows}
    expected = {tuple(file["token"]) for file in (candidate.proof or {}).get("files", [])}
    if tokens != expected:
        raise ValueError("The Cartoons index does not match the complete moved title; review recovery.")


def _has_user_associations(repository: LibraryRepository, identity: tuple[str, str], proof: dict) -> bool:
    connection = repository.user_connection
    for table in ("favorites", "playback_positions", "metadata_overrides", "year_corrections",
                  "episode_coverage_policies", "metadata_matches",
                  "metadata_pending", "metadata_backdrops", "launch_history",
                  "watching_aliases", "title_progress_aliases"):
        if connection.execute(f"SELECT 1 FROM {table} WHERE library_type=? AND title_key=? LIMIT 1",
                              identity).fetchone():
            return True
    tokens = [tuple(file.get("token", ())) for file in proof.get("files", [])]
    for token in tokens:
        if len(token) == 4 and connection.execute(
                "SELECT 1 FROM file_corrections WHERE device_id=? AND inode=? AND file_size=? AND modified_ns=? LIMIT 1",
                token,
        ).fetchone():
            return True
    return False


def undo_cartoon_migration(manifest: Path, database_path: Path) -> list[str]:
    """Undo M6 file moves and reconcile associated data after full restoration."""
    header, rows = _read_manifest(manifest)
    operation_type = header.get("type")
    if operation_type not in {"cartoon_migration", "mark_watched"}:
        return undo_manifest(manifest)
    titles = {row["candidate_id"]: row for row in rows
              if isinstance(row, dict) and row.get("record_type") == "title"}
    statuses = {}
    for row in rows:
        if isinstance(row, dict) and row.get("record_type") == "title_status":
            statuses[row.get("candidate_id")] = row.get("status")
    repository = LibraryRepository(database_path)
    try:
        reverse_proofs = {}
        for candidate_id, record in titles.items():
            expected_status = "paths_complete" if operation_type == "mark_watched" else "associations_complete"
            if statuses.get(candidate_id) != expected_status:
                continue
            destination_identity = tuple(record["destination_identity"])
            try:
                reverse_proofs[candidate_id] = repository.capture_title_transfer(destination_identity)
            except (OSError, ValueError):
                # Partial/unavailable titles stay untouched; the file journal
                # will still reconcile any individual moves that can be undone.
                continue

        errors = undo_manifest(manifest)
        latest_files = {}
        for row in rows:
            if isinstance(row, dict) and row.get("record_type") == "file":
                latest_files[(row.get("candidate_id"), row.get("old_path"), row.get("new_path"))] = row
        # Include the latest file outcomes appended by undo_manifest.
        _, updated_rows = _read_manifest(manifest)
        for row in updated_rows:
            if isinstance(row, dict) and row.get("record_type") == "file":
                latest_files[(row.get("candidate_id"), row.get("old_path"), row.get("new_path"))] = row

        for candidate_id, record in titles.items():
            candidate_files = [row for row in latest_files.values() if row.get("candidate_id") == candidate_id]
            if not candidate_files or any(row.get("status") != "undone" for row in candidate_files):
                continue
            source_identity = tuple(record["source_identity"])
            proof = record.get("proof") or {}
            source_groups: dict[tuple[Path, str], set[Path]] = {}
            target_groups: dict[tuple[Path, str], set[Path]] = {}
            for row in candidate_files:
                old_path, new_path = Path(row["old_path"]), Path(row["new_path"])
                source_root = Path(row["source_root"])
                destination_root = Path(row["destination_root"])
                if not old_path.is_file() or _identity(old_path) != tuple(
                        row[key] for key in ("device", "inode", "size", "mtime_ns")):
                    break
                source_groups.setdefault((source_root, row["source_location"]), set()).add(old_path)
                target_groups.setdefault((destination_root, row["destination_location"]), set()).add(new_path)
            else:
                if operation_type == "mark_watched":
                    # The source and destination share one title identity. Drop
                    # stale Watched index rows first so the restored Unwatched
                    # files do not appear twice during path reconciliation.
                    for (root, location), paths in target_groups.items():
                        for path in paths:
                            repository.remove_path(location, path.relative_to(root).as_posix())
                for (root, location), paths in source_groups.items():
                    result = LibraryScanner(repository, root, location, source_identity[0],
                                            probe_metadata=False).refresh_paths(paths)
                    if result.errors:
                        errors.append(f"{candidate_id}: original files were restored but could not be re-indexed.")
                reverse = reverse_proofs.get(candidate_id)
                if operation_type == "mark_watched" and reverse is not None:
                    try:
                        repository.preserve_title_added_dates(reverse, source_identity)
                        repository.reconcile_title_file_paths(reverse, source_identity)
                    except Exception as error:
                        errors.append(f"{candidate_id}: restored files, but associations need recovery: {error}")
                        continue
                elif reverse is not None and _has_user_associations(
                        repository, tuple(record["destination_identity"]), proof):
                    try:
                        repository.preserve_title_added_dates(reverse, source_identity)
                        repository.transfer_title_associations(reverse, source_identity)
                    except Exception as error:
                        errors.append(f"{candidate_id}: restored files, but associations need recovery: {error}")
                        continue
                if operation_type != "mark_watched":
                    for (root, location), paths in target_groups.items():
                        for path in paths:
                            repository.remove_path(location, path.relative_to(root).as_posix())
                with manifest.open("a", encoding="utf-8") as journal:
                    _append(journal, {"record_type": "title_status", "candidate_id": candidate_id,
                                      "status": "undone"})
        return errors
    finally:
        repository.close()

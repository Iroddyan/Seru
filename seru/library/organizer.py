"""Reviewable, collision-safe file organization plans."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
import ctypes
import errno
import json
import os
import stat
from pathlib import Path
import uuid

from ..database.corrections import correction_for_file
from ..database.repository import LibraryRepository
from .parser import parse_cartoon_file, parse_media_file, parse_movie_file
from .scanner import LibraryScanner


@dataclass(frozen=True)
class FileAction:
    source: Path
    destination: Path
    # Bound during preview so replacing or modifying a source before Apply is
    # not treated as approval to move the newly arrived file.
    identity: tuple[int, int, int, int] | None = None


@dataclass
class OrganizationPlan:
    actions: list[FileAction]
    skipped: list[str]


def _safe_segment(value: str) -> str:
    return value.replace("/", "-").replace("\\", "-").strip().strip(".") or "Unknown"


def build_plan(repository: LibraryRepository, root: Path, library_type: str, location_id: str) -> OrganizationPlan:
    root = root.resolve()
    scanner = LibraryScanner(repository, root, location_id, library_type)
    actions: list[FileAction] = []
    skipped: list[str] = []
    destinations: set[Path] = set()
    for source in scanner._media_files():
        try:
            title_dir = scanner._title_directory(source)
            relative_path = source.relative_to(root).as_posix()
            corrected = correction_for_file(repository.user_connection, location_id, root,
                                            relative_path, source.stat(), library_type)
            if library_type == "movies":
                parsed = corrected or parse_movie_file(source, root, title_dir)
                if parsed.needs_review:
                    skipped.append(f"{source}: {parsed.review_reason or 'movie title is uncertain'}")
                    continue
                title = _safe_segment(parsed.title)
                movie_root = root / "Movies" if (root / "Movies").is_dir() else root
                destination_dir = movie_root / title
                filename = f"{title}{source.suffix.lower()}"
            else:
                loose = scanner._is_loose_file(source, title_dir)
                if corrected is None and loose and library_type != "cartoons":
                    skipped.append(f"{source}: series title is uncertain")
                    continue
                parsed = corrected or (parse_cartoon_file(source, title_dir, loose=loose)
                                        if library_type == "cartoons" else
                                        parse_media_file(source, title_dir, library_type))
                if parsed.needs_review:
                    skipped.append(f"{source}: {parsed.review_reason or 'needs review'}")
                    continue
                title = _safe_segment(parsed.title)
                series_root = root / "Series" if (root / "Series").is_dir() else root
                destination_dir = series_root / title
                if parsed.is_movie:
                    filename = f"{title}{source.suffix.lower()}"
                else:
                    season = parsed.season_number if parsed.season_number is not None else 1
                    destination_dir /= f"Season {season:02d}"
                    location = repository.existing_file(location_id, relative_path)
                    if location is None or not location["probe_status"] == "ok":
                        skipped.append(f"{source}: technical metadata is unavailable")
                        continue
                    resolution = f"{location['height']}p" if location["height"] else "UNK"
                    video = (location["video_codec"] or "UNK").upper()
                    audio = (location["audio_codec"] or "UNK").upper()
                    number = f"{parsed.episode_number:03d}"
                    if parsed.episode_end_number is not None:
                        number += f"-E{parsed.episode_end_number:03d}"
                    if parsed.absolute_numbering:
                        tag = f"E{number}"
                    else:
                        tag = f"S{season:02d}E{number}"
                    filename = f"{title} - {tag} - [{resolution} {video} {audio}]{source.suffix.lower()}"
            destination = destination_dir / filename
            if destination == source:
                continue
            if destination.exists() or destination in destinations:
                skipped.append(f"{source}: destination already exists: {destination}")
                continue
            destinations.add(destination)
            actions.append(FileAction(source, destination, _identity(source)))
        except (OSError, ValueError, TypeError) as error:
            skipped.append(f"{source}: {error}")
    return OrganizationPlan(actions, skipped)


def _sync_directory(path: Path) -> None:
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


class JournalError(OSError):
    pass


def _append(journal, row: dict) -> None:
    try:
        journal.write(json.dumps(row, ensure_ascii=True) + "\n")
        journal.flush()
        os.fsync(journal.fileno())
    except OSError as error:
        raise JournalError(f"Cannot persist organization journal: {error}") from error


def _identity(path: Path) -> tuple[int, int, int, int]:
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode):
        raise OSError(f"Not a regular file: {path}")
    # Device/inode alone can be reused after deletion. Size and modification
    # time make accidental matches less likely without hashing large videos.
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns


def _within(root: Path, path: Path) -> None:
    # Resolve existing parents as well as the final component: symlinks must not
    # allow a recorded operation to escape its approved library root.
    if not path.is_absolute() or not path.resolve(strict=False).is_relative_to(root):
        raise ValueError(f"Path is outside the approved library: {path}")


def _mkdir_durable(path: Path) -> None:
    missing = []
    cursor = path
    while not cursor.exists():
        missing.append(cursor)
        cursor = cursor.parent
    for directory in reversed(missing):
        try:
            directory.mkdir()
        except FileExistsError:
            if not directory.is_dir():
                raise
        _sync_directory(directory.parent)


def _move_no_replace(source: Path, destination: Path) -> None:
    """Use the kernel's atomic no-replace rename; never silently copy or overwrite."""
    libc = ctypes.CDLL(None, use_errno=True)
    renameat2 = getattr(libc, "renameat2", None)
    if renameat2 is None:
        raise OSError(errno.ENOTSUP, "Atomic no-replace rename is unavailable")
    renameat2.argtypes = (ctypes.c_int, ctypes.c_char_p, ctypes.c_int, ctypes.c_char_p, ctypes.c_uint)
    renameat2.restype = ctypes.c_int
    if renameat2(-100, os.fsencode(source), -100, os.fsencode(destination), 1) != 0:
        code = ctypes.get_errno()
        raise OSError(code, os.strerror(code), str(destination))
    _sync_directory(source.parent)
    if destination.parent != source.parent:
        _sync_directory(destination.parent)


def _read_manifest(manifest: Path) -> tuple[dict, list[dict]]:
    data = manifest.read_bytes()
    lines = data.splitlines(keepends=True)
    rows = []
    for index, line in enumerate(lines):
        try:
            rows.append(json.loads(line))
        except (json.JSONDecodeError, UnicodeDecodeError):
            # A crash can leave only the last append incomplete. Earlier durable
            # intent records still allow the affected move to be reconciled.
            if index == len(lines) - 1 and not line.endswith(b"\n"):
                break
            raise ValueError(f"Corrupt organization manifest: {manifest}")
    if not rows or not isinstance(rows[0], dict):
        raise ValueError(f"Invalid organization manifest: {manifest}")
    header = rows[0]
    if "moves" in header:
        return header, header["moves"]
    return header, rows[1:]


def manifest_outcomes(manifest: Path) -> dict[str, int]:
    """Summarize durable outcomes without changing the filesystem or journal."""
    _header, rows = _read_manifest(manifest)
    latest = {}
    for row in rows:
        if isinstance(row, dict) and row.get("record_type") in {"title", "title_status"}:
            continue
        if not isinstance(row, dict) or "old_path" not in row or "new_path" not in row:
            raise ValueError(f"Invalid organization record in {manifest}")
        latest[(row["old_path"], row["new_path"])] = row
    counts = {"moved": 0, "failed": 0, "pending": 0, "uncertain": 0, "undone": 0}
    for row in latest.values():
        status = row.get("status", "complete")
        key = {"complete": "moved", "failed": "failed", "planned": "pending",
               "undone": "undone"}.get(status, "uncertain")
        counts[key] += 1
    return counts


def _manifest_root(header: dict, row: dict, path: Path, *, destination: bool) -> Path:
    """Resolve the approved root for one side of a single- or multi-root move."""
    key = "destination_root" if destination else "source_root"
    value = row.get(key)
    if value:
        root = Path(value).resolve(strict=True)
    elif header.get("root"):
        root = Path(header["root"]).resolve(strict=True)
    else:
        raise ValueError("Manifest lacks an approved library root.")
    _within(root, path)
    return root


def apply_plan(plan: OrganizationPlan, root: Path) -> tuple[Path, list[str]]:
    """Apply confirmed changes with a durable write-ahead journal.

    Cross-filesystem moves are rejected by renameat2 (EXDEV); they require a
    separately reviewed copy-and-verify workflow, never an implicit fallback.
    """
    root = root.resolve(strict=True)
    base = Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local" / "share")) / "seru" / "operations"
    _mkdir_durable(base)
    manifest = base / f"organization-{datetime.now():%Y%m%d-%H%M%S}-{uuid.uuid4().hex[:8]}.jsonl"
    errors: list[str] = []
    with manifest.open("x", encoding="utf-8") as journal:
        _append(journal, {"root": str(root), "type": "organization", "version": 2})
        _sync_directory(base)
        for action in plan.actions:
            _append(journal, {"old_path": str(action.source), "new_path": str(action.destination), "status": "planned"})
        for action in plan.actions:
            row = {"old_path": str(action.source), "new_path": str(action.destination)}
            intent_written = False
            moved = False
            try:
                _within(root, action.source)
                _within(root, action.destination)
                identity = _identity(action.source)
                if action.identity is None or identity != action.identity:
                    raise ValueError("Source changed or was not identified during preview; review again")
                row.update(dict(zip(("device", "inode", "size", "mtime_ns"), identity)))
                _mkdir_durable(action.destination.parent)
                _within(root, action.destination)
                _append(journal, {**row, "status": "in_progress"})
                intent_written = True
                if _identity(action.source) != identity:
                    raise OSError("Source changed after confirmation")
                _move_no_replace(action.source, action.destination)
                moved = True
                _append(journal, {**row, "status": "complete"})
            except JournalError as error:
                errors.append(f"{action.source}: {error}; operation stopped for recovery.")
                break
            except (OSError, ValueError) as error:
                errors.append(f"{action.source}: {error}")
                # If rename or persistence may have occurred, keep the durable
                # intent as the authority and stop. Recovery checks identities.
                if intent_written and (moved or not action.source.exists()):
                    errors.append("Operation interrupted after a possible move; use Undo to reconcile the manifest.")
                    break
                try:
                    _append(journal, {**row, "status": "failed", "error": str(error)})
                except OSError as journal_error:
                    errors.append(f"Cannot save operation status: {journal_error}")
                    break
    return manifest, errors


def undo_manifest(manifest: Path) -> list[str]:
    """Undo completed moves, with crash recovery and no overwrites.

    An interrupted undo can be retried. Ambiguous files and legacy records that
    lack identity evidence are left alone instead of guessing which file to move.
    """
    header, rows = _read_manifest(manifest)
    if not header.get("root") and not any(isinstance(row, dict) and
                                           row.get("source_root") and row.get("destination_root")
                                           for row in rows):
        return ["Cannot safely undo an older manifest without its library root."]
    latest: dict[tuple[str, str], dict] = {}
    for row in rows:
        if isinstance(row, dict) and row.get("record_type") in {"title", "title_status"}:
            continue
        if not isinstance(row, dict) or "old_path" not in row or "new_path" not in row:
            raise ValueError(f"Invalid organization record in {manifest}")
        latest[(row["old_path"], row["new_path"])] = row
    errors = []
    # Repair a torn trailing append before adding new records.
    raw = manifest.read_bytes()
    if raw and not raw.endswith(b"\n"):
        with manifest.open("r+b") as journal:
            journal.truncate(raw.rfind(b"\n") + 1)
            journal.flush()
            os.fsync(journal.fileno())
    with manifest.open("a", encoding="utf-8") as journal:
        for row in reversed(list(latest.values())):
            status = row.get("status", "complete")
            if status in ("planned", "failed", "undone"):
                continue
            source, destination = Path(row["new_path"]), Path(row["old_path"])
            base_row = {key: row[key] for key in ("record_type", "candidate_id", "old_path", "new_path",
                                                   "source_root", "destination_root", "source_location",
                                                   "destination_location", "device", "inode", "size", "mtime_ns")
                        if key in row}
            try:
                _manifest_root(header, row, source, destination=True)
                _manifest_root(header, row, destination, destination=False)
                if not all(key in row for key in ("device", "inode", "size", "mtime_ns")):
                    raise ValueError("Manifest lacks file identity; manual review is required")
                identity = tuple(row[key] for key in ("device", "inode", "size", "mtime_ns"))
                source_exists = os.path.lexists(source)
                destination_exists = os.path.lexists(destination)
                if status in ("in_progress", "undo_in_progress", "undo_failed") and not source_exists and destination_exists:
                    if _identity(destination) != identity:
                        raise ValueError("Original path contains a different file")
                    _append(journal, {**base_row, "status": "undone"})
                    continue
                if not source_exists or destination_exists:
                    raise ValueError("Moved file is missing or original path is occupied")
                if _identity(source) != identity:
                    raise ValueError("Moved file identity changed; manual review is required")
                _mkdir_durable(destination.parent)
                _manifest_root(header, row, destination, destination=False)
                _append(journal, {**base_row, "status": "undo_in_progress"})
                if _identity(source) != identity:
                    raise ValueError("Moved file changed during undo")
                _move_no_replace(source, destination)
                _append(journal, {**base_row, "status": "undone"})
            except JournalError as error:
                errors.append(f"{source}: {error}; undo stopped for recovery.")
                break
            except (OSError, ValueError) as error:
                errors.append(f"{source}: {error}")
                # Leave the most recent intent intact, so retries can identify a
                # rename that succeeded before a journal or fsync failure.
    return errors

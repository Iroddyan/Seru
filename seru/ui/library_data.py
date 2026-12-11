"""Short-lived repository access."""
from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from ..database.repository import LibraryRepository


@contextmanager
def open_repository(database_path: Path) -> Iterator[LibraryRepository]:
    """Open a repository and always close it. Use it on the thread that opened it."""
    repository = LibraryRepository(database_path)
    try:
        yield repository
    finally:
        repository.close()

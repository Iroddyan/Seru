"""Indexed media files and their filesystem fingerprints."""
from __future__ import annotations

from dataclasses import dataclass

from .anime import Movie
from .episode import Episode


@dataclass(frozen=True)
class FileFingerprint:
    """Filesystem identity used for durable associations when available."""

    file_size: int
    modified_ns: int
    device_id: int | None = None
    inode: int | None = None


@dataclass(frozen=True)
class MediaFile:
    """An indexed location and the episode or movie the index associates with it."""

    location_id: str
    relative_path: str
    fingerprint: FileFingerprint
    episode: Episode | None = None
    movie: Movie | None = None

    def __post_init__(self) -> None:
        if (self.episode is None) == (self.movie is None):
            raise ValueError("a media file must reference exactly one episode or movie")

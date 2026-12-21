"""Image loading: texture caches and episode thumbnails, decoded off the UI thread."""
from __future__ import annotations

import hashlib
import logging
import os
import shutil
import statistics
import subprocess
import tempfile
import threading
from collections import OrderedDict
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from .library_gi import Gdk, GdkPixbuf, GLib
from .library_style import POSTER_H, POSTER_W

logger = logging.getLogger(__name__)

TextureCallback = Callable[["Gdk.Texture | None"], None]
PixbufCallback = Callable[["GdkPixbuf.Pixbuf"], None]


def _modified_ns(path: str) -> int | None:
    try:
        return os.stat(path).st_mtime_ns
    except OSError:
        return None


class TextureCache:
    """Textures by file path; an entry goes stale when the file's modification time changes.

    load_async() must be called on the UI thread. Its callback also runs there: at once
    for a cached or missing file, otherwise after a worker has decoded the image.
    """

    def __init__(self, decode: Callable[[str], GdkPixbuf.Pixbuf], thread_name: str,
                 workers: int = 1, max_entries: int | None = None) -> None:
        self._decode = decode
        self._max_entries = max_entries
        self._entries: OrderedDict[str, tuple[int, Gdk.Texture]] = OrderedDict()
        self._waiting: dict[tuple[str, int], list[TextureCallback]] = {}
        self._workers = ThreadPoolExecutor(max_workers=workers, thread_name_prefix=thread_name)

    def _lookup(self, path: str, modified: int) -> Gdk.Texture | None:
        entry = self._entries.get(path)
        if entry is None or entry[0] != modified:
            return None
        self._entries.move_to_end(path)
        return entry[1]

    def _store(self, path: str, modified: int, pixbuf: GdkPixbuf.Pixbuf) -> Gdk.Texture:
        texture = Gdk.Texture.new_for_pixbuf(pixbuf)
        self._entries[path] = (modified, texture)
        self._entries.move_to_end(path)
        while self._max_entries is not None and len(self._entries) > self._max_entries:
            self._entries.popitem(last=False)
        return texture

    def _safe_decode(self, path: str) -> GdkPixbuf.Pixbuf | None:
        try:
            return self._decode(path)
        except Exception:  # a bad image must never leave callers waiting forever
            logger.debug("Could not decode %s", path, exc_info=True)
            return None

    def load(self, path: str) -> Gdk.Texture | None:
        """Load on the calling (UI) thread."""
        modified = _modified_ns(path)
        if modified is None:
            return None
        texture = self._lookup(path, modified)
        if texture is not None:
            return texture
        pixbuf = self._safe_decode(path)
        return None if pixbuf is None else self._store(path, modified, pixbuf)

    def load_async(self, path: str, on_ready: TextureCallback) -> None:
        modified = _modified_ns(path)
        if modified is None:
            on_ready(None)
            return
        texture = self._lookup(path, modified)
        if texture is not None:
            on_ready(texture)
            return
        key = (path, modified)
        if key in self._waiting:  # already decoding: share the result
            self._waiting[key].append(on_ready)
            return
        self._waiting[key] = [on_ready]
        self._workers.submit(self._decode_in_worker, key)

    def _decode_in_worker(self, key: tuple[str, int]) -> None:
        GLib.idle_add(self._deliver, key, self._safe_decode(key[0]))

    def _deliver(self, key: tuple[str, int], pixbuf: GdkPixbuf.Pixbuf | None) -> bool:
        texture = None if pixbuf is None else self._store(*key, pixbuf)
        for on_ready in self._waiting.pop(key, []):
            on_ready(texture)
        return GLib.SOURCE_REMOVE


def _decode_poster(path: str) -> GdkPixbuf.Pixbuf:
    return GdkPixbuf.Pixbuf.new_from_file_at_scale(path, POSTER_W, POSTER_H, True)


def _decode_full_size(path: str) -> GdkPixbuf.Pixbuf:
    return GdkPixbuf.Pixbuf.new_from_file(path)


posters = TextureCache(_decode_poster, "SeruPoster", workers=2)
# Backdrops are large, so only a few stay cached. Their own worker avoids queuing behind posters.
backdrops = TextureCache(_decode_full_size, "SeruBackdrop", max_entries=6)


def poster_texture(path: str) -> Gdk.Texture | None:
    """Load a cached, downscaled poster so source dimensions cannot widen a grid cell."""
    return posters.load(path)


# Episode thumbnails

_THUMBNAIL_LOOKUP_WORKER = ThreadPoolExecutor(max_workers=1, thread_name_prefix="SeruThumbLookup")
EPISODE_THUMBNAIL_WORKERS = ThreadPoolExecutor(max_workers=2, thread_name_prefix="SeruEpisodeThumb")
EPISODE_THUMBNAIL_DIR = (Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache")
                         / "seru" / "episode-thumbnails")
# Shares of the running time to try, in order. For a 24-minute episode the first is about 7
# minutes in: past the cold open and opening, and clear of the mid-episode break and ending.
_FRAME_POSITIONS = (0.30, 0.42, 0.65)
# Below this spread in brightness (0-255 scale) a frame is nearly one flat colour, such as a
# black screen or a fade.
_MIN_FRAME_DETAIL = 12.0
# Part of the cache key. Raise it when frames are chosen differently, so old ones are remade.
_FRAME_CHOICE_VERSION = 2


def episode_thumbnail_path(media_path: Path) -> Path | None:
    """Where this file's thumbnail is cached, or None if one cannot be made."""
    if shutil.which("ffmpeg") is None:
        return None
    try:
        stat = media_path.stat()
        resolved = media_path.resolve()
    except (OSError, RuntimeError):
        return None
    # surrogateescape: file names that are not valid UTF-8 still get a key.
    identity = (f"{resolved}\0{stat.st_size}\0{stat.st_mtime_ns}\0480x270"
                f"\0{_FRAME_CHOICE_VERSION}").encode("utf-8", "surrogateescape")
    return EPISODE_THUMBNAIL_DIR / f"{hashlib.sha256(identity).hexdigest()}.jpg"


def _has_content(path: Path) -> bool:
    try:
        return path.is_file() and path.stat().st_size > 0
    except OSError:
        return False


def _extract_frame(media_path: Path, output: Path, seek_seconds: float, *, hero: bool = False) -> bool:
    # ffmpeg can succeed without writing anything (a seek past the end), so an earlier
    # attempt must not be left behind to pass for this one.
    output.unlink(missing_ok=True)
    size = "1920:1080" if hero else "480:270"
    result = subprocess.run(
        ["ffmpeg", "-hide_banner", "-loglevel", "error", "-nostdin", "-ss",
         f"{seek_seconds:.2f}", "-i", str(media_path), "-frames:v", "1",
         "-vf", f"scale={size}:force_original_aspect_ratio=increase,crop={size}",
         "-q:v", "2" if hero else "5", "-y", str(output)],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=25, check=False,
    )
    return result.returncode == 0 and _has_content(output)


def _frame_detail(image: Path) -> float:
    """The spread of brightness across a frame: 0 for one solid colour."""
    result = subprocess.run(
        ["ffmpeg", "-hide_banner", "-loglevel", "error", "-nostdin", "-i", str(image),
         "-vf", "scale=48:27,format=gray", "-frames:v", "1", "-f", "rawvideo", "pipe:1"],
        stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=10, check=False,
    )
    if result.returncode != 0 or not result.stdout:
        return 0.0
    return statistics.pstdev(result.stdout)


def _write_best_frame(media_path: Path, output: Path, duration_seconds: float, *, hero: bool = False) -> bool:
    """Leave the first frame with enough detail in `output`, else the least flat one."""
    best_detail, best_position = -1.0, 0.0  # 0.0 covers clips too short for any position
    # Choose a different shot for the wide, top-aligned hero than for the tile.
    for share in ((0.325, 0.36, 0.42) if hero else _FRAME_POSITIONS):
        position = max(duration_seconds * share, 1.0)
        if not _extract_frame(media_path, output, position, hero=hero):
            continue
        detail = _frame_detail(output)
        if detail >= _MIN_FRAME_DETAIL:
            return True
        if detail > best_detail:
            best_detail, best_position = detail, position
    return _extract_frame(media_path, output, best_position, hero=hero)


def generate_episode_thumbnail(media_path: Path, destination: Path,
                               duration_seconds: float | None, *, hero: bool = False) -> Path | None:
    """Write the thumbnail atomically, so an interrupted run never leaves a broken one cached."""
    if _has_content(destination):
        return destination
    try:
        destination.parent.mkdir(parents=True, exist_ok=True)
        handle, name = tempfile.mkstemp(prefix=".partial-", suffix=".jpg", dir=destination.parent)
        os.close(handle)
    except OSError:
        return None
    partial = Path(name)
    try:
        if not _write_best_frame(media_path, partial, duration_seconds or 300, hero=hero):
            return None
        os.replace(partial, destination)
        return destination
    except (OSError, subprocess.TimeoutExpired):
        return None
    finally:
        partial.unlink(missing_ok=True)


def local_backdrop(frame: dict, destination: Path) -> Path | None:
    """Worker only. Reuse a local still offline, or extract one from the indexed file."""
    if _has_content(destination):
        return destination
    root = Path(frame["root_path"])
    path = root / frame["relative_path"]
    try:
        if not path.resolve().is_relative_to(root.resolve()) or not path.is_file():
            return None
        stat = path.stat()
    except (OSError, RuntimeError):
        return None
    expected = tuple(frame[key] for key in ("device_id", "inode", "file_size", "modified_ns"))
    if (stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns) != expected:
        return None
    return generate_episode_thumbnail(path, destination, frame["duration_seconds"], hero=True)


def _read_cached_thumbnail(path: Path) -> GdkPixbuf.Pixbuf | None:
    if not _has_content(path):
        return None
    try:
        return GdkPixbuf.Pixbuf.new_from_file(str(path))
    except GLib.Error:
        try:
            path.unlink(missing_ok=True)  # unreadable: make it again
        except OSError:
            logger.debug("Could not remove %s", path, exc_info=True)
        return None


class ThumbnailBatch:
    """The thumbnail requests of one detail view; cancel() drops those not yet started."""

    def __init__(self) -> None:
        self._cancelled = threading.Event()

    @property
    def cancelled(self) -> bool:
        return self._cancelled.is_set()

    def cancel(self) -> None:
        self._cancelled.set()

    def request(self, media_path: Path, duration_seconds: float | None,
                on_ready: PixbufCallback) -> None:
        """Call on_ready(pixbuf) on the UI thread if a thumbnail can be loaded or made."""
        _THUMBNAIL_LOOKUP_WORKER.submit(self._look_up, media_path, duration_seconds, on_ready)

    def _look_up(self, media_path: Path, duration_seconds: float | None,
                 on_ready: PixbufCallback) -> None:
        # Cached thumbnails are answered here, ahead of any slow ffmpeg work.
        if self._cancelled.is_set():
            return
        try:
            destination = episode_thumbnail_path(media_path)
            if destination is None:
                return
            pixbuf = _read_cached_thumbnail(destination)
            if pixbuf is None:
                EPISODE_THUMBNAIL_WORKERS.submit(
                    self._generate, media_path, destination, duration_seconds, on_ready)
            else:
                GLib.idle_add(self._deliver, pixbuf, on_ready)
        except Exception:
            logger.warning("Thumbnail lookup failed for %s", media_path, exc_info=True)

    def _generate(self, media_path: Path, destination: Path, duration_seconds: float | None,
                  on_ready: PixbufCallback) -> None:
        if self._cancelled.is_set():
            return
        try:
            if generate_episode_thumbnail(media_path, destination, duration_seconds) is None:
                return
            pixbuf = _read_cached_thumbnail(destination)
            if pixbuf is not None:
                GLib.idle_add(self._deliver, pixbuf, on_ready)
        except Exception:
            logger.warning("Thumbnail failed for %s", media_path, exc_info=True)

    def _deliver(self, pixbuf: GdkPixbuf.Pixbuf, on_ready: PixbufCallback) -> bool:
        if not self._cancelled.is_set():
            on_ready(pixbuf)
        return GLib.SOURCE_REMOVE

"""Optional, cached TMDB title artwork for the active Home banner."""
from __future__ import annotations

import os
from pathlib import Path
import re
import tempfile
import threading
import time
import urllib.request

from .backdrops import IMG, TmdbError, _get_json
from .sync import load_tmdb_credential

_MISS_TTL = 7 * 24 * 60 * 60
_MAX_BYTES = 2 * 1024 * 1024
# A second visit while a download is running should reuse the first result.
_locks = [threading.Lock() for _ in range(16)]


def _candidates(data):
    """Prefer English, then language-neutral artwork. Never use a company logo."""
    logos = data.get("logos")
    if not isinstance(logos, list):
        raise TmdbError("Invalid title artwork response")
    def rank(logo):
        language = logo.get("iso_639_1")
        return (language == "en", language is None, logo.get("vote_average") or 0,
                logo.get("vote_count") or 0, logo.get("width") or 0)
    return sorted((logo for logo in logos if isinstance(logo, dict)
                   and re.fullmatch(r"/[A-Za-z0-9_-]+\.png", str(logo.get("file_path")))),
                  key=rank, reverse=True)


def _decode(data):
    """Read a bounded PNG and decide whether its lettering needs a light backing."""
    import gi
    gi.require_version("Gdk", "4.0")
    from gi.repository import Gdk, GLib

    if (len(data) > _MAX_BYTES or data[:8] != b"\x89PNG\r\n\x1a\n" or data[12:16] != b"IHDR"
            or not 0 < int.from_bytes(data[16:20], "big") <= 1024
            or not 0 < int.from_bytes(data[20:24], "big") <= 1024):
        raise TmdbError("Invalid title image")
    try:
        texture = Gdk.Texture.new_from_bytes(GLib.Bytes.new(data))
    except GLib.Error as error:
        raise TmdbError("Unreadable title image") from error
    reader = Gdk.TextureDownloader.new(texture)
    reader.set_format(Gdk.MemoryFormat.R8G8B8A8)
    raw, stride = reader.download_bytes()
    pixels = raw.get_data()
    transparent = False
    brightness = count = 0
    for y in range(texture.get_height()):
        offset = y * stride
        for i in range(offset, offset + 4 * texture.get_width(), 4):
            alpha = pixels[i + 3]
            if alpha < 32:
                transparent = True
            elif alpha >= 128:
                brightness += 3 * pixels[i] + 6 * pixels[i + 1] + pixels[i + 2]
                count += 1
    if not transparent or not count:
        return None
    return texture, brightness < 950 * count


def _download(remote, dest):
    with urllib.request.urlopen(f"{IMG}/w500{remote}", timeout=8) as stream:
        image = stream.read(_MAX_BYTES + 1)
    decoded = _decode(image)
    if not decoded:
        return None
    temp = None
    try:
        with tempfile.NamedTemporaryFile(dir=dest.parent, delete=False) as handle:
            temp = Path(handle.name)
            handle.write(image)
        temp.replace(dest)
        return decoded
    finally:
        if temp is not None:
            temp.unlink(missing_ok=True)


def load_title_logo(kind: str, tmdb_id: int):
    """Worker only. Cached transparent images are usable without a TMDB key."""
    if kind not in {"movie", "tv"} or tmdb_id <= 0:
        return None
    root = Path(os.environ.get("XDG_CACHE_HOME", Path.home() / ".cache"))
    dest = root / "seru" / "title-logos" / f"{kind}-{tmdb_id}.png"
    missing = dest.with_suffix(".missing")
    with _locks[tmdb_id % len(_locks)]:
        try:
            if dest.is_file():
                try:
                    with dest.open("rb") as stream:
                        cached = _decode(stream.read(_MAX_BYTES + 1))
                    if cached:
                        return cached
                except TmdbError:
                    pass  # A corrupt cache entry can be replaced by a valid download.
            if missing.is_file() and 0 <= time.time() - missing.stat().st_mtime < _MISS_TTL:
                return None
            credential = load_tmdb_credential()
            if not credential:
                return None
            data = _get_json(f"/{kind}/{tmdb_id}/images", credential,
                             {"include_image_language": "en,null,ja"}, timeout=8)
            dest.parent.mkdir(parents=True, exist_ok=True)
            for candidate in _candidates(data)[:3]:
                if result := _download(candidate["file_path"], dest):
                    return result
            missing.touch()
        except (OSError, TmdbError, TypeError, ValueError):
            # Never persist a negative result for a transient provider failure.
            return None
    return None

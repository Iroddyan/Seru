"""Load a filmography portrait on demand using the saved staff profiles."""
from __future__ import annotations

import hashlib
from http.client import HTTPException
import os
from pathlib import Path
import re
import tempfile
from urllib.request import Request, urlopen

from ..metadata.backdrops import IMG
from .library_gi import Gdk, GLib

_MAX_BYTES = 2 * 1024 * 1024


def portrait_urls(profiles):
    """Only use provider artwork, skipping the generic AniList silhouette."""
    for profile in profiles:
        path = profile.get("portrait") or ""
        if profile["provider"] == "tmdb" and re.fullmatch(r"/[\w-]+\.(?:jpg|png)", path):
            yield f"{IMG}/w185{path}"
        elif (profile["provider"] == "anilist"
              and re.fullmatch(r"https://s\d+\.anilist\.co/file/anilistcdn/staff/(?:medium|large)/"
                               r"[\w-]+\.(?:jpg|png)", path)
              and Path(path).stem.casefold() != "default"):
            yield path


def _decode(stream):
    data = stream.read(_MAX_BYTES + 1)
    if len(data) > _MAX_BYTES or not data.startswith((b"\xff\xd8\xff", b"\x89PNG\r\n\x1a\n")):
        raise ValueError("Invalid portrait")
    return Gdk.Texture.new_from_bytes(GLib.Bytes.new(data)), data


def _store(path, data):
    tmp = None
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as stream:
            tmp = Path(stream.name)
            stream.write(data)
        tmp.replace(path)
    finally:
        if tmp:
            tmp.unlink(missing_ok=True)


def load_portrait(urls):
    """Worker only. Check both linked profiles locally before attempting a download."""
    root = Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache") / "seru" / "portraits"
    paths = {url: root / hashlib.sha256(url.encode()).hexdigest() for url in urls}
    for path in paths.values():
        try:
            with path.open("rb") as stream:
                return _decode(stream)[0]
        except (OSError, ValueError, GLib.Error):
            continue
    for url, path in paths.items():
        try:
            with urlopen(Request(url, headers={"User-Agent": "Seru"}), timeout=8) as response:
                image, data = _decode(response)
        except (HTTPException, OSError, ValueError, GLib.Error):
            continue
        try:
            _store(path, data)
        except OSError:
            pass  # A read-only cache need not prevent this visit's portrait.
        return image
    return None

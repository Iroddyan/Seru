"""User-owned local preferences for Seru."""
from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

from ..presentation.fonts import DEFAULT_FONT_KEY

LIBRARY_TYPES = ("anime", "tv", "movies", "cartoons")
LIBRARY_LABELS = {"anime": "Anime", "tv": "TV Shows", "movies": "Movies", "cartoons": "Cartoons"}
# Subfolders of the "Unwatched folder" and the library each one belongs to.
UNWATCHED_SUBFOLDERS = {
    "anime": ("Anime",),
    "tv": ("TV Shows",),
    "movies": ("Movies", "Animated Movies"),
    "cartoons": ("Cartoons",),
}


def settings_path() -> Path:
    base = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config"))
    return base / "seru" / "settings.json"


class Settings:
    def __init__(self, path: Path | None = None) -> None:
        self.path = path or settings_path()
        self.data: dict[str, Any] = {
            "display_name": "", "library_name": "", "last_library": "anime", "libraries": {},
            "theme": "system", "font": DEFAULT_FONT_KEY,
            "watch_changes": True, "advanced_pin_hash": "",
            "scan_on_startup": True,
        }
        try:
            stored = json.loads(self.path.read_text(encoding="utf-8"))
            if isinstance(stored, dict):
                self.data.update(stored)
        except (OSError, json.JSONDecodeError):
            pass

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temporary = self.path.with_suffix(".tmp")
        temporary.write_text(json.dumps(self.data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        temporary.replace(self.path)

    def library_path(self, library_type: str) -> Path | None:
        paths = self.library_paths(library_type)
        if paths:
            return paths[0]
        if library_type == "anime" and os.environ.get("SERU_LIBRARY_ROOT"):
            return Path(os.environ["SERU_LIBRARY_ROOT"]).expanduser()
        return None

    def library_paths(self, library_type: str) -> list[Path]:
        """Return all configured roots for a library, retaining old string settings."""
        value = self.data.get("libraries", {}).get(library_type)
        if not value:
            if library_type == "anime" and os.environ.get("SERU_LIBRARY_ROOT"):
                return [Path(os.environ["SERU_LIBRARY_ROOT"]).expanduser()]
            return []
        values = value if isinstance(value, list) else [value]
        result: list[Path] = []
        for item in values:
            if not item:
                continue
            path = Path(str(item)).expanduser()
            if path not in result:
                result.append(path)
        # The Theatre layout keeps Animated Movies beside the Movies library.
        # The configured Movies root may be either that folder itself or its
        # common "Library" child (Theatre/Movies/Library).
        if library_type == "movies" and len(result) == 1:
            primary = result[0]
            movies_folder = (primary.parent if primary.name.casefold() == "library"
                             and primary.parent.name.casefold() == "movies" else primary)
            if movies_folder.name.casefold() != "movies":
                return result
            animated_movies = movies_folder.parent / "Animated Movies"
            if animated_movies.is_dir():
                result.append(animated_movies)
        return result

    def unwatched_folder(self) -> Path | None:
        value = str(self.data.get("unwatched_folder") or "").strip()
        return Path(value).expanduser() if value else None

    def unwatched_paths(self, library_type: str) -> list[Path]:
        """The unwatched roots that belong to one library, whether or not they exist yet.

        Missing ones are still listed so an unplugged drive is not treated as a
        removed setting.
        """
        base = self.unwatched_folder()
        if base is None:
            return []
        return [base / name for name in UNWATCHED_SUBFOLDERS.get(library_type, ())]

    def set_unwatched_folder(self, path: Path | None) -> None:
        """Save the unwatched folder. Set the library folders first: overlap is rejected."""
        if path is None:
            self.data.pop("unwatched_folder", None)
            return
        folder = path.expanduser().resolve()
        names = [name for group in UNWATCHED_SUBFOLDERS.values() for name in group]
        if folder.exists() and not folder.is_dir():
            raise ValueError(f"{folder} is not a folder.")
        libraries = [root.resolve() for kind in LIBRARY_TYPES for root in self.library_paths(kind)]
        for candidate in (folder / name for name in names):
            resolved = candidate.resolve()
            for root in libraries:
                if resolved.is_relative_to(root) or root.is_relative_to(resolved):
                    raise ValueError(f"The unwatched folder overlaps the library folder {root}. "
                                     "Choose a folder that is separate from your libraries.")
        if folder.is_dir() and not any((folder / name).is_dir() for name in names):
            raise ValueError(f"{folder} has none of these subfolders: " + ", ".join(names) + ".")
        self.data["unwatched_folder"] = str(folder)

    def set_library_path(self, library_type: str, path: Path | None) -> None:
        self.set_library_paths(library_type, [] if path is None else [path])

    def set_library_paths(self, library_type: str, paths: list[Path]) -> None:
        libraries = self.data.setdefault("libraries", {})
        unique: list[str] = []
        for path in paths:
            resolved = str(path.expanduser().resolve())
            if resolved not in unique:
                unique.append(resolved)
        if not unique:
            libraries.pop(library_type, None)
        else:
            libraries[library_type] = unique

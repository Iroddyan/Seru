"""User-owned local preferences for Seru."""
from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

from ..presentation.fonts import DEFAULT_FONT_KEY

LIBRARY_TYPES = ("anime", "tv", "movies", "cartoons")
LIBRARY_LABELS = {"anime": "Anime", "tv": "TV Shows", "movies": "Movies", "cartoons": "Cartoons"}
LIBRARY_SORT_KEYS = {"title", "recent", "episodes", "size", "year", "rating", "runtime",
                     "recently_watched"}
HOME_SECTION_ORDER = ("continue", "up_next", "new_episodes", "recent", "pick", "favorites", "taste", "rated")
HOME_SECTION_LABELS = {
    "continue": "Continue", "up_next": "Up Next", "new_episodes": "New Episodes", "recent": "Recently Added",
    "pick": "Pick for me", "favorites": "Personal Favorites",
    "taste": "Because You Ranked…", "rated": "Top Rated",
}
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
            "watch_changes": True, "probe_metadata": True,
            "scan_on_startup": True,
            "theatre_root": "",
        }
        try:
            stored = json.loads(self.path.read_text(encoding="utf-8"))
            if isinstance(stored, dict):
                # Retire the old gate on the next normal save. Opening Settings
                # must not write to disk or change the user's probe preference.
                stored.pop("advanced_pin_hash", None)
                self.data.update(stored)
        except (OSError, json.JSONDecodeError):
            pass

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temporary = self.path.with_suffix(".tmp")
        temporary.write_text(json.dumps(self.data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        temporary.replace(self.path)

    def set_probe_metadata(self, enabled: bool) -> None:
        """Save the scan preference independently of folder and monitoring edits."""
        previous = self.data["probe_metadata"]
        self.data["probe_metadata"] = bool(enabled)
        try:
            self.save()
        except OSError:
            self.data["probe_metadata"] = previous
            raise

    def home_sections(self) -> tuple[list[str], set[str]]:
        """Return valid section preferences, appending sections added in newer versions."""
        value = self.data.get("home_sections")
        if not isinstance(value, dict):
            return list(HOME_SECTION_ORDER), set()
        stored_order = value.get("order")
        order: list[str] = []
        if isinstance(stored_order, list):
            for key in stored_order:
                if isinstance(key, str) and key in HOME_SECTION_ORDER and key not in order:
                    order.append(key)
        if "recent" in order and "new_episodes" not in order:
            order.insert(order.index("recent"), "new_episodes")
        order.extend(key for key in HOME_SECTION_ORDER if key not in order)
        stored_hidden = value.get("hidden")
        hidden = ({key for key in stored_hidden if isinstance(key, str) and key in HOME_SECTION_ORDER}
                  if isinstance(stored_hidden, list) else set())
        return order, hidden

    def hidden_continue(self) -> dict[tuple[str, str], str]:
        """Home visibility is a preference, independent of progress and the saved queue."""
        home = self.data.get("home_sections")
        entries = home.get("hidden_titles") if isinstance(home, dict) else None
        if not isinstance(entries, list):
            return {}
        return {(entry[0], entry[1]): entry[2] for entry in entries
                if isinstance(entry, list) and len(entry) == 3 and entry[0] in LIBRARY_TYPES
                and all(isinstance(value, str) and value.strip() for value in entry)}

    def set_home_sections(self, order: list[str], hidden: set[str], *,
                          hidden_titles: dict[tuple[str, str], str] | None = None) -> None:
        """Persist preferences without leaving an in-memory change if saving fails."""
        if hidden_titles is None:
            hidden_titles = self.hidden_continue()
        previous = self.data.get("home_sections")
        existed = "home_sections" in self.data
        self.data["home_sections"] = {"order": list(order), "hidden": list(hidden)}
        try:
            clean_order, clean_hidden = self.home_sections()
            self.data["home_sections"] = {"order": clean_order,
                                          "hidden": [key for key in clean_order if key in clean_hidden]}
            if hidden_titles:
                self.data["home_sections"]["hidden_titles"] = [
                    [library, key, title] for (library, key), title in hidden_titles.items()]
            self.save()
        except Exception:
            if existed:
                self.data["home_sections"] = previous
            else:
                self.data.pop("home_sections", None)
            raise

    def library_sort(self, library_type: str) -> tuple[str, str]:
        """Return a validated per-library sort preference, defaulting to title ascending."""
        values = self.data.get("library_sorts", {})
        value = values.get(library_type, {}) if isinstance(values, dict) else {}
        if not isinstance(value, dict):
            return "title", "asc"
        key = str(value.get("key", "title"))
        direction = str(value.get("direction", "asc"))
        return (key if key in LIBRARY_SORT_KEYS else "title",
                direction if direction in {"asc", "desc"} else "asc")

    def set_library_sort(self, library_type: str, key: str, direction: str) -> None:
        if library_type not in LIBRARY_TYPES or key not in LIBRARY_SORT_KEYS:
            return
        if direction not in {"asc", "desc"}:
            return
        values = self.data.setdefault("library_sorts", {})
        if not isinstance(values, dict):
            values = self.data["library_sorts"] = {}
        values[library_type] = {"key": key, "direction": direction}
        self.save()

    def library_path(self, library_type: str) -> Path | None:
        paths = self.library_paths(library_type)
        if paths:
            return paths[0]
        if library_type == "anime" and os.environ.get("SERU_LIBRARY_ROOT"):
            return Path(os.environ["SERU_LIBRARY_ROOT"]).expanduser()
        return None

    def library_paths(self, library_type: str) -> list[Path]:
        """Return all configured roots for a library, retaining old string settings."""
        paths = self.library_scan_paths(library_type)
        # Preserve the visible/settings behavior: an absent companion folder is
        # considered only by the asynchronous scanner and watcher probes.
        optional = set(self.optional_library_paths(library_type))
        return [root for root in paths if root not in optional or root.is_dir()]

    def optional_library_paths(self, library_type: str) -> list[Path]:
        """Roots Seru may scan when present but should not present as missing settings."""
        if library_type != "movies":
            return []
        value = self.data.get("libraries", {}).get(library_type)
        if not value:
            return []
        values = value if isinstance(value, list) else [value]
        configured = [Path(str(item)).expanduser() for item in values if item]
        if len(configured) != 1:
            return []
        primary = configured[0]
        movies_folder = (primary.parent if primary.name.casefold() == "library"
                         and primary.parent.name.casefold() == "movies" else primary)
        if movies_folder.name.casefold() != "movies":
            return []
        candidate = movies_folder.parent / "Animated Movies"
        return [] if candidate == primary else [candidate]

    def library_scan_paths(self, library_type: str) -> list[Path]:
        """Configured roots plus the optional Movies companion, without disk I/O."""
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
        for optional in self.optional_library_paths(library_type):
            if optional not in result:
                result.append(optional)
        return result

    def unwatched_folder(self) -> Path | None:
        value = str(self.data.get("unwatched_folder") or "").strip()
        return Path(value).expanduser() if value else None

    def theatre_root(self) -> Path | None:
        """Return the configured Theatre root, or infer it above Downloads/Unwatched."""
        value = str(self.data.get("theatre_root") or "").strip()
        if value:
            return Path(value).expanduser()
        unwatched = self.unwatched_folder()
        return unwatched.parent.parent if unwatched is not None else None

    def set_theatre_root(self, path: Path | None) -> None:
        """Validate an explicit storage folder; None restores the inferred default."""
        if path is None:
            self.data["theatre_root"] = ""
            return
        folder = path.expanduser().resolve()
        if not folder.is_dir():
            raise ValueError("Choose an existing folder for Theatre Root.")
        if not os.access(folder, os.R_OK | os.X_OK):
            raise ValueError("Theatre Root must be readable and accessible.")
        self.data["theatre_root"] = str(folder)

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

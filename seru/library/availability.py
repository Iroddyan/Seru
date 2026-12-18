"""Fast, read-only checks that distinguish an unmounted drive from an empty folder."""
from __future__ import annotations

from pathlib import Path
import stat


_ESCAPES = ((r"\040", " "), (r"\011", "\t"), (r"\012", "\n"), (r"\134", "\\"))


def mounted_paths(mountinfo: Path = Path("/proc/self/mountinfo")) -> set[Path]:
    try:
        lines = mountinfo.read_text(encoding="utf-8").splitlines()
    except OSError:
        return set()
    result: set[Path] = set()
    for line in lines:
        fields = line.split(" - ", 1)[0].split()
        if len(fields) < 5:
            continue
        value = fields[4]
        for escaped, character in _ESCAPES:
            value = value.replace(escaped, character)
        result.add(Path(value))
    return result


def expected_mountpoint(path: Path, mounts: set[Path] | None = None) -> Path | None:
    """Return the nearest non-root mounted ancestor, or a conventional mount candidate."""
    candidate = path.expanduser().absolute()
    available_mounts = mounts if mounts is not None else mounted_paths()
    if candidate in available_mounts and candidate != Path("/"):
        return candidate
    parts = candidate.parts
    conventional: Path | None = None
    if len(parts) >= 3 and parts[:2] == ("/", "mnt"):
        conventional = Path(*parts[:3])
    elif parts[:2] == ("/", "media") and len(parts) >= 4:
        # Modern GNOME mounts use /media/<user>/<volume>; older ones use
        # /media/<volume>. The extra path component distinguishes those forms.
        conventional = Path(*parts[:4]) if len(parts) >= 5 else Path(*parts[:3])
    elif parts[:3] == ("/", "run", "media") and len(parts) >= 5:
        conventional = Path(*parts[:5]) if len(parts) >= 6 else Path(*parts[:4])

    if conventional is not None:
        if conventional in available_mounts:
            return conventional
        nested = [mount for mount in available_mounts
                  if mount != Path("/") and mount.is_relative_to(conventional)
                  and candidate.is_relative_to(mount)]
        return max(nested, key=lambda item: len(item.parts)) if nested else conventional

    active = [mount for mount in available_mounts
              if mount != Path("/") and candidate.is_relative_to(mount)]
    if active:
        return max(active, key=lambda item: len(item.parts))
    return None


def path_available(path: Path, *, mounts: set[Path] | None = None,
                   expected: Path | None = None) -> bool:
    """Check mount presence and directory access without walking the library tree."""
    current_mounts = mounts if mounts is not None else mounted_paths()
    required_mount = expected if expected is not None else expected_mountpoint(path, current_mounts)
    if required_mount is not None and required_mount not in current_mounts:
        return False
    try:
        return stat.S_ISDIR(path.stat().st_mode)
    except OSError:
        return False

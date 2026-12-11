"""Catalog of bundled faces, ready for process-local registration in M2."""
from __future__ import annotations

from dataclasses import dataclass
import json
from pathlib import Path

FONT_ASSETS = Path(__file__).resolve().parents[2] / "assets" / "fonts"
DEFAULT_FONT_KEY = "cantarell"


@dataclass(frozen=True)
class FontFace:
    path: Path
    weight: int
    style: str


@dataclass(frozen=True)
class FontFamily:
    key: str
    label: str
    family: str
    license_path: Path
    faces: tuple[FontFace, ...]


def bundled_fonts() -> tuple[FontFamily, ...]:
    """Read packaged assets without installing fonts or touching user settings."""
    catalog = json.loads((FONT_ASSETS / "catalog.json").read_text(encoding="utf-8"))
    return tuple(FontFamily(
        key=entry["key"], label=entry["label"], family=entry["family"],
        license_path=FONT_ASSETS / entry["license"],
        faces=tuple(FontFace(FONT_ASSETS / face["path"], face["weight"], face["style"])
                    for face in entry["faces"]),
    ) for entry in catalog["families"])

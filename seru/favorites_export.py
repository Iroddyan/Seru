"""Create a local, shareable copy of the ranked Personal Favorites list."""
from __future__ import annotations

from collections.abc import Iterable, Mapping
import json
import os
from pathlib import Path
import re
import tempfile

from .favorites import MAX_RANKED


def serialize_favorites(entries: Iterable[Mapping[str, object]], format_name: str) -> str:
    """Export ranks, names, and notes; aliases and paths stay local."""
    if format_name not in {"markdown", "json"}:
        raise ValueError("Unsupported export format")
    ordered = sorted(entries, key=lambda entry: int(entry["rank"]))
    unique: dict[int, dict[str, object]] = {}
    for entry in ordered:
        rank = int(entry["rank"])
        if rank > 0 and rank not in unique:
            unique[rank] = {"rank": rank, "title": str(entry["title"])}
            if isinstance(entry.get("note"), str) and entry["note"]:
                unique[rank]["note"] = entry["note"]
        if len(unique) == MAX_RANKED:
            break
    items = list(unique.values())
    if format_name == "json":
        return json.dumps({"favorites": items}, ensure_ascii=False, indent=2) + "\n"
    lines = ["# My Top 20", ""]
    for item in items:
        # Preserve names as text, not Markdown, including embedded line breaks.
        title = " ".join(str(item["title"]).splitlines())
        title = re.sub(r"([\\`*_{}\[\]<>#|!])", r"\\\1", title)
        lines.append(f'- **#{item["rank"]}** {title}')
        if "note" in item:
            note = " ".join(str(item["note"]).splitlines())
            note = re.sub(r"([\\`*_{}\[\]<>#|!])", r"\\\1", note)
            lines.append(f"  - {note}")
    return "\n".join(lines) + "\n"


def write_export(path: Path, content: str, *, protected_paths: Iterable[Path] = ()) -> None:
    """Replace the chosen file only after the complete UTF-8 export was written."""
    if any(path.resolve() == protected.resolve() for protected in protected_paths):
        raise ValueError("Choose a different file; this is used by Seru")
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", newline="\n",
                                         dir=path.parent, prefix=f".{path.name}.",
                                         delete=False) as stream:
            temporary = Path(stream.name)
            stream.write(content)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)

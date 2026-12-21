"""Person-facing labels and credit details, independent of GTK."""
from __future__ import annotations

from dataclasses import dataclass
import re

from .cards import TitleCardData

_ROLE_NAMES = {
    "director": "Director", "writer": "Writer", "creator": "Creator",
    "producer": "Producer", "composer": "Composer", "original_story": "Original Story",
    "series_composition": "Series Composition", "executive_producer": "Executive Producer",
    "episode_director": "Episode Director", "screenplay": "Screenplay",
    "other:Characters": "Character Creator",
}
# Only remove an explicit episode or opening/ending annotation. Other parentheses
# can qualify the job itself, e.g. "Animation Director (Assistant)".
_ANNOTATION = re.compile(r"(.+?)\s*\(((?:ep(?:isode)?s?\.?\s*\d|(?:op|ed|pv)(?=\b|\d))[^()]*)\)$", re.I)


def credit_parts(role: str, raw: str = "", count: int = 0) -> tuple[str, str]:
    """Return a filter key and a role-specific note, never infer episode numbers."""
    if role == "other:Thanks":
        role = "other:Special Thanks"
    match = _ANNOTATION.fullmatch(raw or role.removeprefix("other:"))
    if match:
        if role.startswith("other:"):
            role = "other:" + match[1].strip()
        note = match[2].strip()
        return role, note[:1].upper() + note[1:]
    if count:
        return role, f"{count} credited ep{'s' if count != 1 else ''}"
    return role, ""


def role_label(role: str) -> str:
    return _ROLE_NAMES.get(role, role.removeprefix("other:"))


def is_thanks(role: str) -> bool:
    return role == "other:Special Thanks"


def filter_filmography(rows, library="", role=None):
    matches = [row for row in rows if (not library or row["library_type"] == library)
               and (not role or role in row["credit_roles"])]
    # Preserve the repository's alphabetical order within each group.
    return sorted(matches, key=lambda row: all(map(is_thanks, row["credit_roles"])))


@dataclass(frozen=True)
class FilmographyCaption:
    facts: str
    roles: str
    note: str
    tooltip: str


def filmography_caption(data: TitleCardData, row: dict, selected=None) -> FilmographyCaption:
    local = (f"{data.episode_count} local ep{'s' if data.episode_count != 1 else ''}"
             if data.episode_count else data.content_summary)
    facts = " · ".join(filter(None, (data.release_year.label, local)))
    roles = sorted(row["credit_roles"], key=is_thanks)
    notes = row["credit_notes"]
    lines = [data.title, facts]
    for role in roles:
        detail = " · ".join(notes[role])
        lines.append(" · ".join(filter(None, (role_label(role), detail))))
    shown = [selected] if selected else roles[:2]
    # Keep the same order as the two jobs above. A dash means no episode detail
    # was supplied for that job. The tooltip spells out the association in full.
    details = [" · ".join(notes[role]) for role in shown]
    note = " / ".join(detail or "—" for detail in details) if any(details) else ""
    return FilmographyCaption(facts, " · ".join(map(role_label, shown)), note, "\n".join(lines))

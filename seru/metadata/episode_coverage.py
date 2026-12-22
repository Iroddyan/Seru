"""Offline episode expectations and set arithmetic shared by browsing and playback."""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from datetime import date
import re

from .canon_runs import canon_run, _identity_key
from ..presentation.story_units import build_episode_layout

LIMIT = 9999
MODES = {"default": "Use library default", "canon": "Canon and mixed",
         "all": "All regular episodes", "custom": "Custom required episodes"}
# Absolute numbering. The One Piece entry is a confirmed lower bound, never a finale.
# https://www.tv-tokyo.co.jp/broad_tvtokyo/program/detail/201203/10155_201203271800.html
# https://one-piece.com/anime/82905/index.html (1180 aired 2026-09-27)
REGULAR_RUNS = {"bleach": (366, True), "onepiece": (1180, False)}
_EXTRA = re.compile(
    r"(?<![a-z0-9])(?:ovas?|oavs?|oads?|specials?|sp)(?=[ ._\-]*(?:\d|[Ee]\d|/|$)|[.\[\]\)])", re.I)


def is_extra(row):
    if row.get("is_movie") or row.get("item_kind") == "movie" or row.get("season_number") == 0:
        return True
    path = str(row.get("relative_path", ""))
    return bool(_EXTRA.search(path) or re.search(r"\bS00E\d", path, re.I))


def number_ranges(numbers):
    parts = []
    for value in sorted(numbers):
        if parts and value == parts[-1][1] + 1:
            parts[-1][1] = value
        else:
            parts.append([value, value])
    return ", ".join(str(a) if a == b else f"{a}–{b}" for a, b in parts) or "None"


def parse_ranges(text):
    """An absolute set, or explicit season-relative sets such as S1=1-12 | S2=1,3."""
    result = {}
    if len(text) > 2000 or "\n" in text:
        raise ValueError("Use a single line of at most 2,000 characters.")
    for part in text.split("|"):
        match = re.fullmatch(r"\s*(?:[Ss](\d{1,3})\s*=)?(.*)", part)
        season = int(match[1]) if match[1] else None
        if season == 0 or season in result or (result and (season is None or None in result)):
            raise ValueError("Use one absolute list or one list per numbered season.")
        numbers = set()
        for token in match[2].split(","):
            span = re.fullmatch(r"\s*(\d{1,4})(?:\s*[-–]\s*(\d{1,4}))?\s*", token)
            if not span or not 1 <= int(span[1]) <= int(span[2] or span[1]):
                raise ValueError("Enter required numbers like 1–25, 27 or S1=1–12 | S2=1–4.")
            numbers.update(range(int(span[1]), int(span[2] or span[1]) + 1))
        result[season] = frozenset(numbers)
        if sum(map(len, result.values())) > 20000:
            raise ValueError("Too many required episodes.")
    return result


@dataclass(frozen=True)
class Policy:
    mode: str = "default"
    ranges: str = ""
    ongoing: bool = False

    def effective(self, library, key):
        if self.mode != "default":
            return self.mode
        return "all" if library != "anime" or _identity_key(key) in REGULAR_RUNS else "canon"


@dataclass(frozen=True)
class Unit:
    label: str
    present: frozenset[int]
    missing: frozenset[int]
    verified: bool
    watched: int = 0

    @property
    def total(self):
        return len(self.present) + len(self.missing)


@dataclass(frozen=True)
class Report:
    policy: Policy
    mode: str
    units: tuple[Unit, ...]
    uncertain: int
    excluded: int
    final: bool
    note: str
    mixed: frozenset[int] = frozenset()
    stories: tuple[tuple[str, str], ...] = ()
    release_status_unknown: bool = False

    @property
    def verified(self):
        return bool(self.units) and not self.uncertain and all(u.verified for u in self.units)

    @property
    def missing(self):
        return 0 if self.uncertain else sum(len(u.missing) for u in self.units)

    @property
    def total(self):
        return sum(u.total for u in self.units)

    @property
    def status(self):
        if self.uncertain:
            return "Needs review"
        if self.missing:
            return "Incomplete"
        if not self.verified:
            return "Unverified"
        return "Complete" if self.final else "Up to date"

    @property
    def summary(self):
        count = f"{self.total - self.missing:,} of {self.total:,}" if self.verified else ""
        gaps = f"{self.missing:,} missing" if self.missing else ""
        return " · ".join(filter(None, (self.status, count, gaps)))

    @property
    def tooltip(self):
        if not self.missing:
            return ""
        return "\n".join(f"{u.label} · Missing {number_ranges(u.missing)}"
                         for u in self.units if u.missing)


def _positive(value):
    return type(value) is int and 0 < value <= LIMIT


def _aired(value):
    try:
        return date.fromisoformat(value) <= date.today()
    except (ValueError, TypeError):
        return False


def _released_seasons(payload):
    """Never count a scheduled season or the unbroadcast tail of the latest season."""
    final = payload.get("status") in ("Ended", "Canceled", "FINISHED")
    last = payload.get("last_episode_to_air")
    last = last if isinstance(last, dict) else {}
    season, episode = last.get("season_number"), last.get("episode_number")
    if not (_positive(season) and _positive(episode)) or (
            last.get("air_date") and not _aired(last["air_date"])):
        if not final or last:
            return {}, False
        season = None
    rows = payload.get("seasons")
    totals = {}
    for row in rows if isinstance(rows, list) else ():
        if not isinstance(row, dict):
            continue
        n, count = row.get("season_number"), row.get("episode_count")
        if not _positive(n) or (season and n > season):
            continue
        if row.get("air_date") and not _aired(row["air_date"]):
            continue
        if n == season:
            count = episode
        if _positive(count):
            totals[n] = count
    if season:
        totals[season] = episode
    if not totals or set(totals) != set(range(1, max(totals) + 1)) or sum(totals.values()) > 20000:
        return {}, False
    return {s: frozenset(range(1, n + 1)) for s, n in totals.items()}, final


def expectations(library, key, policy, payload):
    mode = policy.effective(library, key)
    if mode == "custom":
        return parse_ranges(policy.ranges), not policy.ongoing, "Manually verified ranges"
    run = canon_run(library, key)
    if run and (mode == "canon" or _identity_key(key) not in REGULAR_RUNS):
        numbers = run.episodes if mode == "canon" else frozenset(range(1, max(run.episodes) + 1))
        note = "Curated absolute numbering" if run.final else f"Verified through episode {max(numbers)}"
        return {None: numbers}, run.final, note
    if mode == "canon":
        return {}, False, "No verified canon list. Add required episodes to check this title."
    if library == "anime" and _identity_key(key) in REGULAR_RUNS:
        count, final = REGULAR_RUNS[_identity_key(key)]
        upcoming = payload.get("nextAiringEpisode")
        if not final and isinstance(upcoming, dict) and _positive(upcoming.get("episode")):
            count = max(count, upcoming["episode"] - 1)
        return {None: frozenset(range(1, count + 1))}, final, f"Verified through episode {count}"
    if library == "anime" and payload.get("status") == "FINISHED" and _positive(payload.get("episodes")):
        return {None: frozenset(range(1, payload["episodes"] + 1))}, True, "Finished regular run"
    expected, final = _released_seasons(payload)
    return expected, final, ("Cached release data" if expected else
                             "Only internal numbering gaps can be checked. Release totals are unknown.")


def episode_coverage(library, key, rows, policy=Policy(), payload=None, *, completed_ids=frozenset()):
    """Compare distinct indexed episodes across both locations in compatible units."""
    mode = policy.effective(library, key)
    expected, final, note = expectations(library, key, policy, payload or {})
    absolute = None in expected
    regular = [r for r in rows if not is_extra(r)]
    if not regular or (payload and payload.get("format") in ("OVA", "SPECIAL", "MOVIE")):
        return Report(policy, mode, (), 0, 0, False, "No regular episodes indexed.")
    layout = build_episode_layout(regular)
    labels = dict(layout.choices)
    found = defaultdict(set)
    watched = defaultdict(set)
    uncertain = 0
    sources = {}
    groups = defaultdict(set)
    stories = defaultdict(set)
    for row, group in zip(regular, layout.groups):
        season, first = row.get("season_number"), row.get("episode_number")
        last = row.get("episode_end_number")
        if last is None:
            last = first
        if (row.get("needs_review") or not _positive(first) or not _positive(last)
                or last < first or (absolute and season not in (None, 1))):
            uncertain += 1
            continue
        if absolute:
            unit = None
        elif expected:
            unit = season or (1 if len(expected) == 1 else None)
            if unit not in expected:
                uncertain += 1
                continue
            groups[unit].add(group)
        else:
            unit = group
        numbers = range(first, last + 1)
        if expected and isinstance(group, str):
            stories[group].update(n for n in numbers if n in expected[unit])
        # Distinct arcs restarting at one cannot safely share an absolute map.
        for n in numbers:
            previous = sources.setdefault((unit, n), group)
            if previous != group and (isinstance(previous, str) or isinstance(group, str)):
                uncertain += 1
                break
        found[unit].update(numbers)
        if row.get("media_file_id") in completed_ids:
            watched[unit].update(numbers)
    units = []
    excluded = 0
    if absolute:
        labels[None] = "Absolute episodes"
    for season, keys in groups.items():
        if len(keys) == 1 and (group := next(iter(keys))):
            labels[season] = labels[group]
    for unit in sorted(expected or found, key=lambda k: (isinstance(k, str), k)):
        numbers = found[unit]
        required = expected.get(unit)
        known = required is not None
        if required is None:
            required = (set(range(min(numbers), max(numbers) + 1)) if mode == "all" else numbers)
        elif numbers and max(numbers) > max(required) and mode != "custom":
            if not final and absolute:
                # A later local file does not certify the current broadcast boundary.
                known = False
                if mode == "all":
                    required = required | set(range(max(required) + 1, max(numbers) + 1))
                note = "Local episodes extend beyond the verified release data."
            else:
                uncertain += 1
        if known and mode in ("canon", "custom"):
            excluded += max(required) - len(required)
        label = labels.get(unit) or f"Season {unit}"
        if unit == 0:
            label = "Unnumbered season"
        units.append(Unit(label, frozenset(numbers & required), frozenset(required - numbers),
                          known, len(watched[unit] & required)))
    run = canon_run(library, key) if mode == "canon" else None
    # Never assign a missing number to an arc based on the folder next to it.
    breakdown = tuple((labels[group], number_ranges(numbers))
                      for group, numbers in sorted(stories.items()) if numbers
                      and (absolute or any(len(keys) > 1 and group in keys for keys in groups.values())))
    # A cached last broadcast can establish a count without identifying an ongoing run.
    unknown_status = (not absolute and mode != "custom" and not final
                      and (payload or {}).get("status") not in ("Returning Series", "In Production", "RELEASING"))
    return Report(policy, mode, tuple(units), uncertain, excluded, final, note,
                  run.mixed if run else frozenset(), breakdown, unknown_status)

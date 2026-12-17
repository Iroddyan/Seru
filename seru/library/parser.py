"""Filename and directory parsing adapted from the current anime_rename.py."""
from __future__ import annotations
from dataclasses import dataclass
from pathlib import Path
import re
import unicodedata

VIDEO_EXTENSIONS = {".mkv", ".mp4", ".avi", ".webm", ".m4v", ".mov"}
MOVIE_SIZE_THRESHOLD = 800 * 1024 * 1024
ABSOLUTE_NUMBERING_SHOWS = {"Bleach", "Bleach; Thousand-Year Blood War"}
FORCE_MOVIE_FOLDERS = {("Jujutsu Kaisen", "Season 4 - Jujutsu Kaisen 0")}
FORCE_EPISODE_SHOWS = {"Pluto"}
FORCE_MOVIE_SHOWS = {"Cosmic Princess Kaguya", "Sword of the Stranger", "Your Name", "Spirited Away"}
MANUAL_REVIEW_FOLDER = "_Needs Manual Sorting"
SEASON_FOLDER_PATTERN = re.compile(r"^(?:season|cour|s)\s*0*(\d+)\b", re.I)
SEASON_IN_FILENAME_PATTERN = re.compile(r"\b(?:season\s*[._ ]*|s\s*[._ -]*)0*(\d{1,2})(?=\b|e|[._ -])", re.I)
ORDINAL_SEASON_PATTERN = re.compile(r"\b0*(\d{1,2})(?:st|nd|rd|th)\s+season\b", re.I)
SEASON_SUFFIX_PATTERN = re.compile(r"(?:^|[\s._-])(?:season|cour)\s*0*(\d+)\s*$", re.I)
COUR_EPISODE_RANGE_PATTERN = re.compile(r"^cour\s*\d+\b.*?\[\s*episodes?\s*(\d+)\s*[-–—]\s*(\d+)\s*\]", re.I)
SEASON_DASH_EPISODE_PATTERN = re.compile(
    r"\b(?:season\s*[._ ]*|s\s*[._ -]*)\d{1,2}\s*[._ -]+\s*(\d{1,4})(?:v\d+)?(?![\dp])", re.I)
SEASON_TOKEN_STRIP_PATTERN = re.compile(
    r"\b(?:\d{1,2}(?:st|nd|rd|th)\s+season|season\s*[._ ]*\d{1,2}|s\s*[._ -]*\d{1,2}(?![\dpe]))", re.I)
BARE_NUMBER_PATTERN = re.compile(r"(?<![A-Za-z\d])(?<!\d\.)(\d{1,4})(?:(?=v\d)|(?![A-Za-z\d])(?!\.\d(?!\d)))")
MOVIE_MARKER_PATTERN = re.compile(r"\b(?:movie|film)\s*(?:#?\s*\d+)?\b", re.I)

@dataclass(frozen=True)
class ParsedMedia:
    title: str
    season_number: int | None
    episode_number: int | None
    episode_end_number: int | None
    is_movie: bool
    needs_review: bool
    review_reason: str | None
    absolute_numbering: bool

def season_number(folder: str) -> int | None:
    match = SEASON_FOLDER_PATTERN.match(folder.strip())
    return int(match.group(1)) if match else None

def is_season_folder(name: str) -> bool:
    return season_number(name) is not None

def season_number_in_subfolder(folder: str) -> int | None:
    """Read a season folder below a show, including "Show - Season 3"."""
    number = season_number(folder)
    if number is not None:
        return number
    match = SEASON_SUFFIX_PATTERN.search(folder.strip())
    return int(match.group(1)) if match else None

def season_number_in_filename(filename: str) -> int | None:
    stem = Path(filename).stem.replace("_", " ")
    x_season = re.search(r"\b(\d{1,2})\s*x\s*\d{1,4}\b", stem, re.I)
    if x_season:
        return int(x_season.group(1))
    ordinal = ORDINAL_SEASON_PATTERN.search(stem)
    if ordinal:
        return int(ordinal.group(1))
    match = SEASON_IN_FILENAME_PATTERN.search(stem)
    return int(match.group(1)) if match else None

def extract_episode_number(filename: str, show_name: str | None = None) -> int | None:
    """Use the renamer's explicit-first parser, avoiding resolution/year tokens."""
    stem = Path(filename).stem.replace("_", " ")
    for pattern in (
        r"\bs\d{1,2}\s*[._ -]*e\s*(\d{1,4})\b", r"\b(?:e|ep|episode)\s*[._ -]*(\d{1,4})\b",
        r"\[\s*(?:s\d+\s*)?e\s*(\d{1,4})\s*\]", r"\b(?:ova|special|sp)\s*[._ -]*(\d{1,4})\b",
    ):
        match = re.search(pattern, stem, re.I)
        if match: return int(match.group(1))

    x_episode = re.search(r"\b\d{1,2}\s*x\s*(\d{1,4})\b", stem, re.I)
    if x_episode:
        return int(x_episode.group(1))

    # Port LibraryKit's common season-dash and bracketed-number forms.
    season_episode = SEASON_DASH_EPISODE_PATTERN.search(stem)
    if season_episode:
        return int(season_episode.group(1))
    bracketed = re.search(r"\[\s*(\d{1,4})(?:v\d+)?\s*[-–—]\s*", stem)
    if bracketed:
        return int(bracketed.group(1))

    # Strip known title digits, release tags, and season tokens before the
    # conservative bare-number fallback (e.g. "Overlord - S2 - 03").
    candidate = stem
    if show_name:
        title = re.escape(Path(show_name).stem.replace("_", " ").strip())
        candidate = re.sub(rf"^\s*{title}\b", " ", candidate, count=1, flags=re.I)
    candidate = re.sub(r"\[[^]]*\]", " ", candidate)
    candidate = SEASON_TOKEN_STRIP_PATTERN.sub(" ", candidate)
    for match in BARE_NUMBER_PATTERN.finditer(candidate):
        number = int(match.group(1))
        followed_by = candidate[match.end():match.end() + 1].casefold()
        if (number not in {480, 576, 720, 1080, 1440, 2160, 4320}
                and followed_by != "p" and not 1900 <= number <= 2100):
            return number
    return None

def extract_episode_range(filename: str, show_name: str | None = None) -> tuple[int, int | None] | None:
    """Return the complete episode identity, preserving two-episode bundles."""
    stem = Path(filename).stem.replace("_", " ")
    x_range = re.search(r"\b\d{1,2}\s*x\s*(\d{1,4})\s*[-–—]\s*(\d{1,4})\b", stem, re.I)
    if x_range:
        first, last = (int(value) for value in x_range.groups())
        if last > first:
            return first, last
    for pattern in (
        r"\bs\d{1,2}\s*[._ -]*e\s*(\d{1,4})\s*(?:&|and|to|-)\s*(?:e\s*)?(\d{1,4})\b",
        r"\b(?:e|ep|episode)\s*[._ -]*(\d{1,4})\s*(?:&|and|to|-)\s*(?:e|ep|episode)?\s*(\d{1,4})\b",
        r"(?<!\d)(\d{1,4})\s*(?:&|and|to)\s*(?:e\s*)?(\d{1,4})(?!\d)",
    ):
        match = re.search(pattern, stem, re.I)
        if match:
            first, last = (int(value) for value in match.groups())
            if last > first:
                return first, last
    episode = extract_episode_number(filename, show_name)
    return (episode, None) if episode is not None else None

def cour_episode_range(folder: str) -> tuple[int, int] | None:
    match = COUR_EPISODE_RANGE_PATTERN.match(folder.strip())
    if not match:
        return None
    first, last = (int(value) for value in match.groups())
    return (first, last) if first <= last else None

def normalize_absolute_episode(number: int, limits: tuple[int, int] | None) -> int:
    if limits is None:
        return number
    first, last = limits
    if first <= number <= last:
        return number
    if first <= number - 366 <= last:
        return number - 366
    if 1 <= number <= last - first + 1:
        return first + number - 1
    return number

def looks_like_show_dir(directory: Path) -> bool:
    if season_number(directory.name) is not None: return False
    return any(path.is_file() and path.suffix.lower() in VIDEO_EXTENSIONS for path in directory.rglob("*"))

def discover_show_dirs(root: Path) -> list[Path]:
    """Mirror the renamer's one-or-two-level collection/show discovery."""
    top_level = [path for path in root.iterdir() if path.is_dir() and not path.name.startswith(".")]
    shows: list[Path] = []
    for directory in top_level:
        if directory.name == MANUAL_REVIEW_FOLDER: continue
        children = [path for path in directory.iterdir() if path.is_dir() and path.name != MANUAL_REVIEW_FOLDER]
        child_shows = [path for path in children if looks_like_show_dir(path)]
        if child_shows: shows.extend(child_shows)
        elif looks_like_show_dir(directory): shows.append(directory)
    return sorted(set(shows))

def normalise_for_match(value: str) -> str:
    """Match titles conservatively without punctuation or case differences."""
    decomposed = unicodedata.normalize("NFKD", value)
    return "".join(char for char in decomposed.casefold() if char.isalnum())

def infer_show_name(filename: str, is_movie: bool) -> str | None:
    """Conservatively infer a title from an unfiled collection-level video."""
    stem = Path(filename).stem
    without_tags = re.sub(r"\[[^]]*\]", " ", stem)
    marker = re.search(r"\b(?:s\d{1,2}\s*[._ -]*e|e|ep|episode)\s*[._ -]*\d+\b|(?:^|[._ -])\d{1,3}(?=[._ -]|$)", without_tags, re.I)
    title = without_tags[:marker.start()] if marker else (without_tags if is_movie else "")
    title = re.sub(r"\b(?:x26[45]|h\.?(?:26[45])|hevc|avc|aac|dual\s*audio|sub(?:bed)?|bd|web[ .-]?dl)\b", " ", title, flags=re.I)
    title = re.sub(r"\b(?:480|576|720|1080|1440|2160)p?\b", " ", title, flags=re.I)
    title = re.sub(r"[._]+", " ", title)
    title = re.sub(r"\s*[-–—:]\s*$", "", title).strip()
    if len(normalise_for_match(title)) < 3 or re.fullmatch(r"(?:s\d+|season\s*\d+)", title, re.I):
        return None
    return title.replace("/", "-").replace("\\", "-")

def discover_loose_media_files(root: Path) -> list[tuple[Path, Path]]:
    """Return videos dropped directly inside collection directories only."""
    files: list[tuple[Path, Path]] = []
    for collection in root.iterdir():
        if not collection.is_dir() or collection.name.startswith(".") or collection.name == MANUAL_REVIEW_FOLDER:
            continue
        for file_path in collection.iterdir():
            if file_path.is_file() and file_path.suffix.lower() in VIDEO_EXTENSIONS:
                files.append((file_path, collection))
    return sorted(files)

def parse_loose_media_file(file_path: Path, collection: Path) -> ParsedMedia:
    """Parse a collection-level intake file without assigning it to a folder."""
    return parse_loose_media_file_for_library(file_path, collection, "anime")

def parse_loose_media_file_for_library(file_path: Path, collection: Path,
                                       library_type: str) -> ParsedMedia:
    """Parse a collection-level file using the selected library's rules."""
    if library_type == "cartoons":
        return parse_cartoon_file(file_path, collection, loose=True)
    is_movie = library_type == "anime" and file_path.stat().st_size > MOVIE_SIZE_THRESHOLD
    children = [child for child in collection.iterdir() if child.is_dir() and child.name != MANUAL_REVIEW_FOLDER]
    file_key = normalise_for_match(file_path.stem)
    matches = [child for child in children if normalise_for_match(child.name)
               and normalise_for_match(child.name) in file_key]
    show_dir = max(matches, key=lambda child: len(normalise_for_match(child.name)), default=None)
    title = show_dir.name if show_dir else infer_show_name(file_path.name, is_movie)
    if title is None:
        return ParsedMedia("Unknown / Needs Review", None, None, None, is_movie, True,
                           "Could not confidently identify a title", False)
    absolute_numbering = library_type == "anime" and title in ABSOLUTE_NUMBERING_SHOWS
    if is_movie:
        return ParsedMedia(title, None, None, None, True, False, None, absolute_numbering)
    episode = extract_episode_range(file_path.name, title)
    if episode is None:
        return ParsedMedia(title, None, None, None, False, True,
                           "Could not confidently parse an episode number", absolute_numbering)
    start, end = episode
    season = season_number_in_filename(file_path.name)
    return ParsedMedia(title, None if absolute_numbering else season, start, end, False, False, None, absolute_numbering)

def parse_media_file(file_path: Path, anime_dir: Path,
                     library_type: str = "anime") -> ParsedMedia:
    """Parse an episode, keeping anime-specific movie and numbering rules scoped."""
    if library_type == "cartoons":
        return parse_cartoon_file(file_path, anime_dir)
    parent_folders = file_path.relative_to(anime_dir).parts[:-1]
    title = anime_dir.name.strip() or "Unknown / Needs Review"
    absolute_numbering = library_type == "anime" and title in ABSOLUTE_NUMBERING_SHOWS
    forced_movie = any((title, folder) in FORCE_MOVIE_FOLDERS for folder in parent_folders)
    seasons = [number for folder in parent_folders if (number := season_number_in_subfolder(folder)) is not None]
    movie_marker = MOVIE_MARKER_PATTERN.search(file_path.stem) is not None or any(
        MOVIE_MARKER_PATTERN.search(folder) is not None for folder in parent_folders)
    episode_identity = extract_episode_range(file_path.name, title)
    is_movie = library_type == "anime" and (title in FORCE_MOVIE_SHOWS or forced_movie or movie_marker or (
        title not in FORCE_EPISODE_SHOWS and not seasons and episode_identity is None
        and file_path.stat().st_size > MOVIE_SIZE_THRESHOLD
    ))
    if is_movie:
        return ParsedMedia(title, None, None, None, True, False, None, absolute_numbering)
    episode = episode_identity
    if episode is None:
        return ParsedMedia(title, None, None, None, False, True, "Could not confidently parse an episode number", absolute_numbering)
    episode_number, episode_end_number = episode
    if title == "Bleach; Thousand-Year Blood War":
        limits = next((value for folder in parent_folders if (value := cour_episode_range(folder))), None)
        episode_number = normalize_absolute_episode(episode_number, limits)
        if episode_end_number is not None:
            episode_end_number = normalize_absolute_episode(episode_end_number, limits)
    effective_season = season_number_in_filename(file_path.name) or (seasons[0] if seasons else None)
    # Absolute-numbered shows accept optional S## source tokens but persist
    # their canonical identity as E### only, avoiding season-token conflicts.
    if absolute_numbering: effective_season = None
    return ParsedMedia(title, effective_season, episode_number, episode_end_number, False, False, None, absolute_numbering)


MOVIE_NOISE_PATTERN = re.compile(
    r"\b(?:2160|1440|1080|720|576|480)p?\b|\b(?:4k|8k|uhd|hdr10?|hevc|h\.?265|x265|av1|avc|h\.?264|x264|"
    r"web[ ._-]?dl|webrip|bluray|blu[ ._-]?ray|bdrip|dvdrip|aac\d?(?:\.\d)?|dts(?:-hd)?|truehd|"
    r"atmos|ddp?\d?(?:\.\d)?|proper|repack|remastered|extended|limited|internal|multi(?:sub)?|"
    r"dual[ ._-]?audio|subbed|dubbed)\b", re.I)

def infer_movie_title(filename: str) -> str | None:
    """Remove common release labels while preserving a trailing year."""
    stem = Path(filename).stem
    stem = re.sub(r"\[\s*((?:19|20|21)\d{2})\s*\]", r"(\1)", stem)
    stem = re.sub(r"\[[^]]*\]|\{[^}]*\}", " ", stem)
    stem = MOVIE_NOISE_PATTERN.sub(" ", stem)
    stem = re.sub(r"\b(?:proper|repack|remux|limited|internal)\b", " ", stem, flags=re.I)
    stem = re.sub(r"[._]+", " ", stem)
    stem = re.sub(r"\s*[-–—]+\s*(?:YTS|RARBG)\s*$", " ", stem, flags=re.I)
    stem = re.sub(r"\s+", " ", stem).strip(" -–—:.")
    stem = re.sub(r"\s+((?:19|20|21)\d{2})$", r" (\1)", stem)
    if len(normalise_for_match(stem)) < 3:
        return None
    if re.fullmatch(r"(?:sample|trailer|featurette|extras?|unknown|video)", stem, re.I):
        return None
    return stem

def parse_movie_file(file_path: Path, library_root: Path, movie_dir: Path | None = None) -> ParsedMedia:
    """Parse a Movies-root file conservatively from its title folder or name."""
    title = movie_dir.name.strip() if movie_dir is not None and movie_dir != library_root else ""
    if title.casefold() == "movies":
        title = ""
    if title:
        confident = len(normalise_for_match(title)) >= 3 and title.casefold() not in {
            "movie", "movies", "film", "films", "unknown", "sample", "extras", "trailers"
        }
    else:
        title = infer_movie_title(file_path.name) or "Unknown / Needs Review"
        confident = title != "Unknown / Needs Review"
    return ParsedMedia(
        title, None, None, None, True, not confident,
        None if confident else "Could not confidently identify a movie title from its folder or filename",
        False,
    )


# A bare number can be part of a film title (Toy Story 5, Zootopia 2).
# Cartoons accepts both films/compilations and series, so only explicit episode
# notation or a season context permits the series parser's numeric fallback.
CARTOON_EPISODE_PATTERN = re.compile(
    r"\b(?:s\d{1,2}\s*[._ -]*e\s*\d{1,4}|(?:e|ep|episode|ova|special|sp)\s*[._ -]*\d{1,4})\b"
    r"|\b\d{1,2}\s*x\s*\d{1,4}\b", re.I)


def parse_cartoon_file(file_path: Path, title_dir: Path, *, loose: bool = False) -> ParsedMedia:
    """Classify Cartoons consistently for scanning and organization.

    Explicit episodes and season folders identify series. Other confidently
    named files are films or standalone compilations, independent of size.
    Season context without an identifiable episode is held for review.
    """
    folders = file_path.relative_to(title_dir).parts[:-1]
    seasons = [number for folder in folders
               if (number := season_number_in_subfolder(folder)) is not None]
    stem = file_path.stem.replace("_", " ")
    marker = CARTOON_EPISODE_PATTERN.search(stem)
    filename_season = season_number_in_filename(file_path.name)
    season = filename_season if filename_season is not None else (seasons[0] if seasons else None)
    # "Open Season 2" is a film title, not evidence of a series. A season
    # token in a filename needs an episode number; a season folder already
    # supplies the missing series context for a bare numbered file.
    episode = extract_episode_range(file_path.name, None if loose else title_dir.name)
    if marker or seasons:
        title = title_dir.name.strip()
        if loose:
            start = marker.start() if marker else None
            if start is None:
                season_marker = SEASON_IN_FILENAME_PATTERN.search(stem) or ORDINAL_SEASON_PATTERN.search(stem)
                start = season_marker.start() if season_marker else 0
            title = re.sub(r"\[[^]]*\]", " ", stem[:start])
            title = re.sub(r"[._]+", " ", title)
            title = re.sub(r"\s+", " ", title).strip(" -–—:[]")
        if len(normalise_for_match(title)) < 3:
            return ParsedMedia("Unknown / Needs Review", None, None, None, False, True,
                               "Could not confidently identify a series title", False)
        episode = extract_episode_range(file_path.name, title)
        if episode is None:
            return ParsedMedia(title, season,
                               None, None, False, True,
                               "Could not confidently parse an episode number", False)
        first, last = episode
        return ParsedMedia(title, season,
                           first, last, False, False, None, False)

    # infer_movie_title strips a file suffix. A directory's final dotted word
    # is part of its title, so supply a synthetic suffix for that call.
    candidate = file_path.name if loose else title_dir.name + ".mkv"
    title = infer_movie_title(candidate)
    if title is not None:
        title = re.sub(r"\(\s*\)", " ", title)
        title = re.sub(r"\s+", " ", title).strip(" -–—:.")
    if not title or len(normalise_for_match(title)) < 3:
        return ParsedMedia("Unknown / Needs Review", None, None, None, True, True,
                           "Could not confidently identify a film or compilation title", False)
    return ParsedMedia(title, None, None, None, True, False, None, False)

"""The anime detail page: hero metadata and its indexed episode grid."""
from __future__ import annotations

import json
import logging
import re
import threading
from collections import Counter
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from functools import partial
from pathlib import Path

from ..database.coverage import save_policy
from ..database.credits import CreditJob
from ..database.repository import is_unwatched_location
from ..library.summary import resolution_label
from ..media.player import CelluloidBackend, PlaybackSnapshot, PlayerBackend
from ..metadata.credit_sync import refresh_title
from ..presentation.cards import TitleCardData
from ..presentation.story_units import (
    EpisodeLayout,
    GroupKey,
    MOVIES_KEY,
    build_episode_layout,
    season_kinds,
    season_number,
)
from ..presentation.wording import ACTIONS
from ..presentation.watch_state import (Action, NextAction, detail_watch_line, next_action,
                                        resume_position_ms, season_totals)
from .card_grid import align_card_grid
from .credits import FullCredits, HeroCredits
from .library_background import (
    fetch_and_cache_details,
    fetch_episode_titles,
    run_in_daemon_thread,
    run_in_pool,
)
from .library_data import open_repository
from .library_format import format_size
from .library_gi import Adw, Gdk, GdkPixbuf, GLib, Gtk, Pango
from .library_images import ThumbnailBatch, backdrops, local_backdrop, posters
from .library_metadata import parse_show_metadata
from .library_style import (
    EPISODE_THUMB_HEIGHT,
    EPISODE_THUMB_WIDTH,
    HERO_POSTER_H,
    HERO_POSTER_W,
    install_detail_css,
)
from .library_widgets import HeroBackdrop
from .title_heading import TitleHeading, logo_source
from .year_correction import YearCorrectionDialog
from .file_coverage import FileCoverageDialog

logger = logging.getLogger(__name__)


Episode = Mapping[str, object]
# The thumbnail stretches to fill its tile, so this is only a floor. It must stay small enough
# for eight tiles per row: at the 1536px grid width each tile gets 172px.
_THUMB_MIN_WIDTH = min(EPISODE_THUMB_WIDTH, 160)
_CODEC_NAMES = {"h264": "H.264", "avc": "H.264", "hevc": "HEVC", "h265": "HEVC",
                "av1": "AV1", "vp9": "VP9", "mpeg4": "MPEG-4"}
def title_season(episode: Episode) -> int:
    """The season episode titles are requested under; an unnumbered season counts as 1."""
    return int(episode["season_number"]) if episode["season_number"] is not None else 1


def episode_title(episode: Episode) -> str:
    if episode["is_movie"]:
        return "Movie"
    if episode["needs_review"]:
        return "Needs review"
    number = int(episode["episode_number"] or 0)
    title = f"Episode {number:02d}"
    if episode["episode_end_number"] not in (None, number):
        title += f"–{int(episode['episode_end_number']):02d}"
    return title


def same_title(first: str, second: str) -> bool:
    """Compare titles without treating punctuation or spacing as meaningful."""
    def normalized(value: str) -> str:
        return "".join(char for char in value.casefold() if char.isalnum())
    return bool(normalized(first)) and normalized(first) == normalized(second)


def codec_badge(codec: str) -> str:
    return _CODEC_NAMES.get(codec.strip().casefold(), codec.upper())


def resolution_fact(width: object, height: object) -> str | None:
    """The usual name for a video size, so a cropped 1920x1040 file reads '1080p'.

    A file with only one dimension is treated as 16:9, as the index queries do.
    """
    if not width and not height:
        return None
    wide = int(width) if width else round(int(height) * 16 / 9)
    high = int(height) if height else round(int(width) * 9 / 16)
    return resolution_label(wide, high)


def collapse_repeated_title(text: str) -> str:
    """Turn 'Name (Name)' into 'Name', for when the Japanese title and Romaji are the same."""
    if text.endswith(")"):
        # Try every " (" because the name itself may hold brackets, such as "(2011)".
        for match in re.finditer(r" \(", text):
            first, second = text[:match.start()], text[match.end():-1]
            if first.strip().casefold() == second.strip().casefold():
                return first.strip()
    return text


def technical_specs(episode: Episode) -> dict[str, str]:
    """Normalize known media facts before comparing files with one another."""
    specs = {}
    if resolution := resolution_fact(episode.get("width"), episode.get("height")):
        specs["height"] = resolution
    for field in ("video_codec", "audio_codec"):
        if episode.get(field):
            specs[field] = codec_badge(str(episode[field]))
    return specs


def dominant_specs(episodes: Sequence[Episode]) -> dict[str, str]:
    """Return the most common known value per field; ties have no dominant value."""
    values = [technical_specs(episode) for episode in episodes]
    result = {}
    for field in ("height", "video_codec", "audio_codec"):
        counts = Counter(spec[field] for spec in values if field in spec)
        ranked = counts.most_common()
        if ranked and (len(ranked) == 1 or ranked[0][1] > ranked[1][1]):
            result[field] = ranked[0][0]
    return result


def _spec_order(value: str) -> tuple[int, int | str]:
    """Order tied values: resolutions from highest down, anything else alphabetically."""
    digits = value[:-1] if value.endswith("p") else ""
    return (0, -int(digits)) if digits.isdigit() else (1, value.casefold())


def summary_specs(episodes: Sequence[Episode]) -> dict[str, str]:
    """The hero line's value per field: the most common one, or every tied one ("H.264 / HEVC").

    Unlike dominant_specs, a tie is shown rather than omitted: a half-and-half library is
    exactly the case where the reader should see that the files differ.
    """
    values = [technical_specs(episode) for episode in episodes]
    result = {}
    for field in ("height", "video_codec", "audio_codec"):
        counts = Counter(spec[field] for spec in values if field in spec)
        if counts:
            top = max(counts.values())
            leaders = sorted((value for value, count in counts.items() if count == top),
                             key=_spec_order)
            result[field] = " / ".join(leaders)
    return result


def format_specs(specs: Mapping[str, str]) -> str:
    """'720p H.264 AAC', with a tied field in brackets: '720p (H.264 / HEVC) AAC'."""
    return " ".join(f"({specs[field]})" if " / " in specs[field] else specs[field]
                    for field in ("height", "video_codec", "audio_codec") if field in specs)


def dominant_specs_by_group(episodes: Sequence[Episode],
                            groups: Sequence[GroupKey]) -> dict[GroupKey, dict[str, str]]:
    """Each season's own baseline for hiding repeated facts on its episode cards.

    A group of one file has no norm of its own, so it uses the whole title's baseline and
    its card still shows what differs from the rest.
    """
    overall = dominant_specs(episodes)
    members: dict[GroupKey, list[Episode]] = {}
    for episode, group in zip(episodes, groups, strict=True):
        members.setdefault(group, []).append(episode)
    return {group: dominant_specs(items) if len(items) > 1 else overall
            for group, items in members.items()}


def duration_fact(seconds: object) -> str | None:
    if not seconds:
        return None
    minutes = round(float(seconds) / 60)
    hours, remaining = divmod(minutes, 60)
    return f"{hours}h {remaining}m" if hours else f"{minutes}m"


def episode_column_limit(count: int) -> int:
    """Keep the existing detail grid target: roughly two rows, between six and eight cols."""
    return min(8, max(6, (max(0, count) + 1) // 2))


def default_playback_episode(episodes: Sequence[Episode]) -> Episode | None:
    """Select the first existing file, preferring the Unwatched folder side.

    Folder placement is the only watched/unwatched distinction here: there is no
    per-episode completion state to infer from a title's single progress record.
    """
    candidates = sorted(episodes, key=lambda episode: (
        not is_unwatched_location(str(episode["location_id"])),
        season_number(episode), int(episode["episode_number"] or 0),
        str(episode["relative_path"]).casefold()))
    for episode in candidates:
        try:
            if (Path(str(episode["root_path"])) / str(episode["relative_path"])).is_file():
                return episode
        except OSError:
            # An offline or inaccessible location must not hide other playable files.
            continue
    return None


def episode_chips(episode: Episode, kinds: Mapping[int, str], multiple_seasons: bool,
                  folder_filter: str | None, named_by_selector: bool = False,
                  dominant: Mapping[str, str] | None = None) -> list[str]:
    chips: list[str] = []
    season = season_number(episode)
    # The unwatched side often holds only a later season, so name it there too.
    show_season = multiple_seasons or (folder_filter == "downloads" and season > 1)
    if season and show_season and not named_by_selector:
        chips.append(f"{kinds.get(season, 'Season')} {season}")
    for field, value in technical_specs(episode).items():
        if not dominant or dominant.get(field) != value:
            chips.append(value)
    if duration := duration_fact(episode.get("duration_seconds")):
        chips.append(duration)
    return chips


def show_season_heading(layout: EpisodeLayout) -> bool:
    """A lone Season 1 or movie needs no heading on either library side."""
    return layout.needs_selector or (
        len(layout.choices) == 1 and layout.choices[0][0] not in (1, MOVIES_KEY))


def backdrop_path(row: Mapping[str, object] | None) -> str | None:
    if row and row["status"] == "ok" and row["artwork_path"]:
        return str(row["artwork_path"])
    return None

class DetailHeroMixin:
    """Hero behaviour for AnimeDetailPage.

    The page provides database_path, on_open_tag, anime_id and _metadata_detail_generation.
    """

    def _build_hero(self) -> Gtk.Overlay:
        self._backdrop_identity: tuple[str, str] | None = None
        self._poster_fallback: str | None = None
        self._backdrop_generation = 0
        self._poster_generation = 0
        self.hero = Gtk.Overlay()
        self.hero.set_hexpand(True)
        self.hero.set_visible(False)
        self.hero_backdrop = HeroBackdrop(focal_x=0.5, focal_y=0.0)
        self.hero.set_child(self.hero_backdrop)
        self.hero_left_scrim = Gtk.Box(hexpand=True, vexpand=True)
        self.hero_left_scrim.add_css_class("hero-left-scrim")
        self.hero.add_overlay(self.hero_left_scrim)
        # Poster and text share a fixed-height block, independent of wrapped metadata.
        self.hero_poster = Gtk.Picture(content_fit=Gtk.ContentFit.COVER, overflow=Gtk.Overflow.HIDDEN,
                                       halign=Gtk.Align.START, valign=Gtk.Align.START,
                                       margin_end=24,
                                       margin_top=18, margin_bottom=18)
        self.hero_poster.set_size_request(HERO_POSTER_W, HERO_POSTER_H)
        self.hero_poster.add_css_class("hero-poster")
        self.hero_poster.set_visible(False)
        self._build_hero_info()
        self.hero_info_clamp = Adw.Clamp(maximum_size=1600, tightening_threshold=1600)
        self.hero_info_clamp.set_hexpand(True)
        self.hero_info_clamp.set_valign(Gtk.Align.END)
        self.hero_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=0, hexpand=True,
                                margin_start=32)
        self.hero_row.set_size_request(-1, 360)
        self.hero_row.append(self.hero_poster)
        self.hero_row.append(self.hero_info)
        self.hero_info_clamp.set_child(self.hero_row)
        self.hero.add_overlay(self.hero_info_clamp)
        self.hero.set_measure_overlay(self.hero_info_clamp, True)
        return self.hero

    def _build_hero_info(self) -> None:
        self.hero_info = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10,
                                 hexpand=True, halign=Gtk.Align.FILL, valign=Gtk.Align.FILL)
        self.hero_info.add_css_class("hero-info")
        self.detail_title = Gtk.Label(xalign=0, wrap=True, width_chars=1, max_width_chars=25,
                                      lines=2, ellipsize=Pango.EllipsizeMode.END)
        self.detail_title.add_css_class("hero-title")
        self.title_heading = TitleHeading(self.detail_title)
        self.hero_info.append(self.title_heading)
        self._season_totals = {}
        self._fact_summary = ""
        self._fact_size = ""
        self._fact_specs = ""
        self._fact_year: str | None = None
        self._fact_rating: float | None = None
        self.original_title = Gtk.Label(xalign=0, wrap=True, halign=Gtk.Align.START)
        self.original_title.add_css_class("show-original-title")
        self.original_title.add_css_class("hero-secondary")
        self.original_title.set_visible(False)
        self.hero_info.append(self.original_title)
        self.metadata_links = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=7,
                                      halign=Gtk.Align.START)
        self.hero_info.append(self.metadata_links)
        self.personal_rank_tag = Gtk.Label(xalign=0, halign=Gtk.Align.START)
        self.personal_rank_tag.add_css_class("personal-rank")
        self.personal_rank_tag.set_visible(False)
        self.personal_rank_tag.connect(
            "activate-link",
            lambda *_args: ((self.on_open_personal_favorites()
                             if self.on_open_personal_favorites else None), True)[1],
        )
        self._tag_headings = Gtk.SizeGroup(mode=Gtk.SizeGroupMode.HORIZONTAL)
        self.studio_chips = self._build_tag_bar("Studios")
        self.genre_chips = self._build_tag_bar("Genres")
        self.watch_line = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=7,
                                  hexpand=True, halign=Gtk.Align.START,
                                  valign=Gtk.Align.CENTER)
        self.watch_tag = Gtk.Label(halign=Gtk.Align.START)
        self.watch_tag.add_css_class("hero-watch-state")
        self.progress_label = Gtk.Label(xalign=0, wrap=True, halign=Gtk.Align.START)
        self.progress_label.add_css_class("hero-secondary")
        self.playback_status = Gtk.Label(xalign=0, wrap=True, hexpand=True,
                                         halign=Gtk.Align.START)
        self.playback_status.add_css_class("hero-status")
        self.watch_line.append(self.watch_tag)
        self.watch_line.append(self.progress_label)
        self.watch_line.append(self.playback_status)
        self._credit_job = None
        self._credit_dialog = None
        self._staff = ()
        self._staff_status = "unsupported"
        self.hero_spacer = HeroCredits(self._open_person, self._full_credits, self._tag_headings,
                                       row_spacing=self.hero_info.get_spacing())
        self.hero_info.append(self.hero_spacer)
        self.playback_actions = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=0,
                                        halign=Gtk.Align.START, valign=Gtk.Align.CENTER)
        self.playback_actions.add_css_class("hero-playback-actions")
        self.resume_button = Gtk.Button(label="Play", halign=Gtk.Align.START)
        self.resume_button.add_css_class("hero-watch-button")
        self.resume_button.connect("clicked", self._primary_playback)
        self.playback_actions.append(self.resume_button)
        self.secondary_button = Gtk.MenuButton(icon_name="pan-down-symbolic",
                                               tooltip_text="More playback actions")
        self.secondary_button.add_css_class("hero-playback-more")
        self.secondary_button.set_visible(False)
        self.secondary_popover = Gtk.Popover(autohide=True)
        self.secondary_menu = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        self.secondary_menu.add_css_class("hero-playback-menu")
        self.secondary_popover.set_child(self.secondary_menu)
        self.secondary_button.set_popover(self.secondary_popover)
        self.playback_actions.append(self.secondary_button)
        # The watch state sits beside the action it describes, at the foot of the hero.
        self.hero_action_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=14,
                                       hexpand=True, halign=Gtk.Align.FILL)
        self.hero_action_row.append(self.playback_actions)
        self.hero_action_row.append(self.watch_line)
        # A title can have files on both sides; the page shows one, so name both and let
        # the reader switch. Hidden unless both sides have files.
        self._syncing_side = False
        self.side_switch = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, halign=Gtk.Align.END,
                                   valign=Gtk.Align.CENTER)
        self.side_switch.add_css_class("linked")
        self.watched_side_button = Gtk.ToggleButton(label="Watched")
        self.unwatched_side_button = Gtk.ToggleButton(label="Unwatched")
        self.unwatched_side_button.set_group(self.watched_side_button)
        for button, side in ((self.watched_side_button, "watched"),
                             (self.unwatched_side_button, "downloads")):
            button.connect("toggled", self._on_side_toggled, side)
            self.side_switch.append(button)
        self.side_switch.set_visible(False)
        self.hero_action_row.append(self.side_switch)
        self.hero_info.append(self.hero_action_row)

    def _build_tag_bar(self, caption: str) -> Gtk.Widget:
        row = Gtk.Box(spacing=12, visible=False)
        row.add_css_class("hero-tag-row")
        heading = Gtk.Label(label=caption, xalign=0, width_chars=7, valign=Gtk.Align.START)
        heading.add_css_class("hero-tag-heading")
        self._tag_headings.add_widget(heading)
        row.append(heading)
        if hasattr(Adw, "WrapBox"):
            links = Adw.WrapBox(child_spacing=12, line_spacing=4)
        else:
            links = Gtk.Box(spacing=12)
        links.update_property([Gtk.AccessibleProperty.LABEL], [caption])
        row.append(links)
        self.hero_info.append(row)
        return links

    # Artwork

    def _reset_hero(self) -> None:
        self._backdrop_identity = None
        self._poster_fallback = None
        self._show_backdrop(None)
        self._show_hero_poster(None)
        self.hero.set_visible(False)

    def refresh_backdrop(self) -> None:
        """Refresh only the cached hero art, without resetting episode scroll position."""
        if self._backdrop_identity is None:
            return
        with open_repository(self.database_path) as repository:
            row = repository.metadata_backdrop(*self._backdrop_identity)
        self._show_title_backdrop(row)
        self.hero.set_visible(True)

    def _show_title_backdrop(self, row: Mapping[str, object] | None) -> None:
        frame = row.get("local_frame") if row else None
        if not frame:
            self._show_backdrop(backdrop_path(row))
            return
        self._show_backdrop(self._poster_fallback)
        generation = self._backdrop_generation

        def ready(path):
            if generation == self._backdrop_generation:
                self._show_backdrop(str(path))

        run_in_pool(lambda: local_backdrop(frame, Path(row["artwork_path"])), ready, "Local backdrop")

    def _show_backdrop(self, path: str | None) -> None:
        """Show the art at path. Art already on screen stays until its replacement is ready."""
        self._backdrop_generation += 1
        generation = self._backdrop_generation

        def apply(texture: Gdk.Texture | None) -> None:
            if generation == self._backdrop_generation:
                self.hero_backdrop.set_texture(texture)
                self._set_hero_on_art(texture is not None)

        if path is None:
            apply(None)
            return
        self.hero_backdrop.reserve()
        backdrops.load_async(path, apply)

    def _show_hero_poster(self, path: str | None) -> None:
        self._poster_generation += 1
        generation = self._poster_generation

        def set_space(shown: bool) -> None:
            self.hero_poster.set_visible(shown)
            self.hero_info.set_margin_start(0 if shown else 8)

        def apply(texture: Gdk.Texture | None) -> None:
            if generation == self._poster_generation:
                self.hero_poster.set_paintable(texture)
                set_space(texture is not None)

        self.hero_poster.set_paintable(None)
        set_space(path is not None)  # keep the poster's place while it decodes
        if path is not None:
            posters.load_async(path, apply)

    def _set_hero_on_art(self, on_art: bool) -> None:
        """Scrims and white text apply only while a backdrop is behind the hero."""
        self.hero_left_scrim.set_visible(on_art)
        if on_art:
            self.hero_info.add_css_class("hero-on-art")
        else:
            self.hero_info.remove_css_class("hero-on-art")

    # Text and tags

    def _set_show_metadata(self, payload: Mapping[str, object] | None, title: str,
                           anime: Mapping[str, object] | None = None,
                           unwatched: bool = False) -> None:
        show = parse_show_metadata(payload, title,
                                   anime.get("year") if anime is not None else None)
        self.detail_title.set_label(show.english_title)
        self.title_heading.set_tooltip_text(show.english_title)
        self.title_heading.logo.set_alternative_text(show.english_title)
        self._season_totals = season_totals(payload)
        rank = anime.get("personal_rank") if anime is not None else None
        if isinstance(rank, int):
            self.personal_rank_tag.set_markup(
                f'<a href="personal-favorites">Personal Top #{rank}</a>')
            self.personal_rank_tag.set_visible(True)
        else:
            self.personal_rank_tag.set_visible(False)
        original_title = collapse_repeated_title(show.original_title or "")
        self.original_title.set_label(original_title)
        self.original_title.set_visible(bool(original_title) and not same_title(original_title, show.english_title))
        self._set_tag_bar(self.genre_chips, "genre", show.genres)
        self._set_tag_bar(self.studio_chips, "studio", show.studios)
        if anime is not None:
            self._fact_summary = TitleCardData.from_record(anime).content_summary
            self._fact_size = format_size(int(anime["total_size"] or 0))
        else:
            self._fact_summary = self._fact_size = ""
        correction = anime.get("year_correction") if anime is not None else None
        self._set_metadata_links(str(correction) if correction is not None else show.year, show.score)
        self.hero.set_visible(True)

    def _show_side_switch(self, counts: Mapping[str, int] | None, current: str | None) -> None:
        """Show "Watched N | Unwatched M" when the title has files on both sides."""
        watched = int((counts or {}).get("watched", 0))
        unwatched = int((counts or {}).get("downloads", 0))
        both = watched > 0 and unwatched > 0
        self.side_switch.set_visible(both)
        if not both:
            return
        self._syncing_side = True
        try:
            self.watched_side_button.set_label(f"Watched {watched}")
            self.unwatched_side_button.set_label(f"Unwatched {unwatched}")
            (self.unwatched_side_button if current == "downloads"
             else self.watched_side_button).set_active(True)
        finally:
            self._syncing_side = False

    def _on_side_toggled(self, button: Gtk.ToggleButton, side: str) -> None:
        if self._syncing_side or not button.get_active():
            return
        if self.on_switch_side and self.anime_id is not None:
            self.on_switch_side(self.anime_id, side)

    def _set_metadata_links(self, year: str | None, score: float | None) -> None:
        while child := self.metadata_links.get_first_child():
            self.metadata_links.remove(child)
        rating = f"{score:.1f}" if score is not None else None
        self._fact_year, self._fact_rating = year, score
        if year:
            self._append_metadata_link(year, f"Show all titles from {year}", ("year", year))
        if year and rating:
            self._append_fact_separator()
        if rating:
            # The rating page also receives this title, to highlight it among the results.
            self._append_metadata_link(f"★ {rating}", f"Show all titles rated {rating}",
                                       ("rating", rating, self.anime_id))
        for fact in (self._fact_summary, self._fact_size, self._fact_specs):
            if fact:
                self._append_fact_separator()
                label = Gtk.Label(label=fact, xalign=0, halign=Gtk.Align.START,
                                  ellipsize=Pango.EllipsizeMode.END)
                label.add_css_class("hero-meta")
                self.metadata_links.append(label)
        if self.personal_rank_tag.get_visible():
            self._append_fact_separator()
            self.metadata_links.append(self.personal_rank_tag)
        self.metadata_links.set_visible(bool(self.metadata_links.get_first_child()))

    def _append_fact_separator(self) -> None:
        separator = Gtk.Label(label="|")
        separator.add_css_class("hero-fact-separator")
        self.metadata_links.append(separator)

    def _append_metadata_link(self, label: str, tooltip: str,
                              tag_arguments: tuple[object, ...]) -> None:
        button = Gtk.Button(label=label, halign=Gtk.Align.START)
        for css_class in ("flat", "metadata-link", "hero-meta"):
            button.add_css_class(css_class)
        if tag_arguments[0] == "rating":
            button.add_css_class("rating-link")
        button.set_tooltip_text(tooltip)
        if self.on_open_tag:
            button.connect("clicked", lambda _button: self.on_open_tag(*tag_arguments))
        else:
            button.set_sensitive(False)
        self.metadata_links.append(button)

    def _set_tag_bar(self, links: Gtk.Widget, tag_type: str, names: list[str]) -> None:
        while child := links.get_first_child():
            links.remove(child)
        for name in names:
            button = Gtk.Button(label=name)
            button.add_css_class("show-tag-link")
            button.add_css_class("flat")
            button.set_tooltip_text(f"Show {tag_type}: {name}")
            link_label = button.get_child()
            link_label.set_ellipsize(Pango.EllipsizeMode.END)
            motion = Gtk.EventControllerMotion()

            def underline(_controller, _x, _y, *, item=button, child=link_label, text=name):
                item.set_cursor(Gdk.Cursor.new_from_name("pointer", None))
                child.set_markup(f"<u>{GLib.markup_escape_text(text, -1)}</u>")

            def clear_underline(_controller, *, item=button, child=link_label, text=name):
                item.set_cursor(None)
                child.set_text(text)

            motion.connect("enter", underline)
            motion.connect("leave", clear_underline)
            button.add_controller(motion)
            if self.on_open_tag:
                button.connect("clicked", lambda _button, value=name: self.on_open_tag(tag_type, value))
            else:
                button.set_sensitive(False)
            links.append(button)
        links.get_parent().set_visible(bool(names))

    def _load_metadata_details_async(self, anime_id: int, generation: int,
                                     anime: Mapping[str, object], provider: str,
                                     provider_id: str, unwatched: bool) -> None:
        """Upgrade a search result to full detail data."""
        database_path = self.database_path
        kind = str(anime.get("kind") or "series")

        def apply(details: dict[str, object]) -> None:
            if self.anime_id == anime_id and self._metadata_detail_generation == generation:
                self._set_show_metadata(details, str(anime["title"]), anime, unwatched)
                if self._next_action and self._next_action.kind in {"finished", "finished_next", "unplayed"}:
                    self._show_saved_progress()

        run_in_pool(lambda: fetch_and_cache_details(database_path, provider, provider_id, kind),
                    apply, "Metadata detail fetch")

class EpisodeTile:
    """The widgets for one episode. Its thumbnail is only requested once the tile is shown."""

    def __init__(self, episode: Mapping[str, object], group: GroupKey, chips: Sequence[str],
                 on_play: Callable[[], None]) -> None:
        self.group = group
        self.media_file_id = int(episode["media_file_id"])
        self.flow_child: Gtk.FlowBoxChild | None = None
        self._media_path = Path(str(episode["root_path"])) / str(episode["relative_path"])
        duration = episode["duration_seconds"]
        self._duration_seconds = float(duration) if duration else None
        self._thumbnail_requested = False
        self._thumbnail_shown = False
        self.on_play = on_play

        self.widget = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0,
                              hexpand=True, valign=Gtk.Align.FILL)
        self.widget.add_css_class("episode-tile")
        thumbnail = self._build_thumbnail()
        self.widget.append(thumbnail)

        content = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2, hexpand=True)
        content.add_css_class("episode-tile-body")
        info = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4, hexpand=True)
        self.title_label = self._build_title(episode_title(episode))
        info.append(self.title_label)
        info.append(self._build_chips(chips))
        content.append(info)
        content.append(self._build_actions(episode, on_play))
        self.widget.append(content)

        raw_path = str(self._media_path)
        for widget in (self.widget, self.title_label, thumbnail):
            widget.set_tooltip_text(raw_path)

    def _build_thumbnail(self) -> Gtk.Overlay:
        self._placeholder = Gtk.CenterBox(width_request=_THUMB_MIN_WIDTH,
                                          height_request=EPISODE_THUMB_HEIGHT, hexpand=True)
        self._placeholder.add_css_class("episode-thumbnail-placeholder")
        icon = Gtk.Image.new_from_icon_name("video-x-generic-symbolic")
        icon.set_pixel_size(28)
        self._placeholder.set_center_widget(icon)
        self._picture = Gtk.Picture(width_request=_THUMB_MIN_WIDTH,
                                    height_request=EPISODE_THUMB_HEIGHT, hexpand=True,
                                    content_fit=Gtk.ContentFit.COVER, can_shrink=True)
        self._picture.add_css_class("episode-thumbnail")
        overlay = Gtk.Overlay()
        overlay.set_size_request(_THUMB_MIN_WIDTH, EPISODE_THUMB_HEIGHT)
        overlay.set_hexpand(True)
        overlay.set_child(self._placeholder)
        overlay.add_overlay(self._picture)
        return overlay

    def request_thumbnail(self, batch: ThumbnailBatch) -> None:
        if not self._thumbnail_requested:
            self._thumbnail_requested = True
            batch.request(self._media_path, self._duration_seconds, self._show_thumbnail)

    def forget_pending_thumbnail(self) -> None:
        """Allow a new request if the earlier one was cancelled before it finished."""
        self._thumbnail_requested = self._thumbnail_shown

    def _show_thumbnail(self, pixbuf: GdkPixbuf.Pixbuf) -> None:
        self._thumbnail_shown = True
        self._picture.set_paintable(Gdk.Texture.new_for_pixbuf(pixbuf))
        self._placeholder.set_visible(False)

    @staticmethod
    def _build_title(text: str) -> Gtk.Label:
        label = Gtk.Label(label=text, xalign=0, wrap=True, hexpand=True)
        # These set the card's natural width, which decides FlowBox's column count.
        label.set_width_chars(14)
        label.set_max_width_chars(14)
        label.set_wrap_mode(Pango.WrapMode.WORD_CHAR)
        label.set_lines(2)
        label.set_yalign(0)
        label.set_ellipsize(Pango.EllipsizeMode.END)
        label.add_css_class("episode-title")
        return label

    @staticmethod
    def _build_chips(chips: Sequence[str]) -> Gtk.Box:
        box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=2)
        for text in chips:
            chip = Gtk.Label(label=text)
            chip.add_css_class("episode-chip")
            box.append(chip)
        return box

    def _build_actions(self, episode: Mapping[str, object],
                       on_play: Callable[[], None]) -> Gtk.Box:
        actions = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8,
                          hexpand=True, valign=Gtk.Align.CENTER)
        needs_review = bool(episode["needs_review"])
        self.state_label = Gtk.Label(label="Needs review" if needs_review else "",
                                     xalign=0, hexpand=True)
        self.state_label.add_css_class("episode-state")
        self.state_label.set_visible(needs_review)
        actions.append(self.state_label)
        play_button = Gtk.Button(
            icon_name="media-playback-start-symbolic",
            tooltip_text="Play in Celluloid · " + str(episode["relative_path"]),
            valign=Gtk.Align.CENTER,
        )
        play_button.connect("clicked", lambda _button: on_play())
        for css_class in ("circular", "flat", "episode-play"):
            play_button.add_css_class(css_class)
        actions.append(play_button)
        return actions

@dataclass
class _TitleData:
    """Everything show_anime() reads from the database."""

    anime: Mapping[str, object] | None
    episodes: Sequence[Mapping[str, object]]
    backdrop: Mapping[str, object] | None = None
    metadata_source: Mapping[str, object] | None = None
    metadata: Mapping[str, object] | None = None
    progress: Mapping[str, object] | None = None
    resume_episode: Mapping[str, object] | None = None
    watch_files: Sequence[Mapping[str, object]] = ()
    side_counts: Mapping[str, int] | None = None
    credit_job: CreditJob | None = None
    staff: tuple[dict, ...] = ()
    staff_status: str = "unsupported"
    credits_due: bool = False


def _payload(metadata: Mapping[str, object] | None) -> dict[str, object] | None:
    if metadata is None or not metadata["payload_json"]:
        return None
    try:
        payload = json.loads(metadata["payload_json"])
    except (TypeError, ValueError):
        return None
    return payload if isinstance(payload, dict) else None


class AnimeDetailPage(Gtk.Box, DetailHeroMixin):
    """A cached title summary followed by its indexed files."""

    def __init__(self, database_path: Path, library_root: Path, on_back: Callable[[], None],
                 on_open_tag: Callable[..., None] | None = None,
                 player_backend: PlayerBackend | None = None,
                 on_open_personal_favorites: Callable[[], None] | None = None,
                 on_mark_watched: Callable[[int], None] | None = None,
                 on_switch_side: Callable[[int, str], None] | None = None,
                 on_add_to_collection: Callable[[tuple[str, str]], None] | None = None) -> None:
        super().__init__(orientation=Gtk.Orientation.VERTICAL)
        install_detail_css()
        self.database_path, self.library_root, self.on_back = database_path, library_root, on_back
        self.on_open_tag = on_open_tag
        self.on_switch_side = on_switch_side
        self.on_open_personal_favorites = on_open_personal_favorites
        self.on_mark_watched = on_mark_watched
        self.on_add_to_collection = on_add_to_collection
        self.location_id = "default"
        self.folder_filter: str | None = None
        self.player_backend = player_backend or CelluloidBackend()
        self.anime_id: int | None = None
        self.favorite = False
        self.watching = False
        self.watching_identity = None
        self._playback_lock = threading.Lock()
        self._playback_sessions: dict[tuple[tuple[str, str], int], object] = {}
        self._active_playback_key: tuple[tuple[str, str], int] | None = None
        self._pending_launch: tuple[tuple[str, str], str] | None = None
        self._saved_progress = None
        self._resume_episode = None
        self._default_episode = None
        self._watch_files = ()
        self._next_action: NextAction | None = None
        self._playback_snapshot = getattr(self.player_backend, "snapshot", PlaybackSnapshot())
        self._window_active = True
        self._episode_metadata_generation = 0
        self._metadata_detail_generation = 0
        self._episode_title_labels: dict[tuple[int, int], list[Gtk.Label]] = {}
        self._episode_state_labels: dict[int, Gtk.Label] = {}
        self._episode_selector_values: list[GroupKey] = []
        self._episode_tiles: list[EpisodeTile] = []
        self._episode_selection_by_title: dict[int, GroupKey] = {}
        self._updating_episode_selector = False
        self._thumbnails = ThumbnailBatch()
        # Without this, quitting would wait for every queued ffmpeg job to finish.
        self.connect("unrealize", lambda _page: self._thumbnails.cancel())
        self.connect("realize", lambda _page: self._resume_thumbnails())

        toolbar = Adw.ToolbarView()
        toolbar.set_extend_content_to_top_edge(True)
        toolbar.set_top_bar_style(Adw.ToolbarStyle.FLAT)
        toolbar.add_top_bar(self._build_header())
        toolbar.set_content(self._build_content())
        self.append(toolbar)

    def _build_header(self) -> Adw.HeaderBar:
        header = Adw.HeaderBar()
        header.set_show_start_title_buttons(False)
        header.set_show_end_title_buttons(False)
        header.set_show_title(False)
        back_button = self._build_header_button("go-previous-symbolic", "Back to Library")
        back_button.connect("clicked", lambda _button: self.on_back())
        header.pack_start(back_button)
        self.window_title = Adw.WindowTitle(title="", subtitle="")
        header.set_title_widget(self.window_title)
        self.favorite_button = self._build_header_button("non-starred-symbolic", "Add to Favorites")
        self.favorite_button.connect("clicked", self._toggle_favorite)
        header.pack_end(self.favorite_button)
        self.watching_button = Gtk.Button(label=ACTIONS["add_to_watching"])
        self.watching_button.add_css_class("show-detail-control")
        self.watching_button.connect("clicked", self._toggle_watching)
        header.pack_end(self.watching_button)
        self.mark_watched_button = Gtk.Button(label="Mark as Watched…",
                                              tooltip_text="Review moving this title's Unwatched files into Watched")
        self.mark_watched_button.add_css_class("show-detail-control")
        self.mark_watched_button.set_visible(False)
        self.mark_watched_button.connect("clicked", self._mark_as_watched)
        header.pack_end(self.mark_watched_button)
        self.collection_menu_button = Gtk.MenuButton(icon_name="view-more-symbolic",
                                                     tooltip_text="More title actions")
        self.collection_menu_button.add_css_class("show-detail-control")
        self.collection_menu_button.add_css_class("circular")
        self.collection_menu = Gtk.Popover()
        collection_actions = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4,
                                     margin_top=6, margin_bottom=6,
                                     margin_start=6, margin_end=6)
        self.add_to_collection_button = Gtk.Button(label="Add to collection…")
        self.add_to_collection_button.connect("clicked", self._add_to_collection)
        collection_actions.append(self.add_to_collection_button)
        self.credits_button = Gtk.Button(label="Full Credits")
        self.credits_button.connect("clicked", self._full_credits)
        collection_actions.append(self.credits_button)
        self.correct_year_button = Gtk.Button(label="Correct release year…")
        self.correct_year_button.connect("clicked", self._correct_year)
        collection_actions.append(self.correct_year_button)
        self.file_coverage_button = Gtk.Button(label="Episode coverage…")
        self.file_coverage_button.connect("clicked", self._show_file_coverage)
        collection_actions.append(self.file_coverage_button)
        self.collection_menu.set_child(collection_actions)
        self.collection_menu_button.set_popover(self.collection_menu)
        header.pack_end(self.collection_menu_button)
        return header

    def _add_to_collection(self, _button: Gtk.Button) -> None:
        self.collection_menu.popdown()
        if self.watching_identity is not None and self.on_add_to_collection is not None:
            self.on_add_to_collection(self.watching_identity)

    def _open_person(self, person_id):
        if self.on_open_tag:
            self.on_open_tag("person", str(person_id))

    def _full_credits(self, *_args):
        self.collection_menu.popdown()
        dialog = FullCredits(self.window_title.get_title(), self._open_person)
        self._credit_dialog = dialog
        dialog.update(self._staff, self._staff_status)

        def closed(*_):
            if self._credit_dialog is dialog:
                self._credit_dialog = None

        dialog.connect("closed", closed)
        dialog.present(self)

    def refresh_credit_rows(self, job):
        if not job or self._credit_job != job:
            return
        with open_repository(self.database_path) as repo:
            if repo.credit_job(job.library, job.key, job.kind) != job:
                return
            self._staff = repo.title_credits(job)
            self._staff_status = repo.credit_state(job)["status"]
        self.hero_spacer.set_credits(job.library, self._staff)
        if self._credit_dialog:
            self._credit_dialog.update(self._staff, self._staff_status)

    def _load_credits(self, data: _TitleData):
        job = self._credit_job = data.credit_job
        if not job:
            return
        self._staff, self._staff_status = data.staff, data.staff_status
        self.hero_spacer.set_credits(job.library, self._staff)
        if not data.credits_due:
            return
        path = self.database_path

        def preview():
            GLib.idle_add(self.refresh_credit_rows, job)

        def finished(status):
            if self._credit_job != job:
                return
            self.refresh_credit_rows(job)
            if status == "credential":
                self._staff_status = status
                if self._credit_dialog:
                    self._credit_dialog.update(self._staff, status)

        run_in_daemon_thread(lambda: refresh_title(path, job, preview), finished, "Title credits")

    def _correct_year(self, _button: Gtk.Button) -> None:
        self.collection_menu.popdown()
        identity, title_id = self.watching_identity, self.anime_id
        if identity is None or title_id is None:
            return
        with open_repository(self.database_path) as repository:
            correction = repository.year_correction(*identity)

        def save(year: int | None) -> None:
            if self.watching_identity != identity or self.anime_id != title_id:
                raise ValueError("The displayed title has changed. Open the editor again.")
            with open_repository(self.database_path) as repository:
                row = repository.connection.execute(
                    "SELECT library_type,title_key FROM titles WHERE title_id=?", (title_id,)).fetchone()
                if row is None or tuple(row) != identity:
                    raise ValueError("The title is no longer in the library.")
                repository.set_year_correction(*identity, year)
            self.show_anime(title_id, self.folder_filter)

        YearCorrectionDialog(self.window_title.get_title(), correction, save).present(self)

    def _show_file_coverage(self, _button: Gtk.Button) -> None:
        self.collection_menu.popdown()
        identity, title_id = self.watching_identity, self.anime_id
        if self._coverage is None or not identity or title_id is None:
            return

        def save(policy):
            if self.watching_identity != identity or self.anime_id != title_id:
                raise ValueError("The displayed title has changed. Open the editor again.")
            with open_repository(self.database_path) as repository:
                save_policy(repository, title_id, identity, policy)
            self.show_anime(title_id, self.folder_filter)

        FileCoverageDialog(self.window_title.get_title(), self._coverage, identity[0], save).present(self)

    def _mark_as_watched(self, _button: Gtk.Button) -> None:
        if self.anime_id is not None and self.on_mark_watched is not None:
            self.on_mark_watched(self.anime_id)

    @staticmethod
    def _build_header_button(icon_name: str, tooltip: str) -> Gtk.Button:
        button = Gtk.Button(icon_name=icon_name, tooltip_text=tooltip)
        for css_class in ("circular", "osd", "show-detail-control"):
            button.add_css_class(css_class)
        return button

    def _build_content(self) -> Gtk.ScrolledWindow:
        self.scroll_content = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        self.scroll_content.set_hexpand(True)
        self.scroll_content.add_css_class("detail-page")
        self.scroll_content.append(self._build_hero())
        self.detail_clamp = Adw.Clamp(maximum_size=1600, tightening_threshold=1600)
        self.detail_clamp.set_child(self._build_body())
        self.scroll_content.append(self.detail_clamp)
        self.scroll = Gtk.ScrolledWindow(vexpand=True, hscrollbar_policy=Gtk.PolicyType.NEVER)
        self.scroll.set_child(self.scroll_content)
        return self.scroll

    def _build_body(self) -> Gtk.Box:
        body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12,
                       margin_top=12, margin_start=32, margin_end=32, margin_bottom=16)
        self.detail_body = body
        self._coverage = None
        self.coverage_summary = Gtk.Button(halign=Gtk.Align.START, visible=False)
        self.coverage_summary.add_css_class("flat")
        self.coverage_summary.connect("clicked", self._show_file_coverage)
        body.append(self.coverage_summary)
        self.episodes_heading = Gtk.DropDown(model=Gtk.StringList.new([]))
        self.episodes_heading.add_css_class("episode-season-selector")
        self.episodes_heading.set_halign(Gtk.Align.START)
        self.episodes_heading.set_hexpand(False)
        self.episodes_heading.set_size_request(260, -1)
        self.episodes_heading.connect("notify::selected", self._on_episode_season_changed)
        self.episodes_heading.set_visible(False)
        body.append(self.episodes_heading)
        self.episode_group_label = Gtk.Label(xalign=0, wrap=True, visible=False)
        self.episode_group_label.add_css_class("episode-season-selector")
        body.append(self.episode_group_label)
        self.episodes = Gtk.FlowBox(
            selection_mode=Gtk.SelectionMode.NONE,
            min_children_per_line=1,
            max_children_per_line=6,
            row_spacing=16,
            column_spacing=16,
            homogeneous=True,
            halign=Gtk.Align.FILL,
            hexpand=True,
            valign=Gtk.Align.START,
        )
        self.episodes.add_css_class("episode-grid")
        align_card_grid(self.episodes)
        self.episodes.set_activate_on_single_click(True)
        self.episodes.connect("child-activated", self._on_episode_activated)
        body.append(self.episodes)
        return body

    # Showing a title

    def show_anime(self, anime_id: int, folder_filter: str | None = None) -> None:
        if anime_id != self.anime_id:
            self.scroll.get_vadjustment().set_value(0)
        self.anime_id = anime_id
        self.folder_filter = folder_filter
        self._reset_view()
        data = self._read_title(anime_id, folder_filter)
        self.favorite_button.set_sensitive(data.anime is not None)
        self.watching_button.set_sensitive(data.anime is not None)
        if data.anime is None:
            self.window_title.set_title("Title not found")
            self._set_playback_status("This title is no longer present in the library index.")
            self.favorite = False
            self.watching = False
            self._update_watching_button()
            self._update_favorite_button()
            return
        self._show_header(data)
        self.watching_identity = (str(data.anime["library_type"]), str(data.anime["title_key"]))
        self.collection_menu_button.set_visible(True)
        self._coverage = data.anime.get("coverage")
        if self._coverage:
            self.file_coverage_button.set_visible(True)
            self.coverage_summary.set_label(f"Episode coverage  ·  {self._coverage.summary}  ›")
            self.coverage_summary.set_tooltip_text(self._coverage.tooltip or self._coverage.note)
            self.coverage_summary.set_visible(True)
        self.add_to_collection_button.set_visible(
            data.anime["library_type"] in {"movies", "cartoons"}
            and str(data.anime["kind"]) == "movie"
            and self.on_add_to_collection is not None)
        self.watching = bool(data.anime["watching"])
        self._update_watching_button()
        self.favorite = bool(data.anime["favorite"])
        self._update_favorite_button()
        self._populate_episodes(data.episodes, folder_filter)
        self._show_side_switch(data.side_counts, folder_filter)
        self.mark_watched_button.set_visible(folder_filter == "downloads" and bool(data.episodes)
                                             and self.on_mark_watched is not None)
        self._default_episode = default_playback_episode(data.episodes)
        self._saved_progress, self._resume_episode = data.progress, data.resume_episode
        self._watch_files = data.watch_files
        self._show_saved_progress()
        self.playback_state_changed(getattr(self.player_backend, "snapshot", PlaybackSnapshot()))
        self._load_credits(data)
        self._request_episode_titles(data, anime_id)

    def _reset_view(self) -> None:
        self._coverage = None
        self.coverage_summary.set_visible(False)
        self.file_coverage_button.set_visible(False)
        self._credit_job = None
        self._staff = ()
        self._staff_status = "unsupported"
        self.hero_spacer.set_credits(None, [])
        if self._credit_dialog:
            self._credit_dialog.close()
            self._credit_dialog = None
        self._metadata_detail_generation += 1
        self._episode_metadata_generation += 1
        self._thumbnails.cancel()
        self._thumbnails = ThumbnailBatch()
        self._episode_title_labels.clear()
        self._episode_state_labels.clear()
        self._episode_tiles.clear()
        self.episodes_heading.set_visible(False)
        self.episode_group_label.set_visible(False)
        self._reset_hero()
        self.title_heading.set_source(None)
        self._set_playback_status("")
        self._saved_progress = self._resume_episode = None
        self._default_episode = None
        self._watch_files = ()
        self._next_action = None
        self.watching_identity = None
        self.collection_menu_button.set_visible(False)
        self.mark_watched_button.set_visible(False)
        self._fact_summary = self._fact_size = self._fact_specs = ""
        self._fact_year, self._fact_rating = None, None
        self.side_switch.set_visible(False)
        self.personal_rank_tag.set_visible(False)
        self._set_metadata_links(None, None)
        self._show_saved_progress()
        while child := self.episodes.get_first_child():
            self.episodes.remove(child)

    def _read_title(self, anime_id: int, folder_filter: str | None) -> _TitleData:
        with open_repository(self.database_path) as repository:
            anime = repository.anime_detail(anime_id, self.location_id, folder_filter)
            episodes = repository.anime_episodes(anime_id, self.location_id, folder_filter)
            if anime is None:
                return _TitleData(None, episodes)
            identity = (anime["library_type"], anime["title_key"])
            anime["year_correction"] = repository.year_correction(*identity)
            backdrop = repository.metadata_backdrop(*identity)
            source = (repository.metadata_override(*identity)
                      or repository.metadata_match(*identity))
            if source is None and backdrop and backdrop["tmdb_id"] and backdrop["tmdb_kind"]:
                source = {"provider": "tmdb", "provider_id": str(backdrop["tmdb_id"])}
            metadata = (repository.cached_metadata(source["provider"], source["provider_id"])
                        if source is not None else None)
            watch_files, progress = repository.watch_state_data(*identity, verify_files=False)
            resume_episode = None
            if progress and progress.get("available") and progress.get("media_file_id") is not None:
                resume_episode = next((episode for episode in watch_files
                                       if episode["media_file_id"] == progress["media_file_id"]), None)
            side_counts = repository.title_side_counts(anime_id)
            job = repository.credit_job(*identity, anime["kind"])
            staff = tuple(repository.title_credits(job))
            status = repository.credit_state(job)["status"]
            due = repository.credits_due(job)
        return _TitleData(anime, episodes, backdrop, source, metadata, progress, resume_episode,
                          watch_files, side_counts, job, staff, status, due)

    def _show_header(self, data: _TitleData) -> None:
        anime = data.anime
        self.window_title.set_title(anime["title"])
        self._backdrop_identity = (str(anime["library_type"]), str(anime["title_key"]))
        poster_path = (anime.get("artwork_path")
                       or (data.metadata["artwork_path"] if data.metadata is not None else None))
        self._poster_fallback = str(poster_path) if poster_path else None
        self._show_title_backdrop(data.backdrop)
        self._show_hero_poster(self._poster_fallback)
        payload = _payload(data.metadata)
        unwatched = bool(data.episodes) and all(
            is_unwatched_location(str(episode["location_id"])) for episode in data.episodes)
        self._set_show_metadata(payload, str(anime["title"]), anime, unwatched)
        source = data.metadata_source
        # A series-wide logo can obscure the sequel number. Keep the matched title.
        logo = logo_source(source, data.backdrop, anime.get("kind"))
        self.title_heading.set_source(None if data.backdrop and data.backdrop.get("tmdb_season") else logo)
        if source is not None and not (payload and payload.get("seru_details_cached")):
            self._load_metadata_details_async(
                self.anime_id, self._metadata_detail_generation, anime,
                str(source["provider"]), str(source["provider_id"]), unwatched,
            )

    # Episodes

    def _populate_episodes(self, episodes: Sequence[Mapping[str, object]],
                           folder_filter: str | None) -> None:
        single_movie = len(episodes) == 1 and bool(episodes[0]["is_movie"])
        layout = None if single_movie else build_episode_layout(episodes)
        facts = [format_specs(summary_specs(episodes))]
        if single_movie and (duration := duration_fact(episodes[0].get("duration_seconds"))):
            facts.append(duration)
        spec_line = " ".join(fact for fact in facts if fact)
        if spec_line and layout is not None and len(set(layout.groups)) > 1:
            # The line covers every season on this page, not just the one in the selector.
            spec_line = f"All seasons: {spec_line}"
        self._fact_specs = spec_line
        self._set_metadata_links(self._fact_year, self._fact_rating)
        self.episode_group_label.set_visible(False)
        if layout is None:
            self._configure_episode_selector([], 0)
            self.episodes_heading.set_visible(False)
            return
        baselines = dominant_specs_by_group(episodes, layout.groups)
        self._configure_episode_selector(layout.choices, layout.default_index(
            self._episode_selection_by_title.get(self.anime_id)))
        kinds = season_kinds(episodes)
        multiple_seasons = len({season_number(episode)
                                for episode in episodes if not episode["is_movie"]}) > 1
        # Aim for two rows so a typical season fits without scrolling; FlowBox still
        # falls back to fewer columns when the window is too narrow.
        self.episodes.set_max_children_per_line(episode_column_limit(len(episodes)))
        heading = show_season_heading(layout)
        for episode, group in zip(episodes, layout.groups, strict=True):
            # When the heading already says "Season 3", the tiles need not repeat it.
            named = heading and group == season_number(episode)
            self._add_episode_tile(episode, group, episode_chips(
                episode, kinds, multiple_seasons, folder_filter, named, baselines[group]))
        self.episodes_heading.set_visible(layout.needs_selector)
        if heading and not layout.needs_selector:
            self.episode_group_label.set_label(layout.choices[0][1])
            self.episode_group_label.set_visible(True)
        self._apply_episode_selection()

    def _add_episode_tile(self, episode: Mapping[str, object], group: GroupKey,
                          chips: list[str]) -> None:
        episode_id = int(episode["episode_id"])
        play = partial(self._play_episode, None, episode_id, str(episode["relative_path"]),
                       str(episode["location_id"]), str(episode["root_path"]),
                       int(episode["media_file_id"]))
        tile = EpisodeTile(episode, group, chips, play)
        self._episode_state_labels[episode_id] = tile.state_label
        if not episode["is_movie"] and not episode["needs_review"]:
            key = (title_season(episode), int(episode["episode_number"] or 0))
            self._episode_title_labels.setdefault(key, []).append(tile.title_label)
        self.episodes.append(tile.widget)
        flow_child = self.episodes.get_last_child()
        if isinstance(flow_child, Gtk.FlowBoxChild):
            flow_child.set_halign(Gtk.Align.FILL)
            flow_child.set_hexpand(True)
            tile.flow_child = flow_child
            self._episode_tiles.append(tile)

    def _on_episode_activated(self, _box: Gtk.FlowBox, child: Gtk.FlowBoxChild) -> None:
        for tile in self._episode_tiles:
            if tile.flow_child is child:
                tile.on_play()
                break

    def _configure_episode_selector(self, choices: list[tuple[GroupKey, str]],
                                    selected: int) -> None:
        self._episode_selector_values = [key for key, _label in choices]
        self._updating_episode_selector = True
        self.episodes_heading.set_model(Gtk.StringList.new([label for _key, label in choices]))
        if choices:
            self.episodes_heading.set_selected(selected)
        self._updating_episode_selector = False

    def _selected_group(self) -> GroupKey | None:
        selected = self.episodes_heading.get_selected()
        if selected < len(self._episode_selector_values):
            return self._episode_selector_values[selected]
        return None

    def focus_episode(self, media_file_id: int) -> bool:
        """Open the matching group and bring the episode into view without playing it."""
        tile = next((t for t in self._episode_tiles if t.media_file_id == media_file_id), None)
        if tile is None:
            return False
        if tile.group in self._episode_selector_values:
            self.episodes_heading.set_selected(self._episode_selector_values.index(tile.group))

        def after_layout(_widget, _clock):
            if tile in self._episode_tiles and tile.flow_child.get_visible():
                tile.flow_child.grab_focus()
                ok, bounds = tile.flow_child.compute_bounds(self.scroll_content)
                if ok:
                    self.scroll.get_vadjustment().set_value(max(0, bounds.get_y() - 60))
            return GLib.SOURCE_REMOVE

        # Wait for the selected group's visibility and allocation to settle.
        def wait_for_frame(_widget, _clock):
            self.add_tick_callback(after_layout)
            return GLib.SOURCE_REMOVE

        self.add_tick_callback(wait_for_frame)
        return True

    def _on_episode_season_changed(self, _dropdown: Gtk.DropDown, _pspec: object) -> None:
        if self._updating_episode_selector:
            return
        key = self._selected_group()
        if key is not None and self.anime_id is not None:
            self._episode_selection_by_title[self.anime_id] = key
        self._apply_episode_selection()

    def _apply_episode_selection(self) -> None:
        key = self._selected_group()
        for tile in self._episode_tiles:
            visible = key is None or key == tile.group
            tile.flow_child.set_visible(visible)
            if visible:
                tile.request_thumbnail(self._thumbnails)

    def _resume_thumbnails(self) -> None:
        """Pick up again if the page was taken out of the window and then put back."""
        if not self._thumbnails.cancelled:
            return
        self._thumbnails = ThumbnailBatch()
        for tile in self._episode_tiles:
            tile.forget_pending_thumbnail()
        self._apply_episode_selection()

    def _request_episode_titles(self, data: _TitleData, anime_id: int) -> None:
        backdrop = data.backdrop
        if not (backdrop and backdrop["tmdb_kind"] == "tv" and backdrop["tmdb_id"]):
            return
        seasons = {title_season(episode)
                   for episode in data.episodes
                   if not episode["is_movie"] and episode["episode_number"] is not None}
        if not seasons:
            return
        tmdb_id = int(backdrop["tmdb_id"])
        generation = self._episode_metadata_generation
        season_one = backdrop.get("tmdb_season", 1)
        run_in_daemon_thread(lambda: fetch_episode_titles(tmdb_id, seasons, season_one),
                             partial(self._apply_episode_titles, anime_id, generation),
                             "Episode title fetch")

    def _apply_episode_titles(self, anime_id: int, generation: int,
                              names: dict[tuple[int, int], str]) -> None:
        if self.anime_id != anime_id or self._episode_metadata_generation != generation:
            return
        for key, labels in self._episode_title_labels.items():
            if name := names.get(key):
                for label in labels:
                    full_title = f"{key[1]}. {name}"
                    label.set_label(full_title)
                    # Long names are cut off at two lines, so hovering shows the whole one.
                    path = label.get_tooltip_text()
                    label.set_tooltip_text(f"{full_title}\n{path}" if path else full_title)

    # Actions

    def _update_watching_button(self) -> None:
        label = ACTIONS["remove_from_watching"] if self.watching else ACTIONS["add_to_watching"]
        self.watching_button.set_label(label)
        self.watching_button.set_tooltip_text(label)

    def _toggle_watching(self, _button: Gtk.Button) -> None:
        root = self.get_root()
        if self.anime_id is not None and hasattr(root, "toggle_title_watching"):
            root.toggle_title_watching(self.anime_id, self.watching_identity)

    def _update_favorite_button(self) -> None:
        self.favorite_button.set_icon_name(
            "starred-symbolic" if self.favorite else "non-starred-symbolic")
        self.favorite_button.set_tooltip_text(
            ACTIONS["remove_from_favorites"] if self.favorite else ACTIONS["add_to_favorites"])

    def _toggle_favorite(self, _button: Gtk.Button) -> None:
        if self.anime_id is None:
            return
        favorite = not self.favorite
        try:
            with open_repository(self.database_path) as repository:
                repository.set_favorite(self.anime_id, favorite)
        except Exception as error:  # e.g. the database is locked during a scan
            logger.warning("Could not update Favorites", exc_info=True)
            self._set_playback_status(f"Could not update Favorites: {error}")
            return
        self.favorite = favorite
        self._update_favorite_button()

    def _set_playback_status(self, message: str) -> None:
        self.playback_status.set_label(message)
        self.playback_status.set_visible(bool(message))
        self._rebuild_watch_line()

    def set_window_active(self, active: bool) -> None:
        self._window_active = bool(active)
        self._show_saved_progress()

    def playback_state_changed(self, snapshot: PlaybackSnapshot) -> None:
        """Reflect the shared session through the same pure action used by other pages."""
        if self._pending_launch is not None:
            identity, expected_path = self._pending_launch
            snapshot_path = str(snapshot.media_path) if snapshot.media_path is not None else None
            try:
                snapshot_identity = tuple(snapshot.title_ref) if snapshot.title_ref is not None else None
            except TypeError:
                snapshot_identity = None
            if snapshot_identity == identity and snapshot_path == expected_path:
                if snapshot.state == "none":
                    # Celluloid acknowledges loadfile before mpv reports file-loaded.
                    # Keep the Play control hidden during that transition.
                    return
                self._pending_launch = None
            elif snapshot.state != "none" or snapshot.media_path is None:
                self._pending_launch = None
        self._playback_snapshot = snapshot
        self._show_saved_progress()

    def _show_saved_progress(self) -> None:
        if self.watching_identity and self.anime_id is not None:
            title = {"library_type": self.watching_identity[0], "title_key": self.watching_identity[1]}
            while True:
                action = next_action(title, self._watch_files, self._saved_progress,
                                     self._playback_snapshot, window_active=self._window_active)
                candidate = action.primary.file if action.primary is not None else None
                if candidate is None or candidate.get("available") is False:
                    self._next_action = action
                    break
                path = Path(str(candidate["root_path"])) / str(candidate["relative_path"])
                try:
                    available = path.is_file()
                except OSError:
                    available = False
                if available:
                    self._next_action = action
                    break
                self._watch_files = tuple(
                    {**file, "available": False} if file is candidate else file
                    for file in self._watch_files
                )
        else:
            self._next_action = None
        action = self._next_action
        if action is None:
            self.resume_button.set_visible(False)
            self.secondary_button.set_visible(False)
            self.playback_actions.set_visible(False)
            self.watch_tag.set_label("")
            self.progress_label.set_label("")
            self._set_playback_status("")
            self._rebuild_watch_line()
            return
        tag, detail, status = detail_watch_line(action, self._watch_files, self._season_totals)
        self.watch_tag.set_label(tag)
        self.progress_label.set_label(detail)
        self.progress_label.set_visible(bool(detail))
        self._set_playback_status(status)
        self.resume_button.set_visible(action.primary is not None)
        if action.primary is not None:
            self.resume_button.set_label(action.primary.label)
        self.resume_button.set_sensitive(action.primary is not None and action.primary.file is not None)
        self._set_secondary_actions(action.secondary)

    def _rebuild_watch_line(self) -> None:
        while child := self.watch_line.get_first_child():
            self.watch_line.remove(child)
        widgets = [widget for widget in (self.watch_tag, self.progress_label, self.playback_status)
                   if widget.get_label()]
        for index, widget in enumerate(widgets):
            if index:
                separator = Gtk.Label(label="|")
                separator.add_css_class("hero-fact-separator")
                self.watch_line.append(separator)
            self.watch_line.append(widget)
        self.watch_line.set_visible(bool(widgets))

    def _set_secondary_actions(self, actions: Sequence[Action]) -> None:
        while child := self.secondary_menu.get_first_child():
            self.secondary_menu.remove(child)
        visible_actions = []
        for action in actions:
            if action.file is None:
                continue
            path = Path(str(action.file["root_path"])) / str(action.file["relative_path"])
            try:
                available = path.is_file()
            except OSError:
                available = False
            if available:
                visible_actions.append(action)
        for action in visible_actions:
            button = Gtk.Button(label=action.label, halign=Gtk.Align.FILL, hexpand=True)
            button.add_css_class("flat")
            button.get_child().set_xalign(0)
            button.connect("clicked", lambda _button, choice=action:
                           self._secondary_playback(choice))
            self.secondary_menu.append(button)
        has_actions = bool(visible_actions)
        self.secondary_button.set_visible(has_actions)
        self.playback_actions.set_visible(bool(self.resume_button.get_visible()) or has_actions)
        if has_actions:
            self.playback_actions.add_css_class("linked")
        else:
            self.playback_actions.remove_css_class("linked")

    def _can_resume_playback(self) -> bool:
        return bool(self._next_action and self._next_action.primary
                    and self._next_action.primary.kind in {"continue", "resume"})

    def _primary_playback(self, button: Gtk.Button) -> None:
        action = self._next_action.primary if self._next_action else None
        if action is not None:
            self._perform_playback_action(action)

    def _secondary_playback(self, action) -> None:
        self.secondary_popover.popdown()
        self._perform_playback_action(action)

    def _perform_playback_action(self, action) -> None:
        if action.file is None:
            return
        if action.warning:
            identity = self.watching_identity
            dialog = Adw.AlertDialog.new("Skip missing episodes?", f"{action.warning}\n{action.label}?")
            dialog.add_response("cancel", "Cancel")
            dialog.add_response("play", "Play anyway")
            dialog.set_close_response("cancel")
            dialog.set_default_response("cancel")

            def respond(_dialog, response):
                current = self._next_action
                if (response == "play" and self.watching_identity == identity and current
                        and action in (current.primary, *current.secondary)):
                    self._play_file(action.file)

            dialog.connect("response", respond)
            dialog.present(self)
            return
        if action.kind == "start_over":
            self._play_file(action.file, restart=True)
            return
        resume_ms = 0
        if action.kind in {"continue", "resume"}:
            title = {"identity": self.watching_identity}
            resume_ms = resume_position_ms(title, action.file, self._saved_progress,
                                           self._playback_snapshot)
        self._play_file(action.file, resume_ms=resume_ms)

    def _resume_playback(self, _button: Gtk.Button) -> None:
        self._primary_playback(self.resume_button)

    def _play_file(self, episode: Mapping[str, object], *, resume_ms: int = 0,
                   restart: bool = False) -> None:
        indexed_token = tuple(episode.get(key) for key in ('device_id', 'inode', 'file_size', 'modified_ns'))
        self._play_episode(None, int(episode["episode_id"]), str(episode["relative_path"]),
                           str(episode["location_id"]), str(episode["root_path"]),
                           int(episode["media_file_id"]), resume_ms=resume_ms, restart=restart,
                           expected_token=indexed_token if all(value is not None for value in indexed_token) else None)

    def _play_episode(self, _button: Gtk.Button | None, episode_id: int, relative_path: str,
                      media_location_id: str, root_path: str, media_file_id: int,
                      *, resume_ms: int = 0, expected_token: tuple | None = None,
                      restart: bool = False) -> None:
        """Launch in Celluloid, then record the launch only after it starts."""
        if self.anime_id is None or self.watching_identity is None:
            return
        media_path = Path(root_path) / relative_path
        title_id, identity = self.anime_id, self.watching_identity
        try:
            stat = media_path.stat()
            token = (stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns)
        except OSError as error:
            self._set_playback_status(f"Could not open the media file: {error}")
            return
        if expected_token is not None and token != expected_token:
            self._set_playback_status("This media file has changed. Refresh the library and try again.")
            return
        playback_key = (identity, media_file_id)
        with self._playback_lock:
            previous_session = self._playback_sessions.get(playback_key)
            previous_active_key = self._active_playback_key
            session = object()
            self._playback_sessions[playback_key] = session
            self._active_playback_key = playback_key

        def show_error(message: str) -> None:
            def apply():
                with self._playback_lock:
                    current = (self._playback_sessions.get(playback_key) is session
                               and self._active_playback_key == playback_key)
                if current and self.watching_identity == identity:
                    self._set_playback_status(message)
                return GLib.SOURCE_REMOVE
            GLib.idle_add(apply)

        def save_progress(position_ms: int, duration_ms: int | None, completed: bool) -> None:
            try:
                # CelluloidBackend serializes the outgoing flush before swapping callbacks.
                # Simpler test/legacy backends need the per-item generation guard instead.
                with self._playback_lock:
                    if (self._playback_sessions.get(playback_key) is not session
                            and not getattr(self.player_backend, "serializes_progress_callbacks", False)):
                        return
                    with open_repository(self.database_path) as repository:
                        repository.set_title_progress(title_id, media_file_id, position_ms=position_ms,
                                                      duration_ms=duration_ms, completed=completed,
                                                      expected_identity=identity,
                                                      expected_file=(media_location_id, relative_path),
                                                      expected_token=token)
                        progress = repository.title_progress(*identity)
            except Exception as error:
                logger.warning("Could not save playback progress", exc_info=True)
                show_error(f"Could not save playback progress: {error}")
                raise

            def apply():
                with self._playback_lock:
                    current = (self._playback_sessions.get(playback_key) is session
                               and self._active_playback_key == playback_key)
                if current and self.watching_identity == identity:
                    self._saved_progress = progress
                    self._resume_episode = {"episode_id": episode_id, "relative_path": relative_path,
                                            "location_id": media_location_id, "root_path": root_path,
                                            "media_file_id": media_file_id}
                    self._show_saved_progress()
                return GLib.SOURCE_REMOVE
            GLib.idle_add(apply)

        try:
            self.player_backend.launch(media_path, resume_ms=resume_ms, on_progress=save_progress,
                                       on_error=lambda message: show_error(f"Playback progress unavailable: {message}"),
                                       title_ref=identity, episode_ref=episode_id,
                                       **({"restart": True} if restart else {}))
        except OSError as error:
            with self._playback_lock:
                if self._playback_sessions.get(playback_key) is session:
                    if previous_session is None:
                        self._playback_sessions.pop(playback_key, None)
                    else:
                        self._playback_sessions[playback_key] = previous_session
                    self._active_playback_key = previous_active_key
            self._set_playback_status(f"Could not start Celluloid: {error}")
            return
        self._pending_launch = (identity, str(media_path))
        self._playback_snapshot = PlaybackSnapshot("playing", media_path, identity, episode_id)
        self._show_saved_progress()
        try:
            with open_repository(self.database_path) as repository:
                repository.record_launch(title_id, episode_id, media_location_id,
                                         media_file_id=media_file_id, expected_identity=identity)
        except Exception as error:
            logger.warning("Could not record the launch", exc_info=True)
            self._set_playback_status(
                f"Playback started, but launch history was not saved: {error}"
            )
            return
        self._show_saved_progress()

"""Asynchronously loaded, all-library recommendations and saved-item playback."""
from __future__ import annotations

from ..presentation.cards import TitleCardData
from ..presentation.watch_state import next_action
from ..database.recommendations import home_pick, playable_on_side

import weakref
from pathlib import Path
from typing import Callable

import gi

gi.require_version("Adw", "1")
gi.require_version("Gtk", "4.0")
from gi.repository import Adw, Gdk, GLib, Gtk, Pango

from ..config.settings import LIBRARY_LABELS, LIBRARY_TYPES, Settings
from .library import format_size
from ..presentation.wording import (ACTIONS, DESTINATIONS, UP_NEXT,
                                    home_review_status, home_unwatched_status)
from ..presentation.waiting import home_favorites_with_waiting
from .library_cards import (personal_favorite_card, personal_rank_link, poster_card,
                            poster_only_card)
from .page_header import PageHeader
from .library_style import install_detail_css
from .dashboard_tasks import dashboard_task
from .discovery import RecentGrid, episode_card, recent_card
from .library_images import ThumbnailBatch
from .continue_card import ContinueCard
from .home_sections import HomeSectionsDialog
from .home_feature import FEATURE_HEIGHT, home_continue

# Home fills the available width with a page inset and only clamps on
# very wide displays. The threshold sits just under the maximum because Adw.Clamp eases
# the child's width in from the threshold, so a low threshold would narrow it early.
CONTENT_MAX_WIDTH = 2400
CONTENT_TIGHTEN_AT = 2200

# Section titles and their notes differ in font size; aligning baselines (not box
# bottoms) puts the note on the same line as the title text.
_BASELINE = getattr(Gtk.Align, "BASELINE_FILL", Gtk.Align.BASELINE)

RECENT_LIMIT = 15
TOP_RATED_LIMIT = 12
# Every section header is at least as tall as a button (34px), so a row whose arrows are
# hidden lines up with one that shows them, and two sections placed side by side share a baseline.
HEADER_HEIGHT = 34
PICK_POSTER_W, PICK_POSTER_H = 112, 168
RECENT_SIDES: tuple[tuple[str, str | None], ...] = (
    ("Any", None), ("Watched", "watched"), ("Unwatched", "downloads"),
)
PICK_SIDES: tuple[tuple[str, str], ...] = (
    ("Unwatched", "downloads"), ("Watched", "watched"), ("Any", "preferred"),
)

# Short names for the one-line summary: (singular, plural)
_SUMMARY_NAMES = {
    "anime": ("anime", "anime"),
    "tv": ("show", "shows"),
    "movies": ("movie", "movies"),
    "cartoons": ("cartoon", "cartoons"),
}
_PICK_LIBRARY_NAMES = {
    "anime": "Anime",
    "tv": "TV Show",
    "movies": "Movie",
    "cartoons": "Cartoon",
}

# Shared dashboard surfaces and named categorical colors.
_HOME_CSS = b"""
.arrival-badge {
    background-color: @accent_bg_color; color: @accent_fg_color;
    padding: 3px 8px; border-radius: 8px; font-size: 0.8em; font-weight: 700;
}
.arrival-play { opacity: 0; transition: opacity 120ms ease; }
.arrival-tile:hover .arrival-play, .arrival-tile:focus-within .arrival-play { opacity: 1; }
.home-greeting { font-size: 2em; font-weight: 800; }
.home-section-title { font-size: 1.4em; font-weight: 700; }
.home-pick-meta { font-size: 0.95em; }
.home-pick-facts { font-size: 1em; }
.home-pick-title { font-size: 1.6em; font-weight: 700; }
flowbox.home-flow > flowboxchild { padding: 0; }
.home-tile { padding: 12px 14px; }
.home-tile-label { font-size: 0.9em; font-weight: 600; }
.home-tile-value { font-size: 1.6em; font-weight: 800; }
.home-tile-sub { font-size: 0.9em; }
.home-panel { padding: 14px 16px; }
.home-panel-title { font-size: 1.1em; font-weight: 700; }
.continue-on-art { color: white; text-shadow: 0 1px 3px black; background-color: alpha(black, 0.60); border-radius: 4px; padding: 2px 6px; }
.home-chart-bar { background-color: alpha(@blue_3, 0.55); border-radius: 4px 4px 0 0; }
.home-chart-bar.peak { background-color: @blue_3; }
.home-segment-bar { border-radius: 5px; }
.home-legend-dot { min-width: 10px; min-height: 10px; border-radius: 999px; }
.home-seg-0 { background-color: @blue_3; }
.home-seg-1 { background-color: @green_3; }
.home-seg-2 { background-color: @orange_3; }
.home-seg-3 { background-color: @purple_3; }
.home-seg-4 { background-color: @light_5; }
.home-seg-5 { background-color: @red_3; }
.home-seg-muted { background-color: alpha(currentColor, 0.38); }
"""
_HOME_CSS_INSTALLED = False


def _install_home_css() -> None:
    global _HOME_CSS_INSTALLED
    if _HOME_CSS_INSTALLED:
        return
    display = Gdk.Display.get_default()
    if display is None:
        return
    provider = Gtk.CssProvider()
    provider.load_from_data(_HOME_CSS)
    Gtk.StyleContext.add_provider_for_display(display, provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
    _HOME_CSS_INSTALLED = True


def media_label(row: object) -> str:
    """Create a concise episode or movie label from an indexed row."""
    if row["is_movie"]:
        return "Movie"
    number = row["episode_number"]
    label = f"Episode {number:03d}" if number is not None else "Episode"
    if row["season_number"] is not None:
        label = f"Season {row['season_number']} · {label}"
    if number is not None and row["episode_end_number"] is not None:
        label += f"–{row['episode_end_number']:03d}"
    return label


def _plural(count: int, singular: str, plural: str) -> str:
    return f"{count:,} {singular if count == 1 else plural}"


def _runtime_label(seconds: float | None) -> str | None:
    if seconds is None or seconds <= 0:
        return None
    minutes = round(seconds / 60)
    hours, minutes = divmod(minutes, 60)
    return f"{hours}h {minutes}m" if hours else f"{minutes}m"


def _dominant_label(values: dict[str, int], order: tuple[str, ...] = ()) -> str | None:
    if not values:
        return None
    return min(values, key=lambda key: (-values[key], order.index(key) if key in order else len(order), key))


def _weakly(method: Callable[..., object]) -> Callable[..., object]:
    """A signal handler that calls a bound method without keeping its owner alive."""
    target = weakref.WeakMethod(method)

    def handler(*args: object) -> object:
        bound = target()
        return bound(*args) if bound is not None else False

    return handler


def _identity(card):
    return card["library_type"], card["title_key"]


def _feature_index(cards, preferred):
    return next((i for i, card in enumerate(cards) if _identity(card) == preferred), 0)


def _same_tiles(widgets, cards):
    """Playback state and index IDs may change without invalidating the artwork."""
    fields = ("library_type", "title_key", "title", "artwork_path", "backdrop_path", "feature_info")
    return len(widgets) == len(cards) and all(
        all(widget.card.get(key) == card.get(key) for key in fields)
        for widget, card in zip(widgets, cards))


class PosterRow(Gtk.Box):
    """A titled row of poster cards that scrolls sideways, with previous/next buttons.

    A mouse wheel over the row scrolls the *page* (Shift+wheel scrolls the row), so a row never
    traps the wheel. Touchpads keep their native scrolling.
    """

    def __init__(self, title: str, page_scroll: Gtk.ScrolledWindow) -> None:
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        self._page_scroll = page_scroll
        self._animation: Adw.TimedAnimation | None = None
        self._arrow_tick = 0

        self.header = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        self.header.set_size_request(-1, HEADER_HEIGHT)
        self.title_label = Gtk.Label(label=title, xalign=0, valign=_BASELINE)
        self.title_label.add_css_class("home-section-title")
        self.header.append(self.title_label)
        self.note_label = Gtk.Label(xalign=0, hexpand=True, valign=_BASELINE,
                                    ellipsize=Pango.EllipsizeMode.END)
        self.note_label.add_css_class("dim-label")
        self.note_label.add_css_class("caption")
        self.header.append(self.note_label)
        self.extras = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        self.extras.set_visible(False)
        self.previous = Gtk.Button(icon_name="go-previous-symbolic", tooltip_text="Scroll left")
        self.next = Gtk.Button(icon_name="go-next-symbolic", tooltip_text="Scroll right")
        # These handlers hang off the row's own children. Holding the row strongly would
        # make a cycle Python cannot collect, so a removed row and its cards never freed.
        scroll_by = _weakly(self._scroll_by)
        for button, direction in ((self.previous, -1), (self.next, 1)):
            button.add_css_class("flat")
            button.add_css_class("circular")
            button.connect("clicked", lambda _button, d=direction: scroll_by(d))
            self.header.append(button)
        self.append(self.header)
        self.append(self.extras)

        self.scroller = Gtk.ScrolledWindow(
            hscrollbar_policy=Gtk.PolicyType.EXTERNAL, vscrollbar_policy=Gtk.PolicyType.NEVER,
            propagate_natural_height=True, hexpand=True,
        )
        self.strip = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=16, margin_bottom=4)
        self.scroller.set_child(self.strip)
        self.append(self.scroller)

        adjustment = self.scroller.get_hadjustment()
        update_arrows = _weakly(self._update_arrows)
        # "changed" alone can fire before the row has its final size, which left rows
        # with many cards (To Watch) without arrows. The property notifications track
        # the real upper bound and page size, so the arrows always settle correctly.
        for signal in ("changed", "value-changed", "notify::upper", "notify::page-size"):
            adjustment.connect(signal, update_arrows)

        wheel = Gtk.EventControllerScroll.new(Gtk.EventControllerScrollFlags.VERTICAL)
        wheel.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
        wheel.connect("scroll", _weakly(self._on_wheel))
        self.add_controller(wheel)

    def set_note(self, text: str) -> None:
        self.note_label.set_label(text)

    def replace_tiles(self, tiles):
        while child := self.strip.get_first_child():
            self.strip.remove(child)
        for tile in tiles:
            self.strip.append(tile)
        self.scroller.get_hadjustment().set_value(0)
        self._update_arrows()
        self._refresh_arrows_after_layout()

    def set_cards(self, cards: list[dict[str, object]], on_open: Callable[[int], None],
                  on_open_personal_favorites: Callable[[], None] | None = None, *,
                  include_size: bool = False) -> None:
        self.replace_tiles(poster_card(card, on_open, on_open_personal_favorites, include_size=include_size)
                           for card in cards)

    def _refresh_arrows_after_layout(self) -> None:
        """Update the arrows again on the first frames after the row gets its real size.

        Signal handlers can run before the row is laid out (page size still 0), which
        hides the arrows for good on rows whose layout settles late. Frame-clock ticks
        only run while the row is on screen, so this costs nothing when it is hidden.
        """
        if self._arrow_tick:
            return
        row = weakref.ref(self)
        frames_left = [60]

        def tick(_widget: Gtk.Widget, _clock: Gdk.FrameClock) -> bool:
            target = row()
            if target is None:
                return GLib.SOURCE_REMOVE
            frames_left[0] -= 1
            laid_out = target.scroller.get_hadjustment().get_page_size() > 0
            if laid_out or frames_left[0] <= 0:
                target._arrow_tick = 0
                target._update_arrows()
                return GLib.SOURCE_REMOVE
            return GLib.SOURCE_CONTINUE

        self._arrow_tick = self.scroller.add_tick_callback(tick)

    def _update_arrows(self, *_args: object) -> None:
        adjustment = self.scroller.get_hadjustment()
        room = adjustment.get_upper() - adjustment.get_page_size()
        self.previous.set_sensitive(adjustment.get_value() > 1)
        self.next.set_sensitive(adjustment.get_value() < room - 1)
        overflow = room > 1
        self.previous.set_visible(overflow)
        self.next.set_visible(overflow)

    def _scroll_by(self, direction: int) -> None:
        adjustment = self.scroller.get_hadjustment()
        target = adjustment.get_value() + direction * adjustment.get_page_size() * 0.8
        target = max(adjustment.get_lower(),
                     min(adjustment.get_upper() - adjustment.get_page_size(), target))
        if self._animation is not None:
            self._animation.skip()
        self._animation = Adw.TimedAnimation.new(
            self.scroller, adjustment.get_value(), target, 250,
            Adw.CallbackAnimationTarget.new(lambda value: adjustment.set_value(value)),
        )
        self._animation.set_easing(Adw.Easing.EASE_OUT_CUBIC)
        self._animation.play()

    def _on_wheel(self, controller: Gtk.EventControllerScroll, _dx: float, dy: float) -> bool:
        if controller.get_unit() != Gdk.ScrollUnit.WHEEL:
            return False
        if controller.get_current_event_state() & Gdk.ModifierType.SHIFT_MASK:
            adjustment = self.scroller.get_hadjustment()
        else:
            adjustment = self._page_scroll.get_vadjustment()
        step = adjustment.get_page_size() ** (2 / 3)
        value = adjustment.get_value() + dy * step
        adjustment.set_value(max(adjustment.get_lower(),
                                 min(adjustment.get_upper() - adjustment.get_page_size(), value)))
        return True


class HomePage(Gtk.ScrolledWindow):
    """Seru's start page, built from the index and the user database."""

    def __init__(self, database_path: Path, *,
                 on_open_title: Callable[..., None] | None = None,
                 on_arrival: Callable[[dict, bool], None] | None = None,
                 on_resume_title: Callable[[dict], None] | None = None,
                 on_continue_action: Callable[[str, dict], None] | None = None,
                 on_open_personal_favorites: Callable[[], None] | None = None,
                 on_toggle_watching: Callable[..., None] | None = None,
                 on_open_watching: Callable[[], None] | None = None,
                 on_open_unwatched: Callable[[], None] | None = None,
                 on_open_review: Callable[[], None] | None = None,
                 session_state: object | None = None, window_active: bool = True,
                 settings: Settings | None = None) -> None:
        super().__init__(vexpand=True, hscrollbar_policy=Gtk.PolicyType.NEVER)
        _install_home_css()
        self.database_path = database_path
        self.settings = settings or Settings()
        # Kept because the window still sets it; Home itself always spans every library.
        self.location_id = "default"
        self.display_name = ""
        self._on_open_title = on_open_title
        self._on_resume_title = on_resume_title
        self._on_arrival = on_arrival
        self._episode_library = self._episode_scope = None
        self._episode_side = "downloads"
        self._episode_filters_used = False
        self._episode_row = self._episode_thumbs = None
        self._on_continue_action = on_continue_action
        self._on_toggle_watching = on_toggle_watching
        self._on_open_watching = on_open_watching
        install_detail_css()
        self.add_css_class("media-page")
        self._on_open_unwatched = on_open_unwatched
        self._on_open_review = on_open_review
        self._session_state = session_state
        self._window_active = bool(window_active)
        self._needs_reload = True
        self._featured_identity = None
        self._restore_positions = {}
        self._generation = 0
        self._requests = {}
        self._jobs = {}
        self._pending = set()
        self._errors: dict[str, Gtk.Widget] = {}
        self._on_open_personal_favorites = on_open_personal_favorites
        self._recent_filter: str | None = None
        self._recent_side: str | None = None
        self._pick_filter: str | None = None
        self._pick_side = "downloads"
        self._pick: dict[str, object] | None = None
        self._pick_facts: dict[str, object] | None = None
        self._pick_action = None
        self._pick_watching = False
        self._pick_reason: str | None = None
        self._pick_history: list[tuple[str, str]] = []
        self._pick_use_favorites = False
        # Keep titles started during this Home instance out of suggestions even
        # while the player's progress callback is still being written to disk.
        self._taste_played: set[tuple[str, str]] = set()
        self._taste_matches: list[dict] = []
        self._remember_taste_playback(session_state)
        self._continue_widgets = []
        self._up_next_widgets = []
        self._pick_queue_button = None
        self._pick_play_button = None
        self._pick_result: Gtk.Box | None = None
        self._recent_row: PosterRow | None = None
        self.content = Gtk.Box(
            orientation=Gtk.Orientation.VERTICAL, spacing=24,
            margin_top=18, margin_bottom=26, margin_start=28, margin_end=28,
        )
        clamp = Adw.Clamp(maximum_size=CONTENT_MAX_WIDTH,
                          tightening_threshold=CONTENT_TIGHTEN_AT)
        clamp.set_child(self.content)
        self.set_child(clamp)

    # -- helpers ---------------------------------------------------------

    def _clear(self) -> None:
        while child := self.content.get_first_child():
            self.content.remove(child)

    def _open(self, title_id: int, collection: str | None = None) -> None:
        if self._on_open_title is None:
            return
        if collection:
            self._on_open_title(title_id, collection)
        else:
            self._on_open_title(title_id)

    def _opener(self, cards: list[dict[str, object]]) -> Callable[[int], None]:
        """Open each card on the side (watched or unwatched) that the card describes."""
        sides = {int(card["anime_id"]): str(card["collection"]) for card in cards}
        return lambda title_id: self._open(title_id, sides.get(title_id))

    def _library_dropdown(self, available: list[str], selected: str | None,
                          on_changed: Callable[[str | None], None]) -> Gtk.DropDown:
        """'All libraries' plus one entry per library that has titles."""
        options: list[str | None] = [None, *available]
        dropdown = Gtk.DropDown(model=Gtk.StringList.new(
            ["All Libraries", *(LIBRARY_LABELS[kind] for kind in available)]))
        dropdown.update_property([Gtk.AccessibleProperty.LABEL], ["Library"])
        dropdown.set_selected(options.index(selected) if selected in options else 0)
        dropdown.connect("notify::selected",
                         lambda widget, _pspec: on_changed(options[widget.get_selected()]))
        return dropdown

    @staticmethod
    def _side_dropdown(options: tuple[tuple[str, str | None], ...], selected: str | None,
                       on_changed: Callable[[str | None], None]) -> Gtk.DropDown:
        values = [value for _label, value in options]
        dropdown = Gtk.DropDown(model=Gtk.StringList.new([label for label, _value in options]))
        dropdown.update_property([Gtk.AccessibleProperty.LABEL], ["State"])
        dropdown.set_selected(values.index(selected) if selected in values else 0)
        dropdown.connect("notify::selected",
                         lambda widget, _pspec: on_changed(values[widget.get_selected()]))
        return dropdown

    @staticmethod
    def _summary_line(overview: dict[str, object]) -> str:
        parts = []
        libraries = overview["libraries"]
        for kind in LIBRARY_TYPES:
            entry = libraries.get(kind)
            if not entry:
                continue
            # One title per library identity, across both folder sides.
            count = entry["titles"]
            singular, plural = _SUMMARY_NAMES[kind]
            parts.append(_plural(int(count), singular, plural))
        parts.append(format_size(int(overview["total_size"])))
        return "All titles: " + " · ".join(parts)

    # -- sections --------------------------------------------------------

    def _open_arrival(self, card, play=False):
        if self._on_arrival:
            self._on_arrival(card, play)
        else:
            self._open(card["title_id"], card["collection"])

    def _episode_section(self):
        row = PosterRow("New Episodes", self)
        row.set_note("Last 14 days")
        filters = Gtk.MenuButton(label="Filters")
        row.header.insert_child_after(filters, row.note_label)
        body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8, margin_top=12,
                       margin_bottom=12, margin_start=12, margin_end=12)
        filters.set_popover(Gtk.Popover(child=body))
        body.append(self._library_dropdown([kind for kind in LIBRARY_TYPES if kind != "movies"],
                    self._episode_library, lambda value: self._episode_filter("library", value)))
        body.append(self._side_dropdown(RECENT_SIDES, self._episode_side,
                    lambda value: self._episode_filter("side", value)))
        scope = self._side_dropdown((("All series", None), ("Watching", "watching"),
                                    ("Personal Favorites", "favorites")), self._episode_scope,
                                    lambda value: self._episode_filter("scope", value))
        scope.update_property([Gtk.AccessibleProperty.LABEL], ["Series list"])
        body.append(scope)
        return row

    def _episode_filter(self, key, value):
        self._episode_filters_used = True
        setattr(self, "_episode_" + key, value)
        self.refresh_episodes()

    def refresh_episodes(self):
        row = self._episode_row
        if row is None:
            return
        library, side, scope = self._episode_library, self._episode_side, self._episode_scope
        slot = self._slots["new_episodes"]
        def ready(cards):
            if self._episode_thumbs:
                self._episode_thumbs.cancel()
            self._episode_thumbs = ThumbnailBatch()
            filters = [LIBRARY_LABELS.get(library), next(text for text, key in RECENT_SIDES if key == side),
                       {"watching": "Watching", "favorites": "Personal Favorites"}.get(scope)]
            summary = " · ".join(filter(None, ["Last 14 days", *filters]))
            row.set_note(summary if cards else "No new episodes match these filters")
            row.replace_tiles(episode_card(card, self._episode_thumbs, self._open_arrival)
                              for card in cards)
            # Keep the controls reachable when a narrower filter has no matches.
            slot.set_visible(bool(cards or self._episode_filters_used))
        self._load("new_episodes", lambda repo: repo.home_new_episodes(
            library, RECENT_LIMIT, side, scope), ready, slot)

    def refresh_discovery(self):
        for key in ("recent", "new_episodes"):
            self._remember_row(key)
        self.refresh_episodes()
        if self._recent_row:
            self._on_recent_filter_changed(self._recent_filter)

    def _on_recent_filter_changed(self, library: str | None) -> None:
        self._recent_filter = library
        if self._recent_row is None:
            return
        side = self._recent_side
        row = self._recent_row
        def ready(cards):
            row.set_note("" if cards else "No titles match these filters")
            row.replace_tiles(recent_card(card, self._open_arrival) for card in cards)
        self._load("recent", lambda repo: repo.home_recent_titles(library, RECENT_LIMIT, side), ready, row)

    def _on_recent_side_changed(self, side: str | None) -> None:
        self._recent_side = side
        self._on_recent_filter_changed(self._recent_filter)

    def _recent_section(self, available: list[str]) -> PosterRow:
        row = PosterRow("Recently Added", self)
        see_all = Gtk.Button(label="See All")
        see_all.connect("clicked", lambda _: RecentGrid(self.database_path, self._recent_filter,
                                                       self._recent_side, self._open_arrival).present(self))
        row.header.append(see_all)
        row.remove(row.extras)
        row.header.insert_child_after(row.extras, row.note_label)
        row.extras.set_visible(True)
        row.extras.append(self._library_dropdown(available, self._recent_filter,
                                                 self._on_recent_filter_changed))
        row.extras.append(self._side_dropdown(RECENT_SIDES, self._recent_side,
                                              self._on_recent_side_changed))
        self._recent_row = row
        return row

    def _personal_favorites_section(self, cards, waiting):
        row = PosterRow("Personal Favorites", self)
        button = Gtk.Button(label="See All")
        button.connect("clicked", lambda *_: self._on_open_personal_favorites() if self._on_open_personal_favorites else None)
        row.header.append(button)
        for card in cards[:8]:
            row.strip.append(personal_favorite_card(card, self._opener(cards),
                             self._on_open_personal_favorites, width=148, inset=5,
                             waiting=waiting.get(int(card['anime_id']))))
        return row

    def _pick_section(self, available: list[str]) -> Gtk.Widget:
        section = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        title = Gtk.Label(label="Pick for me", xalign=0)
        title.add_css_class("home-section-title")
        section.append(title)
        controls = Gtk.FlowBox(selection_mode=Gtk.SelectionMode.NONE, homogeneous=False,
                               min_children_per_line=1, max_children_per_line=4,
                               column_spacing=12, row_spacing=8)
        controls.add_css_class("home-flow")
        if self._pick_filter not in available:
            self._pick_filter = None
        for label, widget in (("Library", self._library_dropdown(available, self._pick_filter, self._on_pick_filter_changed)),
                              ("State", self._side_dropdown(PICK_SIDES, self._pick_side, self._on_pick_side_changed))):
            box = Gtk.Box(spacing=8)
            box.append(Gtk.Label(label=label))
            box.append(widget)
            controls.append(box)
        taste = Gtk.CheckButton(label="Use my Favorites")
        taste.set_active(self._pick_use_favorites)
        taste.connect("toggled", self._on_pick_mode_changed)
        controls.append(taste)
        button = Gtk.Button(child=Adw.ButtonContent(label="Pick Another", icon_name="media-playlist-shuffle-symbolic"))
        button.connect("clicked", lambda _button: self._roll_pick())
        controls.append(button)
        section.append(controls)
        self._pick_result = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=16)
        waiting = Gtk.Label(label="Finding a title…", height_request=PICK_POSTER_H, xalign=0)
        waiting.add_css_class("dim-label")
        self._placeholders["pick"] = waiting
        self._pick_result.append(waiting)
        section.append(self._pick_result)
        self._roll_pick(keep_current=True)
        return section

    def _on_pick_filter_changed(self, library: str | None) -> None:
        self._pick_filter = library
        self._roll_pick()

    def _on_pick_side_changed(self, side: str | None) -> None:
        if side is not None:
            self._pick_side = side
            self._roll_pick()

    def _on_pick_mode_changed(self, button: Gtk.CheckButton) -> None:
        self._pick_use_favorites = button.get_active()
        self._roll_pick()

    def _roll_pick(self, *, keep_current: bool = False) -> None:
        previous = int(self._pick["anime_id"]) if self._pick else None
        previous_identity = _identity(self._pick) if self._pick else None
        library, side = self._pick_filter, self._pick_side
        history, use_favorites = tuple(self._pick_history), self._pick_use_favorites
        previous_reason = self._pick_reason
        snapshot, active = self._session_state, self._window_active
        def query(repository):
            card = repository.home_title_card(previous, side) if keep_current and previous is not None else None
            if card and (_identity(card) != previous_identity or (library and card["library_type"] != library)):
                card = None
            if card and not playable_on_side(repository, card, side):
                card = None
            kept = card is not None
            reason, reset = previous_reason, False
            if card is None:
                card, reason, reset = home_pick(repository, library, side, recent=history,
                                                use_favorites=use_favorites)
            facts = None
            action, watching = None, False
            if card:
                card["rating"] = repository.home_title_rating(int(card["anime_id"]))
                facts = repository.home_title_facts(int(card["anime_id"]), side)
                action, watching = repository.home_pick_action(
                    card, session_state=snapshot, window_active=active)
            return card, facts, action, watching, reason, reset, kept
        def ready(result):
            (self._pick, self._pick_facts, self._pick_action, self._pick_watching,
             self._pick_reason, reset, kept) = result
            if reset:
                self._pick_history.clear()
            if self._pick and not kept:
                self._pick_history.append(_identity(self._pick))
            self._render_pick()
            self.set_playback_snapshot(self._session_state, window_active=self._window_active)
            if self._pick is None:
                self._pick_result.set_visible(True)
                self._pick_result.append(Gtk.Label(label="No playable titles match these filters", xalign=0))
        if self._pick_result is not None:
            self._load("pick", query, ready, self._pick_result)

    def _render_pick(self) -> None:
        box = self._pick_result
        if box is None:
            return
        self._pick_queue_button = None
        self._pick_play_button = None
        while child := box.get_first_child():
            box.remove(child)
        box.set_visible(self._pick is not None)
        if self._pick is None:
            return
        # A compact recommendation leaves room for the rows below.
        box.append(poster_only_card(self._pick, self._opener([self._pick]),
                                    width=PICK_POSTER_W, height=PICK_POSTER_H))
        side = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6, valign=Gtk.Align.CENTER)
        title = Gtk.Label(label=str(self._pick["title"]), xalign=0, wrap=True)
        title.set_wrap(False)
        # Ellipsize long names while preserving the full title in the tooltip.
        title.set_max_width_chars(30)
        title.set_ellipsize(Pango.EllipsizeMode.END)
        title.set_tooltip_text(str(self._pick["title"]))
        title.add_css_class("home-pick-title")
        side.append(title)
        library_type = str(self._pick["library_type"])
        meta = [_PICK_LIBRARY_NAMES.get(library_type, LIBRARY_LABELS.get(library_type, library_type))]
        card_data = TitleCardData.from_record(self._pick)
        meta.append(card_data.release_year.label)
        label = Gtk.Label(label=" · ".join(meta), xalign=0)
        label.add_css_class("dim-label")
        label.add_css_class("home-pick-meta")
        side.append(label)
        rating = self._pick.get("rating")
        if isinstance(rating, (int, float)):
            rating_label = Gtk.Label(label=f"★ {float(rating):.1f}", xalign=0)
            rating_label.add_css_class("poster-rating")
            rating_label.add_css_class("home-pick-meta")
            side.append(rating_label)
        rank_label = personal_rank_link(self._pick.get("personal_rank"),
                                        self._on_open_personal_favorites)
        if rank_label is not None:
            side.append(rank_label)
        watched = self._pick.get("collection") == "watched"
        status = Gtk.Label(label="Watched" if watched else "Unwatched", xalign=0)
        status.add_css_class("dim-label")
        status.add_css_class("home-pick-meta")
        side.append(status)
        if self._pick_reason:
            reason = Gtk.Label(label=self._pick_reason, xalign=0, wrap=True, max_width_chars=50)
            reason.add_css_class('dim-label')
            side.append(reason)
        facts = self._pick_facts or {}
        contents: list[str] = []
        episodes = int(self._pick.get("episode_count") or 0)
        contents.append(card_data.content_summary)
        seasons = facts.get("seasons", [])
        season_names = facts.get("season_names", {})
        if seasons:
            contents.append(", ".join(
                str(season_names.get(number) or f"S{number}") for number in seasons))
        if contents:
            content_label = Gtk.Label(label=" · ".join(contents), xalign=0)
            content_label.set_ellipsize(Pango.EllipsizeMode.END)
            content_label.set_max_width_chars(50)
            content_label.set_tooltip_text(" · ".join(contents))
            content_label.add_css_class("home-pick-facts")
            side.append(content_label)
        technical: list[str] = []
        runtime = _runtime_label(facts.get("average_runtime"))
        if runtime and episodes:
            technical.append(f"~{runtime}/episode")
        codec = _dominant_label(facts.get("codecs", {}))
        resolution = _dominant_label(
            facts.get("resolutions", {}), ("360p", "480p", "720p", "1080p", "1440p", "2160p"))
        if codec and codec != "Unknown":
            technical.append(codec)
        if resolution and resolution != "Unknown":
            technical.append(resolution)
        if technical:
            technical_label = Gtk.Label(label=" · ".join(technical), xalign=0)
            technical_label.add_css_class("dim-label")
            technical_label.add_css_class("home-pick-facts")
            side.append(technical_label)
        actions = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        primary = self._pick_action.primary if self._pick_action else None
        if self._on_resume_title is not None:
            play = Gtk.Button(label=("Resume" if primary.kind == "continue" else primary.label)
                              if primary else "Play")
            play.set_visible(primary is not None)
            play.connect("clicked", lambda *_: self._on_resume_title(self._pick))
            actions.append(play)
            self._pick_play_button = play
        if self._on_toggle_watching is not None:
            watching = Gtk.Button(label=ACTIONS['remove_from_watching'] if self._pick_watching
                                  else ACTIONS['add_to_watching'])
            self._pick_queue_button = watching
            watching.connect("clicked", lambda button: self._toggle_saved(self._pick, button))
            actions.append(watching)
        side.append(actions)
        box.append(side)

    # -- page ------------------------------------------------------------

    def stop(self):
        if self._episode_thumbs:
            self._episode_thumbs.cancel()
            self._episode_thumbs = None
        self._generation += 1
        for job in self._jobs.values():
            job.cancel()
        self._pending.clear()

    def _load(self, key, query, ready, error_box):
        if key in self._hidden_sections:
            return
        generation = self._generation
        request = self._requests.get(key, 0) + 1
        self._requests[key] = request
        previous_error = self._errors.pop(key, None)
        if previous_error is not None and previous_error.get_parent() is not None:
            previous_error.get_parent().remove(previous_error)
        old = self._jobs.get(key)
        if old:
            old.cancel()
        self._pending.add(key)
        def done(result, error):
            if generation != self._generation or request != self._requests.get(key):
                return
            self._pending.discard(key)
            placeholder = self._placeholders.pop(key, None)
            if placeholder is not None:
                error_box.remove(placeholder)
            if error:
                if key == "overview":
                    self.summary.set_label("Could not load the library summary. Use Refresh to retry.")
                else:
                    error_box.set_visible(True)
                    label = Gtk.Label(label="Could not load this section. Use Refresh to retry.", xalign=0, wrap=True)
                    error_box.append(label)
                    self._errors[key] = label
                if key == "continue":
                    self.refresh_up_next()
            else:
                ready(result)
            if not self._pending and self._restore_positions:
                self._restore_after_layout()
        self._jobs[key] = dashboard_task(self.database_path, query, done)

    def _toggle_saved(self, card, button):
        """Keep both Home entry points in sync, even if the feature rotates mid-save."""
        identity = _identity(card)
        button.set_sensitive(False)
        def done(active, error):
            button.set_sensitive(True)
            if error:
                return
            for widget in self._continue_widgets:
                if _identity(widget.card) == identity:
                    widget.update_membership(active)
            if self._pick and _identity(self._pick) == identity:
                self._pick_watching = active
                if self._pick_queue_button is not None:
                    key = "remove_from_watching" if active else "add_to_watching"
                    self._pick_queue_button.set_label(ACTIONS[key])
            self.refresh_up_next()
        self._on_toggle_watching(int(card["anime_id"]), identity, done)

    def _continue_command(self, command, card):
        if command == "hide":
            self._set_continue_hidden(card, True)
        elif command == "play":
            (self._on_resume_title or self._open_continue_title)(card)
        elif self._on_continue_action:
            self._on_continue_action(command, card)
        elif command == "choose":
            self._open_continue_title(card)

    def _set_continue_hidden(self, card, hide):
        titles = self.settings.hidden_continue()
        identity = _identity(card)
        if hide:
            titles[identity] = card["title"]
        else:
            titles.pop(identity, None)
        toasts = getattr(self.get_root(), "toasts", None)
        try:
            self.settings.set_home_sections(*self.settings.home_sections(), hidden_titles=titles)
        except OSError:
            if toasts:
                toasts.add_toast(Adw.Toast(title="Could not save Continue preferences."))
            return
        self.refresh_continue()
        if hide and toasts:
            toast = Adw.Toast(title="Hidden from Continue. History kept.", button_label="Undo")
            toast.connect("button-clicked", lambda *_: self._set_continue_hidden(card, False))
            toasts.add_toast(toast)

    def _featured_card(self, card):
        return ContinueCard(card, self._on_resume_title or self._open_continue_title,
                            layout="feature", on_open=self._open_continue_title,
                            on_continue=self._continue_command,
                            on_toggle_watching=self._toggle_saved if self._on_toggle_watching else None,
                            on_open_watching=self._on_open_watching)

    def _continue_section(self, cards):
        section = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=22)
        feature = Gtk.Overlay()
        section.append(feature)
        callback = self._on_resume_title or self._open_continue_title
        row = PosterRow("Continue", self)
        row.title_label.set_tooltip_text("Progress is recorded for playback started from Seru.")
        if self._on_open_watching:
            see_all = Gtk.Button(label="See all", tooltip_text="Open Watching")
            see_all.add_css_class("flat")
            see_all.add_css_class("media-link")
            see_all.connect("clicked", lambda *_: self._on_open_watching())
            row.header.append(see_all)
        if len(cards) > 1:
            section.append(row)

        # Keep the pager in place for keyboard navigation. Only the featured
        # title and the tile it trades places with need a new layout.
        self._featured_index = _feature_index(cards, self._featured_identity)
        if self._featured_identity is not None:
            self._featured_identity = _identity(cards[self._featured_index])
        self._feature = feature
        self._continue_row = row
        self._continue_widgets = []
        for index, card in enumerate(cards):
            widget = (self._featured_card(card) if index == self._featured_index else
                      ContinueCard(card, callback, on_open=self._open_continue_title,
                                   on_continue=self._continue_command))
            self._continue_widgets.append(widget)
            if index == self._featured_index:
                feature.set_child(widget)
            else:
                row.strip.append(widget)
        if len(cards) == 1:
            return section
        pager = Gtk.Box(spacing=6, halign=Gtk.Align.END, valign=Gtk.Align.END,
                        margin_end=18, margin_bottom=10)
        pager.add_css_class("feature-pager")
        self._feature_dots = []
        select = _weakly(self._select_feature)
        for index, card in enumerate(cards):
            dot = Gtk.Button(tooltip_text=str(card["title"]), valign=Gtk.Align.CENTER)
            dot.add_css_class("feature-dot")
            dot.update_property([Gtk.AccessibleProperty.LABEL], [f"Feature {card['title']}"])
            dot.connect("clicked", select, index, False)
            self._feature_dots.append(dot)
            pager.append(dot)
        self._feature_dots[self._featured_index].add_css_class("current")
        for step, icon, label in ((-1, "go-previous", "Previous title"), (1, "go-next", "Next title")):
            button = Gtk.Button(icon_name=icon + "-symbolic", tooltip_text=label)
            button.add_css_class("circular")
            button.connect("clicked", select, step, True)
            pager.append(button)
        feature.add_overlay(pager)
        row._refresh_arrows_after_layout()
        return section

    def _select_feature(self, _button, value, relative):
        cards = self._continue_cards
        old = self._featured_index
        index = (old + value) % len(cards) if relative else value
        if old == index:
            return
        self._featured_index = index
        self._featured_identity = _identity(cards[index])
        self._feature_dots[old].remove_css_class("current")
        self._feature_dots[index].add_css_class("current")
        row = self._continue_row
        callback = self._on_resume_title or self._open_continue_title
        row.strip.remove(self._continue_widgets[index])
        tile = ContinueCard(cards[old], callback, on_open=self._open_continue_title,
                            on_continue=self._continue_command)
        previous = next((self._continue_widgets[i] for i in range(old - 1, -1, -1)
                         if i != index), None)
        row.strip.insert_child_after(tile, previous)
        hero = self._featured_card(cards[index])
        self._feature.set_child(hero)
        self._continue_widgets[old] = tile
        self._continue_widgets[index] = hero
        for widget in (hero, tile):
            widget.update_action(widget.card, snapshot=self._session_state)
        row._refresh_arrows_after_layout()

    def _open_continue_title(self, card):
        self._open(int(card['anime_id']), card.get('collection'))

    def refresh_continue(self) -> None:
        """Refresh playback-dependent content without rebuilding the dashboard."""
        slot = getattr(self, "_slots", {}).get("continue")
        if slot is None:
            return
        if "continue" in self._hidden_sections:
            self.refresh_up_next()
            return

        def ready(cards):
            self._continue_cards = cards
            if cards and _same_tiles(self._continue_widgets, cards):
                for widget, card in zip(self._continue_widgets, cards):
                    widget.card = card
                    widget.update_membership(card.get("watching", False))
            else:
                self._remember_row("continue")
                while child := slot.get_first_child():
                    slot.remove(child)
                self._continue_widgets = []
                self._continue_row = self._feature = None
                self._feature_dots = []
                if cards:
                    slot.append(self._continue_section(cards))
                else:
                    self._featured_identity = None
            slot.set_visible(bool(cards))
            self._render_up_next()
            self.refresh_up_next()

        snapshot, active = self._session_state, self._window_active
        hidden = frozenset(self.settings.hidden_continue())
        self._load("continue", lambda repo: home_continue(repo, snapshot, active, hidden), ready, slot)

    def _remember_taste_playback(self, snapshot) -> bool:
        """Remember a live title so slow recommendation jobs cannot reinsert it."""
        state = getattr(snapshot, 'state', None)
        identity = getattr(snapshot, 'title_ref', None)
        position = getattr(snapshot, 'position_ms', None)
        if (state not in {'playing', 'paused'}
                and not (state == 'ended' and isinstance(position, (int, float)) and position > 0)):
            return False
        if not isinstance(identity, (tuple, list)) or len(identity) != 2 or not all(identity):
            return False
        identity = (str(identity[0]), str(identity[1]))
        if identity in self._taste_played:
            return False
        self._taste_played.add(identity)
        return True

    def _render_taste(self) -> None:
        slot = getattr(self, '_slots', {}).get('taste')
        if slot is None or "taste" in self._hidden_sections:
            return
        self._remember_row("taste")
        while child := slot.get_first_child():
            slot.remove(child)
        matches = [match for match in self._taste_matches
                   if (str(match['card']['library_type']), str(match['card']['title_key']))
                   not in self._taste_played]
        slot.set_visible(bool(matches))
        if not matches:
            self._restore_positions.pop("taste", None)
            return
        cards = [match['card'] for match in matches]
        row = PosterRow("Because You Ranked…", self)
        opener = self._opener(cards)
        for match in matches:
            row.strip.append(poster_card(
                match['card'], opener, self._on_open_personal_favorites,
                captions=(f"Because you ranked {match['matched_favorite']}",)))
        row._update_arrows()
        row._refresh_arrows_after_layout()
        slot.append(row)
        if not self._pending and self._restore_positions:
            self._restore_after_layout()

    def refresh_up_next(self) -> None:
        slot = getattr(self, '_slots', {}).get('up_next')
        if slot is None:
            return
        if "up_next" in self._hidden_sections or "continue" in self._pending:
            return
        continued = {_identity(card) for card in self._continue_cards}
        snapshot, active = self._session_state, self._window_active
        def ready(cards):
            self._up_next_cards = cards
            self._render_up_next()
        self._load('up_next', lambda repo: repo.up_next_titles(
            session_state=snapshot, window_active=active, continued=continued), ready, slot)

    def _render_up_next(self) -> None:
        slot = getattr(self, '_slots', {}).get('up_next')
        if slot is None or "up_next" in self._hidden_sections:
            # Continue still needs live timestamps when Up Next is hidden.
            self.set_playback_snapshot(self._session_state, window_active=self._window_active)
            return
        continued = {_identity(card) for card in self._continue_cards}
        cards = [card for card in self._up_next_cards if _identity(card) not in continued]
        if _same_tiles(self._up_next_widgets, cards):
            slot.set_visible(bool(cards) or "up_next" in self._errors)
            for widget, card in zip(self._up_next_widgets, cards):
                widget.card = card
            self.set_playback_snapshot(self._session_state, window_active=self._window_active)
            return
        self._remember_row("up_next")
        while child := slot.get_first_child():
            slot.remove(child)
        self._up_next_widgets = []
        slot.set_visible(bool(cards))
        if cards:
            row = PosterRow(UP_NEXT, self)
            callback = self._on_resume_title or (lambda card: self._open(int(card['anime_id']), card.get('collection')))
            for card in cards:
                widget = ContinueCard(card, callback, on_open=self._open_continue_title)
                self._up_next_widgets.append(widget)
                row.strip.append(widget)
            slot.append(row)
        self.set_playback_snapshot(self._session_state, window_active=self._window_active)

    def _load_status(self):
        status = self._sections_anchor
        location = self.location_id
        def status_ready(counts):
            while child := status.get_first_child():
                status.remove(child)
            unwatched, review = counts
            if unwatched and self._on_open_unwatched:
                library = LIBRARY_LABELS.get(location, LIBRARY_LABELS['anime'])
                button = Gtk.Button(label=home_unwatched_status(unwatched, library))
                button.connect('clicked', lambda *_: self._on_open_unwatched())
                status.append(button)
            if review and self._on_open_review:
                button = Gtk.Button(label=home_review_status(review))
                button.connect('clicked', lambda *_: self._on_open_review())
                status.append(button)
            status.set_visible(status.get_first_child() is not None)
        self._load('status', lambda repo: repo.home_status_counts(location), status_ready, self.content)

    def invalidate(self):
        """Apply scan changes the next time Home opens without interrupting the current view."""
        self._needs_reload = True

    def revisit(self, location):
        """Returning from a title only changes playback, picks and the library shortcut."""
        changed = location != self.location_id
        self.location_id = location
        if self._needs_reload or self._errors:
            self.reload()
            return
        if changed:
            self._load_status()
        if self._episode_scope:
            self.refresh_episodes()
        self.refresh_continue()
        if self._pick_result is not None and "pick" not in self._pending:
            self._roll_pick(keep_current=True)

    def _row(self, key):
        if key == "continue":
            return self._continue_row
        child = self._slots[key].get_first_child()
        return child if isinstance(child, PosterRow) else None

    def _remember_row(self, key):
        row = self._row(key)
        if row is not None:
            position = row.scroller.get_hadjustment().get_value()
            if position > 0:
                self._restore_positions[key] = position

    def _restore_after_layout(self):
        # GTK updates scroll bounds after allocation. Respect any new user scroll.
        generation = self._generation
        positions = self._restore_positions
        allocated = False
        def tick(*_args):
            nonlocal allocated
            if generation != self._generation or positions is not self._restore_positions:
                return GLib.SOURCE_REMOVE
            if not allocated:
                allocated = True
                return GLib.SOURCE_CONTINUE
            for key, position in positions.items():
                if key == "page":
                    adjustment = self.get_vadjustment()
                elif (row := self._row(key)) is not None:
                    adjustment = row.scroller.get_hadjustment()
                else:
                    continue
                if adjustment.get_value() == 0:
                    adjustment.set_value(position)
            self._restore_positions = {}
            return GLib.SOURCE_REMOVE
        self.add_tick_callback(tick)

    def reload(self) -> None:
        for key in getattr(self, "_slots", {}):
            self._remember_row(key)
        position = self.get_vadjustment().get_value()
        if position > 0:
            self._restore_positions["page"] = position
            # Start from a known baseline instead of an intermediate layout's clamped value.
            self.get_vadjustment().set_value(0)
        self.stop()
        self._needs_reload = False
        self._clear()
        self._errors.clear()
        name = (self.display_name or "").strip()
        self.header = PageHeader("Home", inset=False)
        self.header.title.add_css_class("media-page-title")
        self.pick_shortcut = Gtk.Button(child=Adw.ButtonContent(
            label="Pick for me", icon_name="media-playlist-shuffle-symbolic"))
        self.pick_shortcut.connect("clicked", self._pick_from_header)
        self.header.actions.append(self.pick_shortcut)
        customize = Gtk.Button(icon_name="preferences-system-symbolic", tooltip_text="Customize Home")
        customize.connect("clicked", self._customize_home)
        self.header.actions.append(customize)
        self.content.append(self.header)
        self.summary = self.header.subtitle
        self.summary.set_label("Loading library…")
        self.summary.add_css_class("caption")
        self.header.title.set_tooltip_text(f"Welcome back, {name}" if name else "Welcome back")
        status = Gtk.FlowBox(selection_mode=Gtk.SelectionMode.NONE, homogeneous=False,
                             min_children_per_line=1, max_children_per_line=2,
                             column_spacing=8, row_spacing=8)
        status.add_css_class('home-flow')
        status.set_visible(False)
        self.content.append(status)
        self._sections_anchor = status
        self._placeholders = {}
        self._recent_row = self._pick_result = self._pick_play_button = self._pick_queue_button = None
        self._continue_row = self._feature = None
        self._feature_dots = []
        self._slots = {}
        self._section_containers = {}
        self._taste_matches = []
        self._continue_cards, self._up_next_cards = [], []
        self._continue_widgets, self._up_next_widgets = [], []
        order, hidden = self.settings.home_sections()
        self._hidden_sections = hidden
        self.pick_shortcut.set_visible("pick" not in hidden)
        for name in order:
            container = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
            container.set_visible(False)
            slot = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
            slot.set_visible(False)
            slot.connect("notify::visible", self._section_visibility_changed, name)
            container.append(slot)
            self.content.append(container)
            self._section_containers[name] = container
            self._slots[name] = slot
        def overview_ready(overview):
            self.summary.set_label(self._summary_line(overview))
            if not overview['titles']:
                self.summary.set_label("All titles: 0. Choose a library folder in Settings to get started.")
        self._load("overview", lambda repo: repo.home_overview(), overview_ready, self.content)
        self._load_status()
        if "continue" not in hidden:
            waiting = Gtk.Label(label="Loading Continue…", height_request=FEATURE_HEIGHT)
            waiting.add_css_class("dim-label")
            self._placeholders["continue"] = waiting
            self._slots["continue"].append(waiting)
            self._slots["continue"].set_visible(True)
        self.refresh_continue()
        self._episode_row = None
        self._episode_filters_used = bool(self._episode_library or self._episode_scope
                                          or self._episode_side != "downloads")
        if "new_episodes" not in hidden:
            self._episode_row = self._episode_section()
            self._slots["new_episodes"].append(self._episode_row)
            self.refresh_episodes()
        if "recent" not in hidden:
            recent = self._recent_section(list(LIBRARY_TYPES))
            self._slots['recent'].append(recent)
            self._slots['recent'].set_visible(True)
            recent.set_note("Loading…")
            self._on_recent_filter_changed(self._recent_filter)
        if "pick" not in hidden:
            self._slots['pick'].append(self._pick_section(list(LIBRARY_TYPES)))
            self._slots['pick'].set_visible(True)
        def favorites_ready(result):
            cards, waiting = result
            if cards:
                self._slots['favorites'].append(self._personal_favorites_section(cards, waiting))
                self._slots['favorites'].set_visible(True)
        self._load("favorites", home_favorites_with_waiting, favorites_ready, self._slots['favorites'])
        def rated_ready(cards):
            if cards:
                row = PosterRow(DESTINATIONS['rankings'], self)
                row.set_cards(cards, self._opener(cards), self._on_open_personal_favorites)
                self._slots['rated'].append(row)
                self._slots['rated'].set_visible(True)
        self._load("rated", lambda repo: repo.home_top_rated(TOP_RATED_LIMIT), rated_ready, self._slots['rated'])
        def taste_ready(matches):
            self._taste_matches = matches
            self._render_taste()
        self._load('taste', lambda repo: repo.home_playable_matches(),
                   taste_ready, self._slots['taste'])

    def _pick_from_header(self, _button):
        self._roll_pick()
        section = self._section_containers["pick"]
        ok, bounds = section.compute_bounds(self.content)
        if ok:
            self.get_vadjustment().set_value(bounds.get_y())

    def _customize_home(self, *_args: object) -> None:
        order, hidden = self.settings.home_sections()
        dialog = HomeSectionsDialog(order, hidden, self._save_home_sections,
                                    hidden_titles=self.settings.hidden_continue())
        dialog.present(self)

    def _save_home_sections(self, order: list[str], hidden: set[str], *, restore=()) -> None:
        titles = self.settings.hidden_continue()
        for identity in restore:
            titles.pop(identity, None)
        self.settings.set_home_sections(order, hidden, hidden_titles=titles)
        order, hidden = self.settings.home_sections()
        if hidden != self._hidden_sections:
            self.reload()
            return
        if restore:
            self.refresh_continue()
        previous = self._sections_anchor
        for key in order:
            section = self._section_containers[key]
            self.content.reorder_child_after(section, previous)
            section.set_visible(key not in hidden and self._slots[key].get_visible())
            previous = section

    def _section_visibility_changed(self, slot: Gtk.Widget, _property: object, key: str) -> None:
        # Signal data must not keep the parent and its entire old section alive.
        container = slot.get_parent()
        if container is not None:
            container.set_visible(key not in self._hidden_sections and slot.get_visible())

    def set_playback_snapshot(self, snapshot, *, window_active: bool | None = None) -> None:
        self._session_state = snapshot
        if self._remember_taste_playback(snapshot):
            self._render_taste()
        if window_active is not None:
            self._window_active = bool(window_active)
        for widget in (*self._continue_widgets, *self._up_next_widgets):
            card = widget.card
            card['next_action'] = next_action(card, card.get('watch_files', ()), card.get('progress'),
                                             snapshot, window_active=self._window_active)
            widget.update_action(card, snapshot=snapshot)
        if self._pick and self._pick_play_button is not None:
            self._pick_action = next_action(self._pick, self._pick.get('watch_files', ()),
                                            self._pick.get('progress'), snapshot,
                                            window_active=self._window_active)
            primary = self._pick_action.primary
            self._pick_play_button.set_visible(primary is not None)
            if primary:
                self._pick_play_button.set_label("Resume" if primary.kind == 'continue' else primary.label)

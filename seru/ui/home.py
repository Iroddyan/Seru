"""SQLite-backed Home dashboard: poster rows, a random pick and a "needs attention" strip.

Home spans every library at once. It never shows resume or progress data; "Recently Opened"
is only the launch history Seru already keeps.
"""
from __future__ import annotations

from ..presentation.cards import TitleCardData, content_label as title_content_label

import calendar
import os
import threading
import time
import weakref
from pathlib import Path
from typing import Callable

import gi

gi.require_version("Adw", "1")
gi.require_version("Gtk", "4.0")
from gi.repository import Adw, Gdk, GLib, Gtk, Pango

from ..config.settings import LIBRARY_LABELS, LIBRARY_TYPES
from ..database.repository import LibraryRepository
from .library import format_size, poster_card
from ..presentation.wording import DESTINATIONS
from .library_cards import (personal_favorite_card, personal_rank_link, poster_card,
                            poster_only_card)
from .page_header import PageHeader

# Home fills the window like the library pages (same 18px inset) and only clamps on
# very wide displays. The threshold sits just under the maximum because Adw.Clamp eases
# the child's width in from the threshold, so a low threshold would narrow it early.
CONTENT_MAX_WIDTH = 2400
CONTENT_TIGHTEN_AT = 2200

# Section titles and their notes differ in font size; aligning baselines (not box
# bottoms) puts the note on the same line as the title text.
_BASELINE = getattr(Gtk.Align, "BASELINE_FILL", Gtk.Align.BASELINE)

RECENT_LIMIT = 15
OPENED_LIMIT = 12
TOP_RATED_LIMIT = 12
SIZE_ROW_LIMIT = 12
MONTH_LIMIT = 12
MIN_MONTHS = 6
CHART_HEIGHT = 132
# Every section header is at least as tall as a button (34px), so a row whose arrows are
# hidden lines up with one that shows them, and two sections placed side by side share a baseline.
HEADER_HEIGHT = 34
# Pick for me sits beside Recently Opened. Its width is fixed so that row never shifts when the
# picked title changes, and its poster matches the height of a poster card (298 + 10 padding).
PICK_WIDTH = 640
PICK_POSTER_W, PICK_POSTER_H = 199, 298
# Natural width and side padding of a Personal Favorites card. Ten 148px cards and nine 12px gaps
# are 1588px, which fits the 1626px content area of a full-HD window, so all 20 favorites sit in
# two rows of ten. The grid keeps ten across down to about a 1880px-wide window, then wraps to
# fewer per row (and more rows).
FAVORITE_CARD_WIDTH = 148
FAVORITE_CARD_INSET = 5
RECENT_SIDES: tuple[tuple[str, str | None], ...] = (
    ("Anything", None), ("Watched", "watched"), ("Unwatched", "downloads"),
)
PICK_SIDES: tuple[tuple[str, str], ...] = (
    ("Unwatched", "downloads"), ("Watched", "watched"), ("Anything", "preferred"),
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

# TODO(D3): replace the categorical chart palette during the Statistics redesign.
_HOME_CSS = b"""
.home-greeting { font-size: 28px; font-weight: 800; }
.home-section-title { font-size: 20px; font-weight: 700; }
.home-attention { background-color: alpha(@warning_bg_color, 0.16); border-radius: 12px; padding: 6px 8px 6px 14px; }
.home-pick-meta { font-size: 13px; }
.home-pick-facts { font-size: 14px; }
.home-pick-title { font-size: 22px; font-weight: 700; }
flowbox.home-flow > flowboxchild { padding: 0; }
.home-tile { padding: 12px 14px; }
.home-tile-label { font-size: 12px; font-weight: 600; }
.home-tile-value { font-size: 22px; font-weight: 800; }
.home-tile-sub { font-size: 12px; }
.home-panel { padding: 14px 16px; }
.home-panel-title { font-size: 15px; font-weight: 700; }
.home-chart-bar { background-color: alpha(@accent_bg_color, 0.55); border-radius: 4px 4px 0 0; }
.home-chart-bar.peak { background-color: @accent_bg_color; }
.home-segment-bar { border-radius: 5px; }
.home-legend-dot { min-width: 10px; min-height: 10px; border-radius: 999px; }
.home-fact { font-size: 13px; }
.home-seg-0 { background-color: #3584e4; }
.home-seg-1 { background-color: #33d17a; }
.home-seg-2 { background-color: #ff7800; }
.home-seg-3 { background-color: #9141ac; }
.home-seg-4 { background-color: #e5a50a; }
.home-seg-5 { background-color: #e01b24; }
.home-seg-muted { background-color: alpha(currentColor, 0.38); }
.home-seg-free { background-color: alpha(currentColor, 0.10); box-shadow: inset 0 0 0 1px alpha(currentColor, 0.30); }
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


def _share_label(share: float) -> str:
    """'37%', or '<1%' for a share that exists but would round down to nothing."""
    return "<1%" if 0 < share < 0.005 else f"{share:.0%}"


def _duration_label(seconds: int) -> str:
    """'56d 16h' for long spans, '5h 12m' for short ones."""
    days, hours = divmod(seconds // 3600, 24)
    if days:
        return f"{days}d {hours}h"
    return f"{hours}h {(seconds % 3600) // 60}m"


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


def _month_name(key: str, with_year: bool = False) -> str:
    year, month = key.split("-")
    name = calendar.month_abbr[int(month)]
    return f"{name} {year}" if with_year else name


def _fill_months(months: list[tuple[str, int]], limit: int = MONTH_LIMIT,
                 minimum: int = MIN_MONTHS) -> list[tuple[str, int]]:
    """Months as one unbroken run ending at the latest one, with 0 for quiet months.

    The run covers the data but is padded back to `minimum` months, so a young library
    still gets a readable chart, and capped at the most recent `limit`.
    """
    if not months:
        return []
    counts = dict(months)
    year, month = (int(part) for part in months[0][0].split("-"))
    last = tuple(int(part) for part in months[-1][0].split("-"))
    run: list[tuple[str, int]] = []
    while (year, month) <= last:
        key = f"{year:04d}-{month:02d}"
        run.append((key, counts.get(key, 0)))
        year, month = (year + 1, 1) if month == 12 else (year, month + 1)
    run = run[-limit:]
    year, month = (int(part) for part in run[0][0].split("-"))
    while len(run) < minimum:
        year, month = (year - 1, 12) if month == 1 else (year, month - 1)
        run.insert(0, (f"{year:04d}-{month:02d}", 0))
    return run


_TRASH_TTL = 300.0
_TRASH_PATH = "/mnt/Warehouse/Theatre/Trash(Bin)"
_trash_cache: tuple[float, int] | None = None


def _tree_size(path: str) -> int:
    """Total size of the files under `path`, ignoring anything unreadable."""
    total = 0
    pending = [path]
    while pending:
        try:
            with os.scandir(pending.pop()) as entries:
                for entry in entries:
                    try:
                        if entry.is_dir(follow_symlinks=False):
                            pending.append(entry.path)
                        else:
                            total += entry.stat(follow_symlinks=False).st_size
                    except OSError:
                        continue
        except OSError:
            continue
    return total


def _trash_bytes() -> int:
    """Total file size under the configured Trash(Bin) directory."""
    return _tree_size(_TRASH_PATH)


def _load_trash_async(on_done: Callable[[int], None]) -> None:
    """Report total trash size without blocking Home; cache it briefly."""
    global _trash_cache
    cached = _trash_cache
    if cached is not None and time.monotonic() - cached[0] < _TRASH_TTL:
        on_done(cached[1])
        return

    def work() -> None:
        global _trash_cache
        size = _trash_bytes()
        _trash_cache = (time.monotonic(), size)

        def finish() -> bool:
            on_done(size)
            return GLib.SOURCE_REMOVE
        GLib.idle_add(finish)

    threading.Thread(target=work, daemon=True).start()


def _runway_label(free: int, pace: float) -> str:
    """How long `free` bytes last at `pace` bytes per month."""
    months = free / pace
    if months < 1:
        days = max(1, round(months * 30))
        return f"~{days} day" if days == 1 else f"~{days} days"
    if months >= 24:
        return f"~{months / 12:.1f} years"
    return f"~{months:.0f} months"


def _fact_row(label: str, value: str) -> tuple[Gtk.Widget, Gtk.Label]:
    row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
    name = Gtk.Label(label=label, xalign=0, hexpand=True)
    name.add_css_class("dim-label")
    name.add_css_class("home-fact")
    figure = Gtk.Label(label=value, xalign=1, ellipsize=Pango.EllipsizeMode.END)
    figure.add_css_class("home-fact")
    row.append(name)
    row.append(figure)
    return row, figure


class _SegmentBar(Gtk.Widget):
    """A one-line stacked bar; segments share the width in proportion to their weights."""

    __gtype_name__ = "SeruHomeSegmentBar"
    _GAP = 2
    _HEIGHT = 10

    def __init__(self, parts: list[tuple[float, str]]) -> None:
        super().__init__(hexpand=True, overflow=Gtk.Overflow.HIDDEN)
        self.add_css_class("home-segment-bar")
        self._segments: list[tuple[float, Gtk.Widget]] = []
        for weight, css_class in parts:
            if weight <= 0:
                continue
            segment = Gtk.Box()
            segment.add_css_class(css_class)
            segment.set_parent(self)
            self._segments.append((weight, segment))

    def do_measure(self, orientation: Gtk.Orientation, _for_size: int) -> tuple[int, int, int, int]:
        if orientation == Gtk.Orientation.VERTICAL:
            return self._HEIGHT, self._HEIGHT, -1, -1
        return 0, 0, -1, -1

    def do_size_allocate(self, width: int, height: int, _baseline: int) -> None:
        total = sum(weight for weight, _segment in self._segments)
        if total <= 0:
            return
        usable = max(0, width - self._GAP * (len(self._segments) - 1))
        x = 0.0
        for weight, segment in self._segments:
            share = usable * weight / total
            rect = Gdk.Rectangle()
            rect.x, rect.y, rect.width, rect.height = round(x), 0, max(2, round(share)), height
            segment.size_allocate(rect, -1)
            x += share + self._GAP

    def do_dispose(self) -> None:
        while child := self.get_first_child():
            child.unparent()
        Gtk.Widget.do_dispose(self)


def _flow(min_per_line: int, max_per_line: int) -> Gtk.FlowBox:
    """An even grid with exactly 12px gaps (the home-flow CSS removes GTK's child padding)."""
    flow = Gtk.FlowBox(selection_mode=Gtk.SelectionMode.NONE, homogeneous=True,
                       min_children_per_line=min_per_line, max_children_per_line=max_per_line,
                       column_spacing=12, row_spacing=12, hexpand=True, valign=Gtk.Align.START)
    flow.add_css_class("home-flow")
    return flow


def _stat_tile(label: str, value: str, sub: str = "") -> Gtk.Widget:
    tile = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2, hexpand=True)
    tile.add_css_class("card")
    tile.add_css_class("home-tile")
    caption = Gtk.Label(label=label, xalign=0)
    caption.add_css_class("dim-label")
    caption.add_css_class("home-tile-label")
    number = Gtk.Label(label=value, xalign=0, ellipsize=Pango.EllipsizeMode.END)
    number.add_css_class("home-tile-value")
    tile.append(caption)
    tile.append(number)
    if sub:
        detail = Gtk.Label(label=sub, xalign=0, ellipsize=Pango.EllipsizeMode.END)
        detail.add_css_class("dim-label")
        detail.add_css_class("home-tile-sub")
        tile.append(detail)
        tile.set_tooltip_text(f"{label}: {value}\n{sub}")
    return tile


def _panel(title: str, subtitle: str, *children: Gtk.Widget) -> Gtk.Widget:
    panel = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10, hexpand=True)
    panel.add_css_class("card")
    panel.add_css_class("home-panel")
    heading = Gtk.Label(label=title, xalign=0)
    heading.add_css_class("home-panel-title")
    panel.append(heading)
    if subtitle:
        note = Gtk.Label(label=subtitle, xalign=0, ellipsize=Pango.EllipsizeMode.END)
        note.add_css_class("dim-label")
        note.add_css_class("caption")
        panel.append(note)
    for child in children:
        panel.append(child)
    return panel


def _distribution(parts: list[tuple[str, float, str, str | None]]) -> Gtk.Widget:
    """A stacked bar plus a legend.

    Parts are (label, weight, shown value, tone). A tone of None takes the next palette
    colour; "muted" and "free" are the two greys for leftovers (other files / empty space).
    """
    parts = [part for part in parts if part[1] > 0]
    box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
    colours: list[str] = []
    coloured = 0
    for _label, _weight, _shown, tone in parts:
        if tone:
            colours.append(f"home-seg-{tone}")
        else:
            colours.append(f"home-seg-{coloured % 6}")
            coloured += 1
    box.append(_SegmentBar([(weight, css) for (_l, weight, _s, _t), css in zip(parts, colours)]))
    # START-aligned so the items sit together instead of sharing the leftover width, and at
    # most two per line so a panel's natural width stays small enough for three per row.
    legend = Gtk.FlowBox(selection_mode=Gtk.SelectionMode.NONE, homogeneous=False,
                         min_children_per_line=1, max_children_per_line=2,
                         column_spacing=18, row_spacing=4, halign=Gtk.Align.START)
    legend.add_css_class("home-flow")
    for (label, _weight, shown, _tone), css in zip(parts, colours):
        item = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        dot = Gtk.Box(valign=Gtk.Align.CENTER)
        dot.add_css_class("home-legend-dot")
        dot.add_css_class(css)
        item.append(dot)
        item.append(Gtk.Label(label=label))
        value = Gtk.Label(label=shown)
        value.add_css_class("dim-label")
        value.add_css_class("caption")
        item.append(value)
        legend.append(item)
    box.append(legend)
    return box


def _month_chart(months: list[tuple[str, int]]) -> Gtk.Widget:
    """Titles added per month as vertical bars; the busiest month is drawn stronger."""
    peak = max((count for _key, count in months), default=0)
    # vexpand lets the chart take whatever height the panel has beyond its minimum; each
    # column is bottom-aligned, so the month labels always sit on the panel's lower edge.
    columns = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6, homogeneous=True,
                      hexpand=True, vexpand=True, valign=Gtk.Align.FILL)
    columns.set_size_request(-1, CHART_HEIGHT + 44)
    for key, count in months:
        column = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4, valign=Gtk.Align.END)
        value = Gtk.Label(label=str(count) if count else "")
        value.add_css_class("dim-label")
        value.add_css_class("caption")
        bar = Gtk.Box(halign=Gtk.Align.CENTER)
        bar.add_css_class("home-chart-bar")
        if count and count == peak:
            bar.add_css_class("peak")
        bar.set_size_request(22, max(3, round(CHART_HEIGHT * count / peak)) if peak and count else 3)
        name = Gtk.Label(label=_month_name(key))
        name.add_css_class("dim-label")
        name.add_css_class("caption")
        column.append(value)
        column.append(bar)
        column.append(name)
        columns.append(column)
    return columns


def _weakly(method: Callable[..., object]) -> Callable[..., object]:
    """A signal handler that calls a bound method without keeping its owner alive."""
    target = weakref.WeakMethod(method)

    def handler(*args: object) -> object:
        bound = target()
        return bound(*args) if bound is not None else False

    return handler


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
        self.note_label = Gtk.Label(xalign=0, hexpand=True, valign=_BASELINE)
        self.note_label.add_css_class("dim-label")
        self.note_label.add_css_class("caption")
        self.header.append(self.note_label)
        self.extras = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        self.header.append(self.extras)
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

        self.scroller = Gtk.ScrolledWindow(
            hscrollbar_policy=Gtk.PolicyType.EXTERNAL, vscrollbar_policy=Gtk.PolicyType.NEVER,
            propagate_natural_height=True, hexpand=True,
        )
        self.strip = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12, margin_bottom=4)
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

    def set_cards(self, cards: list[dict[str, object]], on_open: Callable[[int], None],
                  on_open_personal_favorites: Callable[[], None] | None = None, *,
                  include_size: bool = False) -> None:
        while child := self.strip.get_first_child():
            self.strip.remove(child)
        for card in cards:
            self.strip.append(poster_card(card, on_open, on_open_personal_favorites, include_size=include_size))
        self.scroller.get_hadjustment().set_value(0)
        self._update_arrows()
        self._refresh_arrows_after_layout()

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
                 on_show_review: Callable[[], None] | None = None,
                 on_match_metadata: Callable[[], None] | None = None,
                 on_fetch_details: Callable[[], None] | None = None,
                 on_open_personal_favorites: Callable[[], None] | None = None) -> None:
        super().__init__(vexpand=True, hscrollbar_policy=Gtk.PolicyType.NEVER)
        _install_home_css()
        self.database_path = database_path
        # Kept because the window still sets it; Home itself always spans every library.
        self.location_id = "default"
        self.display_name = ""
        self._on_open_title = on_open_title
        self._on_show_review = on_show_review
        self._on_match_metadata = on_match_metadata
        self._on_fetch_details = on_fetch_details
        self._on_open_personal_favorites = on_open_personal_favorites
        self._recent_filter: str | None = None
        self._recent_side: str | None = None
        self._pick_filter: str | None = None
        self._pick_side = "downloads"
        self._pick: dict[str, object] | None = None
        self._pick_facts: dict[str, object] | None = None
        self._pick_result: Gtk.Box | None = None
        self._recent_row: PosterRow | None = None
        self.content = Gtk.Box(
            orientation=Gtk.Orientation.VERTICAL, spacing=18,
            margin_top=18, margin_bottom=24, margin_start=18, margin_end=18,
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
        dropdown.set_selected(options.index(selected) if selected in options else 0)
        dropdown.connect("notify::selected",
                         lambda widget, _pspec: on_changed(options[widget.get_selected()]))
        return dropdown

    @staticmethod
    def _side_dropdown(options: tuple[tuple[str, str | None], ...], selected: str | None,
                       on_changed: Callable[[str | None], None]) -> Gtk.DropDown:
        values = [value for _label, value in options]
        dropdown = Gtk.DropDown(model=Gtk.StringList.new([label for label, _value in options]))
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
            # The movie library counts the movies themselves; the others count titles.
            count = entry["movies"] if kind == "movies" and entry["movies"] else entry["titles"]
            singular, plural = _SUMMARY_NAMES[kind]
            parts.append(_plural(int(count), singular, plural))
        parts.append(format_size(int(overview["total_size"])))
        return " · ".join(parts)

    # -- sections --------------------------------------------------------

    def _attention_strip(self, attention: dict[str, int]) -> Gtk.Widget | None:
        items: list[tuple[str, str, Callable[[], None] | None]] = []
        review = attention["review_files"]
        if review:
            items.append((f"{review:,} file{' needs' if review == 1 else 's need'} review",
                          "Review", self._on_show_review))
        missing = attention["no_metadata"]
        if missing:
            items.append((f"{missing:,} title{' has' if missing == 1 else 's have'} no metadata",
                          "Open Settings…", self._on_match_metadata))
        details = attention["missing_details"]
        if details:
            items.append((f"{details:,} title{' is' if details == 1 else 's are'} missing details",
                          "Open Settings…", self._on_fetch_details))
        if not items:
            return None
        strip = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
        strip.add_css_class("home-attention")
        strip.append(Gtk.Image.new_from_icon_name("dialog-warning-symbolic"))
        flow = Gtk.FlowBox(selection_mode=Gtk.SelectionMode.NONE, homogeneous=False,
                           min_children_per_line=1, max_children_per_line=3,
                           column_spacing=18, row_spacing=0, hexpand=True)
        for text, action, callback in items:
            item = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=4)
            item.append(Gtk.Label(label=text, xalign=0))
            if callback is not None:
                button = Gtk.Button(label=action)
                button.add_css_class("flat")
                button.connect("clicked", lambda _button, run=callback: run())
                item.append(button)
            flow.append(item)
        strip.append(flow)
        return strip

    def _stat_tiles(self, insights: dict[str, object]) -> Gtk.Widget | None:
        library = insights["library"]
        downloads = insights["downloads"]
        storage = insights["storage"]
        tiles: list[Gtk.Widget] = []
        if library["titles"]:
            tiles.append(_stat_tile(
                "Library", _plural(library["titles"], "title", "titles"),
                f"{_plural(library['series'], 'series', 'series')} · "
                f"{_plural(library['movie_titles'], 'movie', 'movies')}"))
            tiles.append(_stat_tile(
                "Episodes", f"{library['episodes']:,}", _plural(library["movies"], "movie", "movies")))
            sizes = []
            if library["series"]:
                sizes.append(f"Series avg {format_size(library['series_size'] // library['series'])}")
            if library["movie_titles"]:
                sizes.append(f"Movie avg {format_size(library['movie_size'] // library['movie_titles'])}")
            tiles.append(_stat_tile("Library size", format_size(library["size"]), " · ".join(sizes)))
        if library["seconds"]:
            covered = library["timed_files"] / max(1, library["files"])
            tiles.append(_stat_tile(
                "Screen time", _duration_label(library["seconds"]),
                "From file durations" if covered >= 0.995 else f"{covered:.0%} of files probed"))
        if downloads["titles"]:
            tiles.append(_stat_tile(
                "Downloads", _plural(downloads["titles"], "title", "titles"),
                f"{format_size(downloads['size'])} unwatched"))
        if storage["disk_free"] is not None:
            tiles.append(_stat_tile("Free space", format_size(storage["disk_free"]),
                                    f"of {format_size(storage['disk_total'])}"))
        if not tiles:
            return None
        flow = _flow(2, 6)
        for tile in tiles:
            flow.append(tile)
        return flow

    def _storage_facts(self, insights: dict[str, object]) -> Gtk.Widget | None:
        """Used space, recent pace, runway and trash: the rows under the Storage legend."""
        storage = insights["storage"]
        rows: list[Gtk.Widget] = []
        total, free = storage["disk_total"], storage["disk_free"]
        if total is not None and free is not None and total > 0:
            used = total - free
            rows.append(_fact_row("Used", f"{format_size(used)} · {used / total:.0%} of drive")[0])
            recent = _fill_months(insights["added_bytes"], limit=3, minimum=1)
            pace = sum(size for _month, size in recent) / len(recent) if recent else 0
            if pace > 0:
                rows.append(_fact_row("Recent pace", f"~{format_size(int(pace))} / month")[0])
                rows.append(_fact_row("Free space lasts", _runway_label(free, pace))[0])
        trash_row, trash_figure = _fact_row("In trash", "")
        trash_row.set_visible(False)
        figure_ref = weakref.ref(trash_figure)
        row_ref = weakref.ref(trash_row)

        def show_trash(size: int) -> None:
            figure, row = figure_ref(), row_ref()
            if figure is None or row is None or size <= 0:
                return
            figure.set_label(f"{format_size(size)} · can be reclaimed")
            row.set_visible(True)

        _load_trash_async(show_trash)
        rows.append(trash_row)
        if not rows:
            return None
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6, margin_top=4)
        box.append(Gtk.Separator(orientation=Gtk.Orientation.HORIZONTAL, margin_bottom=4))
        for row in rows:
            box.append(row)
        return box

    def _insight_panels(self, insights: dict[str, object]) -> Gtk.Widget | None:
        panels: list[Gtk.Widget] = []

        months = _fill_months(insights["months"])
        if months:
            busiest_key, busiest = max(months, key=lambda item: item[1])
            panels.append(_panel(
                "Titles added", f"Busiest: {_month_name(busiest_key, True)} · "
                f"{_plural(busiest, 'title', 'titles')}", _month_chart(months)))

        storage = insights["storage"]
        parts: list[tuple[str, float, str, str | None]] = []
        for kind in LIBRARY_TYPES:
            size = storage["libraries"].get(kind, 0)
            parts.append((LIBRARY_LABELS.get(kind, kind), size, format_size(size), None))
        parts.append(("Downloads", storage["downloads"], format_size(storage["downloads"]), None))
        indexed = sum(size for _l, size, _s, _t in parts)
        subtitle = f"{format_size(indexed)} in your libraries and downloads"
        if storage["disk_total"] is not None:
            other = max(0, storage["disk_total"] - storage["disk_free"] - indexed)
            parts.append(("Other", other, format_size(other), "muted"))
            parts.append(("Free", storage["disk_free"], format_size(storage["disk_free"]), "free"))
            subtitle = f"{format_size(storage['disk_free'])} free of {format_size(storage['disk_total'])}"
        if indexed:
            children = [_distribution(parts)]
            facts = self._storage_facts(insights)
            if facts is not None:
                children.append(facts)
            panels.append(_panel("Storage", subtitle, *children))

        quality: list[Gtk.Widget] = []
        for heading, rows in (("Video codec", insights["codecs"]),
                              ("Resolution", insights["resolutions"])):
            total = sum(count for _label, count in rows)
            if not total:
                continue
            caption = Gtk.Label(label=heading, xalign=0)
            caption.add_css_class("dim-label")
            caption.add_css_class("caption-heading")
            quality.append(caption)
            quality.append(_distribution([
                (label, count, _share_label(count / total), "muted" if label == "Unknown" else None)
                for label, count in rows]))
        if quality:
            panels.append(_panel("Quality", "Share of video files", *quality))

        if not panels:
            return None
        flow = _flow(1, 3)
        for panel in panels:
            flow.append(panel)
        return flow

    def _on_recent_filter_changed(self, library: str | None) -> None:
        self._recent_filter = library
        if self._recent_row is None:
            return
        repository = LibraryRepository(self.database_path)
        try:
            cards = repository.home_recent_titles(library, RECENT_LIMIT, self._recent_side)
        finally:
            repository.close()
        self._recent_row.set_cards(cards, self._opener(cards),
                                   self._on_open_personal_favorites)

    def _on_recent_side_changed(self, side: str | None) -> None:
        self._recent_side = side
        self._on_recent_filter_changed(self._recent_filter)

    def _recent_section(self, available: list[str], cards: list[dict[str, object]]) -> PosterRow:
        row = PosterRow("Recently Added", self)
        row.extras.append(self._library_dropdown(available, self._recent_filter,
                                                 self._on_recent_filter_changed))
        row.extras.append(self._side_dropdown(RECENT_SIDES, self._recent_side,
                                              self._on_recent_side_changed))
        row.set_cards(cards, self._opener(cards), self._on_open_personal_favorites)
        self._recent_row = row
        return row

    def _personal_favorites_section(self, cards: list[dict[str, object]]) -> Gtk.Widget:
        """Every Personal Favorite in rank order, wrapped to the window width.

        A grid rather than sideways-scrolling rows: nothing hides off-screen, no card is cut by
        the window edge, and the mouse wheel over it still scrolls the page (a horizontal-only
        scroller takes the vertical wheel for itself). Cards stretch to fill their slot, so the
        gaps are exactly 12px and the last card ends flush with the margin.
        """
        section = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        heading = Gtk.Label(label="Personal Favorites", xalign=0)
        heading.add_css_class("home-section-title")
        section.append(heading)
        grid = _flow(2, 10)
        open_title = self._opener(cards)
        for card in cards:
            grid.append(personal_favorite_card(card, open_title, self._on_open_personal_favorites,
                                               width=FAVORITE_CARD_WIDTH,
                                               inset=FAVORITE_CARD_INSET))
        section.append(grid)
        return section

    def _pick_section(self, available: list[str]) -> Gtk.Widget:
        section = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        section.set_size_request(PICK_WIDTH, -1)
        header = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        header.set_size_request(-1, HEADER_HEIGHT)
        title = Gtk.Label(label="Pick for me", xalign=0, hexpand=True)
        title.add_css_class("home-section-title")
        header.append(title)
        if self._pick_filter not in available:
            self._pick_filter = None
        header.append(self._library_dropdown(available, self._pick_filter,
                                             self._on_pick_filter_changed))
        header.append(self._side_dropdown(PICK_SIDES, self._pick_side,
                                          self._on_pick_side_changed))
        button = Gtk.Button(child=Adw.ButtonContent(label="Pick for me",
                                                    icon_name="media-playlist-shuffle-symbolic"))
        button.connect("clicked", lambda _button: self._roll_pick())
        header.append(button)
        section.append(header)
        self._pick_result = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=16)
        section.append(self._pick_result)
        if self._pick is None:
            self._roll_pick()
        else:
            self._render_pick()
        return section

    def _on_pick_filter_changed(self, library: str | None) -> None:
        self._pick_filter = library
        self._roll_pick()

    def _on_pick_side_changed(self, side: str | None) -> None:
        if side is not None:
            self._pick_side = side
            self._roll_pick()

    def _roll_pick(self) -> None:
        previous = int(self._pick["anime_id"]) if self._pick else None
        repository = LibraryRepository(self.database_path)
        try:
            self._pick = repository.home_random_title(
                self._pick_filter, previous, self._pick_side)
            if self._pick is not None:
                rating = repository.home_title_rating(int(self._pick["anime_id"]))
                if rating is not None:
                    self._pick["rating"] = rating
                else:
                    self._pick.pop("rating", None)
                self._pick_facts = repository.home_title_facts(
                    int(self._pick["anime_id"]), self._pick_side)
            else:
                self._pick_facts = None
        finally:
            repository.close()
        self._render_pick()

    def _render_pick(self) -> None:
        box = self._pick_result
        if box is None:
            return
        while child := box.get_first_child():
            box.remove(child)
        box.set_visible(self._pick is not None)
        if self._pick is None:
            return
        # Same height as a poster card (poster plus its text area) so the two sit flush.
        box.append(poster_only_card(self._pick, self._opener([self._pick]),
                                    width=PICK_POSTER_W, height=PICK_POSTER_H))
        side = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6, valign=Gtk.Align.CENTER)
        title = Gtk.Label(label=str(self._pick["title"]), xalign=0, wrap=True)
        title.set_wrap(False)
        # Capped so the text column always fits inside PICK_WIDTH; the full title is in the tooltip.
        title.set_max_width_chars(30)
        title.set_ellipsize(Pango.EllipsizeMode.END)
        title.set_tooltip_text(str(self._pick["title"]))
        title.add_css_class("home-pick-title")
        side.append(title)
        library_type = str(self._pick["library_type"])
        meta = [_PICK_LIBRARY_NAMES.get(library_type, LIBRARY_LABELS.get(library_type, library_type))]
        meta.append(TitleCardData.from_record(self._pick).release_year.label)
        label = Gtk.Label(label=" · ".join(meta), xalign=0)
        label.add_css_class("dim-label")
        label.add_css_class("home-pick-meta")
        side.append(label)
        rating = self._pick.get("rating")
        if isinstance(rating, (int, float)):
            rating_label = Gtk.Label(label=f"★ {float(rating):.1f}", xalign=0)
            rating_label.add_css_class("accent")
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
        facts = self._pick_facts or {}
        contents: list[str] = []
        episodes = int(self._pick.get("episode_count") or 0)
        contents.append(title_content_label(episodes, int(self._pick.get("movie_count") or 0)))
        seasons = facts.get("seasons", [])
        season_names = facts.get("season_names", {})
        if seasons:
            contents.append(", ".join(
                str(season_names.get(number) or f"S{number}") for number in seasons))
        if contents:
            content_label = Gtk.Label(label=" · ".join(contents), xalign=0)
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
        size_label = Gtk.Label(label=format_size(int(self._pick.get("total_size") or 0)), xalign=0)
        size_label.add_css_class("dim-label")
        size_label.add_css_class("home-pick-meta")
        side.append(size_label)
        again = Gtk.Button(label="Pick another", halign=Gtk.Align.START)
        again.connect("clicked", lambda _button: self._roll_pick())
        side.append(again)
        box.append(side)

    # -- page ------------------------------------------------------------

    def reload(self) -> None:
        saved_scroll = self.get_vadjustment().get_value()
        self._clear()
        self._recent_row = None
        self._pick_result = None
        repository = LibraryRepository(self.database_path)
        try:
            overview = repository.home_overview()
            insights: dict[str, object] | None = None
            largest: list[dict[str, object]] = []
            personal_favorites: list[dict[str, object]] = []
            if overview["titles"] == 0:
                recent = opened = rated = []
                available: list[str] = []
                attention: dict[str, int] = {}
                personal_favorites = []
            else:
                available = [kind for kind in LIBRARY_TYPES if overview["libraries"].get(kind)]
                if self._recent_filter not in available:
                    self._recent_filter = None
                recent = repository.home_recent_titles(
                    self._recent_filter, RECENT_LIMIT, self._recent_side)
                opened = repository.home_recently_opened(OPENED_LIMIT)
                rated = repository.home_top_rated(TOP_RATED_LIMIT)
                attention = repository.home_attention()
                insights = repository.home_insights()
                largest = repository.home_largest_titles(SIZE_ROW_LIMIT)
                personal_favorites = repository.home_personal_favorites()
        finally:
            repository.close()

        self.content.append(PageHeader("Home", inset=False))
        name = (self.display_name or "").strip()
        if overview["titles"] == 0:
            self.content.append(Adw.StatusPage(
                icon_name="go-home-symbolic", title="Welcome to Seru",
                description=(f"Welcome, {name}. Choose a library folder or add media to an empty library."
                             if name else
                             "Choose a library folder or add media to an empty library."),
            ))
            return

        greeting = Gtk.Label(label=f"Welcome back, {name}" if name else "Welcome back", xalign=0)
        greeting.add_css_class("home-greeting")
        summary = Gtk.Label(label=self._summary_line(overview), xalign=0)
        summary.add_css_class("dim-label")
        heading = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        heading.append(greeting)
        heading.append(summary)
        self.content.append(heading)

        if personal_favorites:
            self.content.append(self._personal_favorites_section(personal_favorites))

        tiles = self._stat_tiles(insights) if insights else None
        if tiles is not None:
            self.content.append(tiles)
        strip = self._attention_strip(attention)
        if strip is not None:
            self.content.append(strip)
        recent_section = self._recent_section(available, recent)
        recent_and_pick = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=24,
                                  hexpand=True, valign=Gtk.Align.START)
        pick_section = self._pick_section(available)
        pick_section.set_hexpand(False)
        recent_and_pick.append(pick_section)
        if opened:
            opened_row = PosterRow("Recently Opened", self)
            opened_row.set_cards(opened, self._opener(opened),
                                 self._on_open_personal_favorites)
            opened_row.set_hexpand(True)
            recent_and_pick.append(opened_row)
            self.content.append(recent_and_pick)
            self.content.append(recent_section)
        else:
            recent_section.set_hexpand(True)
            recent_and_pick.append(recent_section)
            self.content.append(recent_and_pick)
        if rated:
            row = PosterRow(DESTINATIONS["rankings"], self)
            row.set_cards(rated, self._opener(rated), self._on_open_personal_favorites)
            self.content.append(row)
        panels = self._insight_panels(insights) if insights else None
        if panels is not None:
            self.content.append(panels)
        if largest:
            row = PosterRow("Largest Titles", self)
            row.set_cards(largest, self._opener(largest), self._on_open_personal_favorites, include_size=True)
            self.content.append(row)

        GLib.idle_add(self._restore_scroll, saved_scroll)

    def _restore_scroll(self, value: float) -> bool:
        adjustment = self.get_vadjustment()
        adjustment.set_value(max(0.0, min(value, adjustment.get_upper() - adjustment.get_page_size())))
        return GLib.SOURCE_REMOVE

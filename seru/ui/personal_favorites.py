"""Personal Favorites page.

Wide layout (the page area is wider than ~1300px): a grid of backdrop tiles for the ranked
Top list on the left (#1 in gold, the rest of the top seven with accent badges), and two
narrow panels on the right: a taste summary and the Top list's share of the library. Under the grid, titles that dropped off
the ranking; below that, your honorable mentions: titles you starred but have not ranked.

Tiles also show how far each title moved in the latest editing session, and a "New episodes"
(or "New movie") badge when the title has anything in Downloads & Unwatched.

At 1300px or narrower the panels move under the grid and sit side by side, and at 900px or
narrower they stack. Their compact width is capped at 300px in every layout. The tile grid
reflows by itself (4 -> 3 -> 2 columns) as the width shrinks.

The order comes from personal_favorites.json. An entry in that file that matches nothing in the
library gets a dimmed "Not in library" tile at its rank, so a typo or a missing title shows up
instead of leaving a silent gap.

"Edit ranking" adds controls to each tile (move up, move down, move to a rank, re-place,
remove), an "Add Title…" picker for any library title, an "Add to ranking" button on each
starred title and "Add back" on each dropped one. Adding takes either a typed rank or "This or
that?" comparisons; when the ranking is full, the last title drops off.
Every change rewrites the JSON file (see favorites.py) and offers Undo where it matters.
"""
from __future__ import annotations

from collections import Counter
from collections.abc import Callable, Mapping
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from datetime import date
from pathlib import Path

from gi.repository import GLib

from ..config.settings import LIBRARY_LABELS, LIBRARY_TYPES
from ..database.repository import LibraryRepository
from ..favorites import (
    MAX_NOTE_LENGTH, MAX_RANKED, FavoritesEditError, Placement, Snapshot, add_favorite, begin_session,
    dropped_off, end_session, favorites, move_favorite, movements, name_key, remove_favorite,
    restore_favorites, sessions, rank_history, set_note,
)
from ..favorites_restore import RestorePreview, prepare_restore, restore_preview
from ..favorites_export import serialize_favorites, write_export
from ..favorites import _history_path, _user_favorites_path
from .library_favorites import LibraryFavoritesDialog
from ..presentation.wording import ACTIONS, DESTINATIONS, UNKNOWN_YEAR
from ..presentation.cards import TitleCardData
from ..presentation.favorites_filter import filter_favorites, filter_honorable_mentions, watched_library_summary
from ..presentation.favorites_snapshot import FavoriteSnapshot
from ..presentation.taste import _genres, _payload, _studios
from ..presentation.waiting import waiting_for_files
from .library_cards import attach_watching_menu, poster_card, poster_picture
from .library_data import open_repository
from .library_format import format_size
from .library_gi import Adw, Gdk, Gtk, Pango
from .library_style import install_detail_css
from .page_header import PageHeader

TILE_H = 180              # tile height; five rows come out level with the side panels
TILE_MIN_W = 200          # natural width the tile grid plans its columns around
SIDE_W = 300              # compact maximum width of each summary panel
PANEL_TEXT_CHARS = 28     # wrapping panel text asks for no more width than this
WIDE_BELOW = 1300         # at or under this page width the panels move under the grid
NARROW_BELOW = 900        # at or under this page width the panels stack
TOP_ACCENT = 7            # ranks 2..N get an accent-coloured badge; #1 is always gold
GENRE_ROWS = 8
STUDIO_ROWS = 3
CHOICE_W, CHOICE_H = 280, 160   # artwork size in the "This or that?" dialog
BELOW_NAMES = 3           # titles named in the "below 1080p" note
_FAVORITES_WORKERS = ThreadPoolExecutor(max_workers=4, thread_name_prefix="SeruFavorites")


def _read_entries() -> list[dict[str, object]]:
    """Read one independent ranking rather than an in-flight shared cache value."""
    return deepcopy(favorites.__wrapped__())

# Resolution labels as LibraryRepository.home_title_facts reports them, best first.
_RESOLUTION_ORDER = ("2160p", "1440p", "1080p", "720p", "480p", "360p")

_CSS = b"""
.favorites-tile { padding: 0; }
.favorites-tile-shade {
    background-image: linear-gradient(to top, alpha(black, 0.88), alpha(black, 0));
    padding: 34px 10px 8px 10px;
}
.favorites-tile-title { color: white; font-weight: 700; }
.favorites-tile-details { color: alpha(white, 0.8); font-size: 0.85em; }
.favorites-tile.first {
    border: 2px solid @seru_gold; box-shadow: 0 0 10px alpha(@seru_gold, 0.35);
}
.favorites-rank {
    background-color: alpha(black, 0.62); color: white; font-weight: 800; font-size: 18px;
    padding: 0 9px; margin: 8px; border-radius: 8px; min-width: 18px;
}
.favorites-rank.elite { background-color: @seru_gold_fill; color: @seru_gold_fg; }
.favorites-rank.first {
    background-color: @seru_gold_fill; color: @seru_gold_fg;
}
.favorites-tile-rating {
    background-color: alpha(black, 0.62); color: @seru_gold_fill; font-weight: 700; font-size: 12px;
    padding: 1px 7px; margin: 8px; border-radius: 8px;
}
.favorites-missing { opacity: 0.55; }
.favorites-missing-rank { font-size: 26px; font-weight: 800; }
.favorites-panel { padding: 14px; }
.favorites-panel progressbar > trough { min-width: 60px; }
.favorites-move {
    background-color: alpha(black, 0.62); font-weight: 800; font-size: 11px;
    padding: 1px 6px; margin-left: -3px; border-radius: 6px;
}
.favorites-move.up { color: @green_3; }
.favorites-move.down { color: @red_3; }
.favorites-move.new { color: @blue_3; }
.favorites-waiting {
    background-color: @accent_bg_color; color: white; font-weight: 700; font-size: 11px;
    padding: 1px 7px; margin-right: 8px; border-radius: 8px;
}
.favorites-dropped { padding: 8px 10px; }
.favorites-choice { padding: 0 0 10px 0; }
flowbox.favorites-flat > flowboxchild { padding: 0; }
.favorites-edit-bar { background-color: alpha(black, 0.72); border-radius: 12px; padding: 2px; }
.favorites-edit-bar button { color: white; min-width: 28px; min-height: 28px; padding: 0; }
.favorites-edit-bar button:disabled { opacity: 0.35; }
"""
_css_provider: Gtk.CssProvider | None = None


def _install_css() -> None:
    global _css_provider
    if _css_provider is not None:
        return
    display = Gdk.Display.get_default()
    if display is None:
        return
    provider = Gtk.CssProvider()
    provider.load_from_data(_CSS)
    Gtk.StyleContext.add_provider_for_display(
        display, provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION
    )
    _css_provider = provider


def _dominant_resolution(repository: LibraryRepository, card: Mapping[str, object]) -> str:
    """The resolution most of the title's files have, or "Unknown" if none were probed."""
    side = str(card.get("collection") or "preferred")
    counts = repository.home_title_facts(int(card["anime_id"]), side).get("resolutions") or {}
    known = {label: count for label, count in counts.items() if label in _RESOLUTION_ORDER}
    if not known:
        return "Unknown"
    return max(known, key=lambda label: (known[label], -_RESOLUTION_ORDER.index(label)))


# -- small helpers ----------------------------------------------------------------------


def _marker(changes: Mapping[str, int | None], title: str) -> tuple[str, str] | None:
    """Text and style class for a tile's movement marker."""
    if title not in changes:
        return None
    places = changes[title]
    if places is None:
        return "NEW", "new"
    return (f"▲{places}", "up") if places > 0 else (f"▼{-places}", "down")


def _short_date(text: str) -> str:
    try:
        day = date.fromisoformat(text)
    except ValueError:
        return ""
    year = "" if day.year == date.today().year else f" {day.year}"
    return f"{day.day} {day:%b}{year}"


def _plural(count: int, noun: str) -> str:
    return f"{count:,} {noun}{'' if count == 1 else 's'}"


def _percent(part: float, whole: float) -> str:
    if whole <= 0:
        return "–"
    value = part / whole * 100
    return f"{value:.0f}%" if value >= 10 else f"{value:.1f}%"


def _is_movie(card: Mapping[str, object]) -> bool:
    return not int(card.get("episode_count") or 0) and int(card.get("movie_count") or 0) > 0


def _short_facts(card: Mapping[str, object]) -> str:
    return TitleCardData.from_record(card).details


def _label(text: str, *classes: str, xalign: float = 0, wrap: bool = False,
           **kwargs: object) -> Gtk.Label:
    label = Gtk.Label(label=text, xalign=xalign, wrap=wrap, **kwargs)
    for name in classes:
        label.add_css_class(name)
    return label


def _panel_text(text: str, *classes: str, **kwargs: object) -> Gtk.Label:
    """Wrapping text for a side panel. Without the cap, one long line widens the whole column."""
    return _label(text, *classes, wrap=True, wrap_mode=Pango.WrapMode.WORD_CHAR,
                  max_width_chars=PANEL_TEXT_CHARS, **kwargs)


def _clear(container: Gtk.Widget) -> None:
    while child := container.get_first_child():
        container.remove(child)


class _TileSlot(Gtk.Widget):
    """Holds one tile at a fixed natural width and a fixed height.

    A FlowBox plans its columns from its children's natural width, and a backdrop's own size
    would otherwise make every tile enormous (one column). Pinning the natural width to
    TILE_MIN_W lets the FlowBox fit as many columns as the page allows and then stretch the
    tiles to fill the row. The chosen height is fixed for the tile: ranked cards reserve at least TILE_H,
    increasing it for text measured at TILE_MIN_W so larger fonts remain readable
    even when the FlowBox stretches its columns.
    """

    __gtype_name__ = "SeruFavoriteTileSlot"

    def __init__(self, width: int = TILE_MIN_W, height: int = TILE_H) -> None:
        super().__init__()
        self._width = width
        self._height = height
        self._child: Gtk.Widget | None = None

    def set_child(self, child: Gtk.Widget) -> None:
        self._child = child
        child.set_parent(self)

    def do_measure(self, orientation: Gtk.Orientation,
                   for_size: int) -> tuple[int, int, int, int]:
        if orientation == Gtk.Orientation.HORIZONTAL:
            return self._width, self._width, -1, -1
        return self._height, self._height, -1, -1

    def do_size_allocate(self, width: int, height: int, baseline: int) -> None:
        if self._child is not None:
            self._child.allocate(width, height, baseline, None)

    def do_dispose(self) -> None:
        if self._child is not None:
            self._child.unparent()
            self._child = None
        Gtk.Widget.do_dispose(self)


# -- tiles ------------------------------------------------------------------------------


def _slot(widget: Gtk.Widget, height: int = TILE_H) -> Gtk.Widget:
    slot = _TileSlot(height=height)
    slot.set_child(widget)
    return slot


def _with_controls(widget: Gtk.Widget, controls: Gtk.Widget | None) -> Gtk.Widget:
    """Lay edit controls over a tile as its sibling, so they are not buttons inside a button."""
    if controls is None:
        return widget
    overlay = Gtk.Overlay(child=widget)
    overlay.add_overlay(controls)
    return overlay


def _defer(callback: Callable[[], None]) -> None:
    """Run `callback` after the current click or popover has finished.

    An edit rebuilds the tiles, including the button that was just clicked, so it must not run
    inside that button's own signal handler.
    """
    def run() -> bool:
        callback()
        return GLib.SOURCE_REMOVE
    GLib.idle_add(run)


def _ranked_tile(rank: int, card: Mapping[str, object], extras: Mapping[str, object],
                 on_open: Callable[[], None],
                 controls: Gtk.Widget | None = None,
                 marker: tuple[str, str] | None = None, note: str = "") -> Gtk.Widget:
    """Backdrop tile: rank and movement top-left, rating and Downloads badge top-right,
    title and facts over a gradient."""
    # Titles with no backdrop fall back to their poster, cropped to the tile.
    art = card.get("backdrop_path") or card.get("artwork_path")
    overlay = Gtk.Overlay(child=poster_picture(art))

    title = str(card["title"])
    data = TitleCardData.from_record(card)
    facts = data.facts
    shade = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=1,
                    halign=Gtk.Align.FILL, valign=Gtk.Align.END)
    shade.add_css_class("favorites-tile-shade")
    name = _label(title, "favorites-tile-title", wrap=True, yalign=0, lines=2,
                  ellipsize=Pango.EllipsizeMode.END)
    name.set_wrap_mode(Pango.WrapMode.WORD_CHAR)
    shade.append(name)
    shade.append(_label(data.release_year.label, "favorites-tile-details", wrap=True))
    counts = data.facts.removeprefix(data.release_year.label + " · ")
    shade.append(_label(counts, "favorites-tile-details", wrap=True,
                        wrap_mode=Pango.WrapMode.WORD_CHAR))
    matches = card.get("personal_rank_matches")
    if matches:
        kind = str(card["library_type"])
        shade.append(_label(LIBRARY_LABELS.get(kind, kind), "favorites-tile-details", wrap=True))
    overlay.add_overlay(shade)

    badge = _label(str(rank), "favorites-rank", xalign=0.5,
                   halign=Gtk.Align.START, valign=Gtk.Align.START)
    if rank == 1:
        badge.add_css_class("first")
    elif rank <= TOP_ACCENT:
        badge.add_css_class("elite")
    corner = Gtk.Box(halign=Gtk.Align.START, valign=Gtk.Align.START)
    corner.append(badge)
    if marker:
        moved = _label(marker[0], "favorites-move", marker[1], valign=Gtk.Align.CENTER)
        moved.set_tooltip_text("Since your latest editing session began")
        corner.append(moved)
    overlay.add_overlay(corner)

    tags = Gtk.Box(orientation=Gtk.Orientation.VERTICAL,
                   halign=Gtk.Align.END, valign=Gtk.Align.START)
    rating = extras.get("rating")
    if isinstance(rating, (int, float)):
        tags.append(_label(f"★ {float(rating):.1f}", "favorites-tile-rating", xalign=0.5,
                           halign=Gtk.Align.END))
    waiting = extras.get("waiting")
    if isinstance(waiting, Mapping):
        tags.append(_label(str(waiting["badge"]), "favorites-waiting", halign=Gtk.Align.END))
    if matches:
        tags.append(_label("Multiple matches", "favorites-waiting", halign=Gtk.Align.END))
    overlay.add_overlay(tags)

    button = Gtk.Button(child=overlay, halign=Gtk.Align.FILL, valign=Gtk.Align.FILL,
                        hexpand=True, vexpand=True)
    button.set_overflow(Gtk.Overflow.HIDDEN)  # round the artwork's corners with the card
    button.add_css_class("card")
    button.add_css_class("favorites-tile")
    if rank == 1:
        button.add_css_class("first")
    tooltip = f"#{rank} {title}\n{facts}"
    if isinstance(waiting, Mapping):
        tooltip += f"\nIn Downloads: {waiting['line']}"
    if matches:
        descriptions = [f"{match['title']} · {LIBRARY_LABELS.get(str(match['library_type']), str(match['library_type']))}"
                        for match in matches]
        tooltip += "\nThis rank matches multiple titles:\n" + "\n".join(descriptions)
    if note:
        tooltip += f"\nNote: {note}"
    button.set_tooltip_text(tooltip)
    button.connect("clicked", lambda _button: on_open())
    attach_watching_menu(button, int(card["anime_id"]), (data.library_type, data.title_key))
    height = max(TILE_H, shade.measure(Gtk.Orientation.VERTICAL, TILE_MIN_W)[0] + 48)
    return _slot(_with_controls(button, controls), height)


def _missing_tile(rank: int, title: str, controls: Gtk.Widget | None = None,
                  note: str = "", on_add_wishlist: Callable[[], None] | None = None) -> Gtk.Widget:
    box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2,
                  halign=Gtk.Align.CENTER, valign=Gtk.Align.CENTER, margin_start=8, margin_end=8)
    box.append(_label(str(rank), "favorites-missing-rank", xalign=0.5))
    box.append(_label(title, xalign=0.5, wrap=True, justify=Gtk.Justification.CENTER,
                      lines=2, ellipsize=Pango.EllipsizeMode.END))
    box.append(_label(UNKNOWN_YEAR, "dim-label", "caption", xalign=0.5))
    box.append(_label("Not in library", "dim-label", "caption", xalign=0.5))
    if on_add_wishlist is not None:
        add = Gtk.Button(label=ACTIONS["add_to_wishlist"], halign=Gtk.Align.CENTER,
                         margin_top=4)
        add.connect("clicked", lambda _button: _defer(on_add_wishlist))
        box.append(add)
    card = Gtk.Box(halign=Gtk.Align.FILL, valign=Gtk.Align.FILL, hexpand=True, vexpand=True)
    card.append(box)
    card.set_overflow(Gtk.Overflow.HIDDEN)
    card.add_css_class("card")
    card.add_css_class("favorites-missing")
    if note:
        card.set_tooltip_text(f"#{rank} {title}\nNote: {note}")
        card.set_focusable(True)
    height = max(TILE_H, box.measure(Gtk.Orientation.VERTICAL, TILE_MIN_W - 16)[0] + 16)
    return _slot(_with_controls(card, controls), height)


# -- panels -----------------------------------------------------------------------------


def _panel(title: str) -> tuple[Gtk.Box, Gtk.Box]:
    """A card with a heading, and the box its content goes into."""
    panel = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10, hexpand=True,
                    valign=Gtk.Align.START)
    panel.add_css_class("card")
    panel.add_css_class("favorites-panel")
    panel.append(_panel_text(title, "heading"))
    body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
    panel.append(body)
    return panel, body


def _bar(fraction: float) -> Gtk.ProgressBar:
    return Gtk.ProgressBar(fraction=max(0.0, min(1.0, fraction)), valign=Gtk.Align.CENTER,
                           hexpand=True)


def _genre_row(name: str, count: int, peak: int) -> Gtk.Widget:
    row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
    row.append(_label(name, max_width_chars=12, tooltip_text=name,
                      ellipsize=Pango.EllipsizeMode.END))
    row.append(_bar(count / peak))
    row.append(_label(str(count), "dim-label", xalign=1, width_chars=2))
    return row


def _two_line_bar(name: str, value: str, fraction: float) -> Gtk.Widget:
    top = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
    top.append(_label(name, hexpand=True, wrap=True, wrap_mode=Pango.WrapMode.WORD_CHAR))
    top.append(_label(value, "dim-label", xalign=1, wrap=True,
                      wrap_mode=Pango.WrapMode.WORD_CHAR, max_width_chars=20))
    box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=3)
    box.append(top)
    box.append(_bar(fraction))
    return box


# -- notes ------------------------------------------------------------------------------


class _NoteDialog(Adw.Dialog):
    """Edit one short note; an empty value removes it."""

    def __init__(self, title: str, note: str, on_save: Callable[[str], None]) -> None:
        super().__init__(title="Edit Note", content_width=440)
        self.note_entry = Gtk.Entry(text=note, placeholder_text="Why is this a favorite?")
        self.note_entry.set_hexpand(True)
        note_label = Gtk.Label(label="_Note", use_underline=True, xalign=0)
        note_label.set_mnemonic_widget(self.note_entry)
        self.note_error = _label("", "error", wrap=True, visible=False)
        self.save_button = Gtk.Button(label="Save")
        self.save_button.add_css_class("suggested-action")
        cancel = Gtk.Button(label="Cancel")
        cancel.connect("clicked", lambda _button: self.close())

        def save(*_args: object) -> None:
            value = self.note_entry.get_text()
            if len(value.strip()) > MAX_NOTE_LENGTH:
                self.note_error.set_label(f"Notes can be at most {MAX_NOTE_LENGTH} characters.")
                self.note_error.set_visible(True)
                return
            self.close()
            _defer(lambda: on_save(value))

        self.save_button.connect("clicked", save)
        self.note_entry.connect("activate", save)
        actions = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8,
                          halign=Gtk.Align.END)
        actions.append(cancel)
        actions.append(self.save_button)
        body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12,
                       margin_top=18, margin_bottom=18, margin_start=18, margin_end=18)
        body.append(_label(title, "heading", wrap=True, wrap_mode=Pango.WrapMode.WORD_CHAR))
        body.append(_label("Leave blank to remove the note.", "dim-label", wrap=True))
        body.append(note_label)
        body.append(self.note_entry)
        body.append(self.note_error)
        body.append(actions)
        view = Adw.ToolbarView(content=body)
        view.add_top_bar(Adw.HeaderBar())
        self.set_child(view)


# -- "This or that?" ----------------------------------------------------------------------


class _RestoreDialog(Adw.Dialog):
    """Preview a past ranking; only the explicit Restore button writes it."""

    __gtype_name__ = "SeruFavoritesRestoreDialog"

    def __init__(self, session_index: int, expected: dict,
                 on_restored: Callable[[Snapshot], None]) -> None:
        super().__init__(title="Preview Restore", content_width=500, content_height=580)
        self._generation = 0
        self._on_restored = on_restored
        self.preview: RestorePreview | None = None
        self.body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10,
                            margin_top=12, margin_bottom=18, margin_start=18, margin_end=18)
        scroller = Gtk.ScrolledWindow(vexpand=True, hscrollbar_policy=Gtk.PolicyType.NEVER,
                                      child=self.body)
        self.cancel_button = Gtk.Button(label="Cancel")
        self.cancel_button.connect("clicked", lambda _button: self.close())
        self.restore_button = Gtk.Button(label="Restore Ranking", sensitive=False)
        self.restore_button.add_css_class("destructive-action")
        self.restore_button.connect("clicked", self._confirm)
        actions = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8,
                          halign=Gtk.Align.END, margin_top=8, margin_bottom=12,
                          margin_start=18, margin_end=18)
        actions.append(self.cancel_button)
        actions.append(self.restore_button)
        content = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        content.append(scroller)
        content.append(actions)
        view = Adw.ToolbarView(content=content)
        view.add_top_bar(Adw.HeaderBar())
        self.set_child(view)
        self.connect("closed", self._closed)
        self.body.append(_label("Preparing preview…", "dim-label", wrap=True))
        self._generation += 1
        generation = self._generation

        def work() -> None:
            try:
                preview = prepare_restore(session_index, expected_record=expected)
                error = None
            except Exception as caught:
                preview, error = None, str(caught)
            GLib.idle_add(self._show_preview, generation, preview, error)

        _FAVORITES_WORKERS.submit(work)

    def _closed(self, _dialog: Adw.Dialog) -> None:
        self._generation += 1

    def _show_preview(self, generation: int, preview: RestorePreview | None,
                      error: str | None) -> bool:
        if generation != self._generation:
            return GLib.SOURCE_REMOVE
        _clear(self.body)
        if error is not None or preview is None:
            self.body.append(_label(f"Could not prepare restore: {error or 'Please try again.'}",
                                    "error", wrap=True))
            return GLib.SOURCE_REMOVE
        self.preview = preview
        self.body.append(_label("Restore this ranking?", "heading", wrap=True))
        if preview.legacy:
            self.body.append(_label(
                "This older session saved titles only. Entry details were reconstructed from "
                "the current ranking and dropped entries where possible.", "dim-label", wrap=True))
        warnings = {int(item["rank"]): str(item["reason"]) for item in preview.warnings}
        for entry in preview.entries:
            rank = int(entry["rank"])
            self.body.append(_label(f"#{rank}  {entry['title']}", wrap=True,
                                    wrap_mode=Pango.WrapMode.WORD_CHAR))
            if rank in warnings:
                explanation = ("No saved entry details were found" if warnings[rank] == "missing"
                               else "Multiple saved entries match")
                self.body.append(_label(f"{explanation}; only the title can be restored.",
                                        "error", "caption", wrap=True))
        self.restore_button.set_sensitive(True)
        return GLib.SOURCE_REMOVE

    def _confirm(self, _button: Gtk.Button) -> None:
        if self.preview is None:
            return
        self.restore_button.set_sensitive(False)
        self.cancel_button.set_sensitive(False)
        self.set_can_close(False)
        preview = self.preview
        generation = self._generation

        def work() -> None:
            try:
                snapshot, error = restore_preview(preview), None
            except Exception as caught:
                snapshot, error = None, str(caught)
            GLib.idle_add(self._finished, generation, snapshot, error)

        _FAVORITES_WORKERS.submit(work)

    def _finished(self, generation: int, snapshot: Snapshot | None, error: str | None) -> bool:
        if error is None and snapshot is not None:
            if generation == self._generation and self.get_parent() is not None:
                self.set_can_close(True)
                self.close()
            self._on_restored(snapshot)
            return GLib.SOURCE_REMOVE
        if generation != self._generation:
            return GLib.SOURCE_REMOVE
        if error is not None or snapshot is None:
            self.body.append(_label(f"Could not restore: {error or 'Please try again.'}",
                                    "error", wrap=True))
            self.set_can_close(True)
            self.cancel_button.set_sensitive(True)
            return GLib.SOURCE_REMOVE


class _HistoryDialog(Adw.Dialog):
    """Read-only history, loaded independently of the ranking page."""

    __gtype_name__ = "SeruFavoritesHistoryDialog"

    def __init__(self, on_restored: Callable[[Snapshot], None]) -> None:
        super().__init__(title="Ranking History", content_width=560, content_height=620)
        self._generation = 0
        self._records: list[dict] = []
        self._titles: list[str] = []
        self._on_restored = on_restored
        self.body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12,
                            margin_top=12, margin_bottom=18, margin_start=18, margin_end=18)
        self.scroller = Gtk.ScrolledWindow(vexpand=True,
                                           hscrollbar_policy=Gtk.PolicyType.NEVER,
                                           child=self.body)
        view = Adw.ToolbarView(content=self.scroller)
        view.add_top_bar(Adw.HeaderBar())
        self.set_child(view)
        self.connect("closed", self._closed)
        self._load()

    def _closed(self, _dialog: Adw.Dialog) -> None:
        self._generation += 1

    def _load(self) -> None:
        self._generation += 1
        generation = self._generation
        _clear(self.body)
        self.body.append(_label("Loading history…", "dim-label", wrap=True))

        def work() -> None:
            try:
                records, error = sessions(), None
            except Exception as caught:
                records, error = [], str(caught)
            GLib.idle_add(self._show, generation, records, error)

        _FAVORITES_WORKERS.submit(work)

    def _show(self, generation: int, records: list[dict], error: str | None) -> bool:
        if generation != self._generation:
            return GLib.SOURCE_REMOVE
        _clear(self.body)
        if error is not None:
            self.body.append(_label(f"Could not load ranking history: {error}",
                                    "error", wrap=True))
            retry = Gtk.Button(label="Retry", halign=Gtk.Align.START)
            retry.connect("clicked", lambda _button: self._load())
            self.body.append(retry)
            return GLib.SOURCE_REMOVE
        if not records:
            self.body.append(_label("No history yet", "dim-label", wrap=True))
            return GLib.SOURCE_REMOVE

        self._records = records
        names: dict[str, str] = {}
        for record in records:
            for title in [*(record.get("before") or []), *(record.get("after") or [])]:
                names.setdefault(name_key(title), title)
        self._titles = sorted(names.values(), key=str.casefold)
        if self._titles:
            self.body.append(_label("Rank across sessions", "heading"))
            self.body.append(_label(
                "Historical entries with the same name cannot be distinguished.",
                "dim-label", "caption", wrap=True))
            self.title_select = Gtk.DropDown.new_from_strings(self._titles)
            self.title_select.connect("notify::selected", self._selected_title)
            self.body.append(self.title_select)
            self.rank_list = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
            self.body.append(self.rank_list)
            self._selected_title(self.title_select, None)

        self.body.append(_label("Sessions", "heading", margin_top=8))
        for index, record in enumerate(records):
            self.body.append(self._session_row(record, len(records) - index - 1))
        return GLib.SOURCE_REMOVE

    @staticmethod
    def _date(record: Mapping[str, object]) -> str:
        return str(record.get("date") or "Date unknown")

    def _selected_title(self, select: Gtk.DropDown, _pspec: object) -> None:
        _clear(self.rank_list)
        index = select.get_selected()
        if index >= len(self._titles):
            return
        for record in rank_history(self._titles[index], self._records):
            rank = record["rank"]
            value = ("Unavailable" if not record["available"] else
                     f"#{rank}" if rank is not None else "Not ranked")
            self.rank_list.append(_label(f"{self._date(record)} · {value}", wrap=True))

    def _session_row(self, record: dict, session_index: int) -> Gtk.Widget:
        row = Adw.ExpanderRow(title=GLib.markup_escape_text(self._date(record)))
        restore = Gtk.Button(label="Restore…", valign=Gtk.Align.CENTER,
                             sensitive=not record.get("incomplete"))
        restore.connect("clicked", lambda _button: self._open_restore(session_index, record))
        row.add_suffix(restore)
        if record.get("incomplete"):
            row.set_subtitle("Older session: final ranking unavailable")
            return row
        entered, moved, dropped = (record[key] for key in ("entered", "moved", "dropped"))
        row.set_subtitle(f"{len(entered)} entered · {len(moved)} moved · {len(dropped)} dropped")
        for label, changes in (("Entered", entered), ("Moved", moved), ("Dropped", dropped)):
            for change in changes:
                before, after = change["before_rank"], change["after_rank"]
                detail = (f"#{after}" if before is None else f"was #{before}" if after is None
                          else f"#{before} → #{after}")
                child = Adw.ActionRow(title=GLib.markup_escape_text(str(change["title"])),
                                      subtitle=f"{label} · {detail}")
                row.add_row(child)
        return row

    def _open_restore(self, session_index: int, record: dict) -> None:
        def restored(snapshot: Snapshot) -> None:
            self.close()
            self._on_restored(snapshot)
        self.restore_dialog = _RestoreDialog(session_index, record, restored)
        self.restore_dialog.present(self)


class _PlacementDialog(Adw.Dialog):
    """Shows the title being placed beside one ranked title at a time until its rank is known."""

    __gtype_name__ = "SeruPlacementDialog"

    def __init__(self, newcomer: tuple[str, str, object],
                 opponents: list[tuple[str, str, object]], placement: Placement,
                 on_done: Callable[[int], None]) -> None:
        """`newcomer` and each opponent are (title, caption, artwork path)."""
        super().__init__(title=ACTIONS["compare_titles"].rstrip("…"), content_width=2 * CHOICE_W + 48)
        self._newcomer = newcomer
        self._opponents = opponents
        self._placement = placement
        self._on_done = on_done

        self.step = _label("", "dim-label", xalign=0.5)
        self.choices = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12,
                               homogeneous=True)
        self.back = Gtk.Button(label="Back", halign=Gtk.Align.CENTER)
        self.back.connect("clicked", lambda _button: _defer(self._go_back))
        body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12, margin_top=6,
                       margin_bottom=18, margin_start=18, margin_end=18)
        body.append(_label("Which do you rank higher?", "heading", xalign=0.5))
        body.append(self.step)
        body.append(self.choices)
        body.append(self.back)
        view = Adw.ToolbarView(content=body)
        view.add_top_bar(Adw.HeaderBar())
        self.set_child(view)
        self._show()

    def _show(self) -> None:
        index = self._placement.opponent
        if index is None:
            return
        _clear(self.choices)
        self.step.set_label(f"Pick {self._placement.asked + 1} of up to "
                            f"{self._placement.most_questions}")
        self.choices.append(self._choice(*self._newcomer, newcomer_wins=True))
        self.choices.append(self._choice(*self._opponents[index], newcomer_wins=False))
        self.choices.set_sensitive(True)
        self.back.set_sensitive(self._placement.asked > 0)

    def _choice(self, title: str, caption: str, art: object,
                newcomer_wins: bool) -> Gtk.Widget:
        slot = _TileSlot(CHOICE_W, CHOICE_H)
        picture = poster_picture(art)
        picture.set_overflow(Gtk.Overflow.HIDDEN)
        slot.set_child(picture)
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        box.append(slot)
        # One line, so the dialog keeps its height from one question to the next.
        box.append(_label(title, "heading", xalign=0.5, max_width_chars=24, tooltip_text=title,
                          ellipsize=Pango.EllipsizeMode.END, margin_start=8, margin_end=8))
        box.append(_label(caption, "dim-label", "caption", xalign=0.5, wrap=True,
                          max_width_chars=24, wrap_mode=Pango.WrapMode.WORD_CHAR))
        button = Gtk.Button(child=box)
        button.set_overflow(Gtk.Overflow.HIDDEN)
        button.add_css_class("card")
        button.add_css_class("favorites-choice")
        button.set_tooltip_text(f"{title}\n{caption}")

        def clicked(_button: Gtk.Button) -> None:
            self.choices.set_sensitive(False)  # one answer per question
            _defer(lambda: self._choose(newcomer_wins))
        button.connect("clicked", clicked)
        return button

    def _choose(self, newcomer_wins: bool) -> None:
        self._placement.choose(newcomer_wins)
        if self._placement.opponent is None:
            self.close()
            self._on_done(self._placement.position)
        else:
            self._show()

    def _go_back(self) -> None:
        self._placement.back()
        self._show()


class PersonalFavoritesPage(Adw.BreakpointBin):
    """The ranked Personal Top tiles, summary panels, and the titles waiting around them."""

    def __init__(self, database_path: Path, on_open_title: Callable[..., None],
                 on_open_personal_favorites: Callable[[], None] | None = None,
                 on_add_wishlist: Callable[[str], None] | None = None) -> None:
        super().__init__()
        _install_css()
        install_detail_css()
        self.database_path = database_path
        self.on_open_title = on_open_title
        self.on_open_personal_favorites = on_open_personal_favorites
        self.on_add_wishlist = on_add_wishlist
        self.set_size_request(320, 240)
        self._editing = False
        self._has_entries = False
        self._has_starred = False
        self._all_missing = False
        self._loading = False
        self._load_error = False
        self._generation = 0
        self._picker_generation = 0
        self._library_filter: str | None = None
        self._honorable_query = ""
        self._honorable_sort = "title"
        self._loaded_entries: list[dict[str, object]] = []
        self._loaded_data: dict[str, object] | None = None
        self._ranked_count = 0
        self._card_faces: dict[int, tuple[str, object, str]] = {}  # title, art, facts by rank
        self._available_cards: list[dict[str, object]] = []
        self.placement_dialog: _PlacementDialog | None = None
        self._edit_widgets: list[Gtk.Widget] = []
        self._toast: Adw.Toast | None = None

        column = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12,
                         margin_top=12, margin_bottom=24, margin_start=18, margin_end=18)
        self.header = PageHeader(DESTINATIONS["personal-favorites"], inset=False)
        self.summary_label = self.header.subtitle

        self.add_menu = Gtk.MenuButton(label="Add Title…", valign=Gtk.Align.CENTER,
                                       visible=False, popover=self._build_add_popover())
        self.edit_button = Gtk.ToggleButton(label=ACTIONS["edit_ranking"].rstrip("…"), valign=Gtk.Align.CENTER)
        self.edit_button.connect("toggled", self._on_edit_toggled)
        self.history_button = Gtk.Button(label="History", valign=Gtk.Align.CENTER,
                                         tooltip_text="Show ranking history")
        self.history_button.connect("clicked", lambda _button: self._open_history())
        self.header.actions.append(self.history_button)
        library_lists_button = Gtk.Button(label="Library Top 20", valign=Gtk.Align.CENTER)
        library_lists_button.connect("clicked", self._open_library_lists)
        self.header.actions.append(library_lists_button)
        export_choices = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4,
                                 margin_top=8, margin_bottom=8, margin_start=8, margin_end=8)
        for label, format_name in (("Markdown", "markdown"), ("JSON", "json")):
            choice = Gtk.Button(label=label)
            choice.connect("clicked", lambda _button, fmt=format_name: self._choose_export(fmt))
            export_choices.append(choice)
        export_help = _label("Includes ranks, titles and notes from the full list.",
                             "dim-label", wrap=True, max_width_chars=28)
        export_choices.append(export_help)
        self.export_popover = Gtk.Popover(child=export_choices)
        self.export_button = Gtk.MenuButton(label="Export…", valign=Gtk.Align.CENTER,
                                            popover=self.export_popover)
        self.header.actions.append(self.export_button)
        self.header.actions.append(self.add_menu)
        self.header.actions.append(self.edit_button)
        column.append(self.header)
        self.filter_buttons: dict[str | None, Gtk.ToggleButton] = {}
        filters = Gtk.FlowBox(selection_mode=Gtk.SelectionMode.NONE,
                              min_children_per_line=1, max_children_per_line=5,
                              row_spacing=4, column_spacing=4, halign=Gtk.Align.START)
        leader = None
        for library, label in ((None, "All"), ("anime", "Anime"), ("tv", "TV"),
                               ("movies", "Movies"), ("cartoons", "Cartoons")):
            button = Gtk.ToggleButton(label=label)
            button.add_css_class("pill")
            if leader is None:
                leader = button
                button.set_active(True)
            else:
                button.set_group(leader)
            button.connect("toggled", self._on_library_filter_toggled, library)
            self.filter_buttons[library] = button
            filters.append(button)
        column.append(filters)
        self.rank_hint = _label(
            "Nothing is ranked yet. Use Add Title… above, or Add to ranking on a starred "
            "title below.", "dim-label", wrap=True, visible=False)
        column.append(self.rank_hint)

        self.body = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12,
                            hexpand=True, vexpand=True)
        self.tiles = Gtk.FlowBox(
            selection_mode=Gtk.SelectionMode.NONE, homogeneous=True,
            min_children_per_line=1, max_children_per_line=4,
            row_spacing=12, column_spacing=12,
            hexpand=True, valign=Gtk.Align.START,
        )
        self.tiles.add_css_class("favorites-flat")
        main = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12, hexpand=True)
        main.append(self.tiles)
        self.filter_empty = _label("No ranked favorites or starred titles in this library.",
                                   "dim-label", wrap=True, visible=False)
        main.append(self.filter_empty)
        self.dropped_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6,
                                   visible=False)
        self.dropped_heading = _label("", "show-section-title")
        self.dropped_box.append(self.dropped_heading)
        # Keep this one filling the width. With halign START it is measured as several
        # chips per row, then given one, and spills over the heading below.
        self.dropped_grid = Gtk.FlowBox(
            selection_mode=Gtk.SelectionMode.NONE, min_children_per_line=1,
            max_children_per_line=6, row_spacing=8, column_spacing=8,
            valign=Gtk.Align.START,
        )
        self.dropped_grid.add_css_class("favorites-flat")
        self.dropped_box.append(self.dropped_grid)
        main.append(self.dropped_box)
        self.body.append(main)

        self.side = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12,
                            halign=Gtk.Align.START, valign=Gtk.Align.START, hexpand=False)
        self.side.set_size_request(SIDE_W, -1)
        taste, self.taste_body = _panel("Taste summary")
        share, self.share_body = _panel("Share of library")
        self.side_panels = []
        for panel in (taste, share):
            # A width request alone is only a minimum: Clamp also prevents a
            # long line or the horizontal layout from widening the cards.
            clamp = Adw.Clamp(maximum_size=SIDE_W, tightening_threshold=SIDE_W,
                              child=panel)
            clamp.set_size_request(SIDE_W, -1)
            self.side.append(clamp)
            self.side_panels.append(clamp)
        self.body.append(self.side)
        column.append(self.body)

        self.starred_heading = _label("", "show-section-title")
        column.append(self.starred_heading)
        honorable_controls = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        self.honorable_search = Gtk.SearchEntry(placeholder_text="Search Honorable Mentions",
                                                hexpand=True)
        self.honorable_search.connect("search-changed", self._on_honorable_search)
        honorable_controls.append(self.honorable_search)
        self.honorable_sort = Gtk.DropDown.new_from_strings(["Title", "Release year", "Recently added"])
        self.honorable_sort.update_property([Gtk.AccessibleProperty.LABEL], ["Sort Honorable Mentions"])
        self.honorable_sort.connect("notify::selected", self._on_honorable_sort)
        honorable_controls.append(self.honorable_sort)
        column.append(honorable_controls)
        self.starred_hint = _label(
            "Titles you star on their page appear here until you rank them.", "dim-label",
            wrap=True)
        column.append(self.starred_hint)
        self.starred_grid = Gtk.FlowBox(
            selection_mode=Gtk.SelectionMode.NONE, min_children_per_line=1,
            max_children_per_line=30, row_spacing=12, column_spacing=12, homogeneous=True,
            halign=Gtk.Align.FILL, hexpand=True, valign=Gtk.Align.START,
        )
        self.starred_grid.add_css_class("favorites-flat")
        column.append(self.starred_grid)

        scroll = Gtk.ScrolledWindow(vexpand=True,
                                    hscrollbar_policy=Gtk.PolicyType.NEVER)
        scroll.set_child(column)

        self.empty = Adw.StatusPage(
            icon_name="starred-symbolic",
            title="No Personal Favorites yet",
            description="Choose Start Ranking to order titles. Starring a title on its page saves it as an Honorable Mention without assigning a rank.",
        )
        start = Gtk.Button(label="Start Ranking", halign=Gtk.Align.CENTER)
        start.add_css_class("suggested-action")
        start.add_css_class("pill")
        start.connect("clicked", lambda _button: self.edit_button.set_active(True))
        empty_actions = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8,
                                halign=Gtk.Align.CENTER)
        empty_actions.append(start)
        empty_history = Gtk.Button(label="History", halign=Gtk.Align.CENTER)
        empty_history.connect("clicked", lambda _button: self._open_history())
        empty_actions.append(empty_history)
        self.empty_history = empty_history
        self.empty.set_child(empty_actions)
        self.content = Gtk.Stack(vexpand=True)
        self.content.add_named(scroll, "results")
        self.content.add_named(self.empty, "empty")
        loading = Adw.StatusPage(title="Loading Personal Favorites…")
        spinner = Gtk.Spinner(spinning=True, halign=Gtk.Align.CENTER)
        loading.set_child(spinner)
        self.content.add_named(loading, "loading")
        self.error = Adw.StatusPage(icon_name="dialog-warning-symbolic",
                                    title="Personal Favorites could not be loaded")
        retry = Gtk.Button(label="Retry", halign=Gtk.Align.CENTER)
        retry.connect("clicked", lambda _button: self.reload())
        self.error.set_child(retry)
        self.content.add_named(self.error, "error")
        self.toasts = Adw.ToastOverlay()
        self.toasts.set_child(self.content)
        self.set_child(self.toasts)

        self._add_breakpoints()

    def _add_breakpoints(self) -> None:
        """Stack the analytics panels below the tiles as the page gets narrower."""
        vertical, horizontal = Gtk.Orientation.VERTICAL, Gtk.Orientation.HORIZONTAL
        for limit, side_orientation in ((WIDE_BELOW, horizontal), (NARROW_BELOW, vertical)):
            condition = Adw.BreakpointCondition.parse(f"max-width: {limit}px")
            breakpoint_ = Adw.Breakpoint.new(condition)
            breakpoint_.add_setter(self.body, "orientation", vertical)
            breakpoint_.add_setter(self.side, "orientation", side_orientation)
            breakpoint_.add_setter(self.side, "homogeneous", side_orientation == horizontal)
            breakpoint_.add_setter(self.side, "width-request", -1)
            if limit == NARROW_BELOW:
                breakpoint_.add_setter(self.header, "orientation", vertical)
                breakpoint_.add_setter(self.header.actions, "halign", Gtk.Align.START)
            self.add_breakpoint(breakpoint_)
        narrow_header = Adw.Breakpoint.new(
            Adw.BreakpointCondition.parse("max-width: 480px"))
        narrow_header.add_setter(self.body, "orientation", vertical)
        narrow_header.add_setter(self.side, "orientation", vertical)
        narrow_header.add_setter(self.side, "homogeneous", False)
        narrow_header.add_setter(self.side, "width-request", -1)
        for panel in self.side_panels:
            narrow_header.add_setter(panel, "width-request", -1)
        narrow_header.add_setter(self.header, "orientation", vertical)
        narrow_header.add_setter(self.header.actions, "halign", Gtk.Align.START)
        narrow_header.add_setter(self.header.actions, "orientation", vertical)
        self.add_breakpoint(narrow_header)

    # -- data ---------------------------------------------------------------------------

    def _open_library_lists(self, *_args: object) -> None:
        if self._loaded_data is None:
            self._notify("Wait for your library to finish loading")
            return
        try:
            LibraryFavoritesDialog(self._loaded_data["available"]).present(self)
        except Exception as error:
            self._notify(f"Could not open library rankings: {error}")

    def _choose_export(self, format_name: str) -> None:
        """Capture the full ranking before presenting the local save chooser."""
        self.export_popover.popdown()
        entries = deepcopy(self._loaded_entries)
        content = serialize_favorites(entries, format_name)
        extension = "md" if format_name == "markdown" else "json"
        root = self.get_root()
        chooser = Gtk.FileChooserNative(title="Export Top 20", action=Gtk.FileChooserAction.SAVE,
                                        transient_for=root if isinstance(root, Gtk.Window) else None,
                                        accept_label="Export", cancel_label="Cancel")
        chooser.set_current_name(f"seru-top-20.{extension}")
        file_filter = Gtk.FileFilter()
        file_filter.set_name("Markdown" if format_name == "markdown" else "JSON")
        file_filter.add_pattern(f"*.{extension}")
        chooser.add_filter(file_filter)
        self._export_chooser = chooser

        def response(dialog: Gtk.FileChooserNative, response_id: int) -> None:
            selected = dialog.get_file() if response_id == Gtk.ResponseType.ACCEPT else None
            dialog.destroy()
            self._export_chooser = None
            if selected is None:
                return
            destination = selected.get_path()
            if destination is None:
                self._notify("Choose a local file to export")
                return
            protected = [_user_favorites_path(), _history_path()]
            if self.database_path is not None:
                protected.extend((self.database_path, self.database_path.with_name("user.db")))

            def save() -> None:
                try:
                    write_export(Path(destination), content, protected_paths=protected)
                except (OSError, ValueError) as error:
                    message = f"Could not export Top 20: {error}"
                else:
                    message = "Top 20 exported"
                GLib.idle_add(self._notify, message)

            _FAVORITES_WORKERS.submit(save)

        chooser.connect("response", response)
        chooser.show()

    def _open_history(self) -> None:
        def restored(snapshot: Snapshot) -> None:
            self.reload()
            self._notify("Ranking restored", snapshot)
        self.history_dialog = _HistoryDialog(restored)
        self.history_dialog.present(self)

    def _load(self, snapshot: FavoriteSnapshot) -> dict[str, object]:
        with open_repository(self.database_path) as repository:
            repository.set_favorites_snapshot(snapshot)
            cards = repository.home_personal_favorites()
            extras: dict[int, dict[str, object]] = {}
            unique_cards = {int(card["anime_id"]): card for card in cards}
            files = repository.card_files(list(unique_cards))
            for card in unique_cards.values():
                payload = _payload(repository, str(card["library_type"]), str(card["title_key"]))
                extras[int(card["anime_id"])] = {
                    "rating": repository.home_title_rating(int(card["anime_id"])),
                    "genres": _genres(payload),
                    "studios": _studios(payload),
                    "resolution": _dominant_resolution(repository, card),
                    "waiting": waiting_for_files(files.get(int(card["anime_id"]), [])),
                }
            library = dict(repository.home_insights().get("library") or {})
            starred: list[dict[str, object]] = []
            available: list[dict[str, object]] = []
            for library_type in LIBRARY_TYPES:
                found = repository.list_anime(library_type, folder_filter="preferred", sort_by="title")
                available.extend(found)
                starred.extend(item for item in found if item.get("favorite") and item.get("personal_rank") is None)
        starred.sort(key=lambda item: str(item["title"]).casefold())
        return {"cards": cards, "extras": extras, "library": library, "starred": starred, "available": available}

    def reload(self) -> None:
        # The ranking is a hand-edited file; drop the cache so edits show without a restart.
        favorites.cache_clear()
        entries = _read_entries()
        snapshot = FavoriteSnapshot.from_entries(entries)
        self._generation += 1
        generation = self._generation
        self._loading = True
        self._load_error = False
        self.content.set_visible_child_name("loading")

        def work() -> None:
            try:
                data, error = self._load(snapshot), None
            except Exception as caught:
                data, error = None, str(caught)
            GLib.idle_add(self._loaded, generation, entries, data, error)

        _FAVORITES_WORKERS.submit(work)

    def _loaded(self, generation: int, entries: list[dict[str, object]],
                data: dict[str, object] | None, error: str | None) -> bool:
        if generation != self._generation:
            return GLib.SOURCE_REMOVE
        self._loading = False
        if error is not None or data is None:
            self._load_error = True
            self.error.set_description(error or "Please try again.")
            self.content.set_visible_child_name("error")
            return GLib.SOURCE_REMOVE
        self._loaded_entries = entries
        self._loaded_data = data
        self._render_results(entries, data)
        return GLib.SOURCE_REMOVE

    def _on_library_filter_toggled(self, button: Gtk.ToggleButton, library: str | None) -> None:
        if not button.get_active():
            return
        self._library_filter = library
        if library is not None and self.edit_button.get_active():
            self.edit_button.set_active(False)
        self.edit_button.set_sensitive(library is None)
        self.edit_button.set_tooltip_text(None if library is None else "Choose All to edit the ranking")
        if self._loaded_data is not None and not self._loading and not self._load_error:
            self._render_results(self._loaded_entries, self._loaded_data)

    def _on_honorable_search(self, entry: Gtk.SearchEntry) -> None:
        self._honorable_query = entry.get_text()
        if self._loaded_data is not None and not self._loading and not self._load_error:
            self._render_results(self._loaded_entries, self._loaded_data)

    def _on_honorable_sort(self, dropdown: Gtk.DropDown, _property: object) -> None:
        self._honorable_sort = ("title", "year", "recent")[dropdown.get_selected()]
        if self._loaded_data is not None and not self._loading and not self._load_error:
            self._render_results(self._loaded_entries, self._loaded_data)

    def _render_results(self, entries: list[dict[str, object]], data: dict[str, object]) -> None:
        self._edit_widgets.clear()
        self._ranked_count = len(entries)
        self.export_button.set_sensitive(bool(entries))
        entries, cards, starred = filter_favorites(
            entries, data["cards"], data["starred"], self._library_filter)  # type: ignore[arg-type]
        all_starred = starred
        starred = filter_honorable_mentions(starred, self._honorable_query, self._honorable_sort)
        extras: dict[int, dict[str, object]] = data["extras"]  # type: ignore[assignment]
        library: Mapping[str, object] = (data["library"] if self._library_filter is None else
            watched_library_summary(data["available"], self._library_filter))  # type: ignore[arg-type,assignment]

        by_rank: dict[int, list[dict[str, object]]] = {}
        for card in cards:
            by_rank.setdefault(int(card["personal_rank"]), []).append(card)
        first_entry: dict[int, dict[str, object]] = {}
        for entry in sorted(entries, key=lambda item: int(item["rank"])):
            first_entry.setdefault(int(entry["rank"]), entry)

        self._available_cards = data["available"]
        self._card_faces = {
            rank: (str(found[0]["title"]),
                   found[0].get("backdrop_path") or found[0].get("artwork_path"),
                   _short_facts(found[0]))
            for rank, found in by_rank.items()}
        changes = movements()
        _clear(self.tiles)
        missing = 0
        total = len(first_entry)
        for position, rank in enumerate(sorted(first_entry), start=1):
            entry_title = str(first_entry[rank]["title"])
            value = first_entry[rank].get("note")
            note = value if isinstance(value, str) else ""
            matches = by_rank.get(rank, [])
            if not matches:
                missing += 1
                self.tiles.append(_missing_tile(
                    rank, entry_title,
                    self._edit_controls(position, rank, entry_title, total, corner=True,
                                        note=note), note=note,
                    on_add_wishlist=(lambda title=entry_title: self.on_add_wishlist(title))
                    if self.on_add_wishlist is not None else None))
            for card in matches:
                self.tiles.append(_ranked_tile(
                    rank, card, extras[int(card["anime_id"])], self._opener(card),
                    self._edit_controls(position, rank, entry_title, total, note=note),
                    _marker(changes, entry_title), note=note))
        unique_cards = list({int(card["title_id"]): card for card in cards}.values())
        self._fill_taste(unique_cards, extras)
        self._fill_share(unique_cards, extras, library)
        self._fill_dropped(dropped_off() if self._library_filter is None else [])
        self.tiles.set_visible(bool(first_entry))
        self.filter_empty.set_visible(self._library_filter is not None and not first_entry and not all_starred)
        self.body.set_visible(bool(first_entry) or self._library_filter is not None)

        _clear(self.starred_grid)
        for item in starred:
            poster = poster_card(item, lambda title_id: self.on_open_title(title_id),
                                 self.on_open_personal_favorites)
            self.starred_grid.append(_with_controls(
                poster, self._starred_add_button(str(item["title"]))))
            child = self.starred_grid.get_last_child()
            if isinstance(child, Gtk.FlowBoxChild):
                child.set_halign(Gtk.Align.START)
        self.starred_heading.set_label(f"Honorable Mentions · {len(starred)}" if starred
                                       else "Honorable Mentions")
        self.starred_hint.set_visible(not starred)
        self.starred_hint.set_label("No Honorable Mentions match this search." if all_starred and not starred
                                    else "Titles you star on their page appear here until you rank them.")
        self.starred_grid.set_visible(bool(starred))

        self.summary_label.set_label(self._summary(len(first_entry), missing, unique_cards))
        self._has_entries = bool(first_entry)
        self._has_starred = bool(all_starred)
        if not first_entry and starred:
            self.rank_hint.set_label(
                "Stars save titles as Honorable Mentions without ranking them. Choose Edit "
                "ranking, then Add to ranking on a title, or Add Title… to start your list.")
        elif first_entry and missing == len(first_entry):
            self.rank_hint.set_label(
                "Your ranked titles are not in the library. Check their names or add their "
                "files and refresh. Stars save Honorable Mentions separately from the ranking.")
        else:
            self.rank_hint.set_label(
                "Nothing is ranked yet. Use Add Title… above, or Add to ranking on a starred "
                "title below. Stars save Honorable Mentions without ranking them.")
        self._all_missing = bool(first_entry) and missing == len(first_entry)
        self._sync_edit_mode()

    def stop(self) -> None:
        """Discard callbacks from work still running as the window closes."""
        self._generation += 1
        self._picker_generation += 1

    def _opener(self, card: Mapping[str, object]) -> Callable[[], None]:
        # Open on the side (watched or unwatched) the tile describes, as Home does.
        title_id = int(card["anime_id"])
        collection = str(card["collection"]) if card.get("collection") else None

        def open_title() -> None:
            if self._editing:
                return  # while editing, clicks belong to the edit controls
            if collection:
                self.on_open_title(title_id, collection)
            else:
                self.on_open_title(title_id)
        return open_title

    # -- editing ------------------------------------------------------------------------

    def _on_edit_toggled(self, button: Gtk.ToggleButton) -> None:
        self._editing = button.get_active()
        if self._editing:
            begin_session()  # movement markers compare with the order from before this
        else:
            end_session()
        button.set_label("Done" if self._editing else "Edit ranking")
        self._sync_edit_mode()

    def _sync_edit_mode(self) -> None:
        """Show or hide everything that only belongs to editing, and pick the right view."""
        for widget in self._edit_widgets:
            widget.set_visible(self._editing)
        self.add_menu.set_visible(self._editing)
        filtered = self._library_filter is not None
        self.rank_hint.set_visible(not filtered and
                                   ((not self._has_entries and (self._editing or self._has_starred))
                                    or self._all_missing))
        if self._loading or self._load_error:
            return
        showing = self._has_entries or self._has_starred or self._editing or filtered
        self.content.set_visible_child_name("results" if showing else "empty")

    def _edit_controls(self, position: int, rank: int, title: str, total: int,
                       corner: bool = False, note: str = "") -> Gtk.Widget:
        """Move, compare, remove, or edit a note using controls over the tile.

        `position` is where the tile sits in the list (1 = first); `rank` and `title` are what
        the file holds for it, which the edit checks so a stale page cannot hit the wrong entry.
        """
        bar = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2,
                      halign=Gtk.Align.END if corner else Gtk.Align.CENTER,
                      valign=Gtk.Align.START if corner else Gtk.Align.CENTER,
                      margin_top=8 if corner else 0, margin_end=8 if corner else 0)
        bar.add_css_class("favorites-edit-bar")
        row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=2,
                      halign=Gtk.Align.CENTER)
        bar.append(row)

        def tool(icon: str, tip: str, action: Callable[[], None], enabled: bool = True,
                 parent: Gtk.Box = row) -> None:
            button = Gtk.Button(icon_name=icon, tooltip_text=tip, sensitive=enabled,
                                has_frame=False)
            button.connect("clicked", lambda _button: _defer(action))
            parent.append(button)

        tool("go-previous-symbolic", "Move up one place",
             lambda: self._apply(lambda: move_favorite(rank, title, position - 1)),
             position > 1)
        tool("go-next-symbolic", "Move down one place",
             lambda: self._apply(lambda: move_favorite(rank, title, position + 1)),
             position < total)
        row.append(self._move_to_button(position, rank, title, total))
        versus = Gtk.Button(label="vs", tooltip_text=ACTIONS["compare_titles"],
                            sensitive=total > 1, has_frame=False)
        versus.connect("clicked", lambda _button: _defer(
            lambda: self._compare_ranked(rank, title)))
        row.append(versus)
        tool("user-trash-symbolic", "Remove from ranking",
             lambda: self._apply(lambda: remove_favorite(rank, title),
                                 f"Removed {title} from your ranking"))
        tool("document-edit-symbolic", "Edit note…",
             lambda: self._open_note(rank, title, note), parent=bar)
        bar.set_visible(self._editing)
        self._edit_widgets.append(bar)
        return bar

    def _open_note(self, rank: int, title: str, note: str) -> None:
        self.note_dialog = _NoteDialog(
            title, note, lambda value: self._apply(
                lambda: set_note(rank, title, value, expected_note=note), "Note saved"))
        self.note_dialog.present(self)

    def _move_to_button(self, position: int, rank: int, title: str,
                        total: int) -> Gtk.MenuButton:
        adjustment = Gtk.Adjustment(value=position, lower=1, upper=max(1, total),
                                    step_increment=1, page_increment=5)
        spin = Gtk.SpinButton(adjustment=adjustment, numeric=True)
        go = Gtk.Button(label="Move")
        go.add_css_class("suggested-action")
        row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6, margin_top=8,
                      margin_bottom=8, margin_start=8, margin_end=8)
        row.append(spin)
        row.append(go)
        popover = Gtk.Popover(child=row)

        def commit(*_args: object) -> None:
            target = spin.get_value_as_int()
            popover.popdown()
            if target != position:
                _defer(lambda: self._apply(lambda: move_favorite(rank, title, target),
                                           f"Moved {title} to #{target}"))
        go.connect("clicked", commit)
        spin.connect("activate", commit)
        return Gtk.MenuButton(icon_name="view-list-ordered-symbolic", popover=popover,
                              tooltip_text="Move to a rank\u2026", has_frame=False)

    def _next_place(self) -> int:
        """The lowest rank a new title can take: the end of the list, or last place when full."""
        return min(self._ranked_count + 1, MAX_RANKED)

    def _add_at(self, title: str, position: int) -> None:
        self._apply(lambda: add_favorite(title, position), f"Added {title} at #{position}")

    def _starred_add_button(self, title: str) -> Gtk.Widget:
        button = self._add_menu_button(title, "Add to ranking")
        button.set_halign(Gtk.Align.CENTER)
        button.set_valign(Gtk.Align.END)
        button.set_margin_bottom(10)
        button.add_css_class("suggested-action")
        button.add_css_class("pill")
        return button

    def _add_menu_button(self, title: str, text: str) -> Gtk.MenuButton:
        """An edit-mode button offering both ways to add: type a rank, or compare."""
        last = self._next_place()
        adjustment = Gtk.Adjustment(value=last, lower=1, upper=last,
                                    step_increment=1, page_increment=5)
        spin = Gtk.SpinButton(adjustment=adjustment, numeric=True)
        add = Gtk.Button(label="Add")
        add.add_css_class("suggested-action")
        row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6, margin_top=8,
                      margin_bottom=8, margin_start=8, margin_end=8)
        row.append(_label("Rank"))
        row.append(spin)
        row.append(add)
        compare = Gtk.Button(label=ACTIONS["compare_titles"], margin_bottom=8, margin_start=8,
                             margin_end=8)
        choices = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        choices.append(row)
        choices.append(compare)
        popover = Gtk.Popover(child=choices)

        def commit(*_args: object) -> None:
            spin.update()  # take a typed number that has not been confirmed yet
            position = spin.get_value_as_int()
            popover.popdown()
            _defer(lambda: self._add_at(title, position))
        add.connect("clicked", commit)
        spin.connect("activate", commit)

        def start_comparing(_button: Gtk.Button) -> None:
            popover.popdown()
            _defer(lambda: self._compare_new(title))
        compare.connect("clicked", start_comparing)

        # A child instead of a label keeps the drop-down arrow off, so the pill fits the poster.
        button = Gtk.MenuButton(child=_label(text, xalign=0.5), popover=popover)
        button.set_visible(self._editing)
        self._edit_widgets.append(button)
        return button

    def _apply(self, action: Callable[[], Snapshot | None], message: str | None = None) -> None:
        """Run one edit of the file, redraw, and offer Undo when there is a message to show."""
        if self._toast is not None:
            self._toast.dismiss()  # an old Undo would also undo whatever happens after it
            self._toast = None
        try:
            snapshot = action()
        except FavoritesEditError as error:
            self.reload()
            self._notify(str(error))
            return
        if snapshot is None:
            return
        self.reload()
        if message and snapshot.dropped:
            message += f" · {', '.join(snapshot.dropped)} dropped off"
        if snapshot.warning:
            message = f"{message} · {snapshot.warning}" if message else snapshot.warning
        if message:
            self._notify(message, snapshot)

    # -- "This or that?" ------------------------------------------------------------------

    @staticmethod
    def _entries() -> list[tuple[int, str]]:
        """(rank, title) for the ranking as the file has it now, best first."""
        favorites.cache_clear()
        return [(int(entry["rank"]), str(entry["title"])) for entry in favorites()]

    def _compare_new(self, title: str) -> None:
        """Find the rank for a title that is not in the ranking yet, then add it there."""
        def settle(position: int) -> None:
            if position > MAX_RANKED:
                self._notify(f"{title} did not beat #{MAX_RANKED}, so it was not added")
            else:
                self._add_at(title, position)
        shown, facts, art = self._face_for_title(title)
        self._compare((shown, f"{facts}\nNot Ranked Yet", art), self._entries(), settle)

    def _compare_ranked(self, rank: int, title: str) -> None:
        """Run the comparisons again for a ranked title and move it to where it lands."""
        entries = self._entries()
        if (rank, title) not in entries:
            self.reload()
            self._notify("The ranking file changed since this page was drawn.")
            return
        current = entries.index((rank, title)) + 1

        def settle(position: int) -> None:
            if position == current:
                self._notify(f"{title} stays at #{current}")
            else:
                self._apply(lambda: move_favorite(rank, title, position),
                            f"Moved {title} to #{position}")
        others = [entry for entry in entries if entry != (rank, title)]
        self._compare(self._face(rank, title), others, settle)

    def _face(self, rank: int, title: str) -> tuple[str, str, object]:
        """How a ranked title looks in the dialog: the library's name and art when it has them."""
        shown, art, facts = self._card_faces.get(rank, (title, None, f"{UNKNOWN_YEAR} · Not in Library"))
        return shown, f"{facts}\nCurrently #{rank}", art

    def _compare(self, newcomer: tuple[str, str, object], others: list[tuple[int, str]],
                 settle: Callable[[int], None]) -> None:
        started_with = self._entries()

        def finished(position: int) -> None:
            if self._entries() != started_with:
                self.reload()
                self._notify("The ranking changed while you were comparing. Try again.")
                return
            settle(position)

        placement = Placement([title for _rank, title in others])
        if placement.opponent is None:  # nothing to compare against
            finished(placement.position)
            return
        opponents = [self._face(rank, title) for rank, title in others]
        self.placement_dialog = _PlacementDialog(
            newcomer, opponents, placement,
            lambda position: _defer(lambda: finished(position)))
        self.placement_dialog.present(self)

    def _face_for_title(self, title: str) -> tuple[str, str, object]:
        """Use indexed facts when available, without inventing missing identities."""
        wanted = name_key(title) or title.casefold()
        for item in self._available_cards:
            if wanted in (name_key(item["title"]) or str(item["title"]).casefold(),
                          name_key(item["title_key"])):
                return str(item["title"]), _short_facts(item), item.get("backdrop_path") or item.get("artwork_path")
        return title, f"{UNKNOWN_YEAR} · Not in Library", None

    # -- dropped off ----------------------------------------------------------------------

    def _fill_dropped(self, records: list[dict[str, object]]) -> None:
        _clear(self.dropped_grid)
        self.dropped_box.set_visible(bool(records))
        self.dropped_heading.set_label(f"Dropped off · {len(records)}")
        for record in records:
            title = str(record["title"])
            text = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=1,
                           valign=Gtk.Align.CENTER)
            text.append(_label(title, ellipsize=Pango.EllipsizeMode.END, max_width_chars=28))
            text.append(_label(self._face_for_title(title)[1], "dim-label", "caption",
                               wrap=True, max_width_chars=28))
            details = [f"was #{record['rank']}" if record.get("rank") else "",
                       _short_date(str(record.get("date", "")))]
            text.append(_label(" · ".join(part for part in details if part),
                               "dim-label", "caption"))
            chip = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12,
                           halign=Gtk.Align.START)
            chip.add_css_class("card")
            chip.add_css_class("favorites-dropped")
            chip.append(text)
            button = self._add_menu_button(title, "Add back")
            button.set_valign(Gtk.Align.CENTER)
            chip.append(button)
            self.dropped_grid.append(chip)

    def _notify(self, message: str, snapshot: Snapshot | None = None) -> None:
        toast = Adw.Toast.new(GLib.markup_escape_text(message))
        toast.set_timeout(8)
        if snapshot is not None:
            toast.set_button_label("Undo")
            toast.connect("button-clicked", lambda _toast: self._undo(snapshot))
        toast.connect("dismissed", self._on_toast_dismissed)
        self._toast = toast
        self.toasts.add_toast(toast)

    def _on_toast_dismissed(self, toast: Adw.Toast) -> None:
        if self._toast is toast:
            self._toast = None

    def _undo(self, snapshot: Snapshot) -> None:
        try:
            restore_favorites(snapshot)
        except FavoritesEditError as error:
            self._notify(str(error))
            return
        self.reload()

    # -- "Add Title…" picker ------------------------------------------------------------

    def _build_add_popover(self) -> Gtk.Popover:
        self.add_search = Gtk.SearchEntry(placeholder_text="Search your library")
        self.add_search.connect("search-changed", lambda _entry: self.add_list.invalidate_filter())
        self.add_list = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE)
        self.add_list.set_filter_func(self._add_row_visible)
        self.add_placeholder = _label("No unranked titles match.", "dim-label",
                                      margin_top=12, margin_bottom=12)
        self.add_list.set_placeholder(self.add_placeholder)
        self.add_list.connect("row-activated", self._on_add_row)
        scroller = Gtk.ScrolledWindow(hscrollbar_policy=Gtk.PolicyType.NEVER,
                                      min_content_height=300, min_content_width=240,
                                      child=self.add_list)
        self.add_rank = Gtk.SpinButton(
            adjustment=Gtk.Adjustment(value=1, lower=1, upper=MAX_RANKED,
                                      step_increment=1, page_increment=5),
            numeric=True)
        rank_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        rank_row.append(_label("Add at rank", hexpand=True))
        rank_row.append(self.add_rank)
        typed = Gtk.ToggleButton(label="Enter a Rank", active=True, hexpand=True)
        self.add_compare = Gtk.ToggleButton(label=ACTIONS["compare_titles"], group=typed, hexpand=True)
        self.add_compare.connect(
            "toggled", lambda toggle: rank_row.set_visible(not toggle.get_active()))
        modes = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        modes.add_css_class("linked")
        modes.append(typed)
        modes.append(self.add_compare)
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8, margin_top=8,
                      margin_bottom=8, margin_start=8, margin_end=8)
        box.append(modes)
        box.append(rank_row)
        box.append(self.add_search)
        self.picker_status = _label("", "dim-label", wrap=True)
        box.append(self.picker_status)
        self.picker_retry = Gtk.Button(label="Retry", halign=Gtk.Align.START, visible=False)
        self.picker_retry.connect("clicked", lambda _button:
                                  self._fill_add_list(self.add_popover, reset_search=False))
        box.append(self.picker_retry)
        box.append(scroller)
        popover = Gtk.Popover(child=box)
        popover.connect("show", self._fill_add_list)
        self.add_popover = popover
        return popover

    def _unranked_titles(self, snapshot: FavoriteSnapshot) -> list[str]:
        titles: dict[str, str] = {}
        with open_repository(self.database_path) as repository:
            repository.set_favorites_snapshot(snapshot)
            for library_type in LIBRARY_TYPES:
                for item in repository.list_anime(
                        library_type, folder_filter="preferred", favorites_only=False,
                        sort_by="title"):
                    if item.get("personal_rank") is None:
                        titles.setdefault(str(item["title"]).casefold(), str(item["title"]))
        return sorted(titles.values(), key=str.casefold)

    def _fill_add_list(self, _popover: Gtk.Popover, reset_search: bool = True) -> None:
        self._picker_generation += 1
        generation = self._picker_generation
        snapshot = FavoriteSnapshot.from_entries(_read_entries())
        _clear(self.add_list)
        self.add_placeholder.set_label("")
        self.picker_status.set_label("Loading titles…")
        self.picker_retry.set_visible(False)
        last = self._next_place()
        self.add_rank.get_adjustment().configure(last, 1, last, 1, 5, 0)
        if reset_search:
            self.add_search.set_text("")
        self.add_search.grab_focus()

        def work() -> None:
            try:
                titles, error = self._unranked_titles(snapshot), None
            except Exception as caught:
                titles, error = [], str(caught)
            GLib.idle_add(self._add_list_loaded, generation, titles, error)

        _FAVORITES_WORKERS.submit(work)

    def _add_list_loaded(self, generation: int, titles: list[str], error: str | None) -> bool:
        if generation != self._picker_generation:
            return GLib.SOURCE_REMOVE
        if error is not None:
            self.picker_status.set_label(f"Could not load titles: {error}")
            self.picker_retry.set_visible(True)
            return GLib.SOURCE_REMOVE
        self.picker_status.set_label("")
        self.add_placeholder.set_label("No unranked titles match.")
        for title in titles:
            row = Gtk.ListBoxRow(child=_label(
                title, xalign=0, margin_top=6, margin_bottom=6, margin_start=10, margin_end=10,
                ellipsize=Pango.EllipsizeMode.END))
            row.favorite_title = title  # type: ignore[attr-defined]
            row.favorite_key = title.casefold()  # type: ignore[attr-defined]
            self.add_list.append(row)
        self.add_list.invalidate_filter()
        return GLib.SOURCE_REMOVE

    def _add_row_visible(self, row: Gtk.ListBoxRow) -> bool:
        needle = self.add_search.get_text().strip().casefold()
        return not needle or needle in getattr(row, "favorite_key", "")

    def _on_add_row(self, _list: Gtk.ListBox, row: Gtk.ListBoxRow) -> None:
        title = str(getattr(row, "favorite_title", ""))
        self.add_rank.update()
        position = self.add_rank.get_value_as_int()
        comparing = self.add_compare.get_active()
        self.add_popover.popdown()
        if title:
            _defer(lambda: self._compare_new(title) if comparing
                   else self._add_at(title, position))

    @staticmethod
    def _summary(ranked: int, missing: int, cards: list[dict[str, object]]) -> str:
        parts = [f"{ranked} ranked"]
        if missing:
            parts.append(f"{missing} not in library")
        if cards:
            parts.append(_plural(sum(int(card.get("episode_count") or 0) for card in cards),
                                 "episode"))
            parts.append(format_size(sum(int(card.get("total_size") or 0) for card in cards)))
        return " · ".join(parts)

    # -- panels -------------------------------------------------------------------------

    def _fill_taste(self, cards: list[dict[str, object]],
                    extras: Mapping[int, Mapping[str, object]]) -> None:
        self._fill_taste_body(self.taste_body, cards, extras)

    @staticmethod
    def _fill_taste_body(body: Gtk.Box, cards: list[dict[str, object]],
                         extras: Mapping[int, Mapping[str, object]]) -> None:
        _clear(body)
        if not cards:
            body.append(_panel_text("Nothing to summarise yet: none of your ranked titles are "
                                    "in the library.", "dim-label"))
            return
        rows = [extras[int(card["anime_id"])] for card in cards]

        genre_counts = Counter(genre for row in rows for genre in row["genres"])  # type: ignore[union-attr]
        if genre_counts:
            ranked = sorted(genre_counts.items(), key=lambda item: (-item[1], item[0]))
            peak = ranked[0][1]
            body.append(_label("Top genres", "dim-label", "caption"))
            for name, count in ranked[:GENRE_ROWS]:
                body.append(_genre_row(name, count, peak))

        studio_counts = Counter(name for row in rows for name in row["studios"])  # type: ignore[union-attr]
        repeated = [(name, count) for name, count in
                    sorted(studio_counts.items(), key=lambda item: (-item[1], item[0]))
                    if count >= 2][:STUDIO_ROWS]
        if repeated:
            body.append(_panel_text("Studios with more than one favorite", "dim-label", "caption",
                                    margin_top=4))
            body.append(_panel_text(" · ".join(f"{name} ×{count}" for name, count in repeated)))

        movies = sum(1 for card in cards if _is_movie(card))
        body.append(_panel_text(f"{len(cards) - movies} series · {movies} "
                                f"{'movie' if movies == 1 else 'movies'}", "dim-label", "caption",
                                margin_top=4))

    def _fill_share(self, cards: list[dict[str, object]],
                    extras: Mapping[int, Mapping[str, object]],
                    library: Mapping[str, object]) -> None:
        self._fill_share_body(self.share_body, cards, extras, library)

    @staticmethod
    def _fill_share_body(body: Gtk.Box, cards: list[dict[str, object]],
                         extras: Mapping[int, Mapping[str, object]],
                         library: Mapping[str, object]) -> None:
        _clear(body)
        # The denominator is the watched library, the same totals Home's stat cards show, so a
        # favorite that only exists in Downloads is left out of the numerator.
        counted = [card for card in cards if str(card.get("collection")) != "downloads"]
        left_out = len(cards) - len(counted)
        total_titles = int(library.get("titles") or 0)
        total_episodes = int(library.get("episodes") or 0)
        total_size = int(library.get("size") or 0)
        if not counted or not total_titles:
            body.append(_panel_text("Nothing to compare yet.", "dim-label"))
            return

        titles = len(counted)
        episodes = sum(int(card.get("episode_count") or 0) for card in counted)
        size = sum(int(card.get("total_size") or 0) for card in counted)
        body.append(_panel_text(
            f"Your Top {titles} is {_percent(titles, total_titles)} of your titles but "
            f"{_percent(size, total_size)} of your size."))
        body.append(_two_line_bar(
            "Titles", f"{titles:,} of {total_titles:,} · {_percent(titles, total_titles)}",
            titles / total_titles))
        if total_episodes:
            body.append(_two_line_bar(
                "Episodes", f"{episodes:,} of {total_episodes:,} · "
                            f"{_percent(episodes, total_episodes)}", episodes / total_episodes))
        if total_size:
            body.append(_two_line_bar(
                "Size", f"{format_size(size)} of {format_size(total_size)} · "
                        f"{_percent(size, total_size)}", size / total_size))
        if left_out:
            body.append(_panel_text(
                f"{_plural(left_out, 'favorite')} only exist{'s' if left_out == 1 else ''} in "
                "Downloads and are not counted.", "dim-label", "caption"))

        body.append(Gtk.Separator(margin_top=4))
        body.append(_label("Quality", "dim-label", "caption"))
        resolutions = Counter(str(extras[int(card["anime_id"])]["resolution"]) for card in cards)
        ordered = [label for label in (*_RESOLUTION_ORDER, "Unknown") if resolutions.get(label)]
        body.append(_panel_text(" · ".join(f"{label} ×{resolutions[label]}"
                                           for label in ordered)))
        below = [card for card in cards if str(extras[int(card["anime_id"])]["resolution"])
                 in _RESOLUTION_ORDER[3:]]
        if below:
            names = ", ".join(str(card["title"]) for card in below[:BELOW_NAMES])
            more = f" +{len(below) - BELOW_NAMES} more" if len(below) > BELOW_NAMES else ""
            body.append(_panel_text(f"Below 1080p: {names}{more}", "dim-label", "caption"))
        elif resolutions.get("Unknown") != len(cards):
            body.append(_panel_text("Every probed favorite is 1080p or better.", "dim-label",
                                    "caption"))
        if resolutions.get("Unknown"):
            body.append(_panel_text(
                f"{resolutions['Unknown']} not probed yet, so their quality is unknown.",
                "dim-label", "caption"))

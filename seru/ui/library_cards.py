"""Poster cards shared by metadata-tag results and Home rows."""
from __future__ import annotations

from collections.abc import Callable, Mapping

from ..presentation.cards import ARTWORK_VARIANTS, TitleCardData
from ..presentation.filmography import filmography_caption
from .library_format import format_size
from .library_gi import Gdk, GLib, Gtk, Pango
from .library_images import posters
from .library_style import GRID_POSTER_H, GRID_POSTER_W, install_detail_css
from .library_widgets import AspectBin, FixedWidthBin


# A stylesheet min-width applies to the button itself, outside _PinnedWidth, so the pin cannot
# stop it. This sits one step above application CSS, so provider load order does not matter.
_COMPACT_CARD_CSS = b"""
button.favorite-compact { min-width: 0; }
.favorite-waiting {
    background-color: @accent_bg_color; color: white; font-weight: 700; font-size: 11px;
    padding: 1px 7px; margin: 6px; border-radius: 8px;
}
"""
_COMPACT_CARD_CSS_INSTALLED = False


def _install_compact_card_css() -> None:
    global _COMPACT_CARD_CSS_INSTALLED
    if _COMPACT_CARD_CSS_INSTALLED:
        return
    display = Gdk.Display.get_default()
    if display is None:
        return
    provider = Gtk.CssProvider()
    provider.load_from_data(_COMPACT_CARD_CSS)
    Gtk.StyleContext.add_provider_for_display(
        display, provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION + 1
    )
    _COMPACT_CARD_CSS_INSTALLED = True



def artwork_inset(widget: Gtk.Widget, variant: str, inset: int = 0) -> None:
    """Keep the image well's four margins equal, independently of its caption."""
    top, right, bottom, left = ARTWORK_VARIANTS[variant].with_inset(inset).margins
    widget.set_margin_top(top)
    widget.set_margin_end(right)
    widget.set_margin_bottom(bottom)
    widget.set_margin_start(left)


def subtitle_markup(value: str) -> str:
    """Escape filesystem-derived text for Adw.ActionRow's markup subtitle."""
    return GLib.markup_escape_text(value)


def _poster_placeholder() -> Gtk.Widget:
    box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, hexpand=True, vexpand=True,
                  halign=Gtk.Align.FILL, valign=Gtk.Align.FILL)
    icon = Gtk.Image.new_from_icon_name("video-x-generic-symbolic")
    icon.set_vexpand(True)
    box.append(icon)
    box.add_css_class("poster-placeholder")
    return box


def _poster_frame(artwork_path: object, width: int = GRID_POSTER_W,
                  height: int = GRID_POSTER_H) -> Gtk.Widget:
    # A fixed 2:3 frame crops every poster to the same size, whatever its own aspect ratio.
    frame = Gtk.AspectFrame(ratio=width / height, obey_child=False,
                            xalign=0.5, yalign=0.5, hexpand=True,
                            overflow=Gtk.Overflow.HIDDEN)
    frame.set_size_request(width, height)
    frame.add_css_class("poster-art")  # same 12px corners as the hero poster
    frame.set_child(poster_picture(artwork_path))

    # An AspectFrame only gets a minimum size from set_size_request; its natural width still
    # follows the artwork, so a row of cards could differ by a pixel depending on which
    # posters it holds. An Overlay measures only its main child, so an empty spacer of exactly
    # poster size fixes the slot, and the frame is laid over it.
    spacer = Gtk.Box()
    spacer.set_size_request(width, height)
    slot = Gtk.Overlay(hexpand=True)
    slot.set_child(spacer)
    slot.add_overlay(frame)
    return slot


def _responsive_poster_frame(artwork_path: object) -> Gtk.Widget:
    """Fill a grid slot with a poster while retaining its 2:3 proportions."""
    frame = Gtk.AspectFrame(ratio=2 / 3, obey_child=False, overflow=Gtk.Overflow.HIDDEN)
    frame.add_css_class("poster-art")
    frame.set_child(poster_picture(artwork_path))
    slot = AspectBin(GRID_POSTER_W, GRID_POSTER_H)
    slot.set_child(frame)
    return slot


def poster_picture(artwork_path: object) -> Gtk.Widget:
    """Poster art over its placeholder, scaled to fit its parent frame."""
    picture = Gtk.Picture(can_shrink=True, hexpand=True, vexpand=True,
                          overflow=Gtk.Overflow.HIDDEN)
    picture.set_content_fit(Gtk.ContentFit.COVER)
    picture.add_css_class("poster-art")
    overlay = Gtk.Overlay(child=_poster_placeholder(), hexpand=True, vexpand=True,
                          overflow=Gtk.Overflow.HIDDEN)
    overlay.add_overlay(picture)

    if artwork_path:
        def show_artwork(texture: Gdk.Texture | None) -> None:
            if texture is not None:
                picture.set_paintable(texture)
        posters.load_async(str(artwork_path), show_artwork)
    return overlay


def personal_rank_link(rank: object, on_open: Callable[[], None] | None) -> Gtk.Label | None:
    """Clickable Personal Top badge, usable inside an existing title card button."""
    if not isinstance(rank, int):
        return None
    label = Gtk.Label(label=f'<a href="personal-favorites">Personal Top #{rank}</a>',
                      use_markup=True, xalign=0, wrap=True, wrap_mode=Pango.WrapMode.WORD_CHAR)
    label.add_css_class("personal-rank")
    if on_open is not None:
        label.connect("activate-link", lambda *_args: (on_open(), True)[1])
    return label


def _card_text(title: str, details_line: str, rating: object, rank: object,
               on_open_personal_favorites: Callable[[], None] | None,
               ranking_position: int | None = None, *, year_label: str) -> Gtk.Widget:
    # The fixed-width bin keeps the text column exactly poster-wide, so card width
    # never depends on title length. Titles are capped at two lines without reserving a blank line.
    text_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4,
                       margin_top=4, margin_bottom=6, margin_start=6, margin_end=6)
    if ranking_position is not None:
        position = Gtk.Label(label=f"#{ranking_position}", xalign=0)
        position.add_css_class("ranking-position")
        text_box.append(position)
    title_label = Gtk.Label(label=title, wrap=True, xalign=0, yalign=0)
    title_label.set_wrap_mode(Pango.WrapMode.WORD_CHAR)
    title_label.set_lines(2)
    title_label.set_ellipsize(Pango.EllipsizeMode.END)
    title_label.add_css_class("poster-title")
    text_box.append(title_label)
    year = Gtk.Label(label=year_label, xalign=0, wrap=True)
    year.add_css_class("poster-details")
    year.add_css_class("dim-label")
    text_box.append(year)
    rank_label = personal_rank_link(rank, on_open_personal_favorites)
    if rank_label is not None:
        text_box.append(rank_label)
    details = Gtk.Label(label=details_line, xalign=0)
    details.set_wrap(True)
    details.set_wrap_mode(Pango.WrapMode.WORD_CHAR)
    details.add_css_class("dim-label")
    details.add_css_class("poster-details")
    text_box.append(details)
    if isinstance(rating, (int, float)):
        rating_label = Gtk.Label(label=f"★ {float(rating):.1f}", xalign=0)
        rating_label.add_css_class("poster-rating")
        rating_label.add_css_class("poster-details")
        text_box.append(rating_label)
    text_bin = FixedWidthBin(GRID_POSTER_W)
    text_bin.set_child(text_box)
    return text_bin


def add_gap_badge(overlay, report):
    if report and report.missing:
        badge = Gtk.Label(label=f"{report.missing:,} missing", halign=Gtk.Align.END,
                          valign=Gtk.Align.START, margin_top=6, margin_end=6)
        badge.add_css_class("osd")
        badge.add_css_class("caption-heading")
        badge.set_tooltip_text(report.tooltip)
        overlay.add_overlay(badge)


def poster_card(anime: Mapping[str, object], on_open: Callable[[int], None],
                on_open_personal_favorites: Callable[[], None] | None = None, *,
                ranking_position: int | None = None, fill: bool = False,
                progress: float | None = None, captions: tuple[str, ...] = (),
                include_size: bool = False) -> Gtk.Button:
    """One rounded poster card; on_open(title_id) runs when it is clicked."""
    install_detail_css()
    data = TitleCardData.from_record(anime)
    title = data.title
    details_line = " · ".join(filter(None, (
        data.content_summary, format_size(data.total_size) if include_size else "")))
    content = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
    if fill:
        poster = _responsive_poster_frame(data.artwork_path)
    else:
        poster = _poster_frame(data.artwork_path)
    if progress is not None:
        overlay = Gtk.Overlay(child=poster)
        bar = Gtk.ProgressBar(halign=Gtk.Align.FILL, valign=Gtk.Align.END)
        bar.add_css_class("episode-progress")
        bar.set_fraction(max(0.0, min(1.0, progress)))
        if captions:
            bar.update_property([Gtk.AccessibleProperty.LABEL], [captions[-1]])
        overlay.add_overlay(bar)
        poster = overlay
    report = anime.get("coverage")
    if report and report.missing:
        poster = Gtk.Overlay(child=poster)
        add_gap_badge(poster, report)
    artwork_inset(poster, "poster")
    content.append(poster)
    content.append(_card_text(title, details_line, anime.get("rating"),
                              anime.get("personal_rank"), on_open_personal_favorites,
                              ranking_position, year_label=data.release_year.label))
    for caption in captions:
        label = Gtk.Label(label=caption, xalign=0, wrap=True, margin_start=6, margin_end=6)
        label.set_wrap_mode(Pango.WrapMode.WORD_CHAR)
        label.set_max_width_chars(22)
        label.add_css_class("dim-label")
        label.add_css_class("caption")
        caption_bin = FixedWidthBin(GRID_POSTER_W)
        caption_bin.set_child(label)
        content.append(caption_bin)
    tooltip = f"{title}\n{data.details if include_size else data.facts}"
    if report and report.missing:
        tooltip += "\n" + report.tooltip
    return _poster_button(anime, on_open, content, tooltip, fill)


def _two_line_slot(text: str, style: str) -> Gtk.Overlay:
    """Reserve two lines at the current font scale, even for a short label."""
    spacer = Gtk.Label(label="Mg\nMg", opacity=0, accessible_role=Gtk.AccessibleRole.PRESENTATION)
    spacer.add_css_class(style)
    slot = Gtk.Overlay(child=spacer)
    label = Gtk.Label(label=text, xalign=0, yalign=0, wrap=True, lines=2,
                      wrap_mode=Pango.WrapMode.WORD_CHAR, ellipsize=Pango.EllipsizeMode.END)
    label.add_css_class(style)
    slot.add_overlay(label)
    return slot


def _filmography_detail(value: str) -> Gtk.Label:
    label = Gtk.Label(label=value, xalign=0, single_line_mode=True,
                      ellipsize=Pango.EllipsizeMode.END)
    label.add_css_class("caption")
    label.add_css_class("dim-label")
    return label


def filmography_card(row: dict, on_open: Callable[[int], None], role: str | None) -> Gtk.Button:
    """Keep the person's contribution prominent, with all jobs in the tooltip."""
    install_detail_css()
    data = TitleCardData.from_record(row)
    caption = filmography_caption(data, row, role)
    content = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
    poster = _poster_frame(data.artwork_path)
    artwork_inset(poster, "poster")
    content.append(poster)
    text = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=3,
                   margin_start=8, margin_end=8, margin_top=4, margin_bottom=10)
    text.append(_two_line_slot(data.title, "poster-title"))
    text.append(_filmography_detail(caption.facts))
    text.append(_two_line_slot(caption.roles, "heading"))
    text.append(_filmography_detail(caption.note))
    column = FixedWidthBin(GRID_POSTER_W)
    column.set_child(text)
    content.append(column)
    return _poster_button(row, on_open, content, caption.tooltip)


def _poster_button(anime, on_open, content, tooltip, fill=False) -> Gtk.Button:
    button = Gtk.Button(child=content, halign=Gtk.Align.FILL if fill else Gtk.Align.START, hexpand=False)
    button.add_css_class("poster-card")
    button.set_tooltip_text(tooltip)
    title_id = int(anime["anime_id"])
    button.connect("clicked", lambda _button: on_open(title_id))
    attach_watching_menu(button, title_id, (str(anime["library_type"]), str(anime["title_key"])))
    return button


class _PinnedWidth(Gtk.Widget):
    """Holds one child at a fixed natural width, whatever the child itself asks for.

    A wrapped, ellipsized label can report a natural width wider than its column, and a
    homogeneous grid sizes every cell by the widest card. Reporting exactly `width` here keeps
    the card's requested width constant, so the grid's column count depends only on `width`.
    Height is still the child's, measured at the width it will really get.
    """

    __gtype_name__ = "SeruPinnedWidth"

    def __init__(self, width: int) -> None:
        super().__init__()
        self._width = width
        self._child: Gtk.Widget | None = None

    def set_child(self, child: Gtk.Widget) -> None:
        self._child = child
        child.set_parent(self)

    def do_measure(self, orientation: Gtk.Orientation,
                   for_size: int) -> tuple[int, int, int, int]:
        if orientation == Gtk.Orientation.HORIZONTAL:
            return self._width, self._width, -1, -1
        if self._child is None:
            return 0, 0, -1, -1
        return self._child.measure(Gtk.Orientation.VERTICAL,
                                   for_size if for_size >= 0 else self._width)

    def do_size_allocate(self, width: int, height: int, baseline: int) -> None:
        if self._child is not None:
            rect = Gdk.Rectangle()
            rect.x, rect.y, rect.width, rect.height = 0, 0, width, height
            self._child.size_allocate(rect, baseline)

    def do_dispose(self) -> None:
        if self._child is not None:
            self._child.unparent()
            self._child = None
        Gtk.Widget.do_dispose(self)


def personal_favorite_card(anime: Mapping[str, object], on_open: Callable[[int], None],
                           on_open_personal_favorites: Callable[[], None] | None = None,
                           *, width: int = 196, inset: int = 10,
                           waiting: Mapping[str, str] | None = None) -> Gtk.Button:
    """A Production Studio-style title card with a wide backdrop in its art well.

    `width` is the card's natural width: the backdrop slot and the text column are both pinned
    to it, so a long title or detail line can never make a card (and so a grid column) wider.
    `inset` applies equally to all four sides of the artwork well. Metadata wraps
    within its pinned column, including at increased text sizes.
    """
    compact = width < 170
    install_detail_css()
    _install_compact_card_css()
    title = str(anime["title"])
    backdrop = Gtk.AspectFrame(ratio=16 / 9, obey_child=False, xalign=0.5, yalign=0.5,
                               hexpand=True, overflow=Gtk.Overflow.HIDDEN)
    backdrop.add_css_class("favorite-backdrop")
    backdrop.set_child(poster_picture(anime.get("backdrop_path")))

    # Give the image a stable wide slot. The spacer controls the Overlay's natural
    # size while the frame fills that slot, so artwork with a different intrinsic
    # size cannot shrink the visible backdrop inside the card.
    spacer = Gtk.Box()
    art_width = width - 2 * inset  # the slot has `inset` margins either side
    spacer.set_size_request(art_width, round(art_width * 9 / 16))
    art_slot = Gtk.Overlay(halign=Gtk.Align.FILL, hexpand=True)
    art_slot.set_child(spacer)
    art_slot.add_overlay(backdrop)
    if waiting:
        badge = Gtk.Label(label=waiting["badge"], halign=Gtk.Align.END, valign=Gtk.Align.START)
        badge.add_css_class("favorite-waiting")
        art_slot.add_overlay(badge)
    artwork_inset(art_slot, "backdrop", inset)

    # A label's minimum width is width_chars, so it must stay below the text column's width
    # or the card would be forced wider than `width`. 18 is the roomy default.
    name_chars = min(18, max(4, (width - 2 * inset) // 11))
    name = Gtk.Label(label=title, xalign=0, yalign=0, wrap=True,
                     width_chars=1, max_width_chars=name_chars)
    name.set_wrap_mode(Pango.WrapMode.WORD_CHAR)
    name.set_lines(2)
    name.set_ellipsize(Pango.EllipsizeMode.END)
    name.add_css_class("studio-name")
    rank = personal_rank_link(anime.get("personal_rank"), on_open_personal_favorites)
    data = TitleCardData.from_record(anime)
    details = data.content_summary
    shown = details
    detail_label = Gtk.Label(
        label=shown, xalign=0, wrap=True, wrap_mode=Pango.WrapMode.WORD_CHAR)
    detail_label.add_css_class("dim-label")
    detail_label.add_css_class("caption")

    body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
    body.append(art_slot)
    info = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6,
                   margin_top=10, margin_bottom=10, margin_start=inset, margin_end=inset)
    info.append(name)
    year = Gtk.Label(label=data.release_year.label, xalign=0, wrap=True)
    year.add_css_class("dim-label")
    year.add_css_class("caption")
    info.append(year)
    if rank is not None:
        info.append(rank)
    info.append(detail_label)
    body.append(info)
    pinned = _PinnedWidth(width)
    pinned.set_child(body)
    button = Gtk.Button(child=pinned, halign=Gtk.Align.FILL, hexpand=False)
    button.add_css_class("personal-favorite-card")
    button.add_css_class("card")
    button.add_css_class("studio-card")
    if compact:
        button.add_css_class("favorite-compact")
    tooltip = f"{title}\n{data.facts}"
    if waiting:
        tooltip += f"\nIn Downloads: {waiting['line']}"
    button.set_tooltip_text(tooltip)
    title_id = int(anime["anime_id"])
    button.connect("clicked", lambda _button: on_open(title_id))
    attach_watching_menu(button, title_id, (str(anime["library_type"]), str(anime["title_key"])))
    return button


def poster_only_card(anime: Mapping[str, object], on_open: Callable[[int], None], *,
                     width: int = GRID_POSTER_W, height: int = GRID_POSTER_H) -> Gtk.Button:
    """A clickable poster with no title or details beneath it."""
    install_detail_css()
    content = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
    content.append(_poster_frame(anime.get("artwork_path"), width, height))
    button = Gtk.Button(child=content, halign=Gtk.Align.START, hexpand=False)
    button.add_css_class("poster-card")
    button.set_tooltip_text(f"{anime['title']}\n{TitleCardData.from_record(anime).details}")
    title_id = int(anime["anime_id"])
    button.connect("clicked", lambda _button: on_open(title_id))
    attach_watching_menu(button, title_id, (str(anime["library_type"]), str(anime["title_key"])))
    return button


def unavailable_title_card(snapshot: Mapping[str, object], reason: str, *, fill: bool = False) -> Gtk.Widget:
    """Saved title facts without fabricating an index ID for a missing title."""
    from ..presentation.wording import UNKNOWN_YEAR
    install_detail_css()
    title = str(snapshot["title"])
    year = str(snapshot["year"]) if snapshot.get("year") else UNKNOWN_YEAR
    details = str(snapshot.get("facts") or year).removeprefix(year).removeprefix(" · ")
    body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
    body.append(_responsive_poster_frame(snapshot.get("artwork_path")) if fill
                else _poster_frame(snapshot.get("artwork_path")))
    body.append(_card_text(title, details, None, None, None, year_label=year))
    note = Gtk.Label(label="Unavailable", wrap=True, xalign=0, margin_start=6, margin_end=6, margin_bottom=6)
    note.add_css_class("dim-label")
    body.append(note)
    card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL,
                   halign=Gtk.Align.FILL if fill else Gtk.Align.START)
    card.add_css_class("card")
    card.append(body)
    card.set_tooltip_text(f"{title}\n{snapshot.get('facts', year)}\n{reason}\nLast known title information")
    return card


def attach_watching_menu(widget: Gtk.Widget, title_id: int, identity: tuple[str, str]) -> None:
    """A secondary-click / Shift+F10 action shared by current indexed-title cards."""
    # The card owns its controllers and the popover owns its action. Their
    # signal callbacks must not keep either native widget alive.
    card_ref = widget.weak_ref()
    menu_ref = None

    def activate(*_args):
        card = card_ref()
        if card is None:
            return
        root = card.get_root()
        popover = menu_ref() if menu_ref else None
        if popover is not None:
            popover.popdown()
        if hasattr(root, "toggle_title_watching"):
            root.toggle_title_watching(title_id, identity)

    def show():
        nonlocal menu_ref
        card = card_ref()
        if card is None:
            return False
        root = card.get_root()
        if not hasattr(root, "watching_action_label"):
            return False
        try:
            label = root.watching_action_label(title_id)
        except Exception as error:
            if hasattr(root, "toasts"):
                from .library_gi import Adw
                root.toasts.add_toast(Adw.Toast.new(f"Could not load Watching action: {error}"))
            return True
        popover = menu_ref() if menu_ref else None
        if popover is None or popover.get_parent() is None:
            popover = Gtk.Popover(autohide=True)
            popover.set_parent(card)
            menu_ref = popover.weak_ref()
            action = Gtk.Button(label=label)
            action.add_css_class("flat")
            action.connect("clicked", activate)
            popover.set_child(action)
            popover.connect("closed", lambda menu: menu.unparent() if menu.get_parent() else None)
        else:
            popover.get_child().set_label(label)
        popover.popup()
        return True

    gesture = Gtk.GestureClick(button=3)
    def pressed(controller, *_args):
        controller.set_state(Gtk.EventSequenceState.CLAIMED)
        show()
    gesture.connect("pressed", pressed)
    widget.add_controller(gesture)
    keys = Gtk.EventControllerKey()
    keys.connect("key-pressed", lambda _controller, key, _code, state:
                 show() if key == Gdk.KEY_Menu or (key == Gdk.KEY_F10 and state & Gdk.ModifierType.SHIFT_MASK) else False)
    widget.add_controller(keys)

    def unparent_menu(*_args):
        popover = menu_ref() if menu_ref else None
        if popover is not None and popover.get_parent() is not None:
            popover.popdown()
            if popover.get_parent() is not None:
                popover.unparent()
    widget.connect("unrealize", unparent_menu)

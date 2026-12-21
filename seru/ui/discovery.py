"""Home arrival cards and the paged Recently Added grid."""
from __future__ import annotations

from pathlib import Path

from ..presentation.cards import TitleCardData
from .card_grid import align_card_grid
from .dashboard_tasks import dashboard_task
from .library_cards import (_poster_frame, _two_line_slot, attach_watching_menu,
                            poster_picture)
from .library_gi import Adw, Gdk, Gtk, Pango
from .library_images import backdrops
from .library_style import GRID_POSTER_W
from .library_widgets import FixedWidthBin


def _badge(text):
    badge = Gtk.Label(label=text, halign=Gtk.Align.START, valign=Gtk.Align.START,
                      margin_top=8, margin_start=8)
    badge.add_css_class("arrival-badge")
    return badge


def _body(width, art, title, detail, added):
    body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4, valign=Gtk.Align.START)
    body.append(art)
    info = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=3,
                   margin_top=4, margin_start=8, margin_end=8, margin_bottom=10)
    info.append(_two_line_slot(title, "poster-title"))
    for text in (detail, added):
        label = Gtk.Label(label=text, xalign=0, single_line_mode=True, ellipsize=Pango.EllipsizeMode.END)
        label.add_css_class("caption")
        label.add_css_class("dim-label")
        info.append(label)
    column = FixedWidthBin(width)
    column.set_child(info)
    body.append(column)
    button = Gtk.Button(child=body, halign=Gtk.Align.START)
    button.add_css_class("poster-card")
    button.set_tooltip_text(f"{title}\n{detail}\nAdded {added}")
    return button


def recent_card(card, on_open):
    data = TitleCardData.from_record(card)
    art = _poster_frame(data.artwork_path)
    if card["is_new"]:
        art.add_overlay(_badge("NEW"))
    button = _body(GRID_POSTER_W, art, data.title, data.facts, card["added_label"])
    button.connect("clicked", lambda _: on_open(card))
    attach_watching_menu(button, data.title_id, data.identity)
    return button


def episode_card(card, thumbnails, on_activate):
    target = card["arrival_file"]
    art = Gtk.Overlay(child=Gtk.Box(width_request=256, height_request=144))
    art.add_overlay(poster_picture(card.get("artwork_path")))
    # Stack layers in priority order so late artwork never covers a loaded still.
    if card.get("backdrop_path"):
        backdrop = Gtk.Picture(content_fit=Gtk.ContentFit.COVER, can_shrink=True)
        backdrop.add_css_class("poster-art")
        art.add_overlay(backdrop)
        backdrops.load_async(card["backdrop_path"], backdrop.set_paintable)
    still = Gtk.Picture(content_fit=Gtk.ContentFit.COVER, can_shrink=True)
    still.add_css_class("poster-art")
    art.add_overlay(still)
    thumbnails.request(Path(target["root_path"]) / target["relative_path"], target["duration_seconds"],
                       lambda pixbuf: still.set_paintable(Gdk.Texture.new_for_pixbuf(pixbuf)))
    art.add_overlay(_badge(f"{card['new_count']} NEW"))
    button = _body(256, art, card["title"], card["episode_label"], card["added_label"])
    button.connect("clicked", lambda _: on_activate(card, False))
    attach_watching_menu(button, card["title_id"], (card["library_type"], card["title_key"]))
    tile = Gtk.Overlay(child=button)
    tile.add_css_class("arrival-tile")
    play = Gtk.Button(icon_name="media-playback-start-symbolic", halign=Gtk.Align.END,
                      valign=Gtk.Align.START, margin_top=96, margin_end=10,
                      tooltip_text=f"Play earliest new episode of {card['title']}")
    for style in ("circular", "suggested-action", "arrival-play"):
        play.add_css_class(style)
    play.connect("clicked", lambda _: on_activate(card, True))
    tile.add_overlay(play)
    return tile


class RecentGrid(Adw.Dialog):
    PAGE_SIZE = 48

    def __init__(self, database_path, library, side, on_open):
        super().__init__(title="Recently Added", content_width=990, content_height=760)
        self.path, self.library, self.side, self.on_open = database_path, library, side, on_open
        self._generation = 0
        self._job = None
        self.connect("closed", self._closed)
        bar = Adw.HeaderBar()
        self.status = Gtk.Label()
        self.previous = Gtk.Button(icon_name="go-previous-symbolic", tooltip_text="Previous page")
        self.next = Gtk.Button(icon_name="go-next-symbolic", tooltip_text="Next page")
        self.previous.connect("clicked", lambda _: self._load(self.page - 1))
        self.next.connect("clicked", lambda _: self._load(self.page + 1))
        self.grid = Gtk.FlowBox(selection_mode=Gtk.SelectionMode.NONE, homogeneous=True,
                                min_children_per_line=1, max_children_per_line=12,
                                row_spacing=14, column_spacing=14, valign=Gtk.Align.START,
                                margin_top=12, margin_start=16, margin_end=16, margin_bottom=16)
        align_card_grid(self.grid)
        self.scroll = Gtk.ScrolledWindow(child=self.grid, hscrollbar_policy=Gtk.PolicyType.NEVER)
        toolbar = Adw.ToolbarView(content=self.scroll)
        toolbar.add_top_bar(bar)
        navigation = Gtk.Box(halign=Gtk.Align.CENTER, spacing=12, margin_top=8, margin_bottom=8)
        for control in (self.previous, self.status, self.next):
            navigation.append(control)
        toolbar.add_bottom_bar(navigation)
        self.set_child(toolbar)
        self._load(0)

    def _closed(self, *_):
        self._generation += 1
        if self._job:
            self._job.cancel()

    def _open(self, card):
        self.close()
        self.on_open(card)

    def _load(self, page):
        self.page = page
        self._generation += 1
        generation = self._generation
        self.previous.set_sensitive(False)
        self.next.set_sensitive(False)
        self.status.set_label("Loading…")
        while child := self.grid.get_first_child():
            self.grid.remove(child)

        def done(cards, error):
            if generation != self._generation:
                return
            self.previous.set_sensitive(page > 0)
            if error or not cards:
                self.status.set_label("Could not load titles" if error else "No matching titles")
                return
            self.next.set_sensitive(len(cards) > self.PAGE_SIZE)
            self.status.set_label(f"Page {page + 1}")
            for card in cards[:self.PAGE_SIZE]:
                self.grid.append(recent_card(card, self._open))
            self.scroll.get_vadjustment().set_value(0)

        self._job = dashboard_task(self.path, lambda repo: repo.home_recent_titles(
            self.library, self.PAGE_SIZE + 1, self.side, offset=page * self.PAGE_SIZE), done)

"""Favorites-style backdrop tiles and playback controls for Home."""
from .library_gi import GdkPixbuf, Gtk, Pango
from .library_images import TextureCache
from .library_cards import poster_picture
from .library_style import install_detail_css
from .personal_favorites import TILE_H, TILE_MIN_W, _TileSlot, _install_css
from .playback_progress import progress_caption, progress_description


# Decode only the dimensions needed by a tile, never full provider images.
ROW_ART = TextureCache(lambda path: GdkPixbuf.Pixbuf.new_from_file_at_scale(path, 360, 203, True),
                       'SeruContinueRow', max_entries=12)


class ContinueCard(Gtk.Box):
    """A landscape tile like a favorite, with a separate playback button."""

    ROW_WIDTH = TILE_MIN_W
    ROW_HEIGHT = TILE_H

    def __init__(self, card, on_resume, *, on_open=None, hero=False):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        install_detail_css()
        _install_css()
        self.card = card
        self.set_size_request(self.ROW_WIDTH, self.ROW_HEIGHT)
        self.set_overflow(Gtk.Overflow.HIDDEN)

        # The fallback uses the same cropped poster as a favorite without a
        # backdrop.  Keep playback outside the tile button so both remain
        # independently clickable and keyboard accessible.
        self.fallback_poster = poster_picture(card.get('artwork_path'))
        self.picture = Gtk.Picture(content_fit=Gtk.ContentFit.COVER, can_shrink=True,
                                   hexpand=True, vexpand=True)
        self.picture.set_visible(False)
        self.picture.set_can_target(False)
        artwork = Gtk.Overlay(child=self.fallback_poster)
        artwork.add_overlay(self.picture)

        shade = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=1,
                        halign=Gtk.Align.FILL, valign=Gtk.Align.END)
        shade.add_css_class('favorites-tile-shade')
        self.shade = shade
        title = Gtk.Label(label=str(card['title']), xalign=0, wrap=True, lines=2,
                          ellipsize=Pango.EllipsizeMode.END, width_chars=1)
        title.set_wrap_mode(Pango.WrapMode.WORD_CHAR)
        title.add_css_class('favorites-tile-title')
        title.set_tooltip_text(str(card['title']))
        shade.append(title)
        self.caption = Gtk.Label(xalign=0, wrap=True, lines=3, width_chars=1,
                                 ellipsize=Pango.EllipsizeMode.END)
        self.caption.set_wrap_mode(Pango.WrapMode.WORD_CHAR)
        self.caption.add_css_class('favorites-tile-details')
        shade.append(self.caption)
        artwork.add_overlay(shade)

        self.open_button = Gtk.Button(child=artwork, hexpand=True, vexpand=True,
                                      halign=Gtk.Align.FILL, valign=Gtk.Align.FILL)
        self.open_button.add_css_class('card')
        self.open_button.add_css_class('favorites-tile')
        self.open_button.set_overflow(Gtk.Overflow.HIDDEN)
        self.open_button.set_tooltip_text(str(card['title']))
        self.open_button.connect('clicked', lambda *_: (on_open or on_resume)(self.card))

        self.art = Gtk.Overlay(child=self.open_button, hexpand=True, vexpand=True)
        self.resume = Gtk.Button(halign=Gtk.Align.END, valign=Gtk.Align.START,
                                 margin_top=8, margin_end=8)
        self.resume.add_css_class('suggested-action')
        self.resume.connect('clicked', lambda *_: on_resume(self.card))
        self.art.add_overlay(self.resume)
        self.bar = Gtk.ProgressBar(halign=Gtk.Align.FILL, valign=Gtk.Align.END)
        self.bar.add_css_class('episode-progress')
        self.bar.set_can_target(False)
        self.art.add_overlay(self.bar)
        self.append(self.art)
        self.update_action(card)

        if card.get('backdrop_path'):
            def ready(texture):
                self.picture.set_paintable(texture)
                self.picture.set_visible(texture is not None)
                self.fallback_poster.set_visible(texture is None)
            ROW_ART.load_async(str(card['backdrop_path']), ready)

    def _measure_tile_height(self):
        """Leave room between the bottom text and the top playback control."""
        shade_height = self.shade.measure(Gtk.Orientation.VERTICAL, TILE_MIN_W)[0]
        button_height = self.resume.measure(Gtk.Orientation.VERTICAL, TILE_MIN_W)[0]
        # Reserve button space even while it is hidden during active playback.
        return max(TILE_H, shade_height + max(48, button_height) + 24)

    def _resize_to_fit(self):
        self.tile_height = self._measure_tile_height()
        self.set_size_request(self.ROW_WIDTH, self.tile_height)
        parent = self.get_parent()
        if parent is not None:
            parent.queue_resize()

    def update_action(self, card):
        """Update playback state without replacing the card or its parent row."""
        self.card = card
        action = card.get('next_action')
        progress = card.get('progress')
        display_progress = progress if action is None or action.progress_matches_current else None
        status = action.status if action is not None else None
        self.caption.set_label(status or progress_caption(
            display_progress, action.current_label if action else None))
        self.caption.set_tooltip_text(progress_description(display_progress))
        primary = action.primary if action is not None else None
        self.resume.set_label(primary.label if primary is not None else 'Play')
        button_label = getattr(self.resume, 'get_child', lambda: None)()
        if isinstance(button_label, Gtk.Label):
            button_label.set_width_chars(1)
            button_label.set_max_width_chars(18)
            button_label.set_ellipsize(Pango.EllipsizeMode.END)
        self.resume.set_tooltip_text(primary.label if primary is not None else None)
        self.resume.set_visible(primary is not None)
        self.resume.set_sensitive(primary is not None and primary.file is not None)
        self.resume.update_property([Gtk.AccessibleProperty.LABEL],
                                    [f"{primary.label} {card['title']}" if primary is not None
                                     else str(card['title'])])
        progress = display_progress or {}
        duration = progress.get('duration_ms')
        self.bar.set_visible(bool(duration))
        self.bar.set_fraction(min(1.0, int(progress.get('position_ms') or 0) / int(duration))
                              if duration else 0)
        self.bar.update_property([Gtk.AccessibleProperty.LABEL], [progress_description(progress)])
        resize = getattr(self, '_resize_to_fit', None)
        if resize is not None:
            resize()


class ContinueTileSlot(_TileSlot):
    """Keep favorite tile sizing while responding to content and font changes."""

    __gtype_name__ = 'SeruContinueTileSlot'

    def do_measure(self, orientation, for_size):
        if orientation == Gtk.Orientation.VERTICAL and self._child is not None:
            height = self._child._measure_tile_height()
            return height, height, -1, -1
        return super().do_measure(orientation, for_size)


def continue_tile_slot(widget):
    slot = ContinueTileSlot(height=widget.tile_height)
    slot.set_child(widget)
    return slot

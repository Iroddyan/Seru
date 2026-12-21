"""Backdrop tiles and playback controls for Home and Watching."""
from .library_gi import GdkPixbuf, Gtk, Pango
from .library_images import TextureCache
from .library_cards import poster_picture
from .library_style import install_detail_css
from .personal_favorites import TILE_H, TILE_MIN_W, _TileSlot, _install_css
from .playback_progress import display_playback_progress, format_time, progress_caption, progress_description


# Decode only the dimensions needed by a tile, never full provider images.
ROW_ART = TextureCache(lambda path: GdkPixbuf.Pixbuf.new_from_file_at_scale(path, 360, 203, True),
                       'SeruContinueRow', max_entries=12)


def _compact_item(action):
    """Keep the story unit resolved by the title page, including named arcs."""
    if not action:
        return ""
    file = action.current_file or {}
    if file.get("is_movie") or file.get("item_kind") == "movie":
        return "Movie"
    episode, _, unit = (action.current_label or "").partition(" of ")
    if unit.startswith("Season "):
        unit = "S" + unit[7:]
    if episode.startswith("Episode "):
        episode = "E" + episode[8:]
    return f"{unit} {episode}".strip()


class ContinueCard(Gtk.Box):
    """A landscape tile like a favorite, with a separate playback button."""

    ROW_WIDTH = TILE_MIN_W
    ROW_HEIGHT = TILE_H

    def __init__(self, card, on_resume, *, on_open=None, compact=True):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        install_detail_css()
        _install_css()
        self.compact = compact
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
        artwork.add_overlay(shade)

        self.open_button = Gtk.Button(child=artwork, hexpand=True, vexpand=True,
                                      halign=Gtk.Align.FILL, valign=Gtk.Align.FILL)
        self.open_button.add_css_class('card')
        self.open_button.add_css_class('favorites-tile')
        self.open_button.set_overflow(Gtk.Overflow.HIDDEN)
        self.open_button.set_tooltip_text(str(card['title']))
        self.open_button.update_property([Gtk.AccessibleProperty.LABEL], [str(card['title'])])
        if on_open is not None:
            self.open_button.connect('clicked', lambda *_: on_open(self.card))

        self.art = Gtk.Overlay(child=self.open_button, hexpand=True, vexpand=True)
        if compact:
            self.timestamp = Gtk.Label(xalign=0)
            self.timestamp.add_css_class('favorites-tile-details')
            self.timestamp.add_css_class('continue-time')
            shade.append(self.timestamp)
            line = Gtk.Box(spacing=4, halign=Gtk.Align.END)
            self.caption.set_xalign(1)
            line.append(self.caption)
            # Reserve the action's exact size inside the shade while keeping
            # the two buttons as siblings with independent pointer targets.
            self.resume = Gtk.Button()
            space = Gtk.Box()
            group = Gtk.SizeGroup(mode=Gtk.SizeGroupMode.BOTH)
            group.add_widget(space)
            group.add_widget(self.resume)
            self.resume.bind_property("visible", space, "visible")
            action_box = Gtk.Box(halign=Gtk.Align.END, valign=Gtk.Align.END,
                                 margin_end=10, margin_bottom=8)
            action_box.append(self.resume)
            self.resume.add_css_class('flat')
            self.resume.add_css_class('continue-action')
            line.append(space)
            shade.append(line)
            self.art.add_overlay(action_box)
        else:
            shade.append(self.caption)
            self.resume = Gtk.Button(halign=Gtk.Align.END, valign=Gtk.Align.START,
                                     margin_top=8, margin_end=8)
            self.resume.add_css_class('suggested-action')
            self.art.add_overlay(self.resume)
        self.resume.connect('clicked', lambda *_: on_resume(self.card))
        self.bar = Gtk.ProgressBar(halign=Gtk.Align.FILL, valign=Gtk.Align.END)
        self.bar.add_css_class('episode-progress')
        if compact:
            self.bar.add_css_class('continue-progress')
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
        """Allow for the Watching menu above the shade or Up Next’s top button."""
        shade_height = self.shade.measure(Gtk.Orientation.VERTICAL, TILE_MIN_W)[0]
        if self.compact:
            return max(TILE_H, shade_height + 42)
        button_height = self.resume.measure(Gtk.Orientation.VERTICAL, TILE_MIN_W)[0]
        # Reserve button space even while it is hidden during active playback.
        return max(TILE_H, shade_height + max(48, button_height) + 24)

    def _resize_to_fit(self):
        height = self._measure_tile_height()
        if height == getattr(self, 'tile_height', None):
            return
        self.tile_height = height
        self.set_size_request(self.ROW_WIDTH, self.tile_height)
        parent = self.get_parent()
        if parent is not None:
            parent.queue_resize()

    def update_action(self, card, *, snapshot=None):
        """Update playback state without replacing the card or its parent row."""
        self.card = card
        action = card.get('next_action')
        progress = card.get('progress')
        progress, action = display_playback_progress(
            progress, action, snapshot, (card.get('library_type'), card.get('title_key')))
        display_progress = progress if action is None or action.progress_matches_current else None
        primary = action.primary if action is not None else None
        kind = action.kind if action else None
        if self.compact:
            item = _compact_item(action)
            if kind in {'finished', 'finished_next'}:
                item = f"Finished {item}"
            if primary:
                item += " |"
            elif kind in {'playing', 'paused'}:
                item += f" | {kind.title()}"
            self.caption.set_label(item)
            position = (display_progress or {}).get('position_ms')
            show_time = kind in {'playing', 'paused'} and position is not None
            self.timestamp.set_label(format_time(int(position)) if show_time else '')
            self.timestamp.set_visible(show_time)
            self.resume.set_label({'finished_next': 'Next', 'finished': 'Replay',
                                   'continue': 'Continue', 'paused': 'Resume'}.get(kind, 'Play'))
            if kind not in {'playing', 'paused', 'continue'}:
                display_progress = None
        else:
            self.caption.set_label((action.status if action else None) or progress_caption(
                display_progress, action.current_label if action else None))
            self.resume.set_label(primary.label if primary else 'Play')
            button_label = self.resume.get_child()
            button_label.set_width_chars(1)
            button_label.set_max_width_chars(18)
            button_label.set_ellipsize(Pango.EllipsizeMode.END)
        self.caption.set_tooltip_text(action.status if action else None)
        self.resume.set_tooltip_text(primary.label if primary is not None else None)
        self.resume.set_visible(primary is not None)
        self.resume.set_sensitive(primary is not None and primary.file is not None)
        self.resume.update_property([Gtk.AccessibleProperty.LABEL],
                                    [f"{primary.label} {card['title']}" if primary is not None
                                     else str(card['title'])])
        progress = display_progress or {}
        duration = progress.get('duration_ms')
        position = progress.get('position_ms')
        known = bool(duration and int(duration) > 0 and position is not None)
        self.bar.set_visible(known)
        self.bar.set_fraction(min(1.0, max(0, int(position)) / int(duration)) if known else 0)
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

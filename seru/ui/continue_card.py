"""Bounded artwork and saved-item Resume controls for Home."""
from .library_gi import GdkPixbuf, Gtk, Pango
from .library_images import TextureCache
from .library_cards import poster_picture
from .library_style import install_detail_css
from .playback_progress import progress_caption, progress_description

# Decode only the dimensions needed by the hero/row, never full provider images.
HERO_ART = TextureCache(lambda path: GdkPixbuf.Pixbuf.new_from_file_at_scale(path, 1440, 480, True),
                        'SeruContinueHero', max_entries=3)
ROW_ART = TextureCache(lambda path: GdkPixbuf.Pixbuf.new_from_file_at_scale(path, 360, 203, True),
                       'SeruContinueRow', max_entries=12)


class ContentOverlay(Gtk.Overlay):
    """Let controls determine height, then paint artwork behind those controls.

    GTK's normal overlay sizing follows the background's constant request mode.
    Keeping the text in the main child preserves height-for-width at large text.
    """
    def do_snapshot(self, snapshot):
        child = self.get_child()
        overlay = child.get_next_sibling()
        while overlay is not None:
            if overlay.get_visible():
                self.snapshot_child(overlay, snapshot)
            overlay = overlay.get_next_sibling()
        self.snapshot_child(child, snapshot)


class ContinueCard(Gtk.Box):
    ROW_WIDTH = 240
    ROW_HEIGHT = 220

    def __init__(self, card, on_resume, *, hero=False):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        install_detail_css()
        self.card = card
        self.add_css_class('card')
        self.set_overflow(Gtk.Overflow.HIDDEN)
        if not hero:
            # Horizontal scrollers measure their natural height before allocating
            # card widths. Reserve room for two wrapped lines and the Resume button.
            self.set_size_request(self.ROW_WIDTH, self.ROW_HEIGHT)
        self.picture = Gtk.Picture(content_fit=Gtk.ContentFit.COVER, can_shrink=True)
        self.picture.set_visible(False)
        self.picture.set_can_target(False)
        surface = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        surface.set_size_request(-1 if hero else self.ROW_WIDTH,
                                 210 if hero else self.ROW_HEIGHT)
        art = ContentOverlay(child=surface)
        self.art = art
        art.add_overlay(self.picture)
        self.scrim = Gtk.Box()
        self.scrim.add_css_class('hero-left-scrim')
        self.scrim.set_visible(False)
        self.scrim.set_can_target(False)
        art.add_overlay(self.scrim)
        body = Gtk.Box(spacing=18, margin_start=18, margin_end=18, margin_top=16, margin_bottom=16)
        self.fallback_poster = Gtk.AspectFrame(ratio=2/3, obey_child=False)
        self.fallback_poster.set_hexpand(False)
        self.fallback_poster.set_halign(Gtk.Align.START)
        self.fallback_poster.set_size_request(92 if hero else 60, -1)
        self.fallback_poster.set_child(poster_picture(card.get('artwork_path')))
        body.append(self.fallback_poster)
        text = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8, valign=Gtk.Align.CENTER, hexpand=True)
        title = Gtk.Label(label=str(card['title']), xalign=0, wrap=True, lines=2,
                          ellipsize=Pango.EllipsizeMode.END, width_chars=1,
                          max_width_chars=36 if hero else 18)
        title.set_halign(Gtk.Align.START)
        title.add_css_class('title-1' if hero else 'heading')
        title.set_tooltip_text(str(card['title']))
        text.append(title)
        action = card.get('next_action')
        progress = card.get('progress')
        display_progress = progress if action is None or action.progress_matches_current else None
        status = action.status if action is not None else None
        self.caption = Gtk.Label(label=status or progress_caption(display_progress, action.current_label if action else None), xalign=0, wrap=True,
                                 width_chars=1, max_width_chars=36 if hero else 18)
        self.caption.set_halign(Gtk.Align.START)
        self.caption.set_tooltip_text(progress_description(display_progress))
        text.append(self.caption)
        primary = action.primary if action is not None else None
        self.resume = Gtk.Button(label=primary.label if primary is not None else 'Play', halign=Gtk.Align.START)
        self.resume.set_visible(primary is not None)
        self.resume.set_sensitive(primary is not None and primary.file is not None)
        self.resume.add_css_class('suggested-action')
        self.resume.update_property([Gtk.AccessibleProperty.LABEL],
                                    [f"{primary.label} {card['title']}" if primary is not None else str(card['title'])])
        self.resume.connect('clicked', lambda *_: on_resume(self.card))
        text.append(self.resume)
        body.append(text)
        surface.append(body)
        self.append(art)
        self.bar = Gtk.ProgressBar()
        self.bar.add_css_class('episode-progress')
        self.append(self.bar)
        self.update_action(card)
        def ready(texture):
            available = texture is not None
            self.picture.set_paintable(texture)
            self.picture.set_visible(available)
            self.scrim.set_visible(available)
            self.fallback_poster.set_visible(not available)
            for label in (title, self.caption):
                if available:
                    label.add_css_class('continue-on-art')
                else:
                    label.remove_css_class('continue-on-art')
        if card.get('backdrop_path'):
            (HERO_ART if hero else ROW_ART).load_async(str(card['backdrop_path']), ready)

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

"""Native playback cards for the Home carousel, shelves and Watching views."""
from __future__ import annotations

from ..presentation.wording import UNKNOWN_YEAR
from .library_gi import Adw, GdkPixbuf, Gtk, Pango
from .library_images import TextureCache
from .library_cards import poster_picture
from .library_style import install_detail_css
from .library_widgets import HeroBackdrop
from .playback_progress import display_playback_progress, format_time, progress_description


# Keep large decodes out of the queue for the small playback tiles.
ROW_ART = TextureCache(lambda path: GdkPixbuf.Pixbuf.new_from_file_at_scale(path, 560, 315, True),
                       'SeruContinueRow', max_entries=32)
FEATURE_ART = TextureCache(lambda path: GdkPixbuf.Pixbuf.new_from_file_at_scale(path, 1600, 900, True),
                           'SeruContinueFeature', max_entries=3)


def _item_label(action, *, full=False, following=False):
    """Preserve the title page's episode ranges, cours and named arcs."""
    if not action:
        return ""
    file = (action.next_file if following else action.current_file) or {}
    if file.get("is_movie") or file.get("item_kind") == "movie":
        return "Movie"
    description = action.next_label if following else action.current_label
    episode, _, unit = (description or "").partition(" of ")
    if full:
        return " · ".join(filter(None, (unit, episode)))
    if unit.startswith("Season "):
        unit = "S" + unit[7:]
    if episode.startswith("Episode "):
        episode = "E" + episode[8:]
    return f"{unit} {episode}".strip()


def playback_labels(action, progress, *, featured=False):
    """Describe the resolved file, never a stale position for a different item."""
    kind = action.kind if action else None
    item = _item_label(action, full=featured)
    if kind == "finished_next" and action.next_label:
        item = "Up next · " + _item_label(action, full=featured, following=True)
        if action.primary and action.primary.warning:
            item += " · " + action.primary.warning
    elif kind in {"finished", "finished_next"}:
        item = f"Finished {item}".strip()
    elif kind in {"playing", "paused"}:
        item = " · ".join(filter(None, (item, kind.title())))
    label = {"continue": "Resume" if featured else "Continue", "paused": "Resume",
             "finished_next": "Next", "finished": "Replay"}.get(kind, "Play")
    timestamp = ""
    if progress and kind in {"playing", "paused", "continue"} and action.progress_matches_current:
        position, duration = progress.get("position_ms"), progress.get("duration_ms")
        if position is not None:
            timestamp = format_time(int(position))
            if duration and int(duration) > 0:
                timestamp += " / " + format_time(int(duration))
    return item, timestamp, label


def _label(style, lines=1):
    label = Gtk.Label(xalign=0, ellipsize=Pango.EllipsizeMode.END, width_chars=1,
                      wrap=lines > 1, lines=lines, wrap_mode=Pango.WrapMode.WORD_CHAR)
    if lines > 1:
        # Let the container choose column width, even with long titles.
        label.set_max_width_chars(1)
    label.add_css_class(style)
    return label


class ContinueCard(Gtk.Box):
    """The artwork opens details. Playback is a separate sibling button."""

    def __init__(self, card, on_resume, *, on_open=None, layout="shelf"):
        super().__init__(orientation=Gtk.Orientation.VERTICAL)
        install_detail_css()
        self.layout = layout
        self.card = card
        self.add_css_class("playback-card")
        self.add_css_class(layout)
        self.set_overflow(Gtk.Overflow.HIDDEN)
        self.set_hexpand(layout != "shelf")
        featured, listing = layout == "feature", layout == "listing"
        self.set_size_request(*{"feature": (-1, 302), "shelf": (272, 164),
                                "grid": (300, 226), "listing": (-1, 104)}[layout])

        # The art never contributes its natural dimensions to the layout.
        self.fallback_poster = poster_picture(card.get('artwork_path'))
        self.picture = (HeroBackdrop(focal_y=0.29) if featured else
                        Gtk.Picture(content_fit=Gtk.ContentFit.COVER, can_shrink=True))
        self.picture.set_visible(False)
        artwork = Gtk.Overlay(child=Gtk.Box())
        artwork.add_overlay(self.fallback_poster)
        if featured:
            # Leave room for labels on the shaded left edge. The backdrop
            # keeps its focal point toward the upper right of the banner.
            composition = Gtk.Grid(column_homogeneous=True)
            composition.attach(Gtk.Box(), 0, 0, 1, 1)
            composition.attach(self.picture, 1, 0, 5, 1)
            self.picture.set_vexpand(True)
            artwork.add_overlay(composition)
        else:
            artwork.add_overlay(self.picture)
        self.open_button = Gtk.Button(child=artwork, hexpand=True, vexpand=True)
        self.open_button.add_css_class("playback-open")
        self.open_button.update_property([Gtk.AccessibleProperty.LABEL], [str(card['title'])])
        if on_open:
            self.open_button.connect("clicked", lambda *_: on_open(self.card))

        self.resume = Gtk.Button()
        self.action_content = Gtk.Image() if layout == "shelf" else Adw.ButtonContent()
        self.resume.set_child(self.action_content)
        self.resume.add_css_class("playback-action")
        self.resume.connect("clicked", lambda *_: on_resume(self.card))
        self.bar = Gtk.ProgressBar()
        self.bar.add_css_class("continue-progress")
        self.caption = _label("playback-caption", 2)
        self.timestamp = _label("continue-time") if featured else None
        self.title = _label("playback-title", 2)
        self.title.set_label(str(card["title"]))
        self.title.set_tooltip_text(str(card["title"]))

        # Reserve the button's actual size inside the text layout. The buttons
        # themselves are never nested and stay independent keyboard targets.
        self.art = Gtk.Overlay(child=self.open_button, vexpand=True)
        self.append(self.art)
        controls = Gtk.Box(spacing=10)
        anchor = Gtk.Box(halign=Gtk.Align.END, valign=Gtk.Align.CENTER if listing else Gtk.Align.END)
        anchor.append(controls)
        controls.append(self.resume)
        space = Gtk.Box()
        group = Gtk.SizeGroup(mode=Gtk.SizeGroupMode.BOTH)
        group.add_widget(space)
        group.add_widget(controls)
        if not featured:
            self.resume.bind_property("visible", space, "visible")
        text = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6, hexpand=True)
        self.shade = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8,
                             valign=Gtk.Align.END)
        self.shade.add_css_class("playback-shade")
        if featured:
            anchor.set_halign(Gtk.Align.START)
            info = Gtk.Button(child=Adw.ButtonContent(label="More info", icon_name="dialog-information-symbolic"))
            info.add_css_class("feature-info")
            if on_open:
                info.connect("clicked", lambda *_: on_open(self.card))
            controls.append(info)
            eyebrow = Gtk.Box(spacing=9)
            eyebrow.add_css_class("feature-kicker")
            eyebrow.append(Gtk.Image(icon_name="document-open-recent-symbolic"))
            eyebrow.append(Gtk.Label(label="CONTINUE WATCHING"))
            text.append(eyebrow)
            text.append(self.title)
            text.append(self.caption)
            progress = Gtk.Box(spacing=14, margin_top=10, margin_bottom=12)
            self.bar.set_valign(Gtk.Align.CENTER)
            self.bar.set_size_request(170, -1)
            progress.append(self.bar)
            progress.append(self.timestamp)
            text.append(progress)
            text.append(space)
            self.shade.append(text)
            self.shade.set_valign(Gtk.Align.FILL)
            text.set_valign(Gtk.Align.END)
            anchor.set_margin_start(32)
            anchor.set_margin_bottom(54)
        else:
            line = Gtk.Box(spacing=8)
            text.set_valign(Gtk.Align.CENTER)
            if layout == "grid":
                self.shade.append(self.title)
            else:
                text.append(self.title)
            # One wrapping caption on small cards, separate time on the hero.
            text.append(self.caption)
            line.append(text)
            line.append(space)
            self.shade.append(line)
            self.shade.append(self.bar)
            anchor.set_margin_end(16)
            if listing:
                # The artwork is a thumbnail. Clicking the title area still
                # activates the same full-width details button.
                artwork.set_halign(Gtk.Align.START)
                artwork.set_size_request(132, -1)
                self.shade.set_margin_start(132)
                self.shade.set_valign(Gtk.Align.CENTER)
            else:
                anchor.set_margin_bottom(27)
            if layout == "shelf":
                self.resume.add_css_class("circular")
        self.shade.set_can_target(False)
        self.art.add_overlay(self.shade)
        self.art.set_measure_overlay(self.shade, True)
        self.art.add_overlay(anchor)
        self.update_action(card)

        if card.get('backdrop_path'):
            def ready(texture):
                if featured:
                    self.picture.set_texture(texture)
                else:
                    self.picture.set_paintable(texture)
                self.picture.set_visible(texture is not None)
                self.fallback_poster.set_visible(texture is None)
            cache = FEATURE_ART if featured else ROW_ART
            cache.load_async(str(card['backdrop_path']), ready)

    def update_action(self, card, *, snapshot=None):
        """Apply a live tick in place without resetting scroll or decoding art."""
        self.card = card
        progress, action = display_playback_progress(
            card.get("progress"), card.get("next_action"), snapshot,
            (card.get("library_type"), card.get("title_key")))
        primary = action.primary if action else None
        featured = self.layout == "feature"
        item, timestamp, label = playback_labels(action, progress, featured=featured)
        if action and action.kind == "unplayed":
            item = " · ".join(filter(None, (str(card.get("year") or UNKNOWN_YEAR), item)))
        self.caption.set_label(item if featured else " · ".join(filter(None, (item, timestamp))))
        if self.timestamp is not None:
            self.timestamp.set_label(timestamp)
            self.timestamp.set_visible(bool(timestamp))
        status = action.status if action else None
        self.open_button.set_tooltip_text("\n".join(filter(None, (str(card["title"]), status))))
        icon = {"Next": "media-skip-forward-symbolic", "Replay": "media-playlist-repeat-symbolic"}
        icon_name = icon.get(label, "media-playback-start-symbolic")
        if self.layout == "shelf":
            self.action_content.set_from_icon_name(icon_name)
        else:
            self.action_content.set_icon_name(icon_name)
            self.action_content.set_label(label)
        self.resume.set_tooltip_text(primary.label if primary else None)
        self.resume.set_visible(primary is not None)
        self.resume.set_sensitive(primary is not None and primary.file is not None)
        self.resume.update_property([Gtk.AccessibleProperty.LABEL],
                                    [f"{primary.label} {card['title']}" if primary else str(card['title'])])
        duration = (progress or {}).get("duration_ms")
        known = bool(timestamp and duration and int(duration) > 0)
        self.bar.set_visible(known)
        self.bar.set_fraction(min(1.0, max(0, int(progress["position_ms"])) / int(duration)) if known else 0)
        self.bar.update_property([Gtk.AccessibleProperty.LABEL], [progress_description(progress if timestamp else None)])

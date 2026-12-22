"""Native playback cards for the Home carousel, shelves and Watching views."""
from __future__ import annotations

from pathlib import Path

from ..presentation.wording import ACTIONS, UNKNOWN_YEAR
from ..presentation.continue_actions import continue_choices, gap_question, state_label
from .title_heading import TitleHeading
from .home_feature import FEATURE_HEIGHT, FeatureInfo, episode_key, remaining_time
from .library_background import fetch_episode_titles, run_in_daemon_thread, run_in_pool
from .library_gi import Adw, GdkPixbuf, Gtk, Pango
from .library_images import TextureCache, local_backdrop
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


def continue_caption(action, progress, timestamp):
    """The state is already visible in the shelf badge."""
    if not action:
        return ""
    if question := gap_question(action):
        return question
    item = _item_label(action, following=action.kind == "finished_next")
    if timestamp and action.kind == "continue":
        duration = progress.get("duration_ms")
        if duration:
            left = max(0, duration - progress["position_ms"])
            timestamp = "<1 min left" if left < 60000 else f"{(left + 30000) // 60000} min left"
    return " · ".join(filter(None, (item, timestamp)))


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

    def _connect_click(self, button, callback):
        # A child button owns its handler. Resolve the card only during the click
        # so a discarded shelf or banner can release the whole widget tree.
        owner = self.weak_ref()

        def clicked(source):
            tile = owner()
            if tile is not None:
                callback(tile, source)

        button.connect("clicked", clicked)

    def __init__(self, card, on_resume, *, on_open=None, layout="shelf",
                 on_toggle_watching=None, on_open_watching=None, on_continue=None):
        super().__init__(orientation=Gtk.Orientation.VERTICAL)
        install_detail_css()
        self.layout = layout
        self._on_continue = on_continue
        self._on_open = on_open
        self._menu_choices = None
        self._status_badge = None
        self.card = card
        self.add_css_class("playback-card")
        self.add_css_class(layout)
        self.set_overflow(Gtk.Overflow.HIDDEN)
        self.set_hexpand(layout != "shelf")
        featured, listing = layout == "feature", layout == "listing"
        self.set_size_request(*{"feature": (-1, FEATURE_HEIGHT), "shelf": (272, 164),
                                "grid": (300, 226), "listing": (-1, 104)}[layout])

        # The art never contributes its natural dimensions to the layout.
        self.fallback_poster = poster_picture(card.get('artwork_path'))
        self.picture = (HeroBackdrop(focal_y=0.29) if featured else
                        Gtk.Picture(content_fit=Gtk.ContentFit.COVER, can_shrink=True))
        self.picture.set_visible(False)
        artwork = Gtk.Overlay(child=Gtk.Box())
        artwork.add_overlay(self.fallback_poster)
        if featured:
            # Keep the poster's portrait proportions if no landscape art is available.
            self.fallback_poster.set_halign(Gtk.Align.END)
            self.fallback_poster.set_valign(Gtk.Align.CENTER)
            self.fallback_poster.set_size_request(184, 276)
            self.fallback_poster.set_margin_end(72)
            self.fallback_poster.set_margin_bottom(16)
            self.fallback_poster.add_css_class("poster-art")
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
            self._connect_click(self.open_button, lambda tile, _: on_open(tile.card))

        self.resume = Gtk.Button()
        self.action_content = Gtk.Image() if layout == "shelf" else Adw.ButtonContent()
        self.resume.set_child(self.action_content)
        self.resume.add_css_class("playback-action")

        def activate(tile, _button):
            if tile._open_episodes:
                on_open(tile.card)
            elif tile._on_continue and state_label(tile.card.get("next_action")) == "Caught up":
                tile._on_continue("choose", tile.card)
            else:
                on_resume(tile.card)

        self._connect_click(self.resume, activate)
        self.bar = Gtk.ProgressBar()
        self.bar.add_css_class("continue-progress")
        self.caption = _label("playback-caption", 2)
        self.timestamp = _label("continue-time") if featured else None
        self.queue_button = None
        self.title = _label("playback-title", 2)
        self.title.set_label(str(card["title"]))
        self.title.set_tooltip_text(str(card["title"]))

        # Reserve the button's actual size inside the text layout. The buttons
        # themselves are never nested and stay independent keyboard targets.
        self.art = Gtk.Overlay(child=self.open_button, vexpand=True)
        self.append(self.art)
        if layout in {"grid", "listing"} and card.get("series"):
            series = card["series"]
            footer = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=5,
                             margin_start=16, margin_end=16, margin_top=8, margin_bottom=12)
            self.series_label = Gtk.Label(label=series.caption, xalign=0, wrap=True)
            self.series_label.add_css_class("caption-heading")
            footer.append(self.series_label)
            self.series_bar = Gtk.ProgressBar(fraction=series.fraction, visible=bool(series.total))
            self.series_bar.update_property([Gtk.AccessibleProperty.LABEL], [series.caption])
            footer.append(self.series_bar)
            footer.add_css_class("series-progress")
            self.append(footer)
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
            self._build_feature(text, controls, on_open, on_toggle_watching, on_open_watching)
            text.append(space)
            self.shade.append(text)
            self.shade.set_valign(Gtk.Align.FILL)
            text.set_valign(Gtk.Align.END)
            anchor.set_halign(Gtk.Align.START)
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
        if on_continue and not featured:
            tools = Gtk.Box(spacing=8, valign=Gtk.Align.START, margin_top=10, margin_start=12, margin_end=10)
            self._status_badge = Gtk.Label(valign=Gtk.Align.CENTER)
            self._status_badge.add_css_class("continue-state")
            tools.append(self._status_badge)
            tools.append(Gtk.Box(hexpand=True))
            tools.append(self._build_menu(None, None))
            self.art.add_overlay(tools)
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
            path = Path(card["backdrop_path"])
            if featured and self.feature.local_frame:
                run_in_pool(lambda: local_backdrop(self.feature.local_frame, path),
                            lambda image: cache.load_async(str(image), ready), "Home backdrop")
            else:
                cache.load_async(str(path), ready)

    def _build_feature(self, text, controls, on_open, on_toggle, on_watching):
        self.feature = self.card.get("feature_info") or FeatureInfo()
        self._episode_key = None
        self._requested_seasons = set()
        self._names = {}
        self.connect("map", ContinueCard._load_extras)
        text.set_halign(Gtk.Align.START)
        eyebrow = Gtk.Box(spacing=9)
        eyebrow.add_css_class("feature-kicker")
        eyebrow.append(Gtk.Image(icon_name="document-open-recent-symbolic"))
        eyebrow.append(Gtk.Label(label="CONTINUE WATCHING"))
        text.append(eyebrow)

        # Keep the same title area as artwork arrives. The button's accessible
        # name and tooltip always contain the plain-text title.
        self.title.set_max_width_chars(25)
        self.heading = TitleHeading(self.title)
        self.heading.set_source(self.feature.tmdb if self.feature.tmdb_season == 1 else None)
        text.append(self.heading)
        facts = _label("feature-facts")
        facts.set_label(self.feature.facts)
        facts.set_visible(bool(self.feature.facts))
        text.append(facts)
        self.caption.set_max_width_chars(55)
        text.append(self.caption)
        synopsis = _label("feature-synopsis", 2)
        synopsis.set_max_width_chars(66)
        synopsis.set_label(self.feature.synopsis)
        synopsis.set_visible(bool(self.feature.synopsis))
        text.append(synopsis)
        self.bar.set_halign(Gtk.Align.START)
        self.bar.set_size_request(300, -1)
        self.bar.set_margin_top(8)
        text.append(self.bar)
        self.timestamp.set_margin_bottom(8)
        text.append(self.timestamp)

        if on_open:
            info = Gtk.Button(child=Adw.ButtonContent(label="More info", icon_name="dialog-information-symbolic"))
            info.add_css_class("feature-info")
            self._connect_click(info, lambda tile, _: on_open(tile.card))
            controls.append(info)
        if self._on_continue or on_toggle or on_watching:
            controls.append(self._build_menu(on_toggle, on_watching))

    def _build_menu(self, on_toggle, on_watching):
        actions = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        popover = Gtk.Popover(child=actions)
        menu = Gtk.MenuButton(icon_name="view-more-symbolic", popover=popover,
                              tooltip_text="More actions")
        menu.add_css_class("feature-menu" if self.layout == "feature" else "continue-menu")
        menu.update_property([Gtk.AccessibleProperty.LABEL], [f"More actions for {self.card['title']}"])
        self._menu_rows = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        actions.append(self._menu_rows)
        self._popover = popover
        if self._on_continue and (on_toggle or on_watching):
            actions.append(Gtk.Separator())
        if on_toggle:
            self.queue_button = self._menu_item(actions, "", lambda tile, button: on_toggle(tile.card, button))
            self.update_membership(self.card.get("watching", False))
        if on_watching:
            self._menu_item(actions, "Open Watching", lambda *_: on_watching())
        return menu

    def _menu_item(self, box, label, callback):
        button = Gtk.Button(label=label)
        button.add_css_class("flat")

        def activate(tile, source):
            tile._popover.popdown()
            callback(tile, source)

        self._connect_click(button, activate)
        box.append(button)
        return button

    def _update_menu(self, action):
        choices = continue_choices(action)
        if choices == self._menu_choices:
            return
        self._menu_choices = choices
        while child := self._menu_rows.get_first_child():
            self._menu_rows.remove(child)
        for command, label in choices:
            self._menu_item(self._menu_rows, label,
                            lambda tile, _, key=command: tile._on_continue(key, tile.card))

    def update_membership(self, saved):
        self.card["watching"] = saved
        if self.queue_button is not None:
            self.queue_button.set_label(ACTIONS["remove_from_watching" if saved else "add_to_watching"])

    def _load_extras(self, *_args):
        # A banner owns its own callbacks. Rotating cannot apply old artwork
        # to the new feature or make an offscreen shelf fetch a season.
        if not self.feature.tmdb or not self.get_mapped():
            return
        kind, tmdb_id = self.feature.tmdb
        if kind == "tv" and self._episode_key:
            season = self._episode_key[0]
            if season not in self._requested_seasons:
                self._requested_seasons.add(season)
                run_in_daemon_thread(
                    lambda: fetch_episode_titles(tmdb_id, {season}, self.feature.tmdb_season),
                    self._show_names, "Home episode titles")

    def _show_names(self, names):
        self._names.update(names)
        self._show_caption()

    def _show_caption(self):
        name = self._names.get(self._episode_key, "")
        if name and self._episode_key and name.casefold() == f"episode {self._episode_key[1]}":
            name = ""
        self.caption.set_label(" · ".join(filter(None, (self._item, name))))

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
        contextual = getattr(self, "_on_continue", None) is not None
        caught_up = contextual and state_label(action) == "Caught up"
        self._open_episodes = bool(self.layout in {"grid", "listing"} and card.get("series")
                                   and action and action.kind == "finished" and self._on_open)
        if self._open_episodes:
            label = "Episodes"
            if action.series_status:
                item = action.series_status
        if contextual:
            self._update_menu(action)
            if self._status_badge is not None:
                self._status_badge.set_label(state_label(action))
            if caught_up:
                item = "Caught up · " + _item_label(action, full=featured)
                label = "Choose episode"
            elif question := gap_question(action):
                item = question
        if featured:
            self._item = item
            key = episode_key(action)
            if key != self._episode_key:
                self._episode_key = key
                self._load_extras()
            self._show_caption()
            remaining = remaining_time(progress.get("position_ms"), progress.get("duration_ms")) if timestamp else ""
            self.timestamp.set_label("  ·  ".join(filter(None, (timestamp, remaining))))
            self.timestamp.set_visible(bool(timestamp))
        elif contextual:
            self.caption.set_label(continue_caption(action, progress, timestamp))
        else:
            self.caption.set_label(" · ".join(filter(None, (item, timestamp))))
        status = action.status if action else None
        self.open_button.set_tooltip_text("\n".join(filter(None, (str(card["title"]), status))))
        icon = {"Next": "media-skip-forward-symbolic", "Replay": "media-playlist-repeat-symbolic",
                "Choose episode": "view-list-symbolic", "Episodes": "view-list-symbolic"}
        icon_name = icon.get(label, "media-playback-start-symbolic")
        if self.layout == "shelf":
            self.action_content.set_from_icon_name(icon_name)
        else:
            self.action_content.set_icon_name(icon_name)
            self.action_content.set_label(label)
        action_label = label if caught_up or self._open_episodes else (primary.label if primary else None)
        self.resume.set_tooltip_text(action_label)
        self.resume.set_visible(primary is not None)
        self.resume.set_sensitive(primary is not None and primary.file is not None)
        self.resume.update_property([Gtk.AccessibleProperty.LABEL],
                                    [f"{action_label} {card['title']}" if primary else str(card['title'])])
        duration = (progress or {}).get("duration_ms")
        known = bool(timestamp and duration and int(duration) > 0)
        self.bar.set_visible(known)
        self.bar.set_fraction(min(1.0, max(0, int(progress["position_ms"])) / int(duration)) if known else 0)
        self.bar.update_property([Gtk.AccessibleProperty.LABEL], [progress_description(progress if timestamp else None)])

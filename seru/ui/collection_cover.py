"""Collection covers: a tilted collage of member posters with the collection's facts on top."""
from __future__ import annotations

from collections.abc import Mapping, Sequence

import gi
gi.require_version("Gsk", "4.0")
from gi.repository import Gsk  # noqa: E402

from ..presentation.cards import format_size
from .library_gi import Gdk, Graphene, Gtk, Pango
from .library_cards import poster_picture
from .library_images import posters
from .library_style import GRID_POSTER_H, GRID_POSTER_W

TILT_DEGREES = 30.0       # clockwise tilt of the whole poster grid
COLUMNS, ROWS = 5, 4      # enough tiles to cover the cover once the grid is rotated
TILE_WIDTH = 0.34         # one tile's width, as a fraction of the cover's width
TILE_GAP = 4.0
TILE_RADIUS = 5.0
MAX_POSTERS = 12
SCRIM_HEIGHT = 0.52       # the dark fade covers this share of the cover, whatever the title length
MIN_COLLAGE_POSTERS = 3   # fewer distinct posters than this read better as one big poster

_BACKDROP = Gdk.RGBA()
_BACKDROP.red, _BACKDROP.green, _BACKDROP.blue, _BACKDROP.alpha = 0.0, 0.0, 0.0, 1.0
_PLACEHOLDER = Gdk.RGBA()
_PLACEHOLDER.red, _PLACEHOLDER.green, _PLACEHOLDER.blue, _PLACEHOLDER.alpha = 0.14, 0.14, 0.17, 1.0

_CSS = b"""
.collection-cover-scrim {
    background-image: linear-gradient(to top,
        rgba(0, 0, 0, 0.95) 0%, rgba(0, 0, 0, 0.86) 35%,
        rgba(0, 0, 0, 0.55) 70%, rgba(0, 0, 0, 0) 100%);
}
.collection-cover-text { padding: 0 10px 10px 10px; }
.collection-cover-title { color: white; font-weight: 800; font-size: 1.15em; text-shadow: 0 1px 4px rgba(0, 0, 0, 0.9); }
.collection-cover-meta { color: rgba(255, 255, 255, 0.88); font-size: 0.8em; font-weight: 600; text-shadow: 0 1px 3px rgba(0, 0, 0, 0.9); }
"""
_css_installed = False


def _install_css() -> None:
    global _css_installed
    if _css_installed:
        return
    display = Gdk.Display.get_default()
    if display is None:
        return
    provider = Gtk.CssProvider()
    provider.load_from_data(_CSS)
    Gtk.StyleContext.add_provider_for_display(display, provider,
                                              Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
    _css_installed = True


class CollageCover(Gtk.Widget):
    """Member posters in a tilted grid, drawn with GSK so no image file is generated."""

    __gtype_name__ = "SeruCollageCover"

    def __init__(self, paths: Sequence[str], width: int = GRID_POSTER_W,
                 height: int = GRID_POSTER_H) -> None:
        super().__init__(overflow=Gtk.Overflow.HIDDEN)
        self._size = (width, height)
        self._paths = list(paths)
        self._textures: dict[str, Gdk.Texture] = {}
        for path in set(self._paths):
            posters.load_async(path, lambda texture, key=path: self._arrived(key, texture))

    def _arrived(self, path: str, texture: Gdk.Texture | None) -> None:
        if texture is not None:
            self._textures[path] = texture
            self.queue_draw()

    def do_measure(self, orientation: Gtk.Orientation, for_size: int) -> tuple[int, int, int, int]:
        size = self._size[0 if orientation == Gtk.Orientation.HORIZONTAL else 1]
        return size, size, -1, -1

    def do_snapshot(self, snapshot: Gtk.Snapshot) -> None:
        width, height = self.get_width(), self.get_height()
        if width <= 0 or height <= 0 or not self._paths:
            return
        tile_w = width * TILE_WIDTH
        tile_h = tile_w * 1.5
        grid_w = COLUMNS * tile_w + (COLUMNS - 1) * TILE_GAP
        grid_h = ROWS * tile_h + (ROWS - 1) * TILE_GAP
        snapshot.push_clip(Graphene.Rect().init(0, 0, width, height))
        snapshot.append_color(_BACKDROP, Graphene.Rect().init(0, 0, width, height))  # shows in the gaps
        snapshot.save()
        snapshot.translate(Graphene.Point().init(width / 2, height / 2))
        snapshot.rotate(TILT_DEGREES)
        for row in range(ROWS):
            for column in range(COLUMNS):
                # The row offset keeps neighbours different when there are few posters.
                path = self._paths[(row * COLUMNS + column + row) % len(self._paths)]
                x = -grid_w / 2 + column * (tile_w + TILE_GAP)
                y = -grid_h / 2 + row * (tile_h + TILE_GAP)
                self._draw_tile(snapshot, self._textures.get(path), x, y, tile_w, tile_h)
        snapshot.restore()
        snapshot.pop()

    @staticmethod
    def _draw_tile(snapshot: Gtk.Snapshot, texture: Gdk.Texture | None,
                   x: float, y: float, width: float, height: float) -> None:
        rect = Graphene.Rect().init(x, y, width, height)
        # RoundedRect.init_from_rect yields a clip that hides everything through PyGObject,
        # so the corners are given explicitly.
        corner = Graphene.Size().init(TILE_RADIUS, TILE_RADIUS)
        rounded = Gsk.RoundedRect()
        rounded.init(rect, corner, corner, corner, corner)
        snapshot.push_rounded_clip(rounded)
        if texture is None:
            snapshot.append_color(_PLACEHOLDER, rect)
        else:
            scale = max(width / texture.get_width(), height / texture.get_height())
            draw_w, draw_h = texture.get_width() * scale, texture.get_height() * scale
            snapshot.append_texture(texture, Graphene.Rect().init(
                x + (width - draw_w) / 2, y + (height - draw_h) / 2, draw_w, draw_h))
        snapshot.pop()


def collection_facts(collection: Mapping[str, object]) -> tuple[str, str]:
    """The two caption lines drawn on a cover, e.g. ('10 Movies | 23.6 GiB', '9/10 watched')."""
    films = list(collection.get("films", []))
    count = int(collection.get("count", len(films)))
    watched = int(collection.get("watched_count", 0))
    total = sum(int(film.get("total_size") or 0) for film in films)
    first = f"{count} {'Movie' if count == 1 else 'Movies'}"
    if total:
        first += f" | {format_size(total)}"
    return first, f"{watched}/{count} watched"


def collection_cover(collection: Mapping[str, object], width: int = GRID_POSTER_W,
                     height: int = GRID_POSTER_H) -> Gtk.Widget:
    """A fixed-size 2:3 cover: collage (or the single poster) under a title and facts overlay."""
    _install_css()
    paths = [str(film["artwork_path"]) for film in collection.get("films", [])
             if film.get("artwork_path")][:MAX_POSTERS]
    if len(set(paths)) >= MIN_COLLAGE_POSTERS:
        art: Gtk.Widget = CollageCover(paths, width, height)
    else:
        art = poster_picture(collection.get("poster_path"))

    title = Gtk.Label(label=str(collection["name"]), xalign=0, wrap=True, hexpand=True)
    title.set_wrap_mode(Pango.WrapMode.WORD_CHAR)
    title.set_lines(2)
    title.set_ellipsize(Pango.EllipsizeMode.END)
    title.add_css_class("collection-cover-title")
    text = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2,
                   halign=Gtk.Align.FILL, valign=Gtk.Align.END)
    text.add_css_class("collection-cover-text")
    text.append(title)
    for line in collection_facts(collection):
        label = Gtk.Label(label=line, xalign=0)
        label.set_ellipsize(Pango.EllipsizeMode.END)
        label.add_css_class("collection-cover-meta")
        text.append(label)

    scrim = Gtk.Box(halign=Gtk.Align.FILL, valign=Gtk.Align.END, can_target=False)
    scrim.set_size_request(-1, round(height * SCRIM_HEIGHT))
    scrim.add_css_class("collection-cover-scrim")
    overlay = Gtk.Overlay(child=art)
    overlay.add_overlay(scrim)
    overlay.add_overlay(text)
    frame = Gtk.AspectFrame(ratio=width / height, obey_child=False, xalign=0.5, yalign=0.5,
                            hexpand=True, overflow=Gtk.Overflow.HIDDEN)
    frame.set_size_request(width, height)
    frame.add_css_class("poster-art")
    frame.set_child(overlay)
    # An Overlay measures only its main child, so a spacer pins the slot to exactly the cover size.
    spacer = Gtk.Box()
    spacer.set_size_request(width, height)
    slot = Gtk.Overlay(hexpand=True)
    slot.set_child(spacer)
    slot.add_overlay(frame)
    return slot

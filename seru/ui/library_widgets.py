"""Custom widgets used by the library and detail views."""
from __future__ import annotations

import math

from .library_gi import Adw, Gdk, Graphene, Gtk


class _FixedWidthLayout(Gtk.LayoutManager):
    """Asks for a fixed width; the height follows the child wrapped at that width."""
    __gtype_name__ = "SeruFixedWidthLayout"

    def __init__(self, width: int) -> None:
        super().__init__()
        self._width = width

    def do_get_request_mode(self, widget: Gtk.Widget) -> Gtk.SizeRequestMode:
        return Gtk.SizeRequestMode.HEIGHT_FOR_WIDTH

    def do_measure(self, widget: Gtk.Widget, orientation: Gtk.Orientation,
                   for_size: int) -> tuple[int, int, int, int]:
        child = widget.get_first_child()
        if child is None:
            return 0, 0, -1, -1
        if orientation == Gtk.Orientation.HORIZONTAL:
            return self._width, self._width, -1, -1
        minimum, natural, _min_baseline, _nat_baseline = child.measure(
            Gtk.Orientation.VERTICAL, self._width)
        return minimum, natural, -1, -1

    def do_allocate(self, widget: Gtk.Widget, width: int, height: int, baseline: int) -> None:
        child = widget.get_first_child()
        if child is not None:
            child.allocate(width, height, baseline, None)


class FixedWidthBin(Adw.Bin):
    """Holds one child but always asks for a fixed width, whatever the child's own text needs.

    GTK sizes wrapped labels by how wide their text wants to be, so titles of different
    lengths were making library cards different widths. Adw.Bin releases its child when
    the card is removed; a custom widget cannot rely on Python's do_dispose for that,
    which left every removed card's text behind in memory.
    """
    __gtype_name__ = "SeruFixedWidthBin"

    def __init__(self, width: int) -> None:
        super().__init__()
        self.set_layout_manager(_FixedWidthLayout(width))


class _AspectLayout(Gtk.LayoutManager):
    """Takes the width it is given and asks for the height that keeps its shape."""
    __gtype_name__ = "SeruAspectLayout"

    def __init__(self, width: int, height: int) -> None:
        super().__init__()
        self._width = width
        # The shape in its smallest whole units (160x240 is 2x3). Height moves in whole units,
        # so at full HD, grid columns that differ by one pixel get the same poster height.
        step = math.gcd(width, height)
        self._unit_w, self._unit_h = width // step, height // step

    def do_get_request_mode(self, widget: Gtk.Widget) -> Gtk.SizeRequestMode:
        return Gtk.SizeRequestMode.HEIGHT_FOR_WIDTH

    def do_measure(self, widget: Gtk.Widget, orientation: Gtk.Orientation,
                   for_size: int) -> tuple[int, int, int, int]:
        child = widget.get_first_child()
        if child is not None:
            child.measure(orientation, -1)  # GTK expects this before the child is allocated
        if orientation == Gtk.Orientation.HORIZONTAL:
            return self._width, self._width, -1, -1
        height = max(for_size, self._width) // self._unit_w * self._unit_h
        return height, height, -1, -1

    def do_allocate(self, widget: Gtk.Widget, width: int, height: int, baseline: int) -> None:
        child = widget.get_first_child()
        if child is not None:
            child.allocate(width, height, baseline, None)


class AspectBin(Adw.Bin):
    """Fills its width at a fixed shape, and never stretches into spare height.

    `width` and `height` give the shape; `width` is also the narrowest it will be.
    """
    __gtype_name__ = "SeruAspectBin"

    def __init__(self, width: int, height: int) -> None:
        super().__init__()
        self.set_layout_manager(_AspectLayout(width, height))
        # A poster picture asks to expand, which would let a card hand it any spare height.
        self.set_vexpand(False)
        self.set_valign(Gtk.Align.START)


class HeroBackdrop(Gtk.Widget):
    """Responsive cover image with a configurable focal point."""
    __gtype_name__ = "SeruHeroBackdrop"

    def __init__(self, focal_x: float = 0.5, focal_y: float = 0.3) -> None:
        super().__init__(hexpand=True, overflow=Gtk.Overflow.HIDDEN)
        self._texture: Gdk.Texture | None = None
        self._reserved = False
        self._fx = min(1.0, max(0.0, focal_x))
        self._fy = min(1.0, max(0.0, focal_y))

    def set_texture(self, texture: Gdk.Texture | None) -> None:
        self._texture = texture
        self._reserved = False
        self.queue_resize()
        self.queue_draw()

    def reserve(self) -> None:
        """Hold the art's height while it loads, so the page does not jump when it arrives."""
        self._reserved = True
        self.queue_resize()

    def do_get_request_mode(self) -> Gtk.SizeRequestMode:
        return Gtk.SizeRequestMode.HEIGHT_FOR_WIDTH

    def do_measure(self, orientation: Gtk.Orientation, for_size: int) -> tuple[int, int, int, int]:
        has_height = self._texture is not None or self._reserved
        if orientation == Gtk.Orientation.VERTICAL and has_height:
            height = 280 if for_size < 0 else max(280, min(300, int(for_size / 5)))
            return height, height, -1, -1
        return 0, 0, -1, -1

    def do_snapshot(self, snapshot: Gtk.Snapshot) -> None:
        texture = self._texture
        width, height = self.get_width(), self.get_height()
        if texture is None or width <= 0 or height <= 0:
            return
        source_width, source_height = texture.get_width(), texture.get_height()
        scale = max(width / source_width, height / source_height)
        draw_width, draw_height = source_width * scale, source_height * scale
        x = min(0, max(width - draw_width, width / 2 - draw_width * self._fx))
        y = min(0, max(height - draw_height, height / 2 - draw_height * self._fy))
        clip = Graphene.Rect().init(0, 0, width, height)
        bounds = Graphene.Rect().init(x, y, draw_width, draw_height)
        snapshot.push_clip(clip)
        snapshot.append_texture(texture, bounds)
        snapshot.pop()

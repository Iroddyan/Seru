"""Shared Statistics surfaces and native, keyboard-accessible charts."""
from __future__ import annotations

import calendar
import math

import cairo
import gi

gi.require_version("PangoCairo", "1.0")
from gi.repository import PangoCairo

from .library_gi import Adw, Gdk, Gtk, Pango
from .card_grid import align_card_grid
from .theme import STATS_DARK, STATS_LIGHT

_CSS = """
.stats-panel, .stats-strip {
  background: @seru_stats_surface;
  border: 1px solid alpha(@window_fg_color, 0.08);
  border-radius: 17px;
}
.stats-panel { padding: 18px 20px; }
.stats-strip { padding: 9px; background-image: linear-gradient(to right,alpha(@seru_media_link,.09),transparent); }
.stats-metric { padding: 12px 15px; }
.stats-value { font-size: 2.15em; font-weight: 800; font-feature-settings: "tnum"; }
.stats-heading { font-size: 1.24em; font-weight: 750; }
.stats-note { color: alpha(@window_fg_color, .74); font-size: .94em; }
.stats-switch { background: alpha(@window_fg_color,.07); padding: 4px; border-radius: 12px; }
.stats-switch button { background: none; padding: 5px 12px; border-radius: 9px; min-height: 20px; }
.stats-switch button:hover { background: alpha(@window_fg_color,.07); }
.stats-switch button:checked { background: alpha(@seru_media_link,.23); }
.stats-link { color: @seru_media_link; }
.stats-plot { font-size: .86em; }
.stats-plot:focus-visible { outline: 2px solid @seru_media_link; border-radius: 8px; }
.stats-legend { padding: 6px 8px; border-radius: 8px; }
.stats-legend:checked { background: alpha(@seru_media_link,.12); }
.stats-dot { min-width: 11px; min-height: 11px; border-radius: 3px; }
.stats-panel progressbar trough { min-height: 8px; background: alpha(@window_fg_color,.09); }
.stats-panel progressbar progress { min-height: 8px; }
.stats-rank { background: alpha(black,.72); color: white; border-radius: 8px;
              margin: 12px; padding: 4px 9px; font-weight: 700; }
.stats-folder { padding: 8px; }
.stats-panel listview { background: transparent; }
.stats-panel listview row { border-bottom: 1px solid alpha(@window_fg_color,.08); }
"""
_provider = None


def install_statistics_css():
    global _provider
    if _provider:
        return
    manager = Adw.StyleManager.get_default()
    _provider = Gtk.CssProvider()

    def update(*_):
        dark = manager.get_dark()
        css = _CSS
        for i, color in enumerate(STATS_DARK if dark else STATS_LIGHT):
            css += f""".stats-color-{i} {{ color: {color}; }}
                .stats-dot.stats-color-{i}, progressbar.stats-color-{i} progress {{
                    background: {color};
                }}"""
        _provider.load_from_data(css.encode())

    update()
    manager.connect("notify::dark", update)
    Gtk.StyleContext.add_provider_for_display(Gdk.Display.get_default(), _provider,
                                               Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)


def label(text, style=None, *, expand=False, wrap=True):
    item = Gtk.Label(label=text, xalign=0, hexpand=expand, wrap=wrap,
                     wrap_mode=Pango.WrapMode.WORD_CHAR)
    if style:
        item.add_css_class(style)
    return item


def column(spacing=12, style=None):
    box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=spacing, hexpand=True)
    if style:
        box.add_css_class(style)
    return box


def section(title, action=None):
    box = Gtk.Box(spacing=8)
    box.append(label(title, "stats-heading", expand=True))
    if action:
        box.append(action)
    return box


def grid(columns=2, gap=18):
    flow = Gtk.FlowBox(selection_mode=Gtk.SelectionMode.NONE, homogeneous=True,
                       min_children_per_line=1, max_children_per_line=columns,
                       column_spacing=gap, row_spacing=gap, hexpand=True, valign=Gtk.Align.START)
    align_card_grid(flow)
    return flow


def switch(options, current, changed):
    group = Gtk.Box(valign=Gtk.Align.CENTER)
    group.add_css_class("stats-switch")
    first = None
    for option in options:
        button = Gtk.ToggleButton(label=option)
        if first is None:
            first = button
        else:
            button.set_group(first)
        button.set_active(option == current)
        button.connect("toggled", lambda b, value=option: changed(value) if b.get_active() else None)
        group.append(button)
    return group


def meter(fraction, tone, description):
    bar = Gtk.ProgressBar(fraction=min(1, max(0, fraction)), hexpand=True, valign=Gtk.Align.CENTER)
    bar.add_css_class(f"stats-color-{tone}")
    bar.update_property([Gtk.AccessibleProperty.LABEL], [description])
    return bar


def month_window(months, limit, today):
    """Trim empty edges, keeping quiet months between additions."""
    totals = dict(months)
    end = today.year * 12 + today.month - 1
    result = []
    for i in range(end - limit + 1, end + 1):
        year, month = divmod(i, 12)
        key = f"{year:04d}-{month + 1:02d}"
        result.append((f"{calendar.month_abbr[month + 1]} {year}", totals.get(key, 0)))
    while result and not result[0][1]:
        result.pop(0)
    while result and not result[-1][1]:
        result.pop()
    return result


def month_ranges(months, today):
    """Offer only windows whose trimmed bars differ, keeping the longest equivalent one."""
    choices = {}
    for limit in (12, 6, 3):
        points = month_window(months, limit, today)
        if points and points not in choices.values():
            choices[f"{limit} mo"] = points
    return dict(reversed(choices.items()))


def storage_scale(values):
    """Leave space above and below, with a minimum span of about 1% of the total."""
    low, high = min(values), max(values)
    padding = max(2, (high - low + 1) // 2, high // 200)
    return max(0, low - padding), high + padding


def storage_formatter(low, high):
    """Use one binary unit and enough decimals to distinguish adjacent gridlines."""
    units = ("B", "KiB", "MiB", "GiB", "TiB")
    index = next((i for i in range(4) if high < 1024 ** (i + 1)), 4)
    unit = 1024 ** index
    step = (high - low) / 4
    digits = 0 if index == 0 else 1
    while step and step * 10 ** digits < unit and digits < 4:
        digits += 1
    if step and step * 10 ** digits < unit:
        # Tiny changes on a large drive: label offsets from an exact baseline.
        return lambda value: f"+{value - low:,} B"
    return lambda value: f"{value / unit:,.{digits}f} {units[index]}"


def percent(value, total):
    if not total:
        return "—"
    if value < total and value / total >= .9995:
        return ">99.9%"
    if 0 < value / total < .001:
        return "<0.1%"
    return f"{value / total:.1%}"


def _color(context, index, alpha=1):
    color = Gdk.RGBA()
    color.parse((STATS_DARK if Adw.StyleManager.get_default().get_dark() else STATS_LIGHT)[index])
    context.set_source_rgba(color.red, color.green, color.blue, alpha)
    return color


def draw_ring(area, cr, width, height, values, selected):
    total = sum(values)
    radius = min(width, height) * .41
    if not total or radius < 1:
        return
    start = -math.pi / 2
    for i, value in enumerate(values):
        if not value:
            continue
        angle = math.tau * value / total
        gap = min(.027, angle * .1) if value != total else 0
        _color(cr, i, 1 if selected in (None, i) else .53)
        cr.set_line_width(radius * (.33 if i == selected else .26))
        cr.arc(width / 2, height / 2, radius, start + gap, start + angle - gap)
        cr.stroke()
        start += angle


class Trend(Gtk.DrawingArea):
    """Read individual samples with the pointer or arrow keys, with text equivalents."""

    def __init__(self, readout):
        super().__init__(content_width=260, content_height=170, hexpand=True, vexpand=True,
                         focusable=True)
        self.add_css_class("stats-plot")
        self.readout = readout
        self.points = []
        self.positions = []
        self.index = 0
        self.set_draw_func(self._draw)
        self.set_tooltip_text("Select a point or use the left and right arrow keys")
        click = Gtk.GestureClick()
        click.connect("pressed", self._pick)
        self.add_controller(click)
        keys = Gtk.EventControllerKey()
        keys.connect("key-pressed", self._key)
        self.add_controller(keys)

    def set_data(self, points, formatter=str, *, times=None, scan_times=None):
        self.scan_times = scan_times
        self.points = points
        self.formatter = formatter
        self.positions = []
        self.bars = times is None
        visible = bool(points) if self.bars else len(points) > 1
        self.set_visible(visible)
        if not visible:
            self.readout.set_label("No titles added in this period." if self.bars else "Not enough history yet")
            return
        values = [count for _, count in points]
        if times is None:
            self.scale = (0, max(4, math.ceil(max(values) / 4) * 4))
            self.offsets = [(i + .5) / len(values) for i in range(len(values))]
        else:
            self.scale = storage_scale(values)
            self.axis_formatter = storage_formatter(*self.scale)
            self.offsets = [(t - times[0]) / (times[-1] - times[0] or 1) for t in times]
        self.update_property([Gtk.AccessibleProperty.DESCRIPTION],
                             ["Use the left and right arrow keys to explore the chart."])
        self.select(len(points) - 1)

    def select(self, index):
        self.index = max(0, min(len(self.points) - 1, index))
        name, value = self.points[self.index]
        if self.scan_times:
            name += f" · {self.scan_times[self.index]}"
        self.readout.set_label(f"{name}  ·  {self.formatter(value)}")
        self.update_property([Gtk.AccessibleProperty.LABEL], [self.readout.get_text()])
        self.queue_draw()

    def _pick(self, gesture, count, x, y):
        if self.positions:
            self.grab_focus()
            self.select(min(range(len(self.positions)), key=lambda i: abs(self.positions[i] - x)))

    def _key(self, controller, key, code, state):
        if key not in (Gdk.KEY_Left, Gdk.KEY_Right) or not self.points:
            return False
        self.select(self.index + (1 if key == Gdk.KEY_Right else -1))
        return True

    def _draw(self, area, cr, width, height):
        if not self.points or (not self.bars and len(self.points) < 2):
            return
        fg = self.get_style_context().get_color()
        layout = self.create_pango_layout("")
        def caption(text, x, y, align=.5):
            layout.set_text(text, -1)
            w, h = layout.get_pixel_size()
            cr.set_source_rgba(fg.red, fg.green, fg.blue, .78)
            cr.move_to(round(x - w * align), round(y - h / 2))
            PangoCairo.show_layout(cr, layout)

        lo, hi = self.scale
        steps = min(4, hi - lo)
        ticks = [lo] if not steps else [round(lo + (hi - lo) * i / steps) for i in range(steps + 1)]
        tick_format = self.formatter if self.bars else self.axis_formatter
        tick_labels = [tick_format(v).split(" title")[0] for v in ticks]
        longest = 0
        for text in tick_labels:
            layout.set_text(text, -1)
            w, line = layout.get_pixel_size()
            longest = max(longest, w)
        layout.set_text(self.points[-1][0].rsplit(" ", 1)[0], -1)
        right_pad = max(24, layout.get_pixel_size()[0] / 2 + 2)
        left, right, base = longest + 14, width - right_pad, height - line * 2
        if right <= left or base <= line:
            return
        def y(v):
            return line + (base - line) * ((hi - v) / (hi - lo) if hi != lo else .5)

        cr.set_line_width(1)
        previous = None
        for value, text in zip(ticks, tick_labels):
            cy = y(value)
            if text != previous:
                caption(text, left - 12, cy, 1)
            previous = text
            cr.set_source_rgba(fg.red, fg.green, fg.blue, .14)
            cr.set_dash([4, 5])
            cr.move_to(left, cy)
            cr.line_to(right, cy)
            cr.stroke()
        cr.set_dash([])
        inset = 0 if self.bars else min(16, (right - left) / 8)
        self.positions = [left + inset + t * (right - left - 2 * inset) for t in self.offsets]
        coords = [(x, y(v)) for x, (_, v) in zip(self.positions, self.points)]
        if self.bars:
            bar = min(68, (right - left) / len(coords) * .68)
            for i, (x, cy) in enumerate(coords):
                _color(cr, 0, 1 if i == self.index else .65)
                cr.rectangle(x - bar / 2, cy, bar, base - cy)
                cr.fill()
        else:
            # A snapshot records the new value at its timestamp. Never interpolate.
            cr.move_to(*coords[0])
            for (_, previous_y), (x, cy) in zip(coords, coords[1:]):
                cr.line_to(x, previous_y)
                cr.line_to(x, cy)
            color = _color(cr, 0)
            cr.set_line_width(2.5)
            cr.stroke_preserve()
            cr.line_to(coords[-1][0], base)
            cr.line_to(coords[0][0], base)
            cr.close_path()
            gradient = cairo.LinearGradient(0, line, 0, base)
            for offset, alpha in ((0, .32), (1, .02)):
                gradient.add_color_stop_rgba(offset, color.red, color.green, color.blue, alpha)
            cr.set_source(gradient)
            cr.fill()
        last = -math.inf
        for i, (x, cy) in enumerate(coords):
            if not self.bars and i == self.index:
                _color(cr, 0, .24)
                cr.arc(x, cy, 10, 0, math.tau)
                cr.fill()
                cr.set_dash([4, 4])
                cr.move_to(x, cy)
                cr.line_to(x, base)
                cr.stroke()
                cr.set_dash([])
            if not self.bars and (i == self.index or len(coords) <= 14):
                _color(cr, 0)
                cr.arc(x, cy, 5 if i == self.index else 3, 0, math.tau)
                cr.fill()
            short = self.points[i][0].rsplit(" ", 1)[0]
            layout.set_text(short, -1)
            w, _ = layout.get_pixel_size()
            if x - w / 2 > last + 6 and (i == len(coords)-1 or coords[-1][0] - x > w + 6):
                caption(short, min(x, width - w/2), height - line)
                last = x + w / 2

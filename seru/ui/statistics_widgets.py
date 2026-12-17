"""Native chart widgets with text equivalents for Statistics."""
import calendar
from .library_gi import Gdk, Gtk, Pango

MONTH_LIMIT = 12
MIN_MONTHS = 6
CHART_HEIGHT = 132


def _share_label(share: float) -> str:
    """'37%', or '<1%' for a share that exists but would round down to nothing."""
    return "<1%" if 0 < share < 0.005 else f"{share:.0%}"


def _duration_label(seconds: int) -> str:
    """'56d 16h' for long spans, '5h 12m' for short ones."""
    days, hours = divmod(seconds // 3600, 24)
    if days:
        return f"{days}d {hours}h"
    return f"{hours}h {(seconds % 3600) // 60}m"


def _month_name(key: str, with_year: bool = False) -> str:
    year, month = key.split("-")
    name = calendar.month_abbr[int(month)]
    return f"{name} {year}" if with_year else name


def _fill_months(months: list[tuple[str, int]], limit: int = MONTH_LIMIT,
                 minimum: int = MIN_MONTHS) -> list[tuple[str, int]]:
    """Months as one unbroken run ending at the latest one, with 0 for quiet months.

    The run covers the data but is padded back to `minimum` months, so a young library
    still gets a readable chart, and capped at the most recent `limit`.
    """
    if not months:
        return []
    counts = dict(months)
    year, month = (int(part) for part in months[0][0].split("-"))
    last = tuple(int(part) for part in months[-1][0].split("-"))
    run: list[tuple[str, int]] = []
    while (year, month) <= last:
        key = f"{year:04d}-{month:02d}"
        run.append((key, counts.get(key, 0)))
        year, month = (year + 1, 1) if month == 12 else (year, month + 1)
    run = run[-limit:]
    year, month = (int(part) for part in run[0][0].split("-"))
    while len(run) < minimum:
        year, month = (year - 1, 12) if month == 1 else (year, month - 1)
        run.insert(0, (f"{year:04d}-{month:02d}", 0))
    return run


class _SegmentBar(Gtk.Widget):
    """A one-line stacked bar; segments share the width in proportion to their weights."""

    __gtype_name__ = "SeruHomeSegmentBar"
    _GAP = 2
    _HEIGHT = 10

    def __init__(self, parts: list[tuple[float, str]]) -> None:
        super().__init__(hexpand=True, overflow=Gtk.Overflow.HIDDEN)
        self.add_css_class("home-segment-bar")
        self._segments: list[tuple[float, Gtk.Widget]] = []
        for weight, css_class in parts:
            if weight <= 0:
                continue
            segment = Gtk.Box()
            segment.add_css_class(css_class)
            segment.set_parent(self)
            self._segments.append((weight, segment))

    def do_measure(self, orientation: Gtk.Orientation, _for_size: int) -> tuple[int, int, int, int]:
        if orientation == Gtk.Orientation.VERTICAL:
            return self._HEIGHT, self._HEIGHT, -1, -1
        return 0, 0, -1, -1

    def do_size_allocate(self, width: int, height: int, _baseline: int) -> None:
        total = sum(weight for weight, _segment in self._segments)
        if total <= 0:
            return
        usable = max(0, width - self._GAP * (len(self._segments) - 1))
        x = 0.0
        for weight, segment in self._segments:
            share = usable * weight / total
            rect = Gdk.Rectangle()
            rect.x, rect.y, rect.width, rect.height = round(x), 0, max(2, round(share)), height
            segment.size_allocate(rect, -1)
            x += share + self._GAP

    def do_dispose(self) -> None:
        while child := self.get_first_child():
            child.unparent()
        Gtk.Widget.do_dispose(self)


def _flow(min_per_line: int, max_per_line: int) -> Gtk.FlowBox:
    """An even grid with exactly 12px gaps (the home-flow CSS removes GTK's child padding)."""
    flow = Gtk.FlowBox(selection_mode=Gtk.SelectionMode.NONE, homogeneous=True,
                       min_children_per_line=min_per_line, max_children_per_line=max_per_line,
                       column_spacing=12, row_spacing=12, hexpand=True, valign=Gtk.Align.START)
    flow.add_css_class("home-flow")
    return flow


def _stat_tile(label: str, value: str, sub: str = "") -> Gtk.Widget:
    tile = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2, hexpand=True)
    tile.add_css_class("card")
    tile.add_css_class("home-tile")
    caption = Gtk.Label(label=label, xalign=0)
    caption.add_css_class("dim-label")
    caption.add_css_class("home-tile-label")
    number = Gtk.Label(label=value, xalign=0, ellipsize=Pango.EllipsizeMode.END)
    number.add_css_class("home-tile-value")
    tile.append(caption)
    tile.append(number)
    if sub:
        detail = Gtk.Label(label=sub, xalign=0, ellipsize=Pango.EllipsizeMode.END)
        detail.add_css_class("dim-label")
        detail.add_css_class("home-tile-sub")
        tile.append(detail)
        tile.set_tooltip_text(f"{label}: {value}\n{sub}")
    return tile


def _panel(title: str, subtitle: str, *children: Gtk.Widget) -> Gtk.Widget:
    panel = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10, hexpand=True)
    panel.add_css_class("card")
    panel.add_css_class("home-panel")
    heading = Gtk.Label(label=title, xalign=0)
    heading.add_css_class("home-panel-title")
    panel.append(heading)
    if subtitle:
        note = Gtk.Label(label=subtitle, xalign=0, ellipsize=Pango.EllipsizeMode.END)
        note.add_css_class("dim-label")
        note.add_css_class("caption")
        panel.append(note)
    for child in children:
        panel.append(child)
    return panel


def _distribution(parts: list[tuple[str, float, str, str | None]]) -> Gtk.Widget:
    """A stacked bar plus a legend.

    Parts are (label, weight, shown value, tone). A tone of None takes the next palette
    colour; "muted" and "free" are the two greys for leftovers (other files / empty space).
    """
    parts = [part for part in parts if part[1] > 0]
    box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
    colours: list[str] = []
    coloured = 0
    for _label, _weight, _shown, tone in parts:
        if tone:
            colours.append(f"home-seg-{tone}")
        else:
            colours.append(f"home-seg-{coloured % 6}")
            coloured += 1
    box.append(_SegmentBar([(weight, css) for (_l, weight, _s, _t), css in zip(parts, colours)]))
    # START-aligned so the items sit together instead of sharing the leftover width, and at
    # most two per line so a panel's natural width stays small enough for three per row.
    legend = Gtk.FlowBox(selection_mode=Gtk.SelectionMode.NONE, homogeneous=False,
                         min_children_per_line=1, max_children_per_line=2,
                         column_spacing=18, row_spacing=4, halign=Gtk.Align.START)
    legend.add_css_class("home-flow")
    for (label, _weight, shown, _tone), css in zip(parts, colours):
        item = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        dot = Gtk.Box(valign=Gtk.Align.CENTER)
        dot.add_css_class("home-legend-dot")
        dot.add_css_class(css)
        item.append(dot)
        item.append(Gtk.Label(label=label))
        value = Gtk.Label(label=shown)
        value.add_css_class("dim-label")
        value.add_css_class("caption")
        item.append(value)
        legend.append(item)
    box.append(legend)
    return box


def _month_chart(months: list[tuple[str, int]]) -> Gtk.Widget:
    """Titles added per month as vertical bars; the busiest month is drawn stronger."""
    peak = max((count for _key, count in months), default=0)
    # vexpand lets the chart take whatever height the panel has beyond its minimum; each
    # column is bottom-aligned, so the month labels always sit on the panel's lower edge.
    columns = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6, homogeneous=True,
                      hexpand=True, vexpand=True, valign=Gtk.Align.FILL)
    columns.set_size_request(-1, CHART_HEIGHT + 44)
    for key, count in months:
        column = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4, valign=Gtk.Align.END)
        value = Gtk.Label(label=str(count))
        value.add_css_class("dim-label")
        value.add_css_class("caption")
        bar = Gtk.Box(halign=Gtk.Align.CENTER)
        bar.add_css_class("home-chart-bar")
        if count and count == peak:
            bar.add_css_class("peak")
        bar.set_size_request(22, max(3, round(CHART_HEIGHT * count / peak)) if peak and count else 3)
        name = Gtk.Label(label=_month_name(key))
        name.add_css_class("dim-label")
        name.add_css_class("caption")
        column.set_tooltip_text(f"{_month_name(key, True)}: {count} titles")
        column.update_property([Gtk.AccessibleProperty.LABEL], [f"{_month_name(key, True)}: {count} titles"])
        column.append(value)
        column.append(bar)
        column.append(name)
        columns.append(column)
    return columns

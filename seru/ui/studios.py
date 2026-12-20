"""Searchable production studio directory with cached TMDB logos."""
from __future__ import annotations

import hashlib
import os
from pathlib import Path
import tempfile
from concurrent.futures import ThreadPoolExecutor
from urllib.request import Request, urlopen

import gi
gi.require_version("Adw", "1")
from gi.repository import Adw, GdkPixbuf, GLib, Gtk, Pango

from ..database.repository import LibraryRepository
from ..metadata.sync import default_artwork_dir
from .card_grid import align_card_grid
from .page_header import PageHeader


_LOGO_WORKERS = ThreadPoolExecutor(max_workers=4, thread_name_prefix="SeruStudioLogo")
_LOGO_DIRECTORY = default_artwork_dir() / "studio-logos"


def _mean_luminance(path: Path) -> float | None:
    """Return linear luminance weighted by alpha, or None for an unusable image."""
    try:
        image = GdkPixbuf.Pixbuf.new_from_file_at_scale(str(path), 128, 128, True)
        pixels = image.get_pixels()
        channels, stride = image.get_n_channels(), image.get_rowstride()
        weighted = weight = 0.0
        for y in range(image.get_height()):
            for x in range(image.get_width()):
                offset = y * stride + x * channels
                alpha = pixels[offset + 3] / 255 if image.get_has_alpha() else 1.0
                if not alpha:
                    continue
                def linear(value: int) -> float:
                    v = value / 255
                    return v / 12.92 if v <= 0.04045 else ((v + 0.055) / 1.055) ** 2.4
                luminance = sum(coefficient * linear(pixels[offset + index])
                                for index, coefficient in enumerate((0.2126, 0.7152, 0.0722)))
                weighted += alpha * luminance
                weight += alpha
        return weighted / weight if weight else None
    except (GLib.Error, OSError, ValueError):
        return None


def _cached_luminance(path: Path) -> float | None:
    """Cache the computed value next to the artwork; malformed caches are regenerated."""
    sidecar = path.with_name(path.name + ".luminance")
    try:
        contents = sidecar.read_text(encoding="ascii").strip()
        if contents == "unknown":
            return None
        value = float(contents)
        if 0 <= value <= 1:
            return value
    except (OSError, UnicodeError, ValueError):
        pass
    value = _mean_luminance(path)
    temporary_name = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", encoding="ascii", dir=path.parent,
                                         prefix=".seru-logo-", delete=False) as temporary:
            temporary_name = temporary.name
            temporary.write(f"{value:.8f}\n" if value is not None else "unknown\n")
        os.replace(temporary_name, sidecar)
    except OSError:
        if temporary_name:
            try:
                os.unlink(temporary_name)
            except OSError:
                pass
    return value


def _logo_plate(path: Path) -> str:
    luminance = _cached_luminance(path)
    return "dark" if luminance is not None and luminance > 0.4 else "light"


def _cached_logo(company_id: int | None, logo_path: str) -> Path | None:
    """Download a small TMDB company logo once and keep it with Seru artwork."""
    if not logo_path:
        return None
    suffix = Path(logo_path).suffix or ".png"
    # TMDB paths begin with '/'. They must never become absolute local paths
    # when a metadata provider does not supply a company id.
    identity = str(company_id) if company_id is not None else "logo"
    filename = f"{identity}-{hashlib.sha256(logo_path.encode()).hexdigest()[:10]}{suffix}"
    destination = _LOGO_DIRECTORY / filename
    try:
        if destination.is_file() and destination.stat().st_size:
            _cached_luminance(destination)
            return destination
        _LOGO_DIRECTORY.mkdir(parents=True, exist_ok=True)
        url = f"https://image.tmdb.org/t/p/w300/{logo_path.lstrip('/')}"
        request = Request(url, headers={"User-Agent": "Seru/1.0"})
        with urlopen(request, timeout=15) as response:
            data = response.read(2_000_000)
        if not data.startswith((b"\x89PNG\r\n\x1a\n", b"\xff\xd8", b"<svg")):
            return None
        with tempfile.NamedTemporaryFile(dir=destination.parent, prefix=".seru-logo-",
                                         delete=False) as temporary:
            temporary_name = temporary.name
            try:
                temporary.write(data)
            except BaseException:
                os.unlink(temporary_name)
                raise
        try:
            os.replace(temporary_name, destination)
        finally:
            if os.path.exists(temporary_name):
                os.unlink(temporary_name)
        _cached_luminance(destination)
        return destination
    except OSError:
        return None


class ProductionStudiosPage(Gtk.Box):
    """Grid of distinct studios, linked to the titles they produced."""

    def __init__(self, database_path: Path, on_open_studio: object) -> None:
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        self.database_path = database_path
        self.on_open_studio = on_open_studio
        self.sort_key = "count"
        self._search = ""

        self._css_provider: Gtk.CssProvider | None = None
        self._install_css()
        self.grid = Gtk.FlowBox(
            selection_mode=Gtk.SelectionMode.NONE,
            min_children_per_line=1,
            max_children_per_line=30,
            row_spacing=12,
            column_spacing=12,
            homogeneous=False,
            halign=Gtk.Align.FILL,
            hexpand=True,
            valign=Gtk.Align.START,
            margin_start=18,
            margin_end=18,
            margin_bottom=24,
        )
        align_card_grid(self.grid)

        heading = PageHeader("Studios")
        self.count_label = heading.subtitle
        self.hide_single = Gtk.Switch(active=True, valign=Gtk.Align.CENTER,
                                      tooltip_text="Hide studios with only one title")
        self.hide_single.connect("notify::active", self._on_filter_changed)
        heading.actions.append(Gtk.Label(label="Hide single-title studios"))
        heading.actions.append(self.hide_single)
        heading.actions.append(Gtk.Label(label="Sort"))
        self.sort_model = Gtk.StringList.new(["Title Count", "Name"])
        self.sort_dropdown = Gtk.DropDown(model=self.sort_model)
        self.sort_dropdown.connect("notify::selected", self._on_sort_changed)
        heading.actions.append(self.sort_dropdown)
        self.append(heading)

        scroll = Gtk.ScrolledWindow(vexpand=True, hscrollbar_policy=Gtk.PolicyType.NEVER)
        scroll.set_child(self.grid)
        self.empty = Adw.StatusPage(
            icon_name="applications-graphics-symbolic",
            title="No production studios yet",
            description="Studio details appear as metadata is matched and cached.",
        )
        self.content = Gtk.Stack(vexpand=True)
        self.content.add_named(scroll, "results")
        self.content.add_named(self.empty, "empty")
        self.append(self.content)

    def _install_css(self) -> None:
        display = Gtk.Widget.get_display(self)
        if display is None:
            return
        provider = Gtk.CssProvider()
        provider.load_from_data(b"""
            .studio-card { min-width: 176px; }
            .studio-logo-well { min-height: 80px; padding: 8px 10px; border-radius: 8px; }
            .studio-logo-well.light { background-color: @seru_logo_plate_light; }
            .studio-logo-well.dark { background-color: @seru_logo_plate_dark; }
            .studio-logo { min-width: 120px; min-height: 64px; }
            .studio-name { font-weight: 600; }
        """)
        Gtk.StyleContext.add_provider_for_display(
            display, provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION
        )
        self._css_provider = provider

    def _on_sort_changed(self, dropdown: Gtk.DropDown, _pspec: object) -> None:
        self.sort_key = "count" if dropdown.get_selected() == 0 else "name"
        self.reload(self._search)

    def _on_filter_changed(self, _switch: Gtk.Switch, _pspec: object) -> None:
        self.reload(self._search)

    def reload(self, search: str = "") -> None:
        self._search = search
        while child := self.grid.get_first_child():
            self.grid.remove(child)

        repository = LibraryRepository(self.database_path)
        try:
            studios = repository.production_studios()
        finally:
            repository.close()
        needle = search.strip().casefold()
        if needle:
            studios = [studio for studio in studios if needle in str(studio["name"]).casefold()]
        total = len(studios)
        if self.hide_single.get_active():
            studios = [studio for studio in studios if int(studio["title_count"]) > 1]
        if self.sort_key == "count":
            studios.sort(key=lambda studio: (-int(studio["title_count"]),
                                             str(studio["name"]).casefold()))
        else:
            studios.sort(key=lambda studio: str(studio["name"]).casefold())
        self.count_label.set_label(
            f"Showing {len(studios)} of {total} studios"
        )
        if not studios:
            self.empty.set_title("No matching studios" if needle or total else "No production studios yet")
            self.empty.set_description(
                "Try a different search, or clear the search field." if needle else
                "Turn off Hide single-title studios to see more." if total else
                "Studio details appear as metadata is matched and cached."
            )
            self.content.set_visible_child_name("empty")
            return

        self.content.set_visible_child_name("results")
        for studio in studios:
            card = self._studio_card(studio)
            self.grid.append(card)
            flow_child = self.grid.get_last_child()
            if isinstance(flow_child, Gtk.FlowBoxChild):
                # Fill the cell so every card in a column has the same width.
                flow_child.set_halign(Gtk.Align.FILL)
                flow_child.set_hexpand(True)

    def _studio_card(self, studio: dict[str, object]) -> Gtk.Button:
        name = str(studio["name"])
        picture = Gtk.Picture(content_fit=Gtk.ContentFit.CONTAIN,
                              can_shrink=True, halign=Gtk.Align.FILL,
                              valign=Gtk.Align.FILL)
        picture.add_css_class("studio-logo")
        logo_well = Gtk.Box(hexpand=True)
        logo_well.add_css_class("studio-logo-well")
        logo_well.append(picture)
        logo_well.set_visible(False)

        # Fixed character width keeps every card's natural width identical; the
        # reserved two-line height (CSS) keeps the count line aligned across a row.
        name_label = Gtk.Label(label=name, xalign=0, yalign=0, wrap=True,
                               width_chars=18, max_width_chars=18)
        name_label.set_wrap_mode(Pango.WrapMode.WORD_CHAR)
        name_label.set_lines(2)
        name_label.set_ellipsize(Pango.EllipsizeMode.END)
        name_label.add_css_class("studio-name")
        count = int(studio["title_count"])
        count_label = Gtk.Label(
            label=f"{count} title{'s' if count != 1 else ''}", xalign=0
        )
        count_label.add_css_class("dim-label")

        body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6,
                       margin_top=10, margin_bottom=10, margin_start=10, margin_end=10)
        body.append(logo_well)
        body.append(name_label)
        body.append(count_label)
        button = Gtk.Button(child=body, halign=Gtk.Align.FILL, hexpand=True)
        button.add_css_class("card")
        button.add_css_class("studio-card")
        button.set_tooltip_text(f"Show titles by {name}")
        button.connect("clicked", lambda _button, value=name:
                       self.on_open_studio("studio", value))

        logo_path = str(studio.get("logo_path") or "")
        if logo_path:
            company_id_value = studio.get("company_id")
            company_id = int(company_id_value) if company_id_value is not None else None
            def load_logo() -> tuple[Path | None, str]:
                path = _cached_logo(company_id, logo_path)
                return (path, _logo_plate(path) if path is not None else "light")

            future = _LOGO_WORKERS.submit(load_logo)

            def loaded(done: object) -> None:
                try:
                    path, plate = done.result()
                except Exception:
                    path = None
                if path is not None:
                    def apply() -> bool:
                        if picture.get_parent() is not None:
                            picture.set_filename(str(path))
                            logo_well.add_css_class(plate)
                            logo_well.set_visible(True)
                        return GLib.SOURCE_REMOVE
                    GLib.idle_add(apply)

            future.add_done_callback(loaded)
        return button

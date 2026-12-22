"""All-library Statistics. Indexed media and whole-drive snapshots have separate scopes."""
from datetime import date, datetime
from functools import partial
from pathlib import Path
import subprocess

from ..config.settings import LIBRARY_LABELS, LIBRARY_TYPES, Settings
from ..media.ffprobe import probe_media
from ..presentation.cards import TitleCardData, format_size
from .continue_card import ROW_ART
from .dashboard_tasks import dashboard_task
from .home import PosterRow, _install_home_css
from .library_cards import attach_watching_menu, personal_rank_link, poster_picture
from .library_gi import Adw, Gio, GLib, Gtk, Pango
from .library_style import install_detail_css
from .page_header import PageHeader
from .statistics_storage import StorageSection
from .watching import watching_groups, watching_task
from .statistics_widgets import (Trend, column, draw_ring, grid, install_statistics_css,
                                 label, meter, month_ranges, percent, section, switch)


def watching_counts(repo, snapshot):
    """Use the same unfiltered groups as the destination, including next episodes."""
    records = repo.watching_overview(session_state=snapshot)
    return {name: len(items) for name, items in watching_groups(records).items()}


def _link(title, callback):
    button = Gtk.Button(label=title, valign=Gtk.Align.CENTER)
    button.add_css_class("flat")
    button.add_css_class("stats-link")
    button.connect("clicked", lambda *_: callback())
    return button


def _metric(title, value, detail, icon, tone, headings):
    box = column(5, "stats-metric")
    row = Gtk.Box(spacing=8)
    headings.add_widget(row)
    image = Gtk.Image.new_from_icon_name(icon)
    image.add_css_class(f"stats-color-{tone}")
    row.append(image)
    row.append(label(title, "heading", wrap=False))
    box.append(row)
    box.append(label(value, "stats-value"))
    note = label(detail, "stats-note")
    note.set_max_width_chars(26)
    box.append(note)
    return box


def _title_count_note(indexed, watched, unwatched):
    overlap = watched + unwatched - indexed
    if overlap <= 0:
        return "Each title counts once in the overall total."
    subject = "1 title has" if overlap == 1 else f"{overlap:,} titles have"
    return (f"{subject} files in both Watched and Unwatched. "
            "The overall total counts each title once.")


def _summary(data):
    total, watched, unwatched = (data[key] for key in ("all", "library", "downloads"))
    strip = grid(4, 0)
    strip.add_css_class("stats-strip")
    # The info button makes the first row taller. Align all four values below it.
    headings = Gtk.SizeGroup(mode=Gtk.SizeGroupMode.VERTICAL)
    titles = _metric("Indexed titles", f"{total['titles']:,}",
                     f"{total['episodes']:,} episodes · {total['movies']:,} movies",
                     "view-grid-symbolic", 0, headings)
    note = _title_count_note(total["titles"], watched["titles"], unwatched["titles"])
    explanation = label(note + "\n\nLibrary runtime sums known file durations "
                        "and does not measure time watched.")
    explanation.set_max_width_chars(38)
    info = Gtk.MenuButton(icon_name="dialog-information-symbolic", tooltip_text=note,
                          popover=Gtk.Popover(child=explanation))
    info.add_css_class("flat")
    titles.get_first_child().append(info)
    strip.append(titles)
    for title, values, icon, tone in (("Watched", watched, "object-select-symbolic", 1),
                                      ("Unwatched", unwatched, "media-playback-start-symbolic", 2)):
        strip.append(_metric(title, f"{values['titles']:,}", format_size(values["size"]), icon, tone, headings))
    hours, minutes = divmod(total["seconds"] // 60, 60)
    duration = f"{hours:,} h" if hours >= 24 else f"{hours} h {minutes} m"
    strip.append(_metric("Library runtime", duration if total["timed_files"] else "Unknown",
                         f"{total['timed_files']:,} of {total['files']:,} files measured",
                         "preferences-system-time-symbolic", 3, headings))
    return strip


def _largest_card(card, rank, on_open, on_favorites):
    data = TitleCardData.from_record(card)
    poster = poster_picture(data.artwork_path)
    overlay = Gtk.Overlay(child=Gtk.Box(), overflow=Gtk.Overflow.HIDDEN)
    overlay.set_size_request(272, 166)
    overlay.add_overlay(poster)
    if data.backdrop_path:
        picture = Gtk.Picture(can_shrink=True, content_fit=Gtk.ContentFit.COVER)
        overlay.add_overlay(picture)

        def ready(texture):
            picture.set_paintable(texture)
            poster.set_visible(texture is None)
        ROW_ART.load_async(str(data.backdrop_path), ready)

    caption = column(4, "playback-shade")
    caption.set_valign(Gtk.Align.END)
    title = label(data.title, "playback-title")
    title.set_lines(2)
    title.set_max_width_chars(1)
    title.set_ellipsize(Pango.EllipsizeMode.END)
    caption.append(title)
    meta = Gtk.Box(spacing=8)
    meta.append(label(f"{LIBRARY_LABELS[data.library_type]} · {data.release_year.label}",
                      "playback-caption", expand=True))
    meta.append(label(format_size(data.total_size), "heading", wrap=False))
    caption.append(meta)
    caption.set_can_target(False)
    overlay.add_overlay(caption)
    overlay.set_measure_overlay(caption, True)
    badge = Gtk.Box(halign=Gtk.Align.START, valign=Gtk.Align.START, spacing=4)
    badge.add_css_class("stats-rank")
    badge.append(label(f"#{rank}"))
    personal = personal_rank_link(data.personal_rank, on_favorites)
    if personal:
        badge.append(personal)
    overlay.add_overlay(badge)
    button = Gtk.Button(child=overlay, tooltip_text=f"{data.title}\n{data.details}",
                        overflow=Gtk.Overflow.HIDDEN)
    button.add_css_class("playback-open")
    button.update_property([Gtk.AccessibleProperty.LABEL], [f"{rank}. {data.title}, {data.details}"])
    button.connect("clicked", lambda *_: on_open(data.title_id))
    attach_watching_menu(button, data.title_id, (data.library_type, data.title_key))
    return button


def _coverage(counts):
    panel = column(10, "stats-panel")
    panel.append(section("Library coverage"))
    required, present = counts["required"], counts["present"]
    if required:
        panel.append(label(f"{percent(present, required)} · {present:,} of {required:,} verified episodes",
                           "heading"))
        panel.append(meter(present / required, 0, "Verified episode coverage"))
    else:
        panel.append(label("No verified episode totals yet.", "stats-note"))
    panel.append(label("   ·   ".join(f"{counts[name]:,} {name.lower()}" for name in
                                     ("Complete", "Up to date", "Incomplete", "Unverified", "Needs review")),
                       "heading"))
    panel.append(label(f"{counts['missing']:,} missing episodes · {counts['excluded']:,} intentionally excluded"
                       " · Only verified runs count toward the percentage.", "stats-note"))
    return panel


def _quality(data):
    panels = grid()
    for key, heading in (("resolutions", "Resolution"), ("codecs", "Video codec")):
        rows = data[key]
        total = sum(n for _, n in rows)
        box = column(16, "stats-panel")
        box.append(section(heading))
        for i, (name, n) in enumerate(rows):
            item = column(7)
            values = Gtk.Box(spacing=10)
            values.append(label(name, "heading", expand=True))
            values.append(label(f"{n:,} · {percent(n, total)}", "heading", wrap=False))
            item.append(values)
            tone = 5 if name == "Unknown" else i % 5
            item.append(meter(n / total if total else 0, tone, name))
            item.set_tooltip_text(f"{name} · {n:,} files · {percent(n, total)}")
            box.append(item)
        panels.append(box)
    return panels


def _duration_note(total, measured):
    missing = total - measured
    if not missing:
        return f"Duration known for all {total:,} files"
    return f"Duration missing for {missing:,} file{'s' if missing != 1 else ''}"


def reanalyze_file(repo, entry):
    """Run a fresh probe in the dashboard worker, outside any write transaction."""
    path = repo.statistics_file_path(entry)
    try:
        metadata = probe_media(path)
    except FileNotFoundError as error:
        raise ValueError("Install ffprobe to analyze this file.") from error
    except subprocess.TimeoutExpired as error:
        raise ValueError("Analysis timed out. The file is still listed.") from error
    except (OSError, subprocess.CalledProcessError, ValueError) as error:
        raise ValueError("Could not read the media details. The file is still listed.") from error
    repo.save_statistics_probe(entry, metadata)


class StatisticsPage(Gtk.ScrolledWindow):
    DURATION_PAGE_SIZE = 20
    TABS = ("Overview", "Video quality", "Storage")

    def __init__(self, database_path, on_open_title=None, on_open_personal_favorites=None,
                 settings: Settings | None = None, *, on_open_watching=None, playback_snapshot=None,
                 on_play_file=None, on_scan_state=None, on_notice=None):
        super().__init__(vexpand=True, hscrollbar_policy=Gtk.PolicyType.NEVER)
        _install_home_css()
        install_detail_css()
        install_statistics_css()
        self.add_css_class("media-page")
        self.database_path = database_path
        self.location_id = "default"
        self._on_open_title = on_open_title or (lambda *_: None)
        self._on_open_personal_favorites = on_open_personal_favorites
        self._on_open_watching = on_open_watching
        self._playback_snapshot = playback_snapshot
        self._watching_job = None
        self.settings = settings or Settings()
        self._generation = 0
        self._pending = False
        self._job = None
        self.storage_section = None
        self.month_range = "12 mo"
        self._on_play_file = on_play_file
        self._on_scan_state = on_scan_state
        self._files_job = None
        self._notice = on_notice or (lambda *_: None)
        self._analyzing = set()
        self._analysis_buttons = {}
        self._duration_expanded = False
        self._duration_offset = 0
        self._closed = False
        self.content = column(18)
        self.content.set_margin_top(18)
        self.content.set_margin_bottom(24)
        self.content.set_margin_start(28)
        self.content.set_margin_end(28)
        self.set_child(Adw.Clamp(maximum_size=1800, tightening_threshold=1600, child=self.content))
        self.stack = Gtk.Stack(hhomogeneous=False, vhomogeneous=False)
        self.overview = column(20)
        self.quality = column(18)
        self.storage = column(18)
        for name, child in zip(self.TABS, (self.overview, self.quality, self.storage)):
            self.stack.add_named(child, name)
        self.header = PageHeader("Statistics", inset=False)
        self.header.title.add_css_class("media-page-title")
        self.tabs = switch(self.TABS, "Overview", self._select)
        self.header.actions.append(self.tabs)
        self.content.append(self.header)
        self.content.append(self.stack)

    def _select(self, name):
        self.stack.set_visible_child_name(name)
        self.get_vadjustment().set_value(0)

    def _open_storage(self):
        self.tabs.get_last_child().set_active(True)

    def _cancel_queries(self):
        self._generation += 1
        self._pending = False
        if self._job:
            self._job.cancel()
        if self._files_job:
            self._files_job.cancel()
        if self._watching_job:
            self._watching_job.cancel()

    def stop(self):
        self._closed = True
        self._cancel_queries()
        if self.storage_section:
            self.storage_section.stop()

    def _storage_for_root(self):
        if self.storage_section and self.storage_section.root != self.settings.theatre_root():
            self.storage_section.stop()
            self.storage_section = None
        if self.storage_section is None:
            self.storage_section = StorageSection(
                self.database_path, self.settings, self._open_storage, self._on_scan_state)
        return self.storage_section

    def archive_changed(self):
        """Measure storage independently, without switching views or rebuilding the index."""
        self._storage_for_root().load(force=True)

    def reload(self):
        self._analysis_buttons.clear()
        self._cancel_queries()
        for pane in (self.overview, self.quality, self.storage):
            while child := pane.get_first_child():
                pane.remove(child)
        self.header.subtitle.set_label("Loading all libraries…")
        self.header.subtitle.set_visible(True)
        # Keep the chosen interval, scope and expanded paths across dashboard refreshes.
        storage = self._storage_for_root()
        self.storage.append(storage)
        storage.load()
        generation = self._generation
        self._pending = True

        def done(result, error):
            if generation != self._generation:
                return
            self._pending = False
            if error:
                self.header.subtitle.set_label("Could not load statistics. Use Refresh to retry.")
                for pane in (self.overview, self.quality):
                    pane.append(Adw.StatusPage(title="Could not load indexed statistics",
                                              icon_name="dialog-warning-symbolic",
                                              description="Use Refresh Statistics to try again."))
                return
            self._render(*result)

        self._job = dashboard_task(self.database_path, lambda repo: (
            repo.statistics_dashboard(), repo.home_largest_titles(12)), done)

    def _render(self, data, largest):
        count = data["all"]["titles"]
        self.header.subtitle.set_label(f"All libraries · {count} title{'s' if count != 1 else ''} · Watched and Unwatched")
        self.header.subtitle.set_visible(True)
        if not count:
            for pane in (self.overview, self.quality):
                pane.append(Adw.StatusPage(title="No indexed media yet", icon_name="view-list-symbolic",
                                          description="Choose a library folder in Settings and scan it to build the index."))
        else:
            self.overview.append(_summary(data))
            watched, unwatched = data["library"]["titles"], data["downloads"]["titles"]
            if watched + unwatched > count:
                self.overview.append(label(_title_count_note(count, watched, unwatched), "stats-note"))
            panels = grid()
            panels.append(self._growth(data["months"]))
            panels.append(self._indexed_storage(data))
            self.overview.append(panels)
            if data.get("coverage"):
                self.overview.append(_coverage(data["coverage"]))
            if largest:
                row = PosterRow("Largest titles", self)
                row.set_note("Watched and Unwatched")
                for rank, card in enumerate(largest, 1):
                    row.strip.append(_largest_card(card, rank, self._on_open_title,
                                                   self._on_open_personal_favorites))
                row._refresh_arrows_after_layout()
                self.overview.append(row)
            self._render_quality(data)
        self.overview.append(self.storage_section.archive_link)
        self._load_watching()

    def _load_watching(self):
        # Resolving playback can touch a disconnected drive. Keep it independent
        # of the index summary and discard late results on refresh or close.
        generation = self._generation
        snapshot = self._playback_snapshot() if self._playback_snapshot else None
        status = label("Loading Watching…", "stats-note")
        self.overview.append(status)

        def ready(counts, error):
            if generation != self._generation:
                return
            if error:
                status.set_label("Could not load Watching. Use Refresh to retry.")
                return
            self.overview.remove(status)
            self._render_watching(counts)

        self._watching_job = watching_task(self.database_path, lambda repo: watching_counts(repo, snapshot), ready)

    def _growth(self, months):
        box = column(9, "stats-panel")
        readout = label("", "stats-link")
        self.trend = Trend(readout)
        choices = month_ranges(months, date.today())
        if self.month_range not in choices:
            self.month_range = next(reversed(choices), "12 mo")

        def change(period):
            self.month_range = period
            values = choices.get(period, [])
            self.trend.set_data(values, lambda n: f"{n:,} title{'s' if n != 1 else ''}")

        selector = switch(choices, self.month_range, change) if len(choices) > 1 else None
        box.append(section("Titles added", selector))
        box.append(label("By month first indexed", "stats-note"))
        box.append(self.trend)
        box.append(readout)
        change(self.month_range)
        return box

    def _indexed_storage(self, data):
        storage = data["storage"]
        libraries = storage["libraries"]
        downloads = storage["downloads_by_library"]
        sizes = [libraries.get(k, 0) + downloads.get(k, 0) for k in LIBRARY_TYPES]
        box = column(9, "stats-panel")
        box.append(section("Indexed storage", _link("Details ›", self._open_storage)))
        body = Gtk.Box(spacing=12, vexpand=True)
        ring = Gtk.DrawingArea(content_width=158, content_height=172, hexpand=True)
        overlay = Gtk.Overlay(child=ring)
        center = label("", "stats-heading")
        center.set_halign(Gtk.Align.CENTER)
        center.set_valign(Gtk.Align.CENTER)
        overlay.add_overlay(center)
        body.append(overlay)
        legend = column(2)
        legend.set_valign(Gtk.Align.CENTER)
        body.append(legend)
        box.append(body)
        box.append(Gtk.Separator())
        foot = label("", "stats-note")
        box.append(foot)
        if storage.get("indexed_at"):
            updated = datetime.fromisoformat(storage["indexed_at"])
            box.append(label(f"Last library scan · {updated:%-d %b %Y · %H:%M}", "stats-note"))
        total = sum(sizes)
        buttons = []

        def show(index):
            ring.set_draw_func(partial(draw_ring, values=sizes, selected=index))
            ring.queue_draw()
            if index is None:
                center.set_label(format_size(total))
                free = storage["disk_free"]
                space = f"{format_size(free)} free" if free is not None else "Free space unknown"
                drive = storage["disk_path"]
                foot.set_label(f"{data['all']['files']:,} indexed files  ·  {space}" +
                               (f" on the drive containing {drive}" if drive else ""))
                foot.set_tooltip_text(storage["disk_path"] or "No accessible library drive")
            else:
                key = LIBRARY_TYPES[index]
                center.set_label(percent(sizes[index], total))
                foot.set_label(f"{format_size(libraries.get(key))} watched  ·  "
                               f"{format_size(downloads.get(key))} unwatched")
                foot.set_tooltip_text(LIBRARY_LABELS[key])
            ring.update_property([Gtk.AccessibleProperty.LABEL], [center.get_text()])

        def choose(button, index):
            if button.get_active():
                for other in buttons:
                    if other != button:
                        other.set_active(False)
                show(index)
            elif not any(b.get_active() for b in buttons):
                show(None)

        for i, key in enumerate(LIBRARY_TYPES):
            row = Gtk.Box(spacing=9)
            dot = Gtk.Box(valign=Gtk.Align.CENTER)
            dot.add_css_class("stats-dot")
            dot.add_css_class(f"stats-color-{i}")
            row.append(dot)
            row.append(label(LIBRARY_LABELS[key], expand=True))
            row.append(label(format_size(sizes[i]), "stats-note", wrap=False))
            button = Gtk.ToggleButton(child=row, tooltip_text="Show Watched and Unwatched sizes")
            button.add_css_class("flat")
            button.add_css_class("stats-legend")
            button.connect("toggled", choose, i)
            buttons.append(button)
            legend.append(button)
        show(None)
        return box

    def _render_quality(self, data):
        total, measured = data["all"]["files"], data["all"]["timed_files"]
        self.quality.append(section(f"{total:,} video files across all libraries"))
        self.quality.append(_quality(data))
        if any(name == "Unknown" for key in ("codecs", "resolutions") for name, _ in data[key]):
            self.quality.append(label("Unknown includes files whose technical details could not be read "
                                      "or have not been scanned yet.", "stats-note"))
        note = _duration_note(total, measured)
        if total == measured:
            self.quality.append(label(note, "stats-note"))
            return
        listing = column(8)
        expander = Gtk.Expander(label=note, child=listing)
        expander.add_css_class("stats-panel")

        def expanded(widget, *_):
            self._duration_expanded = widget.get_expanded()
            if self._duration_expanded and not listing.get_first_child():
                size = self.DURATION_PAGE_SIZE
                last_page = ((total - measured - 1) // size) * size
                self._duration_page(listing, min(self._duration_offset, last_page))

        expander.connect("notify::expanded", expanded)
        self.quality.append(expander)
        expander.set_expanded(self._duration_expanded)

    def _duration_page(self, listing, offset):
        page_size = self.DURATION_PAGE_SIZE
        self._duration_offset = offset
        self._analysis_buttons.clear()
        generation = self._generation
        while child := listing.get_first_child():
            listing.remove(child)
        status = label("Loading files…", "stats-note")
        listing.append(status)

        def loaded(files, error):
            if generation != self._generation:
                return
            if error:
                status.set_label("Could not load files.")
                listing.append(_link("Retry", lambda: self._duration_page(listing, offset)))
                return
            if files:
                listing.remove(status)
            else:
                status.set_label("The index changed. Refresh Statistics to update the count.")
            for file in files[:page_size]:
                side = "Unwatched" if file["unwatched"] else "Watched"
                name = f"{LIBRARY_LABELS[file['library_type']]} · {side} · {file['relative_path']}"
                row = Gtk.Box(spacing=10)
                row.append(label(name, expand=True))
                analyze = Gtk.Button(valign=Gtk.Align.CENTER)
                analyze.update_property([Gtk.AccessibleProperty.LABEL], [f"Re-analyze {name}"])
                analyze.connect("clicked", lambda _, item=file: self._reanalyze(item))
                self._analysis_buttons[file["media_file_id"]] = analyze
                self._update_analysis_button(file["media_file_id"])
                row.append(analyze)
                folder = Gtk.Button(label="Show in Folder", valign=Gtk.Align.CENTER)
                folder.update_property([Gtk.AccessibleProperty.LABEL], [f"Show {name} in folder"])
                folder.connect("clicked", lambda _, item=file: self._show_in_folder(item))
                row.append(folder)
                play = Gtk.Button(icon_name="media-playback-start-symbolic", tooltip_text=f"Play {name}",
                                  sensitive=self._on_play_file is not None, valign=Gtk.Align.CENTER)
                play.update_property([Gtk.AccessibleProperty.LABEL], [f"Play {name}"])
                play.connect("clicked", lambda _, item=file: self._on_play_file(item))
                row.append(play)
                listing.append(row)
            if offset or len(files) > page_size:
                controls = Gtk.Box(spacing=8)
                if offset:
                    controls.append(_link("Previous", lambda: self._duration_page(listing, offset - page_size)))
                if len(files) > page_size:
                    controls.append(_link("Next", lambda: self._duration_page(listing, offset + page_size)))
                listing.append(controls)

        self._files_job = dashboard_task(
            self.database_path, lambda repo: repo.missing_duration_files(offset, page_size + 1), loaded)

    def _update_analysis_button(self, key):
        button = self._analysis_buttons.get(key)
        if button is not None:
            busy = key in self._analyzing
            button.set_label("Analyzing…" if busy else "Re-analyze")
            button.set_sensitive(not busy)

    def _reanalyze(self, entry):
        key = entry["media_file_id"]
        if key in self._analyzing:
            return
        self._analyzing.add(key)
        self._update_analysis_button(key)

        def finished(_, error):
            self._analyzing.discard(key)
            if self._closed:
                return
            self._update_analysis_button(key)
            name = Path(entry["relative_path"]).name
            self._notice(f"{name} — {error or 'Duration updated'}")
            if not error:
                self.reload()

        dashboard_task(self.database_path, lambda repo: reanalyze_file(repo, entry), finished)

    def _show_in_folder(self, entry):
        def opened(launcher, result):
            try:
                launcher.open_containing_folder_finish(result)
            except GLib.Error:
                if not self._closed:
                    self._notice("Could not open the containing folder.")

        def ready(path, error):
            if self._closed:
                return
            if error:
                self._notice(error)
                return
            launcher = Gtk.FileLauncher.new(Gio.File.new_for_path(str(path)))
            launcher.open_containing_folder(self.get_root(), None, opened)

        dashboard_task(self.database_path, lambda repo: repo.statistics_file_path(entry), ready)

    def _render_watching(self, counts):
        callback = self._on_open_watching
        link = _link("Open Watching ›", partial(callback, "All")) if callback else None
        self.overview.append(section("Watching", link))
        strip = grid(4, 4)
        strip.add_css_class("stats-strip")
        rows = (("In Progress", "Active or incomplete titles"),
                ("Up Next", "Manually saved titles"),
                ("Caught Up", "All released episodes watched"),
                ("Finished", "Completed movies and final runs"))
        for name, note in rows:
            row = Gtk.Box(spacing=14)
            text = column(4)
            text.append(label(name, "heading"))
            text.append(label(note, "stats-note"))
            row.append(text)
            row.append(label(f"{counts[name]:,}", "stats-value"))
            button = Gtk.Button(child=row, sensitive=callback is not None, tooltip_text=f"Open Watching · {name}")
            button.add_css_class("flat")
            button.add_css_class("stats-metric")
            button.connect("clicked", lambda _, tab=name: callback(tab))
            strip.append(button)
        self.overview.append(strip)
        self.overview.append(label("Up Next can include titles in any viewing state.",
                                   "stats-note"))

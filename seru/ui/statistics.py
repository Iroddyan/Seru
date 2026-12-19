"""All-library aggregates and honest, last-item progress counts."""
from .library_gi import Adw, Gtk
from .library import format_size
from .page_header import PageHeader
from .dashboard_tasks import dashboard_task
from .home import PosterRow, _install_home_css
from .statistics_widgets import (_flow, _stat_tile, _panel,
                   _distribution, _month_chart, _fill_months, _duration_label, _share_label)
from .statistics_storage import StorageSection
from ..config.settings import LIBRARY_TYPES, LIBRARY_LABELS, Settings


# Explicit category mappings keep colors stable even when categories disappear.
LIBRARY_TONES = {kind: str(index) for index, kind in enumerate(LIBRARY_TYPES)}
CODEC_TONES = {'AVC': '0', 'HEVC': '1', 'AV1': '2', 'VP9': '3', 'Unknown': 'muted'}
RESOLUTION_TONES = {name: str(index) for index, name in enumerate(
    ('SD', '480p', '720p', '1080p', '1440p', '4K'))}


class StatisticsPage(Gtk.ScrolledWindow):
    def __init__(self, database_path, on_open_title=None, on_open_personal_favorites=None,
                 settings: Settings | None = None):
        super().__init__(vexpand=True, hscrollbar_policy=Gtk.PolicyType.NEVER)
        _install_home_css()
        self.database_path = database_path
        self.location_id = 'default'  # compatibility; statistics always span all libraries
        self._on_open_title = on_open_title
        self._on_open_personal_favorites = on_open_personal_favorites
        self.settings = settings or Settings()
        self._generation = 0
        self._pending = False
        self._job = None
        self.storage_section: StorageSection | None = None
        self.content = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=18,
                               margin_top=18, margin_bottom=24, margin_start=18, margin_end=18)
        clamp = Adw.Clamp(maximum_size=1800, tightening_threshold=1600)
        clamp.set_child(self.content)
        self.set_child(clamp)

    def stop(self):
        self._generation += 1
        self._pending = False
        if self._job:
            self._job.cancel()
        if self.storage_section is not None:
            self.storage_section.stop()

    def reload(self):
        self.stop()
        while child := self.content.get_first_child():
            self.content.remove(child)
        self.header = PageHeader('Statistics', 'Loading all libraries…', inset=False)
        refresh = Gtk.Button(icon_name='view-refresh-symbolic', tooltip_text='Refresh Statistics')
        refresh.connect('clicked', lambda *_: self.reload())
        self.header.actions.append(refresh)
        self.content.append(self.header)
        self.results_container = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=18)
        self.content.append(self.results_container)
        self.storage_section = StorageSection(self.database_path, self.settings)
        self.content.append(self.storage_section)
        self.storage_section.load()
        generation = self._generation
        self._pending = True
        def done(result, error):
            if generation != self._generation:
                return
            self._pending = False
            if error:
                self.header.subtitle.set_label('Could not load statistics. Use Refresh to retry.')
                self.results_container.append(Adw.StatusPage(
                    title='Could not load indexed statistics', icon_name='dialog-warning-symbolic',
                    description='Use Refresh Statistics to try again.'))
                return
            insights, largest = result
            self._render(insights, largest)
        self._job = dashboard_task(self.database_path, lambda repo: (
            repo.statistics_dashboard(), repo.home_largest_titles(12)), done)

    def _render(self, insights, largest):
        all_data, watched, unwatched = (insights[key] for key in ('all', 'library', 'downloads'))
        count = all_data['titles']
        self.header.subtitle.set_label(f"All libraries · {count} title{'s' if count != 1 else ''} · Watched and Unwatched")
        if not count:
            self.results_container.append(Adw.StatusPage(title='No indexed media yet', icon_name='view-list-symbolic',
                description='Choose a library folder in Settings and scan it to build the index.'))
        else:
            heading = Gtk.Label(label='Indexed media', xalign=0)
            heading.add_css_class('title-2')
            self.results_container.append(heading)
            flow = _flow(1, 6)
            storage = insights['storage']
            tiles = [
                ('Indexed titles', str(count), f"{all_data['episodes']} episodes · {all_data['movies']} movies"),
                ('Watched · indexed', str(watched['titles']), f"Titles · {format_size(watched['size'])}"),
                ('Unwatched · indexed', str(unwatched['titles']), f"Titles · {format_size(unwatched['size'])}"),
                ('Indexed media storage', format_size(all_data['size']), f"{all_data['files']} files across both sides"),
                ('Indexed runtime', _duration_label(all_data['seconds']),
                 f"All files · {all_data['timed_files']} of {all_data['files']} durations known"),
                ('Free space', format_size(storage['disk_free']) if storage['disk_free'] is not None else 'Unknown',
                 f"Drive containing {storage['disk_path']}" if storage['disk_path'] else 'No accessible library drive'),
            ]
            for values in tiles:
                flow.append(_stat_tile(*values))
            self.results_container.append(flow)
            note = Gtk.Label(label='All counts each title once. A title on both sides appears in both side counts. '
                             'Library Runtime sums known file durations; it is not time watched.', xalign=0, wrap=True)
            note.add_css_class('dim-label')
            self.results_container.append(note)
            panels = _flow(1, 3)
            months = _fill_months(insights['months'])
            if months:
                chart_scroll = Gtk.ScrolledWindow(hscrollbar_policy=Gtk.PolicyType.AUTOMATIC,
                    vscrollbar_policy=Gtk.PolicyType.NEVER, propagate_natural_height=True)
                chart_scroll.set_child(_month_chart(months))
                panels.append(_panel('Titles added', 'All titles · first indexed month', chart_scroll))
            parts = [(LIBRARY_LABELS[kind] + ' · Watched', storage['libraries'].get(kind, 0),
                      format_size(storage['libraries'].get(kind, 0)), LIBRARY_TONES[kind]) for kind in LIBRARY_TYPES]
            parts.append(('Unwatched · all libraries', storage['downloads'], format_size(storage['downloads']), '4'))
            panels.append(_panel('Indexed storage', 'Indexed files by library · excludes other drive contents', _distribution(parts)))
            quality = []
            for title, rows, tones in (('Video codec', insights['codecs'], CODEC_TONES),
                                       ('Resolution', insights['resolutions'], RESOLUTION_TONES)):
                total = sum(count for _, count in rows)
                if total:
                    quality.append(Gtk.Label(label=title, xalign=0))
                    quality.append(_distribution([(label, count, f'{count} · {_share_label(count/total)}',
                                                   tones.get(label, 'muted')) for label, count in rows]))
            panels.append(_panel('Indexed quality', 'Indexed video files', *quality))
            self.results_container.append(panels)
            if largest:
                row = PosterRow('Largest Indexed Titles', self)
                row.set_note('All files · Watched and Unwatched')
                row.set_cards(largest, self._on_open_title or (lambda *_: None),
                              self._on_open_personal_favorites, include_size=True)
                self.results_container.append(row)
        group = Adw.PreferencesGroup(title='Watching', description=(
            'All saved records, including unavailable titles. Progress is recorded for playback started '
            'from Seru. Only the last item per title is retained.'))
        progress = insights['watching']
        for title, key in (('Watching list · manual membership', 'members'),
                           ('Titles with incomplete saved playback', 'in_progress'),
                           ('Titles whose last saved item is complete', 'completed_items')):
            row = Adw.ActionRow(title=title)
            row.add_suffix(Gtk.Label(label=str(progress[key])))
            group.add(row)
        self.results_container.append(group)

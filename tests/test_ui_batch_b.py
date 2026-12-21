"""Display-backed Batch B Home focus and status-link checks."""
import time
import unittest
from types import SimpleNamespace
from unittest.mock import patch

import test_progress as fixtures
from test_ui_m2 import HAS_DISPLAY

if HAS_DISPLAY:
    from gi.repository import GLib, Gtk
    from seru.config.settings import Settings
    from seru.media.player import PlaybackSnapshot
    from seru.ui.home import HomePage
    from seru.ui.window import SeruWindow
    from test_ui_m3 import children


@unittest.skipUnless(HAS_DISPLAY, "Batch B interface checks require a GTK display")
class BatchBInterfaceTests(unittest.TestCase):
    def setUp(self):
        self.f = fixtures.ProgressTests()
        self.f.setUp()
        self.addCleanup(self.f.doCleanups)
        self.pages = []
        self.windows = []
        self.addCleanup(self.close_pages)

    @staticmethod
    def pump():
        while GLib.MainContext.default().pending():
            GLib.MainContext.default().iteration(False)

    def wait(self, condition):
        deadline = time.monotonic() + 8
        while not condition() and time.monotonic() < deadline:
            self.pump()
            time.sleep(.005)
        self.pump()
        self.assertTrue(condition())

    def close_pages(self):
        for page in self.pages:
            page.stop()
            for job in page._jobs.values():
                if not job.cancelled():
                    job.result(timeout=5)
        for window in self.windows:
            window.destroy()
        self.pump()

    def page(self, **callbacks):
        page = HomePage(self.f.database, **callbacks)
        self.pages.append(page)
        return page

    def test_focus_changes_update_playback_controls_in_place_without_moving_scroll(self):
        title, media, path = self.f.index('Example')
        self.f.repo.set_title_progress(title, media, position_ms=45000, duration_ms=120000)
        playing = PlaybackSnapshot('playing', path, ('tv', 'example'))
        paused = PlaybackSnapshot('paused', path, ('tv', 'example'), position_ms=45000,
                                  duration_ms=120000)
        page = self.page(on_resume_title=lambda card: None, session_state=playing)
        page._pick_side = 'preferred'
        window = Gtk.Window(default_width=500, default_height=300, child=page)
        self.windows.append(window)
        window.present()
        page.reload()
        self.wait(lambda: not page._pending and bool(page._continue_widgets))
        self.wait(lambda: page.get_vadjustment().get_upper() > page.get_vadjustment().get_page_size())
        adjustment = page.get_vadjustment()
        adjustment.set_value((adjustment.get_upper() - adjustment.get_page_size()) / 2)
        self.pump()
        initial_scroll = adjustment.get_value()
        initial_pick = page._pick
        initial_widget = page._continue_widgets[0]
        self.assertFalse(initial_widget.resume.get_visible())
        self.assertFalse(page._pick_play_button.get_visible())

        fake_window = SimpleNamespace(home_page=page, playback_backend=SimpleNamespace(snapshot=paused),
                                      is_active=lambda: False)
        with patch('seru.ui.home.dashboard_task', side_effect=AssertionError('focus scheduled a query')):
            SeruWindow._window_active_changed(fake_window)
            self.assertFalse(initial_widget.resume.get_visible())
            self.assertFalse(page._pick_play_button.get_visible())
            fake_window.is_active = lambda: True
            SeruWindow._window_active_changed(fake_window)
        self.pump()
        self.assertIs(page._continue_widgets[0], initial_widget)
        self.assertIs(page._pick, initial_pick)
        self.assertAlmostEqual(adjustment.get_value(), initial_scroll, places=2)
        self.assertTrue(initial_widget.resume.get_visible())
        self.assertEqual(initial_widget.action_content.get_label(), 'Resume')
        self.assertTrue(page._pick_play_button.get_visible())
        self.assertEqual(page._pick_play_button.get_label(), 'Resume')

    def test_status_links_show_correct_units_and_hide_zero_counts(self):
        title, media, path = self.f.index('Unwatched')
        root = self.f.root / 'unwatched'
        root.mkdir()
        destination = root / 'Unwatched.mkv'
        path.rename(destination)
        stat = destination.stat()
        self.f.repo.begin_scan('unwatched:tv:fixture', root, 'tv')
        self.f.repo.save_file('unwatched:tv:fixture', destination.name, title='Unwatched',
                              title_key='unwatched', season_number=1, episode_number=1,
                              episode_end_number=None, is_movie=False, needs_review=True,
                              review_reason='Needs review', file_size=stat.st_size,
                              modified_ns=stat.st_mtime_ns, device_id=stat.st_dev,
                              inode=stat.st_ino, metadata=None, probe_status='pending',
                              probe_error=None, library_type='tv')
        self.f.repo.commit()
        opened = []
        page = self.page(on_open_unwatched=lambda: opened.append('unwatched'),
                         on_open_review=lambda: opened.append('review'))
        page.location_id = 'tv'
        page.reload()
        self.wait(lambda: not page._pending)
        buttons = {widget.get_label(): widget for widget in children(page)
                   if isinstance(widget, Gtk.Button) and widget.get_label()}
        self.assertIn('1 unwatched TV Shows title', buttons)
        self.assertIn('1 file needs review', buttons)
        buttons['1 unwatched TV Shows title'].emit('clicked')
        buttons['1 file needs review'].emit('clicked')
        self.assertEqual(opened, ['unwatched', 'review'])

        settings = Settings(self.f.root / 'settings.json')
        settings.data.update(display_name='Tester', watch_changes=False,
                             scan_on_startup=False, probe_metadata=False, last_library='tv')
        # The fixture has deliberately synthetic locations; startup reconciliation
        # must not prune them merely because they are not configured in Settings.
        with patch.object(SeruWindow, '_reset_watchers'):
            window = SeruWindow(settings=settings, database_path=self.f.database)
        self.windows.append(window)
        self.pages.append(window.home_page)
        self.addCleanup(window.global_search_page.cancel)
        self.addCleanup(window.watching_page.stop)
        window.present()
        window.show_home()
        self.wait(lambda: not window.home_page._pending)
        status_buttons = {widget.get_label(): widget for widget in children(window.home_page)
                          if isinstance(widget, Gtk.Button) and widget.get_label()}
        status_buttons['1 unwatched TV Shows title'].emit('clicked')
        self.assertEqual(window.stack.get_visible_child_name(), 'downloads-library')
        self.assertEqual(window.downloads_library_page.count_label.get_label(), '1 title')
        window.show_home()
        self.wait(lambda: not window.home_page._pending)
        status_buttons = {widget.get_label(): widget for widget in children(window.home_page)
                          if isinstance(widget, Gtk.Button) and widget.get_label()}
        status_buttons['1 file needs review'].emit('clicked')
        self.assertEqual(window.stack.get_visible_child_name(), 'review')
        self.assertTrue(window.review_page.count_label.get_label().startswith('1 file need review'))

        self.f.repo.connection.execute('DELETE FROM scan_issues')
        self.f.repo.commit()
        page.location_id = 'anime'
        page.reload()
        self.wait(lambda: not page._pending)
        labels = [widget.get_label() for widget in children(page)
                  if isinstance(widget, Gtk.Button) and widget.get_label()]
        self.assertFalse(any('unwatched' in text.lower() or 'needs review' in text.lower()
                             for text in labels))


if __name__ == '__main__':
    unittest.main()

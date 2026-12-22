"""D3 async loading, exact-item Resume and progress controls on temporary data."""
import gc
import time
import threading
import unittest
from types import SimpleNamespace
from unittest.mock import patch
from test_ui_m2 import HAS_DISPLAY
import test_progress as fixtures
from seru.database.coverage import save_policy
from seru.metadata.episode_coverage import Policy

if HAS_DISPLAY:
    from gi.repository import GLib, Gtk
    from seru.ui.home import HomePage
    from seru.ui.statistics import StatisticsPage
    from seru.ui.continue_card import ContinueCard
    from seru.ui.watching import WatchingPage
    from seru.ui.window import SeruWindow
    from seru.config.settings import Settings
    from test_ui_m3 import children


@unittest.skipUnless(HAS_DISPLAY, 'D3 requires a GTK display')
class D3InterfaceTests(unittest.TestCase):
    def setUp(self):
        self.f = fixtures.ProgressTests(); self.f.setUp()
        self.addCleanup(self.f.doCleanups)
        self.pages = []
        self.addCleanup(self.stop_pages)

    def stop_pages(self):
        for page in self.pages:
            page.stop()
            for job in getattr(page, '_jobs', {}).values():
                if not job.cancelled():
                    job.result(timeout=5)
        self.pump()

    @staticmethod
    def pump():
        while GLib.MainContext.default().pending():
            GLib.MainContext.default().iteration(False)

    def wait(self, condition):
        deadline = time.monotonic() + 6
        while not condition() and time.monotonic() < deadline:
            self.pump(); time.sleep(.005)
        self.pump()
        self.assertTrue(condition())

    def index(self, name='Example', position=30000, **kwargs):
        title, media, path = self.f.index(name, name=f'{name}.mkv')
        if position is not None:
            self.f.repo.set_title_progress(title, media, position_ms=position, duration_ms=120000, **kwargs)
        return title, media, path

    def home(self, callback=None):
        page = HomePage(self.f.database, on_resume_title=callback)
        self.pages.append(page)
        page.reload(); self.wait(lambda: not page._pending)
        return page

    def test_pick_survives_reload_and_continue_refresh_is_independent(self):
        self.index('First', position=None)
        self.index('Second', position=None)
        page = HomePage(self.f.database); self.pages.append(page)
        page._pick_side = 'preferred'
        page.reload(); self.wait(lambda: not page._pending)
        original = page._pick['anime_id']
        page.reload(); self.wait(lambda: not page._pending)
        self.assertEqual(page._pick['anime_id'], original)
        with patch('seru.ui.home.dashboard_task', wraps=__import__(
                'seru.ui.home', fromlist=['dashboard_task']).dashboard_task) as task:
            page.refresh_continue(); self.wait(lambda: not page._pending)
            self.assertEqual(task.call_count, 2)  # Continue and independent Up Next
        self.assertEqual(page._pick['anime_id'], original)
        page._roll_pick(); self.wait(lambda: not page._pending)
        self.assertNotEqual(page._pick['anime_id'], original)

    def test_pick_actions_update_without_home_reload(self):
        self.index('Pick', position=None)
        calls = []
        def toggle(title_id, identity, done):
            calls.append((title_id, identity))
            done(True, None)
        page = HomePage(self.f.database, on_resume_title=lambda card: calls.append(card),
                        on_toggle_watching=toggle)
        self.pages.append(page)
        page._pick_side = 'preferred'
        page.reload(); self.wait(lambda: not page._pending)
        buttons = [w for w in children(page._pick_result) if isinstance(w, Gtk.Button)]
        play = next(w for w in buttons if w.get_label() == 'Play')
        watching = next(w for w in buttons if w.get_label() == 'Save for Up Next')
        play.emit('clicked'); watching.emit('clicked')
        self.assertEqual(watching.get_label(), 'Remove from Up Next')
        self.assertEqual(calls[0]['title_key'], 'pick')
        self.assertEqual(calls[1][1], ('tv', 'pick'))

    def test_up_next_is_separate_and_reconciles_with_continue(self):
        title, _, _ = self.index('Waiting', position=None)
        self.f.repo.set_watching(title, True)
        page = self.home()
        self.assertTrue(page._slots['up_next'].get_visible())
        self.assertFalse(page._slots['continue'].get_visible())
        card = page._up_next_cards[0]
        page._continue_cards = [card]
        page._render_up_next()
        self.assertFalse(page._slots['up_next'].get_visible())
        page._continue_cards = []
        page._render_up_next()
        self.assertTrue(page._slots['up_next'].get_visible())

    def test_favorites_pick_mode_keeps_reason_and_skips_recent_picks(self):
        self.index('First', position=None)
        self.index('Second', position=None)
        page = HomePage(self.f.database); self.pages.append(page)
        page._pick_side = 'preferred'
        page.reload(); self.wait(lambda: not page._pending)
        check = next(w for w in children(page) if isinstance(w, Gtk.CheckButton)
                     and w.get_label() == 'Use my Favorites')
        check.set_active(True); self.wait(lambda: not page._pending)
        self.assertIn('Random pick', page._pick_reason)
        current = page._pick['anime_id']
        reason = page._pick_reason
        page.reload(); self.wait(lambda: not page._pending)
        self.assertEqual((page._pick['anime_id'], page._pick_reason), (current, reason))
        page._roll_pick(); self.wait(lambda: not page._pending)
        self.assertNotEqual(page._pick['anime_id'], current)

    def test_empty_one_seven_and_missing_backdrop(self):
        page = self.home()
        self.assertFalse(page._slots['continue'].get_visible())
        self.index()
        page.reload(); self.wait(lambda: not page._pending)
        cards = [w for w in children(page) if isinstance(w, ContinueCard)]
        self.assertEqual(len(cards), 1)
        self.assertTrue(cards[0].fallback_poster.get_visible())
        self.assertFalse(cards[0].picture.get_visible())
        for number in range(8):
            self.index(f'Extra {number}')
        page.reload(); self.wait(lambda: not page._pending)
        self.assertEqual(len([w for w in children(page) if isinstance(w, ContinueCard)]), 7)
        labels = [w.get_text() for w in children(page) if isinstance(w, Gtk.Label)]
        self.assertIn('Pick Another', labels)
        self.assertEqual(labels.count('Pick Another'), 1)
        self.assertNotIn('Largest Titles', labels)
        self.assertNotIn('Library Runtime', labels)
        self.assertTrue(page.summary.get_text().startswith('All titles: '))

    def test_continue_and_watching_separate_open_and_play_and_filter_finished(self):
        title, _, _ = self.index('Started')
        finale, _, _ = self.index('Finale', position=120000, completed=True)
        save_policy(self.f.repo, finale, ('tv', 'finale'), Policy('custom', '1', True))
        opened, played = [], []
        def open_title(title_id, *_):
            opened.append(title_id)
        home = HomePage(self.f.database, on_open_title=open_title, on_resume_title=played.append)
        watching = WatchingPage(self.f.database, open_title, on_resume=played.append)
        self.pages.extend((home, watching))
        home.reload()
        watching.reload()
        self.wait(lambda: not home._pending and len(watching.records) == 2)
        self.assertEqual(len(home._continue_widgets), 2)
        caught = home._continue_widgets[1]
        self.assertEqual(caught._status_badge.get_text(), "Caught up")
        self.assertEqual(caught.resume.get_tooltip_text(), "Choose episode")
        self.assertEqual(watching.counts["Caught Up"].get_text(), "1")
        self.assertTrue(watching.tabs["In Progress"].get_active())
        self.assertEqual(home._continue_widgets[0].layout, "feature")
        for tile in (home._continue_widgets[0], watching._visible_tiles[('tv', 'started')]):
            opened.clear()
            played.clear()
            tile.open_button.emit('clicked')
            self.assertEqual(opened, [title])
            self.assertFalse(played)
            tile.resume.emit('clicked')
            self.assertEqual(played, [tile.card])
            if tile.layout == "feature":
                self.assertEqual(tile.timestamp.get_text(), "0:30 / 2:00  ·  2 minutes remaining")
            self.assertEqual(tile.caption.get_text(), "Season 1 · Episode 1" if tile.layout == "feature"
                             else "S1 E1 · 0:30 / 2:00")
        watching.tabs["Caught Up"].set_active(True)
        finished = [w for w in children(watching.grid) if isinstance(w, ContinueCard)]
        self.assertEqual([w.card['title_key'] for w in finished], ['finale'])
        self.assertEqual(finished[0].action_content.get_label(), 'Episodes')
        self.assertEqual(finished[0].series_bar.get_fraction(), 1)
        watching.set_search("Started")
        self.assertEqual(watching.counts["Caught Up"].get_text(), "0")
        watching.set_search("Finale")
        self.assertEqual(watching.counts["In Progress"].get_text(), "0")
        watching.list_button.set_active(True)
        self.assertEqual(watching.grid.get_max_children_per_line(), 1)
        row = next(iter(watching._visible_tiles.values()))
        self.assertEqual(row.layout, "listing")
        self.assertEqual(row.series_bar.get_fraction(), 1)
        self.assertEqual(row.series_label.get_text(), "Episodes watched · 1/1 · 100%")
        row.resume.emit("clicked")
        self.assertEqual(opened[-1], finale)
        self.assertEqual(len(played), 1)

    def test_watching_series_meter_sort_and_independent_saved_queue(self):
        title, _, _ = self.index("Running", position=120000, completed=True)
        self.f.repo.set_watching(title, True)
        save_policy(self.f.repo, title, ("tv", "running"), Policy("custom", "1-4", True))
        other, _, _ = self.index("Ended", position=120000, completed=True)
        save_policy(self.f.repo, other, ("tv", "ended"), Policy("custom", "1"))
        page = WatchingPage(self.f.database, lambda *_: None)
        self.pages.append(page)
        page.reload()
        self.wait(lambda: len(page.records) == 2)
        self.assertEqual(page.counts["Caught Up"].get_text(), "0")
        self.assertEqual(page.counts["Finished"].get_text(), "1")
        self.assertEqual(page.counts["Up Next"].get_text(), "1")
        tile = page._visible_tiles[("tv", "running")]
        self.assertFalse(tile.bar.get_visible())
        self.assertEqual(tile.series_bar.get_fraction(), .25)
        self.assertEqual(tile.series_label.get_text(), "Episodes watched · 1/4 · 25%")
        page.show_tab("All")
        page.sort.set_selected(3)
        self.assertEqual(list(page._visible_tiles), [("tv", "ended"), ("tv", "running")])
        page.direction_button.emit("clicked")
        self.assertEqual(list(page._visible_tiles), [("tv", "running"), ("tv", "ended")])
        page.show_tab("Caught Up")
        self.assertEqual(page.content.get_visible_child_name(), "empty")
        page.show_tab("Up Next")
        self.assertEqual(list(page._visible_tiles), [("tv", "running")])

    def test_home_reload_releases_sections(self):
        page = self.home()
        sections = [box.weak_ref() for box in page._section_containers.values()]
        slots = [slot.weak_ref() for slot in page._slots.values()]
        recent = page._recent_row.weak_ref()
        self.assertTrue(sections and slots)
        page.reload()
        self.wait(lambda: not page._pending)
        gc.collect()
        self.assertFalse(any(ref() is not None for ref in sections + slots + [recent]))
        slot = page._slots["recent"]
        for visible in (False, True):
            slot.set_visible(visible)
            self.assertEqual(page._section_containers["recent"].get_visible(), visible)

    def test_home_releases_rotated_and_reloaded_continue_cards(self):
        self.index("First")
        self.index("Second")
        page = self.home()
        self.assertEqual(len(page._continue_widgets), 2)
        before = [tile.weak_ref() for tile in page._continue_widgets]
        before.append(page._feature.get_child().heading.weak_ref())
        page._select_feature(None, 1, True)
        rotated = [tile.weak_ref() for tile in page._continue_widgets]
        rotated.append(page._feature.get_child().heading.weak_ref())
        page.reload()
        self.wait(lambda: not page._pending)
        gc.collect()
        self.assertFalse(any(ref() is not None for ref in before + rotated))

    def test_continue_menu_uses_current_card_after_reload(self):
        self.index("First")
        self.index("Second")
        commands = []
        page = HomePage(self.f.database, on_continue_action=lambda key, card: commands.append((key, card)))
        self.pages.append(page)
        for _ in range(2):
            page.reload()
            self.wait(lambda: not page._pending)
            for tile in page._continue_widgets:
                self.assertIsNotNone(tile._popover)
                restart = next(button for button in children(tile._menu_rows)
                               if isinstance(button, Gtk.Button) and button.get_label() == "Start over")
                restart.emit("clicked")
                self.assertEqual(commands[-1][0], "restart")
                self.assertIs(commands[-1][1], tile.card)
        self.assertEqual(len(commands), 4)

    def test_feature_menu_and_info_follow_manual_rotation(self):
        for name in ("First", "Second"):
            self.index(name)
        opened, saved, watching = [], [], []
        def save(title_id, identity, done):
            saved.append((title_id, identity))
            done(True, None)
        page = HomePage(self.f.database, on_open_title=lambda i, *_: opened.append(i),
                        on_toggle_watching=save, on_open_watching=lambda: watching.append(True))
        self.pages.append(page)
        page.reload()
        self.wait(lambda: not page._pending)
        page._select_feature(None, 1, False)
        hero = page._feature.get_child()
        self.assertIs(hero.heading.get_visible_child(), hero.title)
        self.assertEqual(hero.queue_button.get_label(), "Save for Up Next")
        hero.queue_button.emit("clicked")
        self.assertEqual(saved, [(hero.card["anime_id"], ("tv", hero.card["title_key"]))])
        self.assertEqual(hero.queue_button.get_label(), "Remove from Up Next")
        hero.queue_button.get_next_sibling().emit("clicked")
        self.assertEqual(watching, [True])
        info = next(w for w in children(hero) if isinstance(w, Gtk.Button) and w.has_css_class("feature-info"))
        info.emit("clicked")
        self.assertEqual(opened, [hero.card["anime_id"]])

    def test_hero_navigation_keeps_every_title_once_and_uses_selected_actions(self):
        for i in range(4):
            self.index(f"Episode {i}")
        opened, played, see_all = [], [], []
        page = HomePage(self.f.database, on_open_title=lambda i, *_: opened.append(i),
                        on_resume_title=played.append, on_open_watching=lambda: see_all.append(True))
        self.pages.append(page)
        page.reload()
        self.wait(lambda: not page._pending)
        section = page._slots["continue"]
        def press(label):
            next(w for w in children(section) if isinstance(w, Gtk.Button)
                 and w.get_tooltip_text() == label).emit("clicked")
        for index in (1, 2, 3, 0):
            press("Next title")
            self.assertEqual(page._featured_index, index)
            cards = [w for w in children(section) if isinstance(w, ContinueCard)]
            self.assertEqual(len({w.card["title_key"] for w in cards}), 4)
            self.assertEqual(len(cards), 4)
            hero = next(w for w in cards if w.layout == "feature")
            self.assertIs(hero, page._continue_widgets[index])
            hero.open_button.emit("clicked")
            hero.resume.emit("clicked")
            self.assertEqual(opened[-1], played[-1]["anime_id"])
        press("Previous title")
        self.assertEqual(page._featured_index, 3)
        press("Open Watching")
        self.assertEqual(see_all, [True])

    def test_see_all_resets_filters_and_preserves_manually_saved_membership(self):
        title, _, _ = self.index('Still saved')
        self.f.repo.set_watching(title, True)
        self.index('Another')
        complete, _, _ = self.index('Complete', position=120000, completed=True)
        save_policy(self.f.repo, complete, ('tv', 'complete'), Policy('custom', '1'))
        page = WatchingPage(self.f.database, lambda *_: None)
        self.pages.append(page)
        page.reload()
        self.wait(lambda: len(page.records) == 3)
        self.assertEqual([page.counts[name].get_text() for name in
                          ('In Progress', 'Up Next', 'Finished', 'All')], ['2', '1', '1', '3'])
        page.tabs['Up Next'].set_active(True)
        page.list_button.set_active(True)
        self.assertEqual(set(page._visible_tiles), {('tv', 'still saved')})
        page.set_search('unrelated')
        page.availability_filter.set_selected(2)
        page.library_filter.set_selected(1)
        page.sort.set_selected(1)
        page.progress_filter.set_active(True)
        page.show_continue()
        self.assertEqual(set(page._visible_tiles), {('tv', 'still saved'), ('tv', 'another')})
        self.assertTrue(page.tabs['In Progress'].get_active())
        self.assertTrue(page.list_button.get_active())
        self.assertEqual(page.sort.get_selected(), 0)
        self.assertTrue(self.f.repo.is_watching('tv', 'still saved'))

    def test_home_ignores_old_generation_and_old_filter_results(self):
        callbacks = []
        class Job:
            def cancel(self): return True
            def cancelled(self): return True
        def task(_path, _work, done):
            callbacks.append(done); return Job()
        with patch('seru.ui.home.dashboard_task', side_effect=task):
            page = HomePage(self.f.database); self.pages.append(page)
            page.reload(); old = callbacks[:]
            page.reload()
            for done in old:
                done(None, 'stale error')
            self.assertNotIn('Could not load', ' '.join(w.get_text() for w in children(page) if isinstance(w, Gtk.Label)))
            page._on_recent_filter_changed('tv')
            old_recent = callbacks[-1]
            old_recent(None, 'request failed')
            self.assertIn('Could not load', ' '.join(w.get_text() for w in children(page) if isinstance(w, Gtk.Label)))
            page._on_recent_filter_changed('movies')
            callbacks[-1]([], None)
            old_recent(None, 'stale error')
            self.assertEqual(page._recent_row.note_label.get_text(), 'No titles match these filters')
            self.assertNotIn('Could not load', ' '.join(w.get_text() for w in children(page) if isinstance(w, Gtk.Label)))

    def test_home_overview_failure_uses_summary_error(self):
        callbacks = []
        class Job:
            def cancel(self): return True
            def cancelled(self): return True
        with patch('seru.ui.home.dashboard_task',
                   side_effect=lambda _p, _w, done: (callbacks.append(done), Job())[1]):
            page = HomePage(self.f.database); self.pages.append(page)
            page.reload()
            callbacks[0](None, 'failed')
            self.assertEqual(page.summary.get_text(), 'Could not load the library summary. Use Refresh to retry.')

    def test_continue_does_not_wait_for_slow_favorites_or_artwork(self):
        self.index()
        gate = threading.Event()
        from seru.database.repository import LibraryRepository
        with patch.object(LibraryRepository, 'home_personal_favorites', side_effect=lambda: (gate.wait(5), [])[1]):
            page = HomePage(self.f.database); self.pages.append(page)
            try:
                page.reload()
                self.wait(lambda: page._slots['continue'].get_visible())
                self.assertIn('favorites', page._pending)
            finally:
                gate.set()
                self.wait(lambda: not page._pending)

    def test_watching_progress_filter_sort_and_missing_entries(self):
        entries = {}
        for name, position in [('No Progress', None), ('Selected Only', None), ('Zero Position', 0),
                               ('Older', 30000), ('Newest Missing', 30000)]:
            title, media, path = self.index(name, position)
            entries[name] = (title, media)
            self.f.repo.set_watching(title, True)
            if name == 'Selected Only':
                self.f.repo.set_title_progress(title, media)
            if 'Missing' in name: path.unlink()
        self.f.repo.user_connection.execute("UPDATE title_progress SET updated_at='2026-12-17' WHERE title_key IN ('selected only', 'zero position')")
        self.f.repo.user_connection.execute("UPDATE title_progress SET updated_at='2026-12-16' WHERE title_key='newest missing'")
        self.f.repo.user_connection.execute("UPDATE title_progress SET updated_at='2026-01-01' WHERE title_key='older'")
        self.f.repo.user_connection.commit()
        page = WatchingPage(self.f.database, lambda *_: None); self.pages.append(page)
        page.reload(); self.wait(lambda: page.status.get_text() != 'Loading Watching…')
        page.tabs["All"].set_active(True)
        page.sort.set_selected(2)
        labels = [w.get_text() for w in children(page.grid) if isinstance(w, Gtk.Label)]
        self.assertLess(labels.index('Newest Missing'), labels.index('Older'))
        for title in ('Selected Only', 'Zero Position', 'No Progress'):
            self.assertLess(labels.index('Older'), labels.index(title))
        page.progress_filter.set_active(True)
        self.assertTrue(page.status.get_text().startswith('2 titles'))
        page.availability_filter.set_selected(2)
        self.assertTrue(page.status.get_text().startswith('1 title'))
        self.assertIn('Episode 1 · 0:30 of 2:00 · Files moved or archived', [w.get_text() for w in children(page.grid) if isinstance(w, Gtk.Label)])
        page.set_search('Older')
        self.assertEqual(page.content.get_visible_child_name(), 'empty')

    def test_home_resume_reloads_position_and_never_launches_replaced_file(self):
        title, media, path = self.index(position=30000)
        settings = Settings(self.f.root / 'settings.json')
        settings.data.update(display_name="Tester", watch_changes=False, scan_on_startup=False, probe_metadata=False,
                             libraries={'tv': str(self.f.root / 'tv')})
        with patch('seru.ui.library_detail.run_in_daemon_thread'), patch('seru.ui.library_detail.run_in_pool'):
            window = SeruWindow(settings=settings, database_path=self.f.database)
            self.pages.extend([window.home_page, window.statistics_page, window.watching_page])
            calls = []
            window.detail_page.player_backend = SimpleNamespace(launch=lambda path, **kwargs: calls.append((path, kwargs)))
            try:
                card = self.f.repo.continue_titles()[0]
                self.f.repo.set_title_progress(title, media, position_ms=30000, duration_ms=120000)
                window._resume_home_title(card)
                self.assertEqual((calls[-1][0], calls[-1][1]['resume_ms']), (path, 30000))
                path.write_bytes(b'replaced content')
                window._resume_home_title(card)
                self.assertEqual(len(calls), 1)
                # If a cached ID is reused, resolve the original durable identity instead.
                self.f.repo.connection.execute('DELETE FROM media_files')
                self.f.repo.connection.execute('DELETE FROM episodes')
                self.f.repo.connection.execute('DELETE FROM titles')
                self.f.repo.commit()
                window._resume_home_title(card)
                self.assertEqual(len(calls), 1)
            finally:
                window.global_search_page.cancel()
                window.destroy()

    def test_home_resume_rejects_detail_identity_mismatch(self):
        self.index(position=30000)
        settings = Settings(self.f.root / 'settings.json')
        settings.data.update(display_name="Tester", watch_changes=False, scan_on_startup=False, probe_metadata=False,
                             libraries={'tv': str(self.f.root / 'tv')})
        with patch('seru.ui.library_detail.run_in_daemon_thread'), patch('seru.ui.library_detail.run_in_pool'):
            window = SeruWindow(settings=settings, database_path=self.f.database)
            self.pages.extend([window.home_page, window.statistics_page, window.watching_page])
            card = self.f.repo.continue_titles()[0]
            with patch.object(window, 'show_title',
                              side_effect=lambda *_: setattr(window.detail_page, 'watching_identity', ('movies', 'replacement'))), \
                    patch.object(window.detail_page, '_primary_playback') as resume:
                window._resume_home_title(card)
                resume.assert_not_called()
            window.global_search_page.cancel()
            window.destroy()

    def test_continue_buttons_fit_wrapped_cards_at_large_text(self):
        from seru.ui.home import _install_home_css
        _install_home_css()
        from seru.ui.appearance import apply_appearance
        from seru.presentation.fonts import bundled_fonts
        settings = Gtk.Settings.get_default()
        dpi = settings.get_property('gtk-xft-dpi')
        self.addCleanup(settings.set_property, 'gtk-xft-dpi', dpi)
        self.addCleanup(apply_appearance, {'theme': 'system', 'font': 'cantarell'})
        settings.set_property('gtk-xft-dpi', 96 * 1024 * 3 // 2)
        art = self.f.root / 'bright.svg'
        art.write_text('<svg xmlns="http://www.w3.org/2000/svg" width="3840" height="2160"><rect width="3840" height="2160" fill="white"/></svg>')
        from seru.presentation.watch_state import Action, NextAction
        action = NextAction('continue', '', '', None, Action('continue', 'Continue', {}), (),
                            current_label='Episode 5 of Season 2', progress_matches_current=True)
        card = {'title': 'The Long Journey Home 日本語', 'backdrop_path': str(art), 'next_action': action,
                'progress': {'item_kind': 'episode', 'season_number': 2, 'episode_number': 5,
                             'position_ms': 860000, 'duration_ms': 1420000, 'available': True}}
        for family in bundled_fonts():
            with self.subTest(font=family.key):
                apply_appearance({'theme': 'light', 'font': family.key})
                row = ContinueCard(card, lambda *_: None)
                strip = Gtk.Box(spacing=12)
                strip.append(row)
                strip.append(ContinueCard(card, lambda *_: None))
                scroll = Gtk.ScrolledWindow(hscrollbar_policy=Gtk.PolicyType.EXTERNAL,
                    vscrollbar_policy=Gtk.PolicyType.NEVER, propagate_natural_height=True, child=strip)
                window = Gtk.Window(default_width=500, default_height=100)
                window.set_resizable(False)
                window.set_child(scroll)
                window.present()
                try:
                    self.wait(lambda: row.get_mapped() and row.picture.get_visible())
                    deadline = time.monotonic() + .1
                    while time.monotonic() < deadline:
                        self.pump(); time.sleep(.005)
                    ok, bounds = row.resume.compute_bounds(row.art)
                    self.assertTrue(ok)
                    self.assertGreaterEqual(bounds.get_y(), 0)
                    self.assertLessEqual(bounds.get_y() + bounds.get_height(), row.art.get_height(),
                                         'Wrapped captions must not clip the Resume button')
                    ok, bounds = row.resume.compute_bounds(scroll)
                    self.assertTrue(ok)
                    self.assertLessEqual(bounds.get_y() + bounds.get_height(), scroll.get_height(),
                                         'The horizontal viewport must reserve wrapped card height')
                finally:
                    window.destroy()

    def test_statistics_ignores_stale_result_and_reports_retry(self):
        callbacks = []
        with patch('seru.ui.statistics.dashboard_task', side_effect=lambda _p, _w, done: callbacks.append(done)):
            page = StatisticsPage(self.f.database); self.pages.append(page)
            page.reload(); page.reload()
            callbacks[0](None, 'stale')
            self.assertEqual(page.header.subtitle.get_text(), 'Loading all libraries…')
            callbacks[1](None, 'failed')
            self.assertIn('Use Refresh', page.header.subtitle.get_text())

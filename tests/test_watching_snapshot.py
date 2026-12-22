"""Watching responds to playback changes without rebuilding on every tick."""
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from seru.presentation.watch_state import NextAction
from seru.ui.playback_progress import display_playback_progress
from seru.ui.watching import WatchingPage
from seru.ui.window import SeruWindow


def snapshot(state, identity=None, position=0):
    return SimpleNamespace(state=state, title_ref=identity, position_ms=position)


class WatchingSnapshotTests(unittest.TestCase):
    def test_new_session_loads_once_and_progress_updates_existing_tile(self):
        identity = ('tv', 'example')
        entry = {'snapshot': {'library_type': 'tv', 'title_key': 'example'},
                 'progress': None, 'watch_files': []}
        updates, reloads = [], []
        page = SimpleNamespace(_session_state=snapshot('none'), _window_active=True,
                               _closed=False, _generation=1, records=[entry], _visible_tiles={identity: object()},
                               reload=lambda: reloads.append(True),
                               _update_tile=lambda record, tile: updates.append((record, tile)))
        with patch('seru.ui.watching.next_action', return_value=object()):
            WatchingPage.set_playback_snapshot(page, snapshot('playing', identity))
            self.assertEqual(len(reloads), 1)
            WatchingPage.set_playback_snapshot(page, snapshot('playing', identity, 3000))
            WatchingPage.set_playback_snapshot(page, snapshot('paused', identity, 4000))
            self.assertEqual(len(reloads), 1)
            self.assertEqual(len(updates), 2)
            WatchingPage.set_playback_snapshot(page, snapshot('playing', ('tv', 'other')))
            self.assertEqual(len(reloads), 2)

    def test_window_focus_updates_watching_controls_without_a_reload(self):
        state = snapshot('paused', ('tv', 'example'))
        watching = SimpleNamespace(set_playback_snapshot=Mock())
        window = SimpleNamespace(is_active=lambda: False, playback_backend=SimpleNamespace(snapshot=state),
                                 watching_page=watching)
        SeruWindow._window_active_changed(window)
        watching.set_playback_snapshot.assert_called_once_with(state, window_active=False)

    def test_live_position_requires_matching_title_and_media_file(self):
        file = {'root_path': '/media', 'relative_path': 'example.mkv', 'episode_number': 2}
        action = NextAction('playing', 'In progress', '', 'Playing', None, (), current_file=file)
        saved = {'position_ms': 30_000, 'duration_ms': 120_000}
        live = SimpleNamespace(state='playing', title_ref=['tv', 'example'],
                               media_path='/media/example.mkv', position_ms=60_000,
                               duration_ms=120_000)
        progress, shown_action = display_playback_progress(saved, action, live, ('tv', 'example'))
        self.assertEqual(progress['position_ms'], 60_000)
        self.assertTrue(shown_action.progress_matches_current)
        self.assertEqual(saved['position_ms'], 30_000)
        live.media_path = '/media/other.mkv'
        self.assertEqual(display_playback_progress(saved, action, live, ('tv', 'example')), (saved, action))
        live.media_path = '/media/example.mkv'
        self.assertEqual(display_playback_progress(saved, action, live, ('movies', 'example')), (saved, action))


if __name__ == '__main__':
    unittest.main()

"""Playback events must only update the file that Seru opened."""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from seru.media.player import CelluloidBackend, _ProgressState, _monitor


def change(name, value):
    return {"event": "property-change", "name": name, "data": value}


class ProgressEventsTest(unittest.TestCase):
    def setUp(self):
        self.saved = []
        self.state = _ProgressState(Path('/media/episode.mkv'),
                                    lambda *value: self.saved.append(value), interval=100000)
        # Avoid an immediate interval-triggered write in tests.
        self.state.last_saved = float('inf')

    def test_pause_and_eof_save_position_and_duration(self):
        self.state.event(change('path', '/media/episode.mkv'))
        self.state.event(change('duration', 120.0))
        self.state.event(change('time-pos', 42.25))
        self.state.event(change('pause', True))
        self.assertEqual(self.saved, [(42250, 120000, False)])
        self.state.event(change('time-pos', 119.5))
        self.state.event({'event': 'end-file', 'reason': 'eof'})
        self.assertEqual(self.saved[-1], (119500, 120000, True))

    def test_other_file_never_saves_to_initial_identity(self):
        self.state.event(change('path', '/media/episode.mkv'))
        self.state.event(change('time-pos', 30))
        self.state.event(change('path', '/media/other.mkv'))
        self.state.event(change('time-pos', 99))
        self.state.event({'event': 'end-file', 'reason': 'eof'})
        self.assertEqual(self.saved, [(30000, None, False)])

    def test_path_unloaded_before_eof_keeps_last_sample(self):
        self.state.event(change('path', '/media/episode.mkv'))
        self.state.event(change('duration', 60))
        self.state.event(change('time-pos', 59))
        self.state.event(change('path', None))
        self.state.event({'event': 'end-file', 'reason': 'eof'})
        self.assertEqual(self.saved, [(59000, 60000, False), (59000, 60000, True)])

    def test_duration_after_position_is_saved_on_next_flush(self):
        self.state.event(change('path', '/media/episode.mkv'))
        self.state.event(change('time-pos', 20))
        self.state.flush()
        self.state.event(change('duration', 60))
        self.state.flush()
        self.assertEqual(self.saved, [(20000, None, False), (20000, 60000, False)])

    def test_nonpositive_duration_ignored_and_position_clamped(self):
        self.state.event(change('path', '/media/episode.mkv'))
        self.state.event(change('duration', 0))
        self.state.event(change('time-pos', 61))
        self.state.flush()
        self.state.event(change('duration', 60))
        self.state.flush()
        self.assertEqual(self.saved, [(61000, None, False), (60000, 60000, False)])

    def test_new_file_resets_previous_eof_state(self):
        self.state.event(change('path', '/media/episode.mkv'))
        self.state.event(change('time-pos', 30))
        self.state.event({'event': 'start-file'})
        self.state.event(change('path', '/media/another.mkv'))
        self.state.event(change('time-pos', 59))
        self.state.event({'event': 'end-file', 'reason': 'eof'})
        self.assertEqual(self.saved, [(30000, None, False)])

    def test_invalid_times_are_ignored_and_backward_seek_is_preserved(self):
        self.state.event(change('path', '/media/episode.mkv'))
        for value in (None, -1, float('nan'), float('inf'), True, '42'):
            self.state.event(change('time-pos', value))
        self.state.flush()
        self.assertEqual(self.saved, [])
        self.state.event(change('time-pos', 42))
        self.state.event(change('pause', True))
        self.state.event(change('time-pos', 5))
        self.state.flush()
        self.assertEqual(self.saved, [(42000, None, False), (5000, None, False)])

    def test_failed_save_is_retried(self):
        callback = Mock(side_effect=[RuntimeError('busy'), None])
        state = _ProgressState(Path('/media/episode.mkv'), callback, interval=100000)
        state.last_saved = float('inf')
        state.event(change('path', '/media/episode.mkv'))
        state.event(change('time-pos', 10))
        with self.assertLogs('seru.media.player', level='ERROR'):
            state.flush()
        state.flush()
        self.assertEqual(callback.call_count, 2)

    def test_failed_eof_save_is_retried_after_file_unloads(self):
        callback = Mock(side_effect=[RuntimeError('busy'), None])
        state = _ProgressState(Path('/media/episode.mkv'), callback, interval=100000)
        state.last_saved = float('inf')
        state.event(change('path', '/media/episode.mkv'))
        state.event(change('duration', 60))
        state.event(change('time-pos', 59))
        with self.assertLogs('seru.media.player', level='ERROR'):
            state.event({'event': 'end-file', 'reason': 'eof'})
        state.flush()
        self.assertEqual(callback.call_count, 2)
        self.assertEqual(callback.call_args.args, (59000, 60000, True))


class CelluloidBackendTest(unittest.TestCase):
    @patch('seru.media.player.threading.Thread')
    @patch('seru.media.player.subprocess.Popen')
    def test_monitored_launch_uses_private_socket_and_resume(self, popen, thread):
        callback = Mock()
        with patch('seru.media.player.tempfile.mkdtemp', return_value='/tmp/seru-private'):
            CelluloidBackend().launch(Path('/media/ep 1.mkv'), resume_ms=42000, on_progress=callback)
        args = popen.call_args.args[0]
        self.assertEqual(args, ['celluloid', '--no-existing-session',
                                '--mpv-input-ipc-server=/tmp/seru-private/mpv.sock',
                                '--mpv-start=42.000', '/media/ep 1.mkv'])
        thread.return_value.start.assert_called_once()
        self.assertTrue(thread.call_args.kwargs['daemon'])

    @patch('seru.media.player.subprocess.Popen', side_effect=FileNotFoundError())
    def test_failed_launch_cleans_private_directory(self, _popen):
        with tempfile.TemporaryDirectory() as parent:
            real_mkdtemp = tempfile.mkdtemp
            with patch('seru.media.player.tempfile.mkdtemp', side_effect=lambda **kw: real_mkdtemp(dir=parent)):
                with self.assertRaises(FileNotFoundError):
                    CelluloidBackend().launch(Path('/media/ep.mkv'), on_progress=Mock())
            self.assertEqual(list(Path(parent).iterdir()), [])

    @patch('seru.media.player.socket.socket')
    def test_connection_failure_reports_and_cleans_up(self, socket_class):
        socket_class.return_value.connect.side_effect = OSError('unavailable')
        error = Mock()
        with tempfile.TemporaryDirectory() as parent:
            directory = Path(parent) / 'private'
            directory.mkdir()
            _monitor(directory / 'mpv.sock', directory, Path('/media/ep.mkv'), Mock(), error,
                     connect_timeout=0)
            self.assertFalse(directory.exists())
        error.assert_called_once()

    @patch('seru.media.player.socket.socket')
    def test_event_stream_ignores_bad_lines_and_cleans_up(self, socket_class):
        connection = socket_class.return_value
        connection.recv.side_effect = [
            b'{bad json}\n{"event":"property-change","name":"path","data":"/media/ep.mkv"}\n'
            b'{"event":"property-change","name":"time-pos","data":9}\n'
            b'{"event":"property-change","name":"duration","data":10}\n',
            b'{"event":"end-file","reason":"eof"}\n', b'']
        progress, error = Mock(), Mock()
        with tempfile.TemporaryDirectory() as parent:
            directory = Path(parent) / 'private'
            directory.mkdir()
            with self.assertLogs('seru.media.player', level='WARNING'):
                _monitor(directory / 'mpv.sock', directory, Path('/media/ep.mkv'), progress, error)
            self.assertFalse(directory.exists())
        self.assertEqual(progress.call_args_list[-1].args, (9000, 10000, True))
        error.assert_not_called()
        self.assertEqual(connection.sendall.call_count, 4)
        connection.close.assert_called_once()

    @patch('seru.media.player.socket.socket')
    def test_unexpected_disconnect_reports_and_flushes(self, socket_class):
        connection = socket_class.return_value
        connection.recv.side_effect = [
            b'{"event":"property-change","name":"path","data":"/media/ep.mkv"}\n'
            b'{"event":"property-change","name":"time-pos","data":3}\n', b'']
        progress, error = Mock(), Mock()
        with tempfile.TemporaryDirectory() as parent:
            directory = Path(parent) / 'private'
            directory.mkdir()
            with self.assertLogs('seru.media.player', level='WARNING'):
                _monitor(directory / 'mpv.sock', directory, Path('/media/ep.mkv'), progress, error)
        progress.assert_called_with(3000, None, False)
        error.assert_called_once()


if __name__ == '__main__':
    unittest.main()

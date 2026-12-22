"""Progress is explicit, durable and never inferred from a launch."""
import os
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import sqlite3
import tempfile
import threading
import unittest
from unittest.mock import Mock, patch
from types import SimpleNamespace

from seru.database.repository import LibraryRepository
from seru.database.schema import USER_SCHEMA_VERSION


class ProgressTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='seru-progress-')
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.database = self.root / 'index.db'
        self.repo = LibraryRepository(self.database)
        self.addCleanup(lambda: self.repo.close())

    def index(self, title='Example', library='tv', name='Example S01E01.mkv', number=1):
        path = self.root / library / title / name
        path.parent.mkdir(parents=True, exist_ok=True)
        if not path.exists():
            path.write_bytes(b'fixture media')
        stat = path.stat()
        self.repo.begin_scan(library, self.root / library, library)
        self.repo.save_file(library, str(path.relative_to(self.root / library)), title=title,
                            title_key=title.lower(), season_number=1, episode_number=number,
                            episode_end_number=None, is_movie=library == 'movies',
                            needs_review=False, review_reason=None, file_size=stat.st_size,
                            modified_ns=stat.st_mtime_ns, device_id=stat.st_dev, inode=stat.st_ino,
                            metadata=None, probe_status='pending', probe_error=None, library_type=library)
        self.repo.commit()
        row = self.repo.connection.execute(
            '''SELECT t.title_id,m.media_file_id FROM titles t
               JOIN episodes e ON e.title_id=t.title_id JOIN media_files m ON m.episode_id=e.episode_id
               WHERE t.library_type=? AND t.title_key=? AND m.relative_path=?
               UNION ALL SELECT t.title_id,m.media_file_id FROM titles t
               JOIN movies v ON v.title_id=t.title_id JOIN media_files m ON m.movie_id=v.movie_id
               WHERE t.library_type=? AND t.title_key=? AND m.relative_path=?''',
            (library, title.lower(), str(path.relative_to(self.root / library))) * 2).fetchone()
        return row[0], row[1], path

    @staticmethod
    def token(path):
        s = path.stat()
        return s.st_dev, s.st_ino, s.st_size, s.st_mtime_ns

    def test_selection_and_observed_progress_are_distinct_and_persist(self):
        title, media, path = self.index()
        episode = self.repo.connection.execute('SELECT episode_id FROM episodes WHERE title_id=?', (title,)).fetchone()[0]
        self.repo.record_launch(title, episode, location_id='tv')
        self.assertIsNone(self.repo.title_progress('tv', 'example'))
        self.repo.set_title_progress(title, media, expected_identity=('tv', 'example'),
                                     expected_file=('tv', 'Example/Example S01E01.mkv'))
        result = self.repo.title_progress('tv', 'example')
        self.assertEqual((result['season_number'], result['episode_number']), (1, 1))
        self.assertIsNone(result['position_ms'])
        self.assertFalse(result['completed'])
        self.assertTrue(result['available'])
        self.repo.set_title_progress(title, media, position_ms=23000, duration_ms=60000,
                                     completed=True, expected_token=self.token(path))
        self.repo.close()
        self.repo = LibraryRepository(self.database)
        result = self.repo.title_progress('tv', 'example')
        self.assertEqual((result['position_ms'], result['duration_ms'], result['completed']), (23000, 60000, True))
        self.repo.clear_title_progress('tv', 'example')
        self.assertIsNone(self.repo.title_progress('tv', 'example'))
        self.assertTrue(path.exists())

    def test_launch_history_matches_title_and_media_with_overlapping_item_ids(self):
        series, episode_media, _ = self.index('Series')
        movie_path = self.root / 'tv' / 'Film' / 'Film.mkv'
        movie_path.parent.mkdir(parents=True)
        movie_path.write_bytes(b'movie fixture')
        stat = movie_path.stat()
        self.repo.save_file('tv', 'Film/Film.mkv', title='Film', title_key='film',
                            season_number=None, episode_number=None, episode_end_number=None,
                            is_movie=True, needs_review=False, review_reason=None,
                            file_size=stat.st_size, modified_ns=stat.st_mtime_ns,
                            device_id=stat.st_dev, inode=stat.st_ino, metadata=None,
                            probe_status='pending', probe_error=None, library_type='tv')
        self.repo.commit()
        movie = self.repo.connection.execute(
            'SELECT t.title_id,m.media_file_id,m.movie_id FROM titles t JOIN movies v ON v.title_id=t.title_id '
            'JOIN media_files m ON m.movie_id=v.movie_id WHERE t.title_key=?', ('film',)).fetchone()
        episode_id = self.repo.connection.execute(
            'SELECT episode_id FROM media_files WHERE media_file_id=?', (episode_media,)).fetchone()[0]
        self.assertEqual(episode_id, movie['movie_id'])
        self.repo.record_launch(movie['title_id'], movie['movie_id'], 'tv',
                                media_file_id=movie['media_file_id'], expected_identity=('tv', 'film'))
        self.repo.record_launch(series, episode_id, 'tv', media_file_id=episode_media,
                                expected_identity=('tv', 'series'))
        rows = self.repo.user_connection.execute(
            'SELECT title_key,item_kind,relative_path FROM launch_history ORDER BY rowid').fetchall()
        self.assertEqual([tuple(row) for row in rows],
                         [('film', 'movie', 'Film/Film.mkv'),
                          ('series', 'episode', 'Series/Example S01E01.mkv')])
        for title_id, media_id, identity in ((movie['title_id'], episode_media, ('tv', 'film')),
                                             (movie['title_id'], movie['media_file_id'], ('tv', 'series'))):
            with self.subTest(media_id=media_id, identity=identity), self.assertRaises(ValueError):
                self.repo.record_launch(title_id, episode_id, 'tv', media_file_id=media_id,
                                        expected_identity=identity)
        self.assertEqual(self.repo.user_connection.execute('SELECT COUNT(*) FROM launch_history').fetchone()[0], 2)

    def test_rebuild_rename_and_reclassification_preserve_progress(self):
        title, media, path = self.index()
        self.repo.set_title_progress(title, media, position_ms=1000, duration_ms=10000)
        target = self.root / 'cartoons' / 'Renamed' / 'Renamed S01E01.mkv'
        target.parent.mkdir(parents=True)
        path.rename(target)
        self.repo.close()
        self.database.unlink()
        self.repo = LibraryRepository(self.database)
        other, _, _ = self.index('Other', name='Other S01E01.mkv')
        new_title, new_media, _ = self.index('Renamed', 'cartoons', 'Renamed S01E01.mkv')
        self.assertNotEqual(new_title, title)
        progress = self.repo.title_progress('cartoons', 'renamed')
        self.assertEqual((progress['position_ms'], progress['media_file_id']), (1000, new_media))
        self.assertEqual(self.repo.title_progress('tv', 'example')['progress_id'], progress['progress_id'])

    def test_missing_file_and_ambiguous_hardlinks_are_not_reassigned(self):
        title, media, path = self.index()
        self.repo.set_title_progress(title, media)
        for name in ('First', 'Second'):
            target = self.root / 'cartoons' / name / f'{name} S01E01.mkv'
            target.parent.mkdir(parents=True)
            os.link(path, target)
            self.index(name, 'cartoons', target.name)
        path.unlink()
        self.assertFalse(self.repo.title_progress('tv', 'example')['available'])
        self.assertIsNone(self.repo.title_progress('cartoons', 'first'))
        self.assertIsNone(self.repo.title_progress('cartoons', 'second'))

    def test_movie_and_input_validation(self):
        title, media, path = self.index('Film', 'movies', 'Film.mkv')
        self.repo.set_title_progress(title, media)
        progress = self.repo.title_progress('movies', 'film')
        self.assertEqual(progress['item_kind'], 'movie')
        self.assertIsNotNone(progress['movie_key'])
        for values in ({'position_ms': -1}, {'duration_ms': 0}, {'position_ms': 100, 'duration_ms': 99},
                       {'completed': 1}, {'position_ms': True}):
            with self.subTest(values=values), self.assertRaises(ValueError):
                self.repo.set_title_progress(title, media, **values)

    def test_playback_actions_carry_episode_and_movie_ids_to_dispatch(self):
        from seru.ui.library_detail import AnimeDetailPage
        for name, library in (('Series', 'tv'), ('Film', 'movies')):
            with self.subTest(library=library):
                title, media, path = self.index(name, library, f'{name}.mkv')
                card = self.repo.home_title_card(title)
                action, _watching = self.repo.home_pick_action(card)
                stored = self.repo.connection.execute(
                    'SELECT COALESCE(episode_id,movie_id) FROM media_files WHERE media_file_id=?',
                    (media,)).fetchone()[0]
                self.assertEqual(action.primary.file['episode_id'], stored)
                dispatch = Mock()
                detail = SimpleNamespace(_play_episode=dispatch, _saved_progress=None,
                                         _playback_snapshot=None,
                                         watching_identity=(library, name.lower()))
                detail._play_file = lambda file, **kwargs: AnimeDetailPage._play_file(detail, file, **kwargs)
                AnimeDetailPage._perform_playback_action(detail, action.primary)
                dispatch.assert_called_once_with(None, stored, str(path.relative_to(self.root / library)),
                                                 library, str(self.root / library), media, resume_ms=0, restart=False,
                                                 expected_token=self.token(path))

    def test_resume_ignores_other_title_live_position(self):
        from seru.media.player import PlaybackSnapshot
        from seru.ui.library_detail import AnimeDetailPage
        title, media, path = self.index('Resume')
        self.repo.set_title_progress(title, media, position_ms=48000, duration_ms=120000)
        card = self.repo.home_title_card(title)
        action, _ = self.repo.home_pick_action(card)
        detail = SimpleNamespace(_saved_progress=self.repo.title_progress('tv', 'resume'),
                                 watching_identity=('tv', 'resume'), _play_file=Mock(),
                                 _playback_snapshot=PlaybackSnapshot(
                                     'paused', path, ('tv', 'other'), action.primary.file['episode_id'],
                                     position_ms=80000))
        AnimeDetailPage._perform_playback_action(detail, action.primary)
        detail._play_file.assert_called_once_with(action.primary.file, resume_ms=48000)
        detail._playback_snapshot = PlaybackSnapshot(
            'paused', path, ('tv', 'resume'), action.primary.file['episode_id'], position_ms=0)
        AnimeDetailPage._perform_playback_action(detail, action.primary)
        self.assertEqual(detail._play_file.call_args.kwargs['resume_ms'], 0)

    def test_stale_playback_callback_cannot_write_replaced_or_reused_item(self):
        title, media, path = self.index()
        token = self.token(path)
        path.unlink()
        path.write_bytes(b'different file contents')
        for kwargs in ({'expected_identity': ('movies', 'other')},
                       {'expected_file': ('tv', 'wrong.mkv')}, {'expected_token': token}):
            with self.subTest(kwargs=kwargs), self.assertRaises(ValueError):
                self.repo.set_title_progress(title, media, position_ms=4000, **kwargs)
        self.assertIsNone(self.repo.title_progress('tv', 'example'))

    def test_two_first_saves_use_one_progress_identity(self):
        from seru.database.progress import ProgressRepositoryMixin
        title, media, _ = self.index()
        barrier = threading.Barrier(2)
        original = ProgressRepositoryMixin._progress_resolve

        def synchronized_resolve(repo, identity, files):
            result = original(repo, identity, files)
            barrier.wait(timeout=5)
            return result

        def save(position):
            repo = LibraryRepository(self.database)
            try:
                repo.set_title_progress(title, media, position_ms=position, duration_ms=10000)
            finally:
                repo.close()

        with patch.object(ProgressRepositoryMixin, '_progress_resolve', autospec=True,
                          side_effect=synchronized_resolve):
            with ThreadPoolExecutor(max_workers=2) as pool:
                list(pool.map(save, (1000, 2000)))
        progress = self.repo.title_progress('tv', 'example')
        self.assertIn(progress['position_ms'], (1000, 2000))
        history, = self.repo.episode_history('tv', 'example')
        self.assertEqual(history['position_ms'], progress['position_ms'])
        self.assertEqual(self.repo.user_connection.execute('SELECT count(*) FROM title_progress').fetchone()[0], 1)
        self.assertEqual(self.repo.user_connection.execute('SELECT count(*) FROM title_progress_aliases').fetchone()[0], 1)

    def test_regular_playback_save_stats_only_current_file(self):
        title, media, _ = self.index()
        self.index(name='Example S01E02.mkv', number=2)
        self.repo.set_title_progress(title, media)
        with patch.object(self.repo, '_watching_token', wraps=self.repo._watching_token) as token:
            self.repo.set_title_progress(title, media, position_ms=1000, duration_ms=10000)
            self.assertEqual(token.call_count, 1)

    def test_version_five_upgrade_retains_existing_user_data(self):
        title, _, _ = self.index()
        self.repo.set_favorite(title, True)
        self.repo.close()
        with sqlite3.connect(self.root / 'user.db') as connection:
            for table in ('title_progress_files', 'title_progress_aliases', 'title_progress'):
                connection.execute(f'DROP TABLE {table}')
            connection.execute('PRAGMA user_version=5')
        self.repo = LibraryRepository(self.database)
        self.assertEqual(self.repo.user_connection.execute('PRAGMA user_version').fetchone()[0], USER_SCHEMA_VERSION)
        self.assertTrue(self.repo.is_favorite('tv', 'example'))
        self.assertIsNone(self.repo.title_progress('tv', 'example'))
        self.assertEqual(len(list(self.root.glob('user.db.backup-*'))), 1)


if __name__ == '__main__':
    unittest.main()

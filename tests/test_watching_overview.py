"""The Watching overview extends Home's Continue without changing saved lists."""
from types import SimpleNamespace
import unittest

import test_progress as fixture


class WatchingOverviewTests(unittest.TestCase):
    def setUp(self):
        self.fixture = fixture.ProgressTests()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.repo = self.fixture.repo

    def add(self, name, library='tv', *, position=31000):
        title, media, path = self.fixture.index(name, library, f'{name}.mkv')
        if position is not None:
            self.repo.set_title_progress(title, media, position_ms=position, duration_ms=120000)
        return title, media, path

    @staticmethod
    def identity(entry):
        card = entry['card'] or entry['snapshot']
        return card['library_type'], card['title_key']

    def test_all_continue_items_appear_in_order_without_manual_membership(self):
        for number in range(10):
            self.add(f'Title {number}')
            self.repo.user_connection.execute(
                'UPDATE title_progress SET updated_at=? WHERE title_key=?',
                (f'2026-12-{number + 1:02d} 12:00:00', f'title {number}'))
            self.repo.user_connection.commit()

        limited = self.repo.continue_titles()
        unlimited = self.repo.continue_titles(None)
        entries = self.repo.watching_overview()
        self.assertEqual(len(limited), 7)
        self.assertEqual(len(unlimited), 10)
        self.assertEqual([self.identity(entry) for entry in entries],
                         [(card['library_type'], card['title_key']) for card in unlimited])
        self.assertTrue(all(entry['automatic'] for entry in entries))
        self.assertTrue(all(entry['watching_id'] is None for entry in entries))
        self.assertTrue(all(entry['next_action'].kind == 'continue' for entry in entries))
        self.assertEqual(self.repo.watching_entries(), [])
        self.assertEqual(self.repo.continue_titles(0), [])

    def test_finished_movie_and_series_are_kept_once_outside_continue(self):
        title, _, path = self.add('Movie', 'movies', position=114000)
        self.repo.set_watching(title, True)
        self.add('Finale', position=120000)
        self.add('Started')
        self.assertEqual([c['title_key'] for c in self.repo.continue_titles()], ['started'])
        self.assertEqual(self.repo.up_next_titles(), [])
        finished = [e for e in self.repo.watching_overview() if e['next_action'].kind == 'finished']
        self.assertCountEqual([self.identity(e) for e in finished], [('movies', 'movie'), ('tv', 'finale')])
        self.assertEqual(sum(bool(e['watching_id']) for e in finished), 1)
        playing = SimpleNamespace(state='playing', media_path=path, title_ref=('movies', 'movie'))
        self.assertEqual(self.repo.continue_titles(session_state=playing)[0]['next_action'].kind, 'playing')

    def test_saved_entries_are_merged_and_up_next_is_preserved(self):
        started, _, _ = self.add('Started')
        unplayed, _, _ = self.add('Unplayed', position=None)
        missing, _, missing_path = self.add('Missing', position=None)
        for title in (started, unplayed, missing):
            self.repo.set_watching(title, True)
        before = {self.identity(e): e['watching_id'] for e in self.repo.watching_entries()}
        missing_path.unlink()

        entries = self.repo.watching_overview()
        by_identity = {self.identity(entry): entry for entry in entries}
        self.assertEqual(len(entries), 3)
        self.assertEqual(self.identity(entries[0]), ('tv', 'started'))
        self.assertEqual({key: entry['watching_id'] for key, entry in by_identity.items()}, before)
        self.assertTrue(by_identity[('tv', 'started')]['automatic'])
        self.assertFalse(by_identity[('tv', 'missing')]['available'])
        self.assertIsNone(by_identity[('tv', 'missing')]['card'])
        self.assertEqual([card['title_key'] for card in self.repo.up_next_titles()], ['unplayed'])
        self.assertEqual(self.repo.user_connection.execute('SELECT COUNT(*) FROM watching').fetchone()[0], 3)

    def test_equal_names_in_different_libraries_remain_distinct(self):
        movie, _, _ = self.add('Shared', 'movies')
        self.add('Shared', 'tv')
        self.repo.set_watching(movie, True)
        entries = self.repo.watching_overview()
        self.assertEqual({self.identity(entry) for entry in entries},
                         {('movies', 'shared'), ('tv', 'shared')})
        self.assertEqual(len(entries), 2)
        self.assertEqual(sum(entry['watching_id'] is not None for entry in entries), 1)

    def test_active_playback_is_shown_even_before_progress_is_saved(self):
        _, _, path = self.add('Live', position=None)
        snapshot = SimpleNamespace(title_ref=('tv', 'live'), media_path=path,
                                   state='playing', position_ms=1000, duration_ms=120000)
        entries = self.repo.watching_overview(session_state=snapshot)
        self.assertEqual([self.identity(entry) for entry in entries], [('tv', 'live')])
        self.assertEqual(entries[0]['next_action'].kind, 'playing')
        self.assertEqual(self.repo.watching_entries(), [])

    def test_paused_action_respects_window_activity(self):
        _, _, path = self.add('Paused', position=None)
        snapshot = SimpleNamespace(title_ref=('tv', 'paused'), media_path=path,
                                   state='paused', position_ms=1000, duration_ms=120000)
        active = self.repo.watching_overview(session_state=snapshot, window_active=True)[0]
        inactive = self.repo.watching_overview(session_state=snapshot, window_active=False)[0]
        self.assertEqual(active['next_action'].kind, 'paused')
        self.assertEqual(active['next_action'].primary.kind, 'resume')
        self.assertEqual(inactive['next_action'].kind, 'paused')
        self.assertIsNone(inactive['next_action'].primary)


if __name__ == '__main__':
    unittest.main()

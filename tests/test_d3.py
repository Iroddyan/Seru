"""D3 saved-item eligibility and all-library statistics use isolated databases."""
import os
import unittest
import test_progress as fixture


class DashboardDataTests(unittest.TestCase):
    def setUp(self):
        self.fixture = fixture.ProgressTests()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.repo = self.fixture.repo

    def save(self, name, library='tv', **values):
        title, media, path = self.fixture.index(name, library, f'{name}.mkv')
        self.repo.set_title_progress(title, media, **values)
        return title, media, path

    def test_continue_without_watching_orders_only_incomplete_observed_items(self):
        self.assertEqual(self.repo.continue_titles(), [])
        self.save('Selection')
        self.save('Zero', position_ms=0)
        self.save('Completed', position_ms=60000, duration_ms=60000, completed=True)
        self.save('Episode', position_ms=31000, duration_ms=60000)
        self.save('Film', 'movies', position_ms=32000, duration_ms=60000)
        self.repo.user_connection.execute("UPDATE title_progress SET updated_at='2026-12-17 12:00:00' WHERE title_key='film'")
        self.repo.user_connection.execute("UPDATE title_progress SET updated_at='2026-12-16 12:00:00' WHERE title_key='episode'")
        self.repo.user_connection.execute("UPDATE title_progress SET updated_at='2026-12-15 12:00:00' WHERE title_key='completed'")
        self.repo.user_connection.commit()
        self.assertEqual(self.repo.watching_entries(), [])
        cards = self.repo.continue_titles()
        self.assertEqual([card['title_key'] for card in cards], ['film', 'episode'])
        self.assertEqual(cards[0]['progress']['item_kind'], 'movie')
        self.assertEqual(cards[1]['progress']['item_kind'], 'episode')
        self.assertEqual(self.repo.watching_overview()[-1]['next_action'].kind, 'finished')
        self.assertEqual(len(self.repo.continue_titles(1)), 1)
        self.assertEqual(self.repo.continue_titles(0), [])

    def test_continue_excludes_missing_replaced_and_ambiguous_files(self):
        _, _, missing = self.save('Missing', position_ms=500)
        missing.unlink()
        _, _, replaced = self.save('Replaced', position_ms=500)
        replaced.write_bytes(b'changed content')
        _, _, original = self.save('Ambiguous', position_ms=500)
        duplicate = original.with_name('Second copy.mkv')
        os.link(original, duplicate)
        self.fixture.index('Ambiguous', 'tv', duplicate.name)
        self.save('Available', position_ms=30000)
        self.assertEqual([c['title_key'] for c in self.repo.continue_titles()], ['available'])

    def test_statistics_all_sides_deduplicate_titles_and_use_measured_runtime(self):
        import test_watching as watching
        f = watching.WatchingTests(); f.setUp()
        self.addCleanup(f.doCleanups)
        title, _ = f.index('Shared')
        f.index('Shared', side='unwatched:tv:fixture')
        f.index('Only Unwatched', library='movies', side='unwatched:movies:fixture', relative='Film.mkv')
        f.repo.connection.execute('UPDATE media_files SET duration_seconds=60')
        f.repo.connection.execute("UPDATE media_files SET discovered_at='2026-11-01 00:00:00'")
        f.repo.commit()
        f.repo.set_watching(title, True)
        data = f.repo.statistics_dashboard()
        self.assertEqual(data['all']['titles'], 2)
        self.assertEqual(data['library']['titles'], 1)
        self.assertEqual(data['downloads']['titles'], 2)
        storage = data['storage']
        self.assertEqual(set(storage['downloads_by_library']), {'tv', 'movies'})
        self.assertEqual(sum(storage['downloads_by_library'].values()), data['downloads']['size'])
        self.assertEqual(sum(storage['libraries'].values()) + storage['downloads'], data['all']['size'])
        self.assertEqual(data['all']['seconds'], 180)
        self.assertEqual(data['all']['timed_files'], 3)
        self.assertEqual(data['months'], [('2026-11', 2)])
        self.assertEqual(data['watching'], {'members': 1, 'in_progress': 0, 'completed_items': 0})
        largest = f.repo.home_largest_titles()
        self.assertEqual(sum(c['total_size'] for c in largest), data['all']['size'])

    def test_unwatched_only_statistics_are_not_empty_and_progress_is_not_time_watched(self):
        import test_watching as watching
        f = watching.WatchingTests(); f.setUp()
        self.addCleanup(f.doCleanups)
        title, path = f.index('Unwatched', side='unwatched:tv:fixture')
        media = f.repo.connection.execute('SELECT media_file_id FROM media_files').fetchone()[0]
        f.repo.set_title_progress(title, media, position_ms=1000, duration_ms=5000)
        path.unlink()
        data = f.repo.statistics_dashboard()
        self.assertEqual((data['all']['titles'], data['library']['titles'], data['downloads']['titles']), (1, 0, 1))
        self.assertEqual(data['all']['seconds'], 0)
        self.assertEqual(data['watching']['in_progress'], 1)
        self.assertEqual(f.repo.continue_titles(), [])


if __name__ == '__main__':
    unittest.main()

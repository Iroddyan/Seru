"""Ranked Home matches use only cached local data and respect saved progress."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from seru import favorites as favorite_store
from seru.database.repository import LibraryRepository


class TasteRepository(LibraryRepository):
    pass


class RankedRecommendationsTests(unittest.TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory(prefix='seru-ranked-recommendations-')
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.repo = TasteRepository(self.root / 'index.db')
        self.addCleanup(self.repo.close)
        self.entries = [{'rank': 1, 'title': 'Seed', 'aliases': ['Ranked Alias']}]
        self.real_uncached = favorite_store.favorites.__wrapped__
        favorite_patch = patch.object(favorite_store.favorites, '__wrapped__',
                                      side_effect=lambda: self.entries)
        favorite_patch.start()
        self.addCleanup(favorite_patch.stop)

    def add(self, name, side='downloads', *, genres=None, studios=None, library='movies', is_movie=True):
        location = library if side == 'watched' else f'unwatched:{library}:fixture'
        self.repo.begin_scan(location, self.root / location, library)
        self.repo.save_file(location, f'{name}.mkv', title=name, title_key=name.lower(),
                            season_number=None if is_movie else 1, episode_number=None if is_movie else 1,
                            episode_end_number=None, is_movie=is_movie, needs_review=False, review_reason=None,
                            file_size=100, modified_ns=1, device_id=None, inode=None,
                            metadata=None, probe_status='pending', probe_error=None,
                            library_type=library)
        self.repo.commit()
        title_id = self.repo.connection.execute('SELECT title_id FROM titles WHERE library_type=? AND title_key=?',
                                                (library, name.lower())).fetchone()[0]
        if genres is not None or studios is not None:
            self.repo.cache_metadata('tmdb', name, json.dumps({'genres': genres or [],
                                                                'production_companies': [
                                                                    {'name': studio} for studio in studios or []]}))
            self.repo.set_metadata_match(library, name.lower(), 'tmdb', name)
        return title_id

    def progress(self, name, position, completed=0, kind='movie'):
        self.repo.user_connection.execute(
            'INSERT INTO title_progress(progress_id,library_type,title_key,item_kind,position_ms,completed) '
            'VALUES(?,?,?,?,?,?)', (name, 'movies', name.lower(), kind, position, completed))
        self.repo.user_connection.execute(
            'INSERT INTO title_progress_aliases(library_type,title_key,progress_id) VALUES(?,?,?)',
            ('movies', name.lower(), name))
        self.repo.user_connection.commit()

    def test_local_scoring_exclusions_alias_and_progress(self):
        self.add('Seed', 'watched', genres=['Science Fiction'], studios=['Studio'])
        self.add('Ranked Alias', genres=['Sci-Fi'])
        self.add('Best', genres=['Sci-Fi & Fantasy'], studios=['studio'])
        self.add('Weak', genres=['Sci-Fi'])
        self.add('In Progress', genres=['Sci-Fi'])
        self.progress('In Progress', 1000)
        self.add('Selected', genres=['Sci-Fi'])
        self.progress('Selected', None)
        self.add('Zero', genres=['Sci-Fi'])
        self.progress('Zero', 0)
        watching = self.add('Watching', genres=['Sci-Fi'])
        self.repo.set_watching(watching, True)
        self.add('Watched Only', 'watched', genres=['Sci-Fi'])
        before = self.repo.user_connection.total_changes
        with patch('socket.socket', side_effect=AssertionError('network access')):
            matches = self.repo.home_ranked_recommendations()
        self.assertEqual([match['card']['title'] for match in matches],
                         ['Best', 'Selected', 'Watching', 'Weak', 'Zero'])
        self.assertEqual(matches[0]['matched_favorite'], 'Seed')
        self.assertEqual(matches[0]['score'], 2)
        self.assertEqual(self.repo.user_connection.total_changes, before)
        self.assertIsNone(self.repo._favorites_snapshot)

    def test_progress_aliases_exclude_both_sides_without_cross_library_false_matches(self):
        self.add('Seed', 'watched', genres=['Drama'])
        self.add('Both', 'watched', genres=['Drama'])
        self.add('Both', 'downloads', genres=['Drama'])
        self.progress('Both', 1000)
        self.add('Shared', genres=['Drama'], library='movies')
        self.add('Shared', genres=['Drama'], library='tv')
        self.add('Shared', genres=['Drama'], library='anime')
        self.progress('Shared', 2000)
        self.repo.user_connection.execute(
            'INSERT INTO title_progress_aliases(library_type,title_key,progress_id) VALUES(?,?,?)',
            ('tv', 'shared', 'Shared'))
        self.repo.user_connection.commit()
        self.add('Malformed', genres=['Drama'])
        self.repo.cache_metadata('tmdb', 'Malformed', '{broken')
        self.add('Orphan', genres=['Drama'])
        self.repo.user_connection.execute(
            'INSERT INTO title_progress(progress_id,library_type,title_key,item_kind,position_ms,completed) '
            'VALUES(?,?,?,?,?,?)', ('orphan', 'movies', 'orphan', 'movie', 1000, 0))
        self.repo.user_connection.commit()
        matches = self.repo.home_ranked_recommendations()
        self.assertEqual([(match['card']['library_type'], match['card']['title_key'])
                          for match in matches], [('anime', 'shared')])

    def test_each_generation_uses_a_fresh_disk_read_even_if_the_cache_is_stale(self):
        self.add('Seed', 'watched', genres=['Comedy'])
        self.add('Other', 'watched', genres=['Drama'])
        self.add('Comedy Match', genres=['Comedy'])
        self.add('Drama Match', genres=['Drama'])
        data = self.root / 'favorite-data'
        data.mkdir()
        ranking = data / 'ranking.json'
        ranking.write_text(json.dumps({'favorites': [{'rank': 1, 'title': 'Seed'}]}))
        favorite_store.favorites.cache_clear()
        self.addCleanup(favorite_store.favorites.cache_clear)
        with patch.object(favorite_store, '_LEGACY_FAVORITES_PATH', self.root / 'ranking.json'), \
             patch.object(favorite_store, '_user_data_dir', return_value=data), \
             patch.object(favorite_store.favorites, '__wrapped__', self.real_uncached):
            self.assertEqual(favorite_store.favorites()[0]['title'], 'Seed')
            first = self.repo.home_ranked_recommendations()
            self.assertEqual([item['card']['title'] for item in first], ['Comedy Match'])
            ranking.write_text(json.dumps({'favorites': [{'rank': 1, 'title': 'Other'}]}))
            self.assertEqual(favorite_store.favorites()[0]['title'], 'Seed')
            second = self.repo.home_ranked_recommendations()
            self.assertEqual([item['card']['title'] for item in second], ['Drama Match'])

    def test_moved_progress_fingerprints_are_excluded_without_alias_mutation(self):
        self.add('Seed', 'watched', genres=['Drama'])
        self.add('Moved', genres=['Drama'])
        self.add('Moved Primary', genres=['Drama'])
        self.add('Different File', genres=['Drama'])
        for name, token in [('Moved', (11, 22, 100, 44)),
                            ('Moved Primary', (21, 22, 100, 44)),
                            ('Different File', (11, 22, 100, 45))]:
            self.repo.connection.execute(
                'UPDATE media_files SET device_id=?,inode=?,file_size=?,modified_ns=? WHERE relative_path=?',
                (*token, f'{name}.mkv'))
        self.repo.connection.commit()
        self.progress('Old Name', 1000)
        self.repo.user_connection.execute(
            'INSERT INTO title_progress_files(progress_id,device_id,inode,file_size,modified_ns) '
            'VALUES(?,?,?,?,?)', ('Old Name', 11, 22, 100, 44))
        self.repo.user_connection.execute(
            'INSERT INTO title_progress(progress_id,library_type,title_key,item_kind,position_ms,completed,'
            'item_device_id,item_inode,item_file_size,item_modified_ns) VALUES(?,?,?,?,?,?,?,?,?,?)',
            ('old-primary', 'movies', 'old primary', 'movie', 1000, 0, 21, 22, 100, 44))
        self.repo.user_connection.commit()
        changes = self.repo.user_connection.total_changes
        aliases = list(self.repo.user_connection.execute('SELECT * FROM title_progress_aliases'))
        with patch('socket.socket', side_effect=AssertionError('network access')):
            matches = self.repo.home_ranked_recommendations()
        self.assertEqual([match['card']['title'] for match in matches], ['Different File'])
        self.assertEqual(self.repo.user_connection.total_changes, changes)
        self.assertEqual(list(self.repo.user_connection.execute('SELECT * FROM title_progress_aliases')), aliases)

    def test_a_finished_episode_excludes_its_series_not_just_incomplete_progress(self):
        self.add('Seed', 'watched', genres=['Drama'])
        self.add('Finished Episode', genres=['Drama'], is_movie=False)
        self.progress('Finished Episode', 0, completed=1, kind='episode')
        self.add('Unstarted Episode', genres=['Drama'], is_movie=False)
        self.progress('Unstarted Episode', 0, kind='episode')
        matches = self.repo.home_ranked_recommendations()
        self.assertEqual([match['card']['title'] for match in matches], ['Unstarted Episode'])

    def test_no_cached_features_or_no_overlap_returns_empty_and_override_applies(self):
        self.add('Seed', 'watched', genres=['Comedy'])
        self.add('Candidate', genres=['Drama'])
        self.assertEqual(self.repo.home_ranked_recommendations(), [])
        self.repo.cache_metadata('tmdb', 'replacement', json.dumps({'genres': ['Drama']}))
        self.repo.set_metadata_override('movies', 'seed', 'tmdb', 'replacement')
        self.assertEqual(self.repo.home_ranked_recommendations()[0]['card']['title'], 'Candidate')
        self.repo.cache_metadata('tmdb', 'replacement', 'malformed')
        self.assertEqual(self.repo.home_ranked_recommendations(), [])
        self.entries.clear()
        self.assertEqual(self.repo.home_ranked_recommendations(), [])

    def test_limit_and_snapshot_restoration(self):
        self.add('Seed', 'watched', genres=['Drama'])
        for i in range(16):
            self.add(f'Match {i:02}', genres=['Drama'])
        from seru.presentation.favorites_snapshot import FavoriteSnapshot
        prior = FavoriteSnapshot.from_entries([{'rank': 5, 'title': 'Earlier'}])
        self.repo.set_favorites_snapshot(prior)
        matches = self.repo.home_ranked_recommendations(limit=100)
        self.assertEqual(len(matches), 12)
        self.assertEqual(matches[0]['card']['title'], 'Match 00')
        self.assertIs(self.repo._favorites_snapshot, prior)


if __name__ == '__main__':
    unittest.main()

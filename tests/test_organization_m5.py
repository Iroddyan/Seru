"""Temporary-file safety checks for reviewed organization and recovery."""
import errno
import json
import os
import sqlite3
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from seru.library import organizer


class OrganizationSafetyTests(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name)
        self.root = self.base / 'library'
        self.root.mkdir()
        self.env = patch.dict(os.environ, {'XDG_DATA_HOME': str(self.base / 'data')})
        self.env.start()
        self.addCleanup(self.env.stop)

    def action(self, name='one'):
        source = self.root / f'{name}.mkv'
        source.write_bytes(name.encode())
        return organizer.FileAction(source, self.root / 'Sorted' / f'{name}.mkv', organizer._identity(source))

    def apply(self, *actions):
        return organizer.apply_plan(organizer.OrganizationPlan(list(actions), []), self.root)

    def test_atomic_conflict_preserves_both_files_and_other_actions(self):
        one, two = self.action(), self.action('two')
        move = organizer._move_no_replace
        def compete(source, dest):
            if source == one.source:
                dest.write_bytes(b'new occupant')
            move(source, dest)
        with patch.object(organizer, '_move_no_replace', side_effect=compete):
            manifest, errors = self.apply(one, two)
        self.assertEqual(len(errors), 1)
        self.assertEqual(one.source.read_bytes(), b'one')
        self.assertEqual(one.destination.read_bytes(), b'new occupant')
        self.assertEqual(two.destination.read_bytes(), b'two')
        self.assertEqual(organizer.manifest_outcomes(manifest),
                         {'moved': 1, 'failed': 1, 'pending': 0, 'uncertain': 0, 'undone': 0})
        self.assertEqual(organizer.undo_manifest(manifest), [])
        self.assertEqual(organizer.manifest_outcomes(manifest)['undone'], 1)
        self.assertEqual(two.source.read_bytes(), b'two')
        self.assertEqual(one.destination.read_bytes(), b'new occupant')

    def test_interrupted_apply_and_undo_recover_from_durable_intent(self):
        action = self.action()
        append = organizer._append
        def interrupted_apply(journal, row):
            if row.get('status') == 'complete':
                raise organizer.JournalError('simulated crash')
            append(journal, row)
        with patch.object(organizer, '_append', side_effect=interrupted_apply):
            manifest, errors = self.apply(action)
        self.assertTrue(errors)
        self.assertFalse(action.source.exists())
        self.assertTrue(action.destination.exists())
        self.assertEqual(organizer.manifest_outcomes(manifest)['uncertain'], 1)
        def interrupted_undo(journal, row):
            if row.get('status') == 'undone':
                raise organizer.JournalError('simulated crash')
            append(journal, row)
        with patch.object(organizer, '_append', side_effect=interrupted_undo):
            self.assertTrue(organizer.undo_manifest(manifest))
        self.assertTrue(action.source.exists())
        self.assertEqual(organizer.undo_manifest(manifest), [])
        self.assertEqual(organizer.undo_manifest(manifest), [])
        self.assertEqual(action.source.read_bytes(), b'one')

    def test_undo_blocks_conflicts_and_preserves_replacement(self):
        one, two = self.action(), self.action('two')
        manifest, errors = self.apply(one, two)
        self.assertEqual(errors, [])
        one.source.write_bytes(b'occupant')
        errors = organizer.undo_manifest(manifest)
        self.assertEqual(len(errors), 1)
        self.assertEqual(one.source.read_bytes(), b'occupant')
        self.assertEqual(one.destination.read_bytes(), b'one')
        self.assertEqual(two.source.read_bytes(), b'two')
        one.source.unlink()
        self.assertEqual(organizer.undo_manifest(manifest), [])
        self.assertEqual(one.source.read_bytes(), b'one')

    def test_replaced_moved_file_is_not_undone(self):
        action = self.action()
        manifest, errors = self.apply(action)
        self.assertEqual(errors, [])
        replacement = self.root / 'replacement'
        replacement.write_bytes(b'unrelated')
        replacement.replace(action.destination)
        self.assertTrue(organizer.undo_manifest(manifest))
        self.assertFalse(action.source.exists())
        self.assertEqual(action.destination.read_bytes(), b'unrelated')

    def test_changed_source_and_unbound_plan_are_not_applied(self):
        changed = self.action()
        changed.source.write_bytes(b'changed since preview')
        unbound = self.action('unbound')
        unbound = organizer.FileAction(unbound.source, unbound.destination)
        manifest, errors = self.apply(changed, unbound)
        self.assertEqual(len(errors), 2)
        self.assertEqual(changed.source.read_bytes(), b'changed since preview')
        self.assertTrue(unbound.source.exists())
        self.assertFalse(changed.destination.exists())
        self.assertFalse(unbound.destination.exists())
        self.assertEqual(organizer.undo_manifest(manifest), [])

    def test_cross_device_is_reported_without_copy_or_delete(self):
        action = self.action()
        with patch.object(organizer, '_move_no_replace', side_effect=OSError(errno.EXDEV, 'Cross-device link')):
            manifest, errors = self.apply(action)
        self.assertTrue(errors)
        self.assertEqual(action.source.read_bytes(), b'one')
        self.assertFalse(action.destination.exists())
        self.assertEqual(organizer.undo_manifest(manifest), [])

    def test_torn_last_journal_row_is_recovered(self):
        action = self.action()
        manifest, errors = self.apply(action)
        self.assertEqual(errors, [])
        with manifest.open('ab') as journal:
            journal.write(b'{"status":')
        self.assertEqual(organizer.undo_manifest(manifest), [])
        self.assertTrue(action.source.exists())
        for line in manifest.read_text().splitlines():
            json.loads(line)

    def test_destination_symlink_outside_root_is_rejected(self):
        action = self.action()
        outside = self.base / 'outside'
        outside.mkdir()
        (self.root / 'Sorted').symlink_to(outside, target_is_directory=True)
        manifest, errors = self.apply(action)
        self.assertTrue(errors)
        self.assertTrue(action.source.exists())
        self.assertEqual(list(outside.iterdir()), [])
        self.assertEqual(organizer.undo_manifest(manifest), [])

    def test_plan_uses_explicit_correction_for_loose_file(self):
        from seru.database.corrections import _TABLE
        connection = sqlite3.connect(':memory:')
        connection.row_factory = sqlite3.Row
        self.addCleanup(connection.close)
        connection.execute(_TABLE)
        source = self.root / 'ambiguous.mkv'
        source.write_bytes(b'video')
        info = source.stat()
        connection.execute("""INSERT INTO file_corrections(location_id,root_path,relative_path,
            device_id,inode,file_size,modified_ns,title,item_kind,season_number,episode_number)
            VALUES(?,?,?,?,?,?,?,?,?,?,?)""", ('loc', str(self.root), source.name, info.st_dev,
            info.st_ino, info.st_size, info.st_mtime_ns, 'Reviewed Show', 'episode', 2, 3))
        class Repo:
            user_connection = connection
            def existing_file(self, *_):
                return {'probe_status': 'ok', 'height': 1080, 'video_codec': 'h264', 'audio_codec': 'aac'}
        plan = organizer.build_plan(Repo(), self.root, 'tv', 'loc')
        self.assertEqual(len(plan.actions), 1)
        self.assertIn('Reviewed Show - S02E003', plan.actions[0].destination.name)
        connection.execute("UPDATE file_corrections SET season_number=0")
        plan = organizer.build_plan(Repo(), self.root, 'tv', 'loc')
        self.assertIn('Season 00', str(plan.actions[0].destination))
        self.assertIn('S00E003', plan.actions[0].destination.name)
        connection.execute("UPDATE file_corrections SET title='Bleach',season_number=NULL")
        anime = organizer.build_plan(Repo(), self.root, 'anime', 'loc')
        self.assertIn(' - E003', anime.actions[0].destination.name)
        tv = organizer.build_plan(Repo(), self.root, 'tv', 'loc')
        self.assertIn('S01E003', tv.actions[0].destination.name)
        source.write_bytes(b'changed')
        plan = organizer.build_plan(Repo(), self.root, 'tv', 'loc')
        self.assertEqual(plan.actions, [])
        self.assertTrue(plan.skipped)

    def test_plan_uses_library_parser_and_conservative_movie_titles(self):
        class Repo:
            user_connection = sqlite3.connect(':memory:')
            def existing_file(self, *_):
                return {'probe_status': 'ok', 'height': 1080, 'video_codec': 'h264', 'audio_codec': 'aac'}
        self.addCleanup(Repo.user_connection.close)
        show = self.root / 'Bleach' / 'Season 01'
        show.mkdir(parents=True)
        (show / 'Bleach S01E05.mkv').write_bytes(b'episode')
        tv = organizer.build_plan(Repo(), self.root, 'tv', 'loc')
        self.assertEqual(len(tv.actions), 1)
        self.assertIn('S01E005', tv.actions[0].destination.name)
        anime = organizer.build_plan(Repo(), self.root, 'anime', 'loc')
        self.assertIn(' - E005', anime.actions[0].destination.name)
        movie_root = self.base / 'movies'
        movie_root.mkdir()
        (movie_root / 'sample.mkv').write_bytes(b'sample')
        (movie_root / 'A.Good.Movie.2020.1080p.mkv').write_bytes(b'movie')
        movies = organizer.build_plan(Repo(), movie_root, 'movies', 'loc')
        self.assertEqual(len(movies.actions), 1)
        self.assertIn('A Good Movie (2020)', str(movies.actions[0].destination))
        self.assertTrue(any('sample.mkv' in line for line in movies.skipped))


if __name__ == '__main__':
    unittest.main()

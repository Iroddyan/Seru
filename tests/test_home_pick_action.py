"""Home uses the shared playback decision and explicit Watching membership."""
import unittest

import test_progress as fixtures


class HomePickActionTests(unittest.TestCase):
    def setUp(self):
        self.fixture = fixtures.ProgressTests()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)

    def test_play_resume_membership_and_missing_file(self):
        repo = self.fixture.repo
        title, media, path = self.fixture.index()
        card = repo.home_title_card(title)
        action, watching = repo.home_pick_action(card)
        self.assertEqual(action.primary.label, 'Play')
        self.assertEqual(action.primary.file['media_file_id'], media)
        self.assertFalse(watching)
        repo.set_watching(title, True)
        repo.set_title_progress(title, media, position_ms=30000, duration_ms=120000)
        action, watching = repo.home_pick_action(card)
        self.assertEqual(action.primary.kind, 'continue')
        self.assertEqual(action.primary.file['media_file_id'], media)
        self.assertTrue(watching)
        path.unlink()
        action, _ = repo.home_pick_action(card)
        self.assertIsNone(action.primary)

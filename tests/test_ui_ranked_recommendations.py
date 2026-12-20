"""The ranked-taste Home row renders, opens its side and loads independently."""
import threading
import time
import unittest
from unittest.mock import patch
from test_ui_m2 import HAS_DISPLAY
import test_progress as fixtures

if HAS_DISPLAY:
    from gi.repository import GLib, Gtk
    from seru.database.repository import LibraryRepository
    from seru.media.player import PlaybackSnapshot
    from seru.ui.home import HomePage
    from test_ui_m3 import children


@unittest.skipUnless(HAS_DISPLAY, 'Ranked recommendations need a GTK display')
class RankedRecommendationUiTests(unittest.TestCase):
    def setUp(self):
        self.fixture = fixtures.ProgressTests()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.pages = []
        self.addCleanup(self.stop_pages)

    def stop_pages(self):
        for page in self.pages:
            page.stop()
            for job in page._jobs.values():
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
            self.pump()
            time.sleep(.005)
        self.pump()
        self.assertTrue(condition())

    def test_row_labels_match_and_opens_unwatched_side_then_hides_empty(self):
        title, _, _ = self.fixture.index('Candidate', name='candidate.mkv')
        card = self.fixture.repo.home_title_card(title)
        card['collection'] = 'downloads'
        match = {'card': card, 'matched_favorite': 'Seed Title', 'matched_rank': 1, 'score': 2}
        openings = []
        with patch.object(LibraryRepository, 'home_ranked_recommendations', return_value=[match], create=True):
            page = HomePage(self.fixture.database, on_open_title=lambda *args: openings.append(args))
            self.pages.append(page)
            page.reload()
            self.wait(lambda: not page._pending)
            self.assertTrue(page._slots['taste'].get_visible())
            labels = [w.get_text() for w in children(page._slots['taste']) if isinstance(w, Gtk.Label)]
            self.assertIn('Because You Ranked…', labels)
            self.assertIn('Because you ranked Seed Title', labels)
            button = next(w for w in children(page._slots['taste'])
                          if isinstance(w, Gtk.Button) and w.has_css_class('poster-card'))
            button.emit('clicked')
            self.assertEqual(openings, [(title, 'downloads')])
        with patch.object(LibraryRepository, 'home_ranked_recommendations', return_value=[], create=True):
            page.reload()
            self.wait(lambda: not page._pending)
            self.assertFalse(page._slots['taste'].get_visible())

    def test_continue_appears_while_recommendations_are_still_loading(self):
        title, media, _ = self.fixture.index('In Progress', name='progress.mkv')
        self.fixture.repo.set_title_progress(title, media, position_ms=30000, duration_ms=120000)
        gate = threading.Event()
        def slow(_repository):
            gate.wait(5)
            return []
        with patch.object(LibraryRepository, 'home_ranked_recommendations', new=slow, create=True):
            page = HomePage(self.fixture.database)
            self.pages.append(page)
            try:
                page.reload()
                self.wait(lambda: page._slots['continue'].get_visible())
                self.assertIn('taste', page._pending)
            finally:
                gate.set()
                self.wait(lambda: not page._pending)

    def test_started_title_disappears_without_reloading_home_or_reappearing_on_end(self):
        first, _, _ = self.fixture.index('First', name='first.mkv')
        second, _, _ = self.fixture.index('Second', name='second.mkv')
        cards = [self.fixture.repo.home_title_card(title) for title in (first, second)]
        matches = [{'card': card, 'matched_favorite': 'Favorite', 'matched_rank': 1, 'score': 1}
                   for card in cards]
        with patch.object(LibraryRepository, 'home_ranked_recommendations', return_value=matches, create=True):
            page = HomePage(self.fixture.database)
            self.pages.append(page)
            page.reload()
            self.wait(lambda: not page._pending)
            generation, requests = page._generation, dict(page._requests)
            page.set_playback_snapshot(PlaybackSnapshot('playing', title_ref=('tv', 'first')))
            titles = [w.get_text() for w in children(page._slots['taste']) if isinstance(w, Gtk.Label)]
            self.assertNotIn('First', titles)
            self.assertIn('Second', titles)
            self.assertEqual((page._generation, page._requests), (generation, requests))
            page.set_playback_snapshot(PlaybackSnapshot('ended', title_ref=('tv', 'first'), position_ms=1000))
            titles = [w.get_text() for w in children(page._slots['taste']) if isinstance(w, Gtk.Label)]
            self.assertNotIn('First', titles)
            page.set_playback_snapshot(PlaybackSnapshot('paused', title_ref=('tv', 'second')))
            self.assertFalse(page._slots['taste'].get_visible())

    def test_inflight_recommendation_cannot_reinsert_title_that_started_playback(self):
        title, _, _ = self.fixture.index('Candidate', name='candidate.mkv')
        card = self.fixture.repo.home_title_card(title)
        match = {'card': card, 'matched_favorite': 'Favorite', 'matched_rank': 1, 'score': 1}
        gate = threading.Event()
        def slow(_repository):
            gate.wait(5)
            return [match]
        with patch.object(LibraryRepository, 'home_ranked_recommendations', new=slow, create=True):
            page = HomePage(self.fixture.database)
            self.pages.append(page)
            try:
                page.reload()
                self.assertIn('taste', page._pending)
                page.set_playback_snapshot(PlaybackSnapshot('playing', title_ref=('tv', 'candidate')))
                page.set_playback_snapshot(PlaybackSnapshot('ended', title_ref=('tv', 'candidate'),
                                                            position_ms=1000))
            finally:
                gate.set()
                self.wait(lambda: not page._pending)
            self.assertFalse(page._slots['taste'].get_visible())


if __name__ == '__main__':
    unittest.main()

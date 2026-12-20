"""Home status totals match the destinations they open."""
import unittest

import test_watching as fixtures
from seru.presentation.wording import home_review_status, home_unwatched_status


class HomeStatusTests(unittest.TestCase):
    def setUp(self):
        self.f = fixtures.WatchingTests()
        self.f.setUp()
        self.addCleanup(self.f.doCleanups)

    def test_counts_match_unfiltered_library_and_review(self):
        repo = self.f.repo
        self.f.index('One', 'tv', 'One/E01.mkv', 'unwatched:tv:main')
        self.f.index('One', 'tv', 'One/E02.mkv', 'unwatched:tv:main')
        self.f.index('Film', 'movies', 'Film/Film.mkv', 'unwatched:movies:main')
        self.f.index('Watched', 'tv', 'Watched/E01.mkv')
        media = repo.connection.execute('SELECT MIN(media_file_id) FROM media_files').fetchone()[0]
        repo.connection.execute("INSERT INTO scan_issues(media_file_id,library_type,issue_kind,candidate_title,reason) VALUES (?,?,?,?,?)", (media, 'tv', 'episode', 'One', 'test'))
        repo.commit()
        for library in ('tv', 'movies', 'anime'):
            unwatched, review = repo.home_status_counts(library)
            self.assertEqual(unwatched, len(repo.list_anime(library, folder_filter='downloads')))
            self.assertEqual(review, repo.scan_issue_count())
        self.assertEqual(repo.home_status_counts('tv'), (1, 1))
        self.assertEqual(repo.home_status_counts('movies'), (1, 1))
        self.assertEqual(repo.home_status_counts('anime'), (0, 1))

    def test_status_wording_is_clear_about_units(self):
        self.assertEqual(home_unwatched_status(1, 'Anime'), '1 unwatched Anime title')
        self.assertEqual(home_review_status(2), '2 files need review')

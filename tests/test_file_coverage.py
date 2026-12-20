"""Coverage describes trusted indexed absolute episode numbers, not progress."""
import unittest

from seru.database.coverage import library_file_coverage, number_ranges
from test_progress import ProgressTests


class FileCoverageTests(unittest.TestCase):
    def setUp(self):
        self.fixture = ProgressTests()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.repo = self.fixture.repo

    def test_ranges_and_untrusted_episodes(self):
        title, _, _ = self.fixture.index("Naruto", library="anime", name="one.mkv", number=1)
        self.fixture.index("Naruto", library="anime", name="two.mkv", number=2)
        self.repo.connection.execute("UPDATE episodes SET episode_end_number=4 WHERE title_id=? AND episode_number=2", (title,))
        self.repo.connection.execute("UPDATE episodes SET season_number=2 WHERE title_id=? AND episode_number=1", (title,))
        self.repo.connection.commit()
        report = library_file_coverage(self.repo, title)
        self.assertEqual(report.present, frozenset({2, 3, 4}))
        self.assertIn(1, report.missing)
        self.assertEqual(report.uncertain_files, 1)
        self.assertEqual(number_ranges({1, 2, 3, 5, 8, 9}), "1–3, 5, 8–9")

    def test_unlisted_titles_do_not_claim_coverage(self):
        title, _, _ = self.fixture.index("Not curated", library="anime")
        self.assertIsNone(library_file_coverage(self.repo, title))

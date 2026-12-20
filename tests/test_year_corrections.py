"""Year corrections are durable, local and shared by card surfaces."""
from pathlib import Path
import tempfile
import unittest

from seru.database.repository import LibraryRepository
from seru.presentation.cards import ReleaseYear


class YearCorrectionTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="seru-year-")
        self.addCleanup(self.temp.cleanup)
        self.index = Path(self.temp.name) / "index.db"
        self.repo = LibraryRepository(self.index)
        self.addCleanup(lambda: self.repo.close())
        self.repo.begin_scan("movies", Path(self.temp.name), "movies")
        self.repo.save_file("movies", "Film.mkv", title="Film", title_key="film",
                            season_number=None, episode_number=None, episode_end_number=None,
                            is_movie=True, needs_review=False, review_reason=None,
                            file_size=1, modified_ns=1, device_id=None, inode=None,
                            metadata=None, probe_status="pending", probe_error=None,
                            library_type="movies")
        self.repo.commit()
        self.repo.set_metadata_match("movies", "film", "tmdb", "1")
        self.repo.cache_metadata("tmdb", "1", '{"release_date":"2001-01-01"}')

    def test_override_precedes_provider_on_cards_and_year_directory_and_can_clear(self):
        self.repo.set_year_correction("movies", "film", 1998)
        self.assertEqual(self.repo.list_anime("movies")[0]["release_year"], ReleaseYear(1998, "override"))
        self.assertEqual(len(self.repo.titles_with_metadata_tag("year", "1998")), 1)
        self.assertEqual(len(self.repo.titles_with_metadata_tag("year", "2001")), 0)
        self.repo.set_year_correction("movies", "film", None)
        self.assertEqual(self.repo.list_anime("movies")[0]["release_year"], ReleaseYear(2001, "provider"))

    def test_invalid_values_cannot_replace_saved_correction(self):
        self.repo.set_year_correction("movies", "film", 2000)
        for value in (True, 1799, 2200, "2001", 2000.0):
            with self.subTest(value=value), self.assertRaises(ValueError):
                self.repo.set_year_correction("movies", "film", value)
        self.assertEqual(self.repo.year_correction("movies", "film"), 2000)

    def test_survives_reopen_and_index_rebuild(self):
        self.repo.set_year_correction("movies", "film", 1998)
        self.repo.close()
        self.index.unlink()
        self.repo = LibraryRepository(self.index)
        self.assertEqual(self.repo.year_correction("movies", "film"), 1998)


if __name__ == "__main__":
    unittest.main()

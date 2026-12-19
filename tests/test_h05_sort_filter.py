"""H05 sort, facet and preference rules independent of a live GTK display."""
from pathlib import Path
import tempfile
import unittest

from seru.config.settings import Settings
from seru.database.repository import LibraryRepository
from seru.presentation.cards import resolve_release_year
from seru.ui.library_filter import filter_library_rows


class LibrarySortAndFilterTests(unittest.TestCase):
    def test_unknown_values_stay_last_for_both_directions(self):
        values = {
            "year": ("release_year", [2012, None, 2015]),
            "rating": ("_sort_rating", [7.1, None, 8.4]),
            "runtime": ("runtime_seconds", [3600, None, 7200]),
            "recently_watched": ("_last_watched", ["2026-01-01", None, "2026-12-01"]),
        }
        for sort_key, (field, data) in values.items():
            for direction, expected in (("asc", ["Alpha", "Gamma", "Beta"]),
                                        ("desc", ["Gamma", "Alpha", "Beta"])):
                rows = []
                for title, value in zip(("Alpha", "Beta", "Gamma"), data):
                    row = {"title": title, field: value}
                    if field == "release_year":
                        row[field] = resolve_release_year(kind="movie", indexed=value)
                    rows.append(row)
                LibraryRepository._sort_library_rows(rows, sort_key, direction)
                self.assertEqual([row["title"] for row in rows], expected,
                                 f"{sort_key} {direction}")

    def test_facets_use_any_within_and_all_across(self):
        rows = [
            {"title": "A", "title_key": "a", "release_year": resolve_release_year(kind="movie", indexed=2012),
             "_filter_genres": ["Sports"], "_filter_studios": ["Studio X"],
             "_filter_resolutions": ["1080p"]},
            {"title": "B", "title_key": "b", "release_year": resolve_release_year(kind="movie", indexed=2015),
             "_filter_genres": ["Drama"], "_filter_studios": ["Studio Y"],
             "_filter_resolutions": ["720p"]},
            {"title": "C", "title_key": "c", "release_year": resolve_release_year(kind="movie"),
             "_filter_genres": ["Sports", "Drama"], "_filter_studios": ["Studio X"],
             "_filter_resolutions": ["1080p"]},
        ]
        filters = {"genres": {"sports", "drama"}, "studios": {"studio x"},
                   "resolutions": set(), "year_from": 2010, "year_to": 2015}
        self.assertEqual([row["title"] for row in filter_library_rows(rows, filters)], ["A"])
        filters["year_from"] = filters["year_to"] = None
        self.assertEqual([row["title"] for row in filter_library_rows(rows, filters)], ["A", "C"])

    def test_sort_preferences_persist_per_library(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "settings.json"
            settings = Settings(path)
            settings.set_library_sort("anime", "rating", "desc")
            settings.set_library_sort("tv", "title", "asc")
            reopened = Settings(path)
            self.assertEqual(reopened.library_sort("anime"), ("rating", "desc"))
            self.assertEqual(reopened.library_sort("tv"), ("title", "asc"))
            self.assertEqual(reopened.library_sort("movies"), ("title", "asc"))


class LibraryAggregateTests(unittest.TestCase):
    def setUp(self):
        from test_watching import WatchingTests
        self.fixture = WatchingTests()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)

    def test_runtime_and_resolution_come_from_files_on_the_current_side(self):
        _alpha_id, alpha_path = self.fixture.index(
            "Alpha", library="tv", relative="Alpha/Alpha S01E01.mkv")
        _beta_id, beta_path = self.fixture.index(
            "Beta", library="tv", relative="Beta/Beta S01E01.mkv")
        _gamma_id, gamma_path = self.fixture.index(
            "Gamma", library="tv", relative="Gamma/Gamma S01E01.mkv")
        self.fixture.repo.connection.executemany(
            "UPDATE media_files SET duration_seconds=?,width=?,height=? WHERE relative_path=?",
            [(3600, 1920, 800, str(alpha_path.relative_to(alpha_path.parents[1]))),
             (7200, 1280, 720, str(beta_path.relative_to(beta_path.parents[1]))),
             (None, None, None, str(gamma_path.relative_to(gamma_path.parents[1])))],
        )
        self.fixture.repo.commit()
        rows = self.fixture.repo.list_anime("tv", folder_filter="watched", sort_by="runtime",
                                            sort_direction="desc")
        by_title = {row["title"]: row for row in rows}
        self.assertEqual([row["title"] for row in rows], ["Beta", "Alpha", "Gamma"])
        self.assertEqual(by_title["Alpha"]["runtime_seconds"], 3600)
        self.assertEqual(by_title["Alpha"]["_filter_resolutions"], ["1080p"])
        self.assertIsNone(by_title["Gamma"]["runtime_seconds"])
        self.assertEqual(by_title["Gamma"]["_filter_resolutions"], ["Unknown"])

    def test_recently_watched_follows_progress_aliases(self):
        title_id, path = self.fixture.index("Alias", library="tv", relative="Alias/Alias S01E01.mkv")
        media_file_id = self.fixture.repo.connection.execute(
            "SELECT media_file_id FROM media_files WHERE relative_path=?",
            (str(path.relative_to(path.parents[1])),),
        ).fetchone()[0]
        self.fixture.repo.set_title_progress(title_id, int(media_file_id), position_ms=0)
        self.fixture.repo.user_connection.execute(
            "UPDATE title_progress SET title_key='previous-alias',updated_at='2026-12-19 10:00:00' WHERE library_type='tv'")
        self.fixture.repo.user_connection.commit()
        row = self.fixture.repo.list_anime("tv", folder_filter="watched",
                                           sort_by="recently_watched")[0]
        self.assertEqual(row["title"], "Alias")
        self.assertEqual(row["_last_watched"], "2026-12-19 10:00:00")


if __name__ == "__main__":
    unittest.main()

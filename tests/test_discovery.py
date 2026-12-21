"""Disposable indexes, fixed UTC arrival times and actual scanner passes."""
from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock, patch

from seru.config.settings import Settings
from seru.database.repository import LibraryRepository
from seru.library.scanner import LibraryScanner
from seru.presentation.discovery import arrival_text

NOW = datetime(2026, 12, 21, 18, 0, tzinfo=timezone.utc)
DOWNLOADS = "unwatched:tv:tv"


class Arrivals(TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.path = self.root / "index.db"
        self.repo = LibraryRepository(self.path)
        self.addCleanup(lambda: self.repo.close())
        self.size = 0

    def index(self, title, *numbers, season=1, age=0, location=DOWNLOADS, library="tv",
              folder="", movie=False, commit=True):
        root = self.root / location
        self.repo.begin_scan(location, root, library)
        date = (NOW - timedelta(days=age)).strftime("%Y-%m-%d %H:%M:%S")
        for number in numbers:
            self.size += 1
            start, end = number if isinstance(number, tuple) else (number, None)
            relative = f"{title}/{folder}file-{self.size}.mkv"
            self.repo.save_file(location, relative, title=title, title_key=title.lower(),
                season_number=season, episode_number=start, episode_end_number=end,
                is_movie=movie, needs_review=False, review_reason=None, file_size=self.size,
                modified_ns=10, device_id=1, inode=self.size, metadata=None, probe_status="disabled",
                probe_error=None, library_type=library)
            self.repo.connection.execute("UPDATE media_files SET discovered_at=? WHERE relative_path=?",
                                         (date, relative))
        if commit:
            self.repo.commit()

    def recent(self, side=None, **kwargs):
        return self.repo.home_recent_titles(side=side, now=NOW, **kwargs)

    def new(self, **kwargs):
        return self.repo.home_new_episodes(now=NOW, **kwargs)

    def test_bulk_title_then_ranges_gaps_and_earliest_play_target(self):
        self.index("Show", 1, 2, age=60, location="tv")
        self.index("Movie", None, library="movies", location="movies", movie=True, age=2)
        self.assertEqual(self.new(side=None), [])
        self.index("Show", 11, (4, 6), 8, 4, season=2, folder="Cour 2/")
        card, = self.new()
        self.assertEqual(card["new_count"], 5)
        self.assertEqual(card["episode_label"], "Cour 2 · Episodes 4–6, 8, 11")
        self.assertEqual(card["arrival_file"]["episode_number"], 4)
        self.assertEqual(card["collection"], "downloads")
        self.assertEqual([c["title"] for c in self.recent()], ["Movie", "Show"])
        self.assertFalse(self.recent(side="downloads")[0]["is_new"])
        self.assertEqual(self.new(side="watched"), [])
        self.assertEqual(self.new(library_type="anime"), [])

    def test_same_import_spanning_two_roots_stays_out_of_new_episodes(self):
        self.repo.discovery_batch = "combined"
        self.index("Series", 1, location="tv")
        self.index("Series", 2)
        self.assertEqual(self.new(side=None), [])
        self.assertEqual(len(self.recent()), 1)
        self.repo.discovery_batch = None
        self.index("Series", 3, 4, folder="Final Arc/")
        self.assertEqual(self.new()[0]["episode_label"], "Final Arc · Episodes 3–4")

    def test_range_overlap_reencode_and_expiration(self):
        self.index("Show", (1, 3), age=50)
        self.index("Show", (3, 5), age=14)
        self.index("Show", 3, 4, 5, 6, age=13)
        self.index("Show", 6, 7, age=2)
        card, = self.new()
        self.assertEqual(card["episode_label"], "Season 1 · Episodes 6–7")
        self.assertEqual(card["added_label"], "2 days ago")
        self.assertEqual(self.repo.home_new_episodes(now=NOW + timedelta(days=12)), [])

    def test_filters_use_explicit_membership_and_ranking(self):
        self.index("One", 1)
        self.index("Two", 1)
        self.index("One", 2)
        self.index("Two", 2)
        self.assertEqual(self.new(scope="watching"), [])
        self.repo.user_connection.execute("INSERT INTO watching VALUES ('id','tv','one','{}',CURRENT_TIMESTAMP)")
        self.repo.user_connection.execute("INSERT INTO watching_aliases VALUES ('tv','one','id')")
        self.repo.user_connection.commit()
        self.assertEqual([c["title"] for c in self.new(scope="watching")], ["One"])
        with patch("seru.database.repository.rank_for", side_effect=lambda name, key: 2 if key=="two" else None):
            self.assertEqual([c["title"] for c in self.new(scope="favorites")], ["Two"])

    def test_removed_files_never_return_and_dates_survive_index_rebuild(self):
        self.index("Series", 1, age=55)
        self.index("Series", 2, age=4)
        original = self.recent()[0]["first_seen"]
        self.repo.remove_location_files(DOWNLOADS)
        self.assertEqual(self.new(), [])
        self.assertEqual(self.recent(), [])
        self.repo.close()
        self.path.unlink()
        self.repo = LibraryRepository(self.path)
        self.index("Series", 1, 2, location="tv")
        self.assertEqual(self.recent()[0]["first_seen"], original)
        self.assertEqual(self.new(), [])
        self.assertEqual(self.new(side=None)[0]["added_label"], "4 days ago")
        self.assertEqual(self.new(side="watched")[0]["new_count"], 1)

    def test_upgrade_baselines_all_current_files_and_backs_up_once(self):
        self.index("Existing", 1, age=45)
        self.index("Existing", 2)
        expected = self.recent()[0]["first_seen"]
        self.repo.user_connection.executescript("DROP TABLE discovery_episodes; DROP TABLE discovery_titles;")
        self.repo.close()
        self.repo = LibraryRepository(self.path)
        self.assertEqual(self.new(), [])
        self.assertEqual(self.recent()[0]["first_seen"], expected)
        self.index("Existing", 3)
        self.repo.close()
        self.repo = LibraryRepository(self.path)
        self.assertEqual(self.new()[0]["episode_label"], "Season 1 · Episode 3")
        self.assertEqual(len(list(self.root.glob("user.db.backup-*"))), 1)

    def test_paging_and_shelf_limits(self):
        for i in range(19):
            self.index(f"Series {i}", 1, age=45-i, commit=False)
        self.repo.commit()
        for i in range(19):
            self.index(f"Series {i}", 2, commit=False)
        self.repo.commit()
        self.assertEqual(len(self.new()), 15)
        first = self.recent()
        self.assertEqual(len(first), 15)
        self.assertEqual(first[0]["title"], "Series 18")
        self.assertEqual(len({c["title"] for c in first + self.recent(offset=15)}), 19)

    def test_real_scanner_refresh_and_rescan(self):
        folder = self.root / "tv" / "Series"
        folder.mkdir(parents=True)
        first = folder / "Series S01E01.mkv"
        first.write_bytes(b"one")
        scanner = LibraryScanner(self.repo, folder.parent, DOWNLOADS, "tv", probe_metadata=False)
        self.assertEqual(scanner.scan().errors, 0)
        self.assertEqual(self.repo.home_new_episodes(), [])
        second = folder / "Series S01E02.mkv"
        second.write_bytes(b"second")
        self.assertEqual(scanner.refresh_paths({second}).errors, 0)
        self.assertEqual(self.repo.home_new_episodes()[0]["new_count"], 1)
        first.write_bytes(b"re-encoded first episode")
        self.assertEqual(scanner.scan().errors, 0)
        self.assertEqual(self.repo.home_new_episodes()[0]["arrival_file"]["episode_number"], 2)
        second.unlink()
        scanner.refresh_paths({second})
        self.assertEqual(self.repo.home_new_episodes(), [])

    def test_upgrade_saved_home_layout(self):
        settings = Settings(self.root / "settings.json")
        settings.data["home_sections"] = {"order": ["pick", "recent", "continue"], "hidden": ["recent"]}
        order, hidden = settings.home_sections()
        self.assertEqual(order[:4], ["pick", "new_episodes", "recent", "continue"])
        self.assertEqual(hidden, {"recent"})

    def test_relative_date(self):
        self.assertEqual(arrival_text("2026-12-21 17:59:52", NOW), "Just now")
        self.assertEqual(arrival_text("2026-12-20 18:00:00", NOW), "Yesterday")

    def test_open_and_play_recheck_identity_and_file(self):
        from seru.ui.window import SeruWindow
        self.index("Series", 1)
        self.index("Series", 2)
        card, = self.new()
        files = self.repo._progress_index_files(("tv", "series"))
        window = Mock(database_path=self.path)
        page = window.detail_page
        page.watching_identity, page._watch_files = ("tv", "series"), files
        SeruWindow._open_arrival(window, card, False)
        page.focus_episode.assert_called_once_with(card["arrival_file"]["media_file_id"])
        page._play_file.assert_not_called()
        SeruWindow._open_arrival(window, card, True)
        page._play_file.assert_called_once()
        page._play_file.reset_mock()
        for file in files:
            file["inode"] += 1
        SeruWindow._open_arrival(window, card, True)
        page._play_file.assert_not_called()
        window.toasts.add_toast.assert_called_once()

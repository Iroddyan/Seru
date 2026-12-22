"""Whole-title association transfers use only disposable indexed files."""
import json
import os
from pathlib import Path
import tempfile
import unittest

from seru.database.repository import LibraryRepository


class TitleTransferTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="seru-transfer-")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.repo = LibraryRepository(self.root / "index.db")
        self.addCleanup(self.repo.close)

    def index(self, library, title, relative, *, movie=False):
        path = self.root / library / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        if not path.exists():
            path.write_bytes(b"disposable media")
        stat = path.stat()
        self.repo.begin_scan(library, self.root / library, library)
        self.repo.save_file(library, relative, title=title, title_key=title.lower(),
                            season_number=None if movie else 1, episode_number=None if movie else 1,
                            episode_end_number=None, is_movie=movie, needs_review=False,
                            review_reason=None, file_size=stat.st_size, modified_ns=stat.st_mtime_ns,
                            device_id=stat.st_dev, inode=stat.st_ino, metadata=None,
                            probe_status="pending", probe_error=None, library_type=library)
        self.repo.commit()
        file = self.repo._progress_index_files((library, title.lower()))[0]
        return file["title_id"], file["media_file_id"], path

    def prepare(self):
        title, media, path = self.index("tv", "Example", "Example/Example S01E01.mkv")
        self.repo.set_favorite(title, True)
        self.repo.set_watching(title, True)
        self.repo.set_title_progress(title, media, position_ms=2000, duration_ms=10000)
        self.repo.set_playback_position("tv", "example", item_kind="episode", season_number=1,
                                        episode_number=1, position_ms=2000)
        self.repo.set_metadata_override("tv", "example", "tmdb", "42")
        self.repo.set_year_correction("tv", "example", 2002)
        self.repo.set_metadata_match("tv", "example", "tmdb", "42")
        episode = self.repo.connection.execute("SELECT episode_id FROM episodes WHERE title_id=?", (title,)).fetchone()[0]
        self.repo.record_launch(title, episode, location_id="tv")
        proof = json.loads(json.dumps(self.repo.capture_title_transfer(("tv", "example"))))
        target = self.root / "cartoons" / "Renamed" / "Renamed S01E01.mkv"
        target.parent.mkdir(parents=True)
        path.rename(target)
        self.index("cartoons", "Renamed", "Renamed/Renamed S01E01.mkv")
        return proof, target, path

    def test_transfers_and_reverses_favorites_progress_watching_history_and_metadata(self):
        proof, target, original = self.prepare()
        watching_id = self.repo.user_connection.execute("SELECT watching_id FROM watching").fetchone()[0]
        self.repo.transfer_title_associations(proof, ("cartoons", "renamed"))
        self.assertTrue(self.repo.is_favorite("cartoons", "renamed"))
        self.assertFalse(self.repo.is_favorite("tv", "example"))
        self.assertEqual(self.repo.user_connection.execute("SELECT watching_id FROM watching WHERE library_type='cartoons'").fetchone()[0], watching_id)
        self.assertEqual(self.repo.title_progress("cartoons", "renamed")["position_ms"], 2000)
        self.assertTrue(self.repo.title_progress("cartoons", "renamed")["available"])
        saved, = self.repo.episode_history("cartoons", "renamed")
        self.assertEqual((saved["position_ms"], saved["available"]), (2000, True))
        self.assertEqual(self.repo.playback_position("cartoons", "renamed", item_kind="episode", season_number=1, episode_number=1)["position_ms"], 2000)
        self.assertEqual(self.repo.metadata_override("cartoons", "renamed")["provider_id"], "42")
        self.assertEqual(self.repo.year_correction("cartoons", "renamed"), 2002)
        self.assertEqual(self.repo.metadata_match("cartoons", "renamed")["provider_id"], "42")
        history = self.repo.user_connection.execute("SELECT * FROM launch_history").fetchone()
        self.assertEqual((history["library_type"], history["title_key"], history["location_id"], history["relative_path"]),
                         ("cartoons", "renamed", "cartoons", "Renamed/Renamed S01E01.mkv"))
        reverse = self.repo.capture_title_transfer(("cartoons", "renamed"))
        original.parent.mkdir(parents=True, exist_ok=True)
        target.rename(original)
        self.index("tv", "Example", "Example/Example S01E01.mkv")
        self.repo.transfer_title_associations(reverse, ("tv", "example"))
        self.assertTrue(self.repo.is_favorite("tv", "example"))
        self.assertEqual(self.repo.title_progress("tv", "example")["position_ms"], 2000)
        restored, = self.repo.episode_history("tv", "example")
        self.assertEqual((restored["progress_id"], restored["available"]), (saved["progress_id"], True))
        self.assertEqual(self.repo.year_correction("tv", "example"), 2002)
        self.assertEqual(self.repo.user_connection.execute("SELECT watching_id FROM watching").fetchone()[0], watching_id)

    def test_transfer_preserves_the_original_discovery_batch(self):
        proof, _, _ = self.prepare()
        with self.repo.user_connection as db:
            db.execute("UPDATE discovery_titles SET first_seen='2024-01-01 00:00:00' WHERE library_type='tv'")
        self.repo.transfer_title_associations(proof, ("cartoons", "renamed"))
        card, = self.repo.home_recent_titles("cartoons")
        self.assertEqual(card["first_seen"], "2024-01-01 00:00:00")
        self.assertEqual(self.repo.home_new_episodes("cartoons", side=None), [])

    def test_conflicts_abort_without_changing_either_title(self):
        proof, _, _ = self.prepare()
        self.repo.set_metadata_override("cartoons", "renamed", "tmdb", "99")
        with self.assertRaisesRegex(ValueError, "destination already has"):
            self.repo.transfer_title_associations(proof, ("cartoons", "renamed"))
        self.assertTrue(self.repo.is_favorite("tv", "example"))
        self.assertEqual(self.repo.metadata_override("cartoons", "renamed")["provider_id"], "99")
        self.assertEqual(self.repo.user_connection.execute("SELECT library_type FROM watching").fetchone()[0], "tv")

    def test_changed_or_partial_destination_is_refused(self):
        proof, target, _ = self.prepare()
        target.write_bytes(b"a changed file")
        with self.assertRaises(ValueError):
            self.repo.transfer_title_associations(proof, ("cartoons", "renamed"))
        self.assertTrue(self.repo.is_favorite("tv", "example"))

    def test_hardlinked_source_is_refused(self):
        _, _, path = self.index("tv", "Example", "Example/Example S01E01.mkv")
        os.link(path, self.root / "another-hardlink.mkv")
        with self.assertRaisesRegex(ValueError, "ambiguous"):
            self.repo.capture_title_transfer(("tv", "example"))

    def test_available_source_is_refused(self):
        proof, _, original = self.prepare()
        original.write_bytes(b"replacement")
        with self.assertRaisesRegex(ValueError, "Source files remain"):
            self.repo.transfer_title_associations(proof, ("cartoons", "renamed"))

    def test_late_failure_rolls_back_every_association(self):
        proof, _, _ = self.prepare()
        self.repo.user_connection.execute("UPDATE title_progress SET item_inode=0")
        self.repo.user_connection.commit()
        with self.assertRaisesRegex(ValueError, "selected progress item"):
            self.repo.transfer_title_associations(proof, ("cartoons", "renamed"))
        self.assertTrue(self.repo.is_favorite("tv", "example"))
        self.assertFalse(self.repo.is_favorite("cartoons", "renamed"))
        self.assertEqual(self.repo.metadata_override("tv", "example")["provider_id"], "42")
        self.assertEqual(self.repo.user_connection.execute("SELECT library_type FROM watching").fetchone()[0], "tv")
        self.assertEqual(self.repo.user_connection.execute("SELECT library_type FROM launch_history").fetchone()[0], "tv")

    def test_historical_alias_cannot_steal_another_active_membership(self):
        proof, _, _ = self.prepare()
        self.repo.user_connection.execute("UPDATE watching SET library_type='anime',title_key='other'")
        self.repo.user_connection.commit()
        with self.assertRaisesRegex(ValueError, "alias for another"):
            self.repo.transfer_title_associations(proof, ("cartoons", "renamed"))
        self.assertTrue(self.repo.is_favorite("tv", "example"))
        self.assertEqual(self.repo.user_connection.execute("SELECT library_type FROM watching").fetchone()[0], "anime")

    def test_reclassification_updates_progress_item_details(self):
        title, media, path = self.index("tv", "Example", "Example/Example S01E01.mkv")
        self.repo.set_title_progress(title, media, position_ms=1000)
        self.repo.set_playback_position("tv", "example", item_kind="episode", season_number=1,
                                        episode_number=1, position_ms=1000)
        proof = self.repo.capture_title_transfer(("tv", "example"))
        target = self.root / "movies" / "Film.mkv"
        target.parent.mkdir(parents=True)
        path.rename(target)
        self.index("movies", "Film", "Film.mkv", movie=True)
        self.repo.transfer_title_associations(proof, ("movies", "film"))
        progress = self.repo.title_progress("movies", "film")
        self.assertTrue(progress["available"])
        self.assertEqual((progress["item_kind"], progress["position_ms"]), ("movie", 1000))
        self.assertEqual(self.repo.playback_position("movies", "film", item_kind="movie")["position_ms"], 1000)

    def test_rescan_preserves_added_date_for_fixture_move(self):
        _, _, path = self.index("tv", "Example", "Example/Example S01E01.mkv")
        self.repo.connection.execute("UPDATE media_files SET discovered_at='2001-02-03 04:05:06'")
        self.repo.connection.commit()
        proof = self.repo.capture_title_transfer(("tv", "example"))
        target = self.root / "cartoons" / "Renamed" / "Renamed S01E01.mkv"
        target.parent.mkdir(parents=True)
        path.rename(target)
        self.index("cartoons", "Renamed", "Renamed/Renamed S01E01.mkv")
        self.repo.transfer_title_associations(proof, ("cartoons", "renamed"))
        date = self.repo.connection.execute("SELECT discovered_at FROM media_files WHERE location_id='cartoons'").fetchone()[0]
        self.assertEqual(date, "2001-02-03 04:05:06")


if __name__ == "__main__":
    unittest.main()

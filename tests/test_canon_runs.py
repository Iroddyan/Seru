"""Canon-run coverage is reported from indexed absolute episode numbers."""
from pathlib import Path
import tempfile
import unittest

from seru.database.repository import LibraryRepository
from seru.metadata.canon_runs import canon_run
from seru.presentation.cards import TitleCardData


def intervals(numbers: set[int]) -> list[tuple[int, int]]:
    return [(number, number) for number in sorted(numbers)]


class CanonCatalogTests(unittest.TestCase):
    def test_curated_counts_and_canon_movie_lead_in_are_exact(self):
        naruto = canon_run("anime", "Naruto")
        shippuden = canon_run("anime", "Naruto: Shippuden")
        self.assertIsNotNone(naruto)
        self.assertIsNotNone(shippuden)
        self.assertEqual(naruto.total, 130)
        self.assertEqual(shippuden.total, 297)
        self.assertTrue({479, 484, 500} <= shippuden.episodes)
        self.assertFalse({480, 483} & shippuden.episodes)
        self.assertIsNone(canon_run("tv", "Naruto"))
        self.assertIsNone(canon_run("anime", "Boruto"))

    def test_completeness_requires_all_canon_episodes_and_ignores_fillers(self):
        run = canon_run("anime", "naruto")
        all_canon = set(run.episodes)
        self.assertTrue(run.complete(intervals(all_canon | {26, 97, 101})))
        self.assertEqual(run.present(intervals(all_canon | {26, 97})), 130)
        self.assertFalse(run.complete(intervals(all_canon - {220})))
        self.assertEqual(run.present(intervals(all_canon - {220})), 129)

    def test_episode_ranges_cover_all_episodes_inside_a_multi_episode_file(self):
        run = canon_run("anime", "Naruto: Shippuden")
        self.assertEqual(run.present([(1, 3), (5, 5)]), 4)
        self.assertFalse(run.complete([(1, 3), (5, 5)]))


class CanonCardRepositoryTests(unittest.TestCase):
    def test_library_card_uses_full_canon_total_and_confirms_completion(self):
        with tempfile.TemporaryDirectory(prefix="seru-canon-") as temporary:
            root = Path(temporary)
            repository = LibraryRepository(root / "index.db")
            try:
                repository.begin_scan("anime", root / "Anime", "anime")
                shows = (
                    ("Naruto", "naruto", {26, 97}, 132),
                    ("Naruto: Shippuden", "naruto: shippuden", {57, 91, 480}, 300),
                )
                for title, key, fillers, raw_total in shows:
                    run = canon_run("anime", key)
                    for number in sorted(run.episodes | fillers):
                        repository.save_file(
                            "anime", f"{title}/Season 01/{title} - {number:03}.mkv",
                            title=title, title_key=key, season_number=1,
                            episode_number=number, episode_end_number=None, is_movie=False,
                            needs_review=False, review_reason=None, file_size=1, modified_ns=number,
                            device_id=None, inode=None, metadata=None,
                            probe_status="pending", probe_error=None, library_type="anime",
                        )
                repository.commit()

                records = {record["title_key"]: record for record in repository.list_anime("anime")}
                for title, key, _fillers, raw_total in shows:
                    with self.subTest(title=title):
                        card = TitleCardData.from_record(records[key])
                        expected = ("130 episodes | Complete canon run" if key == "naruto"
                                    else "297 episodes | Complete canon run")
                        self.assertEqual(records[key]["episode_count"], raw_total)
                        self.assertEqual(card.content_summary, expected)
                        self.assertIn(expected, card.facts)
                        detail = repository.anime_detail(records[key]["title_id"], "anime")
                        self.assertEqual(TitleCardData.from_record(detail).content_summary, expected)
            finally:
                repository.close()

    def test_missing_canon_episode_is_not_hidden_by_equal_raw_episode_count(self):
        with tempfile.TemporaryDirectory(prefix="seru-canon-") as temporary:
            root = Path(temporary)
            repository = LibraryRepository(root / "index.db")
            try:
                repository.begin_scan("anime", root / "Anime", "anime")
                run = canon_run("anime", "Naruto")
                for number in sorted((run.episodes - {220}) | {26}):
                    repository.save_file(
                        "anime", f"Naruto/Season 01/Naruto - {number:03}.mkv",
                        title="Naruto", title_key="naruto", season_number=1,
                        episode_number=number, episode_end_number=None, is_movie=False,
                        needs_review=False, review_reason=None, file_size=1, modified_ns=number,
                        device_id=None, inode=None, metadata=None,
                        probe_status="pending", probe_error=None, library_type="anime",
                    )
                repository.commit()

                record = repository.list_anime("anime")[0]
                card = TitleCardData.from_record(record)
                self.assertEqual(record["episode_count"], 130)
                self.assertEqual(card.content_summary, "129 of 130 canon episodes")
            finally:
                repository.close()


if __name__ == "__main__":
    unittest.main()

"""Regression checks for the coverage model, index integration and playback policy."""
import unittest

from seru.database.coverage import coverage_policy, coverage_statistics, save_policy
from seru.database.repository import LibraryRepository
from seru.metadata.episode_coverage import Policy, episode_coverage, parse_ranges
from seru.presentation.watch_state import next_action
from seru.ui.library_filter import filter_library_rows
from test_watch_state import media, progress


def file(number, season=1, name=None, end=None, **kwargs):
    return dict(media(number, season=season, relative=name), episode_end_number=end, **kwargs)


class CoverageRules(unittest.TestCase):
    def test_canon_mixed_and_pure_filler(self):
        report = episode_coverage("anime", "Black Clover", [file(1, end=7), file(9, end=176)])
        self.assertEqual(report.units[0].missing, {8})
        self.assertNotIn(29, report.units[0].present)
        self.assertEqual(report.excluded, 18)
        self.assertEqual(report.status, "Incomplete")

    def test_filler_exceptions_are_exact_and_can_be_overridden(self):
        for key, total, omitted in (("One Piece", 1180, 54), ("Bleach", 366, 33)):
            rows = [file(1, end=omitted - 1), file(omitted + 1, end=total)]
            report = episode_coverage("anime", key, rows)
            self.assertEqual(report.units[0].missing, {omitted})
            self.assertEqual(report.total, total)
            self.assertEqual(episode_coverage("anime", key, rows, Policy("canon")).missing, 0)
        self.assertEqual(episode_coverage("anime", "Bleach Movie", rows).status, "Unverified")

    def test_extras_never_fill_a_gap_or_expand_a_run(self):
        for name in ("Show/OVAs/E02.mkv", "Show/Special 02.mkv", "Show/SP02.mkv",
                     "Show/S00E02.mkv", "Show/OVA 2.mkv"):
            rows = [file(1), file(2, name=name), file(2, season=0), file(3), media(2, movie=True)]
            report = episode_coverage("anime", "Naruto", rows)
            self.assertNotIn(2, report.units[0].present, name)
            self.assertEqual(report.uncertain, 0)
        self.assertEqual(episode_coverage("anime", "Naruto", [file(1, season=0)]).status, "Unverified")

    def test_ambiguous_or_impossible_numbers_never_create_alerts(self):
        for row in (file(1, season=2), file(1, needs_review=True), file(2, end=1),
                    file(1, end=10**9), file(0)):
            report = episode_coverage("anime", "Bleach", [file(4), row])
            self.assertEqual(report.status, "Needs review")
            self.assertFalse(report.missing)
            self.assertFalse(report.verified)
        rows = [file(1, name=f"Example/Arc {n}/01.mkv") for n in (1, 2)]
        self.assertEqual(episode_coverage("anime", "Naruto", rows).status, "Needs review")

    def test_absolute_arc_labels_and_cached_release_floor(self):
        rows = [file(1, season=None, name="Show/First Arc/E01.mkv", end=50),
                file(51, season=None, name="Show/Second Arc/E51.mkv", end=1181)]
        report = episode_coverage("anime", "One Piece", rows,
                                  payload={"nextAiringEpisode": {"episode": 1182}})
        self.assertEqual(report.status, "Up to date")
        self.assertEqual(report.stories, (("First Arc", "1–50"), ("Second Arc", "51–1181")))
        self.assertEqual(episode_coverage("anime", "One Piece", rows).status, "Unverified")

    def test_unclassified_anime_does_not_use_provider_total_as_canon(self):
        rows = [file(1), file(3)]
        payload = {"episodes": 12, "status": "FINISHED"}
        report = episode_coverage("anime", "Example", rows, payload=payload)
        self.assertEqual(report.status, "Unverified")
        self.assertFalse(report.missing)
        self.assertEqual(episode_coverage("anime", "Example", rows, Policy("all"), payload).missing, 10)

    def test_seasons_and_release_boundary(self):
        payload = {"status": "Returning Series",
                   "last_episode_to_air": {"season_number": 2, "episode_number": 3, "air_date": "2021-01-01"},
                   "seasons": [{"season_number": i, "episode_count": 5} for i in range(4)]}
        rows = [file(1, end=5), file(1, season=2, end=3)]
        report = episode_coverage("tv", "Series", rows, payload=payload)
        self.assertEqual((report.status, report.total), ("Up to date", 8))
        report = episode_coverage("tv", "Series", rows[1:], payload=payload)
        self.assertEqual(report.units[0].missing, set(range(1, 6)))
        payload["last_episode_to_air"]["air_date"] = "2999-01-01"
        self.assertEqual(episode_coverage("tv", "Series", rows, payload=payload).status, "Unverified")

    def test_no_total_only_reports_internal_gaps_in_the_same_unit(self):
        rows = [file(3, name="Show/Arc 1/E03.mkv"), file(5, name="Show/Arc 1/E05.mkv"),
                file(1, name="Show/Arc 2/E01.mkv")]
        report = episode_coverage("cartoons", "Example", rows)
        self.assertFalse(report.verified)
        self.assertEqual(report.tooltip, "Arc 1 · Missing 4")
        self.assertEqual(episode_coverage("cartoons", "Example", rows[1:]).status, "Unverified")

    def test_custom_cours_and_separate_numbers(self):
        rows = [file(1, name="Show/Cour 1/E01.mkv"), file(1, season=2, name="Show/Cour 2/E01.mkv")]
        report = episode_coverage("anime", "Example", rows, Policy("custom", "S1=1–2 | S2=1"))
        self.assertEqual(report.tooltip, "Cour 1 · Missing 2")
        self.assertEqual(report.total, 3)
        for text in ("", "2-1", "0", "1-9999999", "S0=1", "S1=1 | 2", "S2=1 | S2=2"):
            with self.assertRaises(ValueError, msg=text):
                parse_ranges(text)

    def test_playback_does_not_warn_about_intentional_gaps(self):
        def warning(key, first, last, policy=Policy()):
            a = file(first, coverage_policy=policy)
            b = file(last)
            action = next_action({"library_type": "anime", "title_key": key}, [a, b],
                                 progress(a, completed=True), None)
            self.assertIs(action.next_file, b)
            return action.primary.warning

        self.assertIsNone(warning("Naruto", 25, 27))
        self.assertEqual(warning("Naruto", 25, 28), "Episode 27 is unavailable.")
        self.assertIsNone(warning("Unclassified", 5, 9))
        self.assertEqual(warning("One Piece", 53, 55), "Episode 54 is unavailable.")
        self.assertEqual(warning("Bleach", 32, 34), "Episode 33 is unavailable.")
        self.assertIsNone(warning("Bleach", 32, 34, Policy("canon")))
        self.assertEqual(warning("Show", 1, 6, Policy("custom", "1,3,5,6")),
                         "Episodes 3, 5 are unavailable.")


class IndexCoverage(unittest.TestCase):
    def setUp(self):
        from test_progress import ProgressTests
        self.fixture = ProgressTests()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.repo = self.fixture.repo
        self.identity = ("anime", "example")
        self.title, _, _ = self.fixture.index(library="anime")
        self.fixture.index(library="anime", name="Duplicate E1.mkv")
        _, mid, _ = self.fixture.index(library="anime", name="E3.mkv", number=3)
        self.repo.begin_scan("unwatched:anime:downloads", self.fixture.root, "anime")
        self.repo.connection.execute("UPDATE media_files SET location_id=? WHERE media_file_id=?",
                                     ("unwatched:anime:downloads", mid))
        self.repo.commit()

    def test_cross_side_deduplication_filters_and_statistics(self):
        save_policy(self.repo, self.title, self.identity, Policy("custom", "1–3"))
        self.fixture.index("Unknown", library="anime")
        self.fixture.index("Film", library="movies")
        for side in ("watched", "downloads"):
            rows = self.repo.list_anime("anime", folder_filter=side)
            matches = filter_library_rows(rows, {"coverage": "Incomplete"})
            self.assertEqual(len(matches), 1)
            report = matches[0]["coverage"]
            self.assertEqual(report.units[0].present, {1, 3})
            self.assertEqual(report.units[0].missing, {2})
        stats = coverage_statistics(self.repo)
        self.assertEqual(dict(stats), {"Unverified": 1, "Incomplete": 1, "required": 3,
                                       "present": 2, "excluded": 0, "missing": 1})
        save_policy(self.repo, self.title, self.identity, Policy("custom", "1,3", True))
        files, _ = self.repo.watch_state_data(*self.identity, verify_files=False)
        self.assertEqual(files[0]["coverage_policy"].ranges, "1,3")
        self.assertEqual(coverage_statistics(self.repo)["Up to date"], 1)
        save_policy(self.repo, self.title, self.identity, Policy())
        self.assertEqual(coverage_statistics(self.repo)["Unverified"], 2)

    def test_stale_edits_and_durable_storage(self):
        with self.assertRaises(ValueError):
            save_policy(self.repo, self.title, ("anime", "another"), Policy("all"))
        with self.assertRaises(ValueError):
            save_policy(self.repo, self.title, self.identity, Policy("custom", "x"))
        policy = Policy("custom", "1-3", True)
        save_policy(self.repo, self.title, self.identity, policy)
        rebuilt = LibraryRepository(self.fixture.root / "rebuilt.db")
        self.addCleanup(rebuilt.close)
        self.assertEqual(coverage_policy(rebuilt, *self.identity), policy)

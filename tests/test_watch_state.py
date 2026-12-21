"""Effective watched state and next actions are pure, shared presentation rules."""
import unittest

from seru.presentation.watch_state import (
    COMPLETE_FRACTION,
    RESUME_MIN_SECONDS,
    effective_file_state,
    next_action,
    resume_position_ms,
)


def media(number=4, *, season=3, relative=None, location="unwatched:tv:downloads", movie=False):
    return {
        "episode_id": number,
        "episode_number": number if not movie else None,
        "episode_end_number": None,
        "season_number": season if not movie else None,
        "item_kind": "movie" if movie else "episode",
        "is_movie": movie,
        "movie_title": "Example Film" if movie else None,
        "location_id": location,
        "relative_path": relative or (f"Example/Season {season}/Example S{season:02d}E{number:02d}.mkv" if not movie
                                       else "Example/Example Film.mkv"),
        "root_path": "/media",
        "device_id": 1,
        "inode": number,
        "file_size": 1000 + number,
        "modified_ns": 10000 + number,
        "available": True,
    }


def progress(file, *, position=90000, duration=120000, completed=False):
    return {
        "available": True,
        "position_ms": position,
        "duration_ms": duration,
        "completed": completed,
        "item_device_id": file["device_id"],
        "item_inode": file["inode"],
        "item_file_size": file["file_size"],
        "item_modified_ns": file["modified_ns"],
    }


class WatchStateTests(unittest.TestCase):
    title = {"library_type": "tv", "title_key": "example", "title": "Example"}

    def action(self, files, saved=None, session=None, *, active=True):
        return next_action(self.title, files, saved, session, window_active=active)

    def test_resume_position_uses_only_a_matching_paused_session(self):
        file = media(4)
        saved = progress(file, position=48000)
        session = {"state": "paused", "title_ref": ("tv", "example"),
                   "media_path": "/media/Example/Season 3/Example S03E04.mkv",
                   "episode_ref": 4, "position_ms": 0}
        self.assertEqual(resume_position_ms(self.title, file, saved, session), 0)
        for change in ({"title_ref": ("tv", "other")}, {"media_path": "/different.mkv"},
                       {"state": "ended"}, {"position_ms": None}):
            self.assertEqual(resume_position_ms(self.title, file, saved, {**session, **change}), 48000)
        self.assertEqual(resume_position_ms(self.title, file, saved,
                                            {**session, "media_path": None, "position_ms": 60000}), 60000)
        self.assertEqual(resume_position_ms(self.title, file, saved,
                                            {**session, "media_path": None, "episode_ref": 5}), 48000)
        self.assertEqual(resume_position_ms(self.title, media(5), saved,
                                            {**session, "media_path": None, "episode_ref": 5,
                                             "position_ms": None}), 0)

    def test_table_driven_primary_and_status_rules(self):
        first, next_file = media(4), media(5)
        finished_progress = progress(first, position=120000, duration=120000, completed=True)
        cases = [
            ("never played", [first], None, None, "unplayed", None, "Play"),
            ("playing", [first], None,
             {"state": "playing", "title_ref": ("tv", "example"),
              "media_path": "/media/Example/Season 3/Example S03E04.mkv", "episode_ref": 4},
             "playing", "Playing Episode 4 of Season 3", None),
            ("paused", [first], None,
             {"state": "paused", "title_ref": ("tv", "example"),
              "media_path": "/media/Example/Season 3/Example S03E04.mkv", "episode_ref": 4,
              "position_ms": 751000, "duration_ms": 1450000},
             "paused", "Paused, Episode 4 of Season 3, 12:31 / 24:10", "Resume"),
            ("closed mid-episode", [first, next_file], progress(first), None,
             "continue", "Last played was Episode 4 of Season 3", "Continue"),
            ("episode finished with next", [first, next_file], finished_progress, None,
             "finished_next", "Finished Episode 4 of Season 3 · Next up: Episode 5 of Season 3",
             "Play Episode 5 of Season 3"),
            ("last item finished", [first], finished_progress, None,
             "finished", "Finished Episode 4 of Season 3", "Replay from start"),
        ]
        for name, files, saved, session, kind, status, button in cases:
            with self.subTest(name=name):
                result = self.action(files, saved, session)
                self.assertEqual(result.kind, kind)
                self.assertEqual(result.status, status)
                self.assertEqual(result.primary.label if result.primary else None, button)

    def test_playing_has_no_primary_and_inactive_paused_session_has_no_resume(self):
        file = media()
        session = {"state": "playing", "title_ref": ("tv", "example"),
                   "media_path": "/media/Example/Season 3/Example S03E04.mkv", "episode_ref": 4}
        self.assertIsNone(self.action([file], session=session).primary)
        session["state"] = "paused"
        action = self.action([file], session=session, active=False)
        self.assertEqual(action.kind, "paused")
        self.assertIsNone(action.primary)

    def test_watched_folder_is_watched_but_saved_position_still_resumes(self):
        file = media(location="tv")
        result = self.action([file])
        self.assertEqual(result.watch_state, "Watched")
        self.assertEqual(result.primary.label, "Play")
        saved = progress(file, position=60000, duration=120000)
        result = self.action([file], saved)
        self.assertEqual(result.primary.label, "Continue")

    def test_mixed_sides_report_watched_units_and_hybrid_units(self):
        watched = media(1, season=1, location="tv", relative="Example/Season 1/E1.mkv")
        unwatched = media(1, season=2, relative="Example/Cour 2/E1.mkv")
        result = self.action([watched, unwatched])
        self.assertEqual(result.watch_state, "Partially watched")
        self.assertEqual(result.watch_detail, "Season 1 watched")

        arc = media(2, season=4, relative="Example/Season 4/Entertainment District Arc/E2.mkv")
        result = self.action([arc], progress(arc, position=120000, duration=120000, completed=True))
        self.assertEqual(result.status, "Finished Episode 2 of Entertainment District Arc")

    def test_play_starts_the_first_unwatched_file_not_the_first_file(self):
        watched_one = media(1, season=1, location="tv", relative="Example/Season 1/E1.mkv")
        watched_two = media(2, season=1, location="tv", relative="Example/Season 1/E2.mkv")
        new = media(3, season=2, relative="Example/Season 2/E3.mkv")
        result = self.action([new, watched_two, watched_one])
        self.assertEqual(result.watch_state, "Partially watched")
        self.assertEqual(result.kind, "unplayed")
        self.assertEqual(result.primary.label, "Play Episode 3 of Season 2")
        self.assertIs(result.primary.file, new)
        # A short saved position on the new episode is still "not watched yet".
        result = self.action([watched_one, new], progress(new, position=4000, duration=120000))
        self.assertEqual(result.primary.label, "Play Episode 3 of Season 2")
        self.assertIs(result.primary.file, new)

    def test_play_stays_plain_when_it_starts_the_first_file(self):
        everything_watched = [media(1, season=1, location="tv", relative="Example/Season 1/E1.mkv"),
                              media(2, season=1, location="tv", relative="Example/Season 1/E2.mkv")]
        result = self.action(everything_watched)
        self.assertEqual((result.primary.label, result.primary.file), ("Play", everything_watched[0]))
        all_new = [media(1, season=1), media(2, season=1)]
        result = self.action(all_new)
        self.assertEqual((result.primary.label, result.primary.file), ("Play", all_new[0]))

    def test_short_position_is_not_resume_and_95_percent_is_complete(self):
        file = media()
        short = progress(file, position=4000, duration=120000)
        self.assertEqual(effective_file_state(file, short), "unwatched")
        self.assertEqual(RESUME_MIN_SECONDS, 30)
        result = self.action([file], short)
        self.assertEqual(result.kind, "unplayed")
        self.assertEqual(result.primary.label, "Play")

        near_end = progress(file, position=114000, duration=120000)
        self.assertEqual(114000 / 120000, COMPLETE_FRACTION)
        self.assertEqual(effective_file_state(file, near_end), "watched")
        self.assertEqual(self.action([file], near_end).kind, "finished")

    def test_next_up_warns_about_missing_episode_and_season_numbers(self):
        current = media(25, season=4)
        next_existing = media(1, season=6, relative="Example/Season 6/Example S06E01.mkv")
        result = self.action([current, next_existing],
                             progress(current, position=120000, duration=120000, completed=True))
        self.assertEqual(result.next_file, next_existing)
        self.assertIn("Next up: Episode 1 of Season 6", result.status)
        self.assertEqual(result.primary.warning, "Numbering jumps from Season 4 to Season 6.")

        first = media(4, season=1, relative="Example/Season 1/Example S01E04.mkv")
        later = media(6, season=1, relative="Example/Season 1/Example S01E06.mkv")
        result = self.action([first, later],
                             progress(first, position=120000, duration=120000, completed=True))
        self.assertEqual(result.next_file, later)
        self.assertEqual(result.primary.warning, "Episode 5 is unavailable.")
        self.assertIn(result.primary.warning, result.status)
        self.assertIsNone(result.secondary[0].warning)

    def test_duplicate_encodes_ranges_and_unavailable_files(self):
        first = dict(media(1), episode_end_number=3)
        duplicate = dict(media(1), inode=23)
        fourth = dict(media(4), available=False)
        sixth = media(6, relative="Example/Season 3/Alternative/E6.mkv")
        files = [first, duplicate, media(2), fourth, sixth, media(7)]
        result = self.action(files, progress(first, completed=True))
        self.assertIs(result.next_file, sixth)
        self.assertEqual(result.primary.warning, "Episodes 4–5 are unavailable.")
        mid = self.action(files, progress(first))
        self.assertIsNone(mid.primary.warning)
        self.assertEqual(mid.secondary[-1].warning, result.primary.warning)
        fourth["available"] = True
        result = self.action(files, progress(first, completed=True))
        self.assertIs(result.next_file, fourth)
        self.assertIsNone(result.primary.warning)

    def test_arc_order_is_preserved_when_episode_numbers_restart(self):
        first = media(3, season=0, relative="Example/Arc 1/Episode 3.mkv")
        following = media(1, season=0, relative="Example/Arc 2/Episode 1.mkv")
        result = self.action([following, first],
                             progress(first, position=120000, duration=120000, completed=True))
        self.assertEqual(result.next_file, following)
        self.assertIn("Next up: Episode 1 of Arc 2", result.status)
        self.assertIsNone(result.primary.warning)

    def test_episode_numbers_win_over_misleading_filenames_within_a_unit(self):
        first = media(4, season=1, relative="Example/Season 1/z-renamed.mkv")
        following = media(5, season=1, relative="Example/Season 1/a-renamed.mkv")
        result = self.action([following, first],
                             progress(first, position=120000, duration=120000, completed=True))
        self.assertEqual(result.next_file, following)
        self.assertIn("Next up: Episode 5 of Season 1", result.status)

    def test_reused_arc_labels_are_qualified_by_their_season(self):
        first = media(1, season=1, relative="Example/Season 1/Final Arc/Episode 1.mkv")
        second = media(2, season=2, relative="Example/Season 2/Final Arc/Episode 1.mkv")
        second["episode_number"] = 1
        result = self.action([first, second],
                             progress(first, position=120000, duration=120000, completed=True))
        self.assertIn("Finished Episode 1 of Season 1 · Final Arc", result.status)
        self.assertIn("Next up: Episode 1 of Season 2 · Final Arc", result.status)

    def test_movie_actions_have_no_episode_label(self):
        film = media(movie=True)
        result = self.action([film], progress(film, position=90000, duration=120000))
        self.assertEqual(result.status, "Last played was Example Film")
        self.assertEqual(result.primary.label, "Resume")
        finished = self.action([film], progress(film, position=120000, duration=120000, completed=True))
        self.assertEqual(finished.status, "Finished Example Film")
        self.assertEqual(finished.primary.label, "Replay")


if __name__ == "__main__":
    unittest.main()

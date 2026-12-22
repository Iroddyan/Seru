"""Commit-103 checks use temporary files, local index fixtures and fake players."""
from types import SimpleNamespace
import unittest
from seru.database.coverage import save_policy
from seru.metadata.episode_coverage import Policy
from unittest.mock import Mock, patch

import test_progress as fixtures
from test_watch_state import media, progress
from seru.config.settings import Settings
from seru.presentation.continue_actions import continue_choices, gap_question, state_label, target_file
from seru.presentation.watch_state import detail_watch_line, next_action, season_totals
from seru.ui.continue_card import continue_caption
from seru.ui.home import HomePage
from seru.ui.home_feature import home_continue
from seru.ui.library_detail import AnimeDetailPage
from seru.ui.title_heading import TitleHeading, logo_source
from seru.ui.window import SeruWindow


class ContinueTests(unittest.TestCase):
    def setUp(self):
        self.f = fixtures.ProgressTests()
        self.f.setUp()
        self.addCleanup(self.f.doCleanups)
        self.repo = self.f.repo
        self.title, self.file, self.path = self.f.index()
        self.repo.set_title_progress(self.title, self.file, position_ms=35000, duration_ms=120000)

    def card(self):
        return home_continue(self.repo, None, True)[0]

    def test_finish_current_then_next_then_new_arrival(self):
        _, second, path = self.f.index(name="S01E02.mkv", number=2)
        card = self.card()
        self.assertEqual(state_label(card["next_action"]), "Resume")
        self.assertEqual(self.repo.verified_file_path(target_file(card["next_action"]), "Home"), self.path)
        self.repo.finish_continue_item(card)
        card = self.card()
        self.assertEqual(state_label(card["next_action"]), "Up next")
        self.assertEqual(card["progress"]["position_ms"], 35000)
        self.assertEqual(self.repo.verified_file_path(target_file(card["next_action"]), "Home"), path)
        self.repo.finish_continue_item(card)
        save_policy(self.repo, self.title, ("tv", "example"), Policy("custom", "1-2", True))
        caught = self.card()
        self.assertEqual(state_label(caught["next_action"]), "Caught up")
        self.assertEqual(caught["progress"]["media_file_id"], second)
        self.assertIsNone(caught["progress"]["position_ms"])
        history = self.repo.episode_history("tv", "example")
        self.assertEqual([(item["episode_number"], item["completed"]) for item in history],
                         [(1, True), (2, True)])
        self.assertNotIn("finish", dict(continue_choices(caught["next_action"])))
        self.assertEqual(self.repo.continue_titles(), [])
        self.assertEqual(self.repo.user_connection.execute("SELECT count(*) FROM launch_history").fetchone()[0], 0)
        self.f.index(name="S01E03.mkv", number=3)
        save_policy(self.repo, self.title, ("tv", "example"), Policy("custom", "1-3", True))
        self.assertEqual(self.card()["next_action"].next_file["episode_number"], 3)

    def test_stale_confirmation_and_replaced_file(self):
        card = self.card()
        self.repo.set_title_progress(self.title, self.file, position_ms=61000, duration_ms=120000)
        with self.assertRaisesRegex(ValueError, "progress changed"):
            self.repo.finish_continue_item(card)
        self.assertEqual(self.card()["progress"]["position_ms"], 61000)
        self.path.write_bytes(b"new replacement")
        with self.assertRaises(ValueError):
            self.repo.finish_continue_item(card)
        with self.assertRaises(ValueError):
            self.repo.verified_file_path(target_file(card["next_action"]), "Home")

    def test_mark_next_finished_preserves_its_previous_position(self):
        _, second, _ = self.f.index(name="S01E02.mkv", number=2)
        self.repo.set_title_progress(self.title, second, position_ms=42000, duration_ms=100000)
        self.repo.set_title_progress(self.title, self.file, completed=True)
        card = self.card()
        self.assertEqual(card["next_action"].kind, "finished_next")
        self.repo.finish_continue_item(card)
        first, other = self.repo.episode_history("tv", "example")
        self.assertEqual(first["position_ms"], 35000)
        self.assertTrue(other["completed"])
        self.assertEqual((other["position_ms"], other["duration_ms"]), (42000, 100000))
        self.assertEqual(self.repo.title_progress("tv", "example")["position_ms"], 42000)

    def test_cannot_skip_new_arrival_on_delayed_confirmation(self):
        self.f.index(name="S01E03.mkv", number=3)
        self.repo.finish_continue_item(self.card())
        stale = self.card()
        self.assertTrue(gap_question(stale["next_action"]))
        self.f.index(name="S01E02.mkv", number=2)
        with self.assertRaisesRegex(ValueError, "item changed"):
            self.repo.finish_continue_item(stale)
        self.assertEqual(self.card()["next_action"].next_file["episode_number"], 2)

    def test_known_ended_and_finished_movies_leave_home(self):
        self.repo.finish_continue_item(self.card())
        self.repo.cache_metadata("tmdb", "ended", '{"status":"Ended"}')
        self.repo.set_metadata_match("tv", "example", "tmdb", "ended")
        title, movie, _ = self.f.index("Film", "movies", "Film.mkv")
        self.repo.set_title_progress(title, movie, position_ms=35000)
        choices = dict(continue_choices(self.card()["next_action"]))
        self.assertEqual(choices["finish"], "Mark movie as finished")
        self.assertNotIn("choose", choices)
        self.repo.finish_continue_item(self.card())
        self.assertFalse(home_continue(self.repo, None, True))
        self.assertEqual(len(self.repo.continue_titles(include_finished=True)), 2)

    def test_hide_undo_and_failed_save_preserve_history_and_queue(self):
        settings = Settings(self.f.root / "preferences.json")
        page = Mock(settings=settings)
        page.get_root.return_value = None
        card = self.card()
        self.repo.set_watching(self.title, True)
        HomePage._set_continue_hidden(page, card, True)
        settings.set_home_sections(*settings.home_sections())
        hidden = Settings(settings.path).hidden_continue()
        self.assertEqual(hidden, {("tv", "example"): "Example"})
        self.assertFalse(home_continue(self.repo, None, True, frozenset(hidden)))
        self.assertEqual(self.repo.continue_titles()[0]["progress"], card["progress"])
        self.assertTrue(self.repo.is_watching("tv", "example"))
        with patch.object(settings, "save", side_effect=OSError("read-only")):
            HomePage._set_continue_hidden(page, card, False)
        self.assertEqual(settings.hidden_continue(), hidden)
        HomePage._set_continue_hidden(page, card, False)
        self.assertFalse(Settings(settings.path).hidden_continue())
        self.assertEqual(page.refresh_continue.call_count, 2)

    def test_active_before_caught_up_and_hide_refills(self):
        save_policy(self.repo, self.title, ("tv", "example"), Policy("custom", "1", True))
        self.repo.finish_continue_item(self.card())
        for n in range(7):
            title, file, _ = self.f.index(f"Show {n}")
            self.repo.set_title_progress(title, file, position_ms=30000)
        cards = home_continue(self.repo, None, True)
        self.assertEqual(len(cards), 7)
        self.assertTrue(all(c["next_action"].kind == "continue" for c in cards))
        hidden = frozenset({("tv", cards[0]["title_key"])})
        cards = home_continue(self.repo, None, True, hidden)
        self.assertEqual(len(cards), 7)
        self.assertEqual(cards[-1]["title_key"], "example")

    def test_folder_action_targets_the_next_file_and_blocks_replacements(self):
        _, _, path = self.f.index(name="S01E02.mkv", number=2)
        self.repo.finish_continue_item(self.card())
        card = self.card()
        window = Mock(_closing=False)
        with patch("seru.ui.window.Gtk.FileLauncher") as launcher, patch("seru.ui.window.Adw.Toast"), \
                patch("seru.ui.window.watching_task") as worker:
            SeruWindow._continue_action(window, "folder", card)
            _, work, ready = worker.call_args.args
            ready(work(self.repo), None)
            self.assertEqual(launcher.new.call_args.args[0].get_path(), str(path))
            launcher.new.return_value.open_containing_folder.assert_called_once()
            path.unlink()
            with self.assertRaises(ValueError):
                work(self.repo)
            ready(None, "changed")
            launcher.new.assert_called_once()

    def test_choose_and_restart_do_not_launch_a_substitute(self):
        card = self.card()
        detail = Mock(watching_identity=("tv", "example"), _watch_files=card["watch_files"],
                      _next_action=card["next_action"])
        window = Mock(database_path=self.f.database, detail_page=detail)
        SeruWindow._resume_home_title(window, card, command="choose")
        detail.focus_episode.assert_called_once_with(self.file)
        detail._play_file.assert_not_called()
        SeruWindow._resume_home_title(window, card, command="restart")
        detail._play_file.assert_called_once_with(card["watch_files"][0], restart=True)
        detail._watch_files = [dict(card["watch_files"][0], inode=0)]
        with patch("seru.ui.window.Adw.Toast"):
            SeruWindow._resume_home_title(window, card, command="restart")
        self.assertEqual(detail._play_file.call_count, 1)
        detail._primary_playback.assert_not_called()

    def test_confirm_finish_blocks_live_session_cancel_and_rotated_target(self):
        card = self.card()
        window = Mock(_closing=False)
        player = window.playback_backend.snapshot
        player.state, player.title_ref = "paused", ("tv", "example")
        with patch("seru.ui.window.Adw.AlertDialog") as alert, patch("seru.ui.window.Adw.Toast"), \
                patch("seru.ui.window.watching_task") as worker:
            SeruWindow._continue_action(window, "finish", card)
            response = alert.new.return_value.connect.call_args.args[1]
            response(None, "cancel")
            response(None, "finish")
            worker.assert_not_called()
            player.state = "none"
            card["next_action"] = None
            response(None, "finish")
            worker.call_args.args[1](self.repo)
            self.assertTrue(self.repo.title_progress("tv", "example")["completed"])


class CardPresentationTests(unittest.TestCase):
    def test_episode_menu_time_and_live_states(self):
        file = media(5, season=2)
        saved = progress(file, position=60000, duration=540000)
        title = dict(library_type="tv", title_key="show")
        action = next_action(title, [file], saved, None)
        self.assertEqual(continue_caption(action, saved, "1:00"), "S2 E5 · 8 min left")
        self.assertEqual(list(dict(continue_choices(action))), ["play", "restart", "finish", "choose", "hide", "folder"])
        for state in ("playing", "paused"):
            session = dict(title_ref=("tv", "show"), state=state, episode_ref=5)
            live = next_action(title, [file], saved, session)
            self.assertEqual(state_label(live), state.title())
            self.assertNotIn("finish", dict(continue_choices(live)))

    def test_gaps_ranges_arcs_cours_and_absolute_numbers(self):
        first = dict(media(1), episode_end_number=2)
        self.assertEqual(gap_question(next_action({}, [first, media(4)], progress(first, completed=True), None)),
                         "Episode 3 unavailable · Play Episode 4 of Season 3?")
        for current, following in [
                (first, media(3)), (media(102), media(103)),
                (media(8, season=0, relative="Show/Arc 1/E8.mkv"), media(1, season=0, relative="Show/Arc 2/E1.mkv")),
                (media(12, season=1, relative="Show/Cour 1/E12.mkv"), media(1, season=2, relative="Show/Cour 2/E1.mkv"))]:
            action = next_action({}, [current, following], progress(current, completed=True), None)
            self.assertIs(target_file(action), following)
            self.assertFalse(gap_question(action))

    def test_golden_kamuy_season_transition_and_finale(self):
        season = [media(n, season=1) for n in range(1, 13)]
        following = dict(media(1, season=2), inode=101)
        saved = progress(season[-1], completed=True)
        files = season + [following]
        action = next_action({}, files, saved, None)
        self.assertEqual(detail_watch_line(action, files, {}),
                         ("In progress", "", "S1 complete (12/12) · Next: S2E1"))
        totals = season_totals({"seasons": [None, {"season_number": 1, "episode_count": 12}]})
        for final in (season, season + [dict(following, available=False)]):
            result = next_action({}, final, saved, None)
            self.assertEqual(detail_watch_line(result, final, totals), ("Episode finished", "", "S1E12"))
        self.assertNotIn("complete", detail_watch_line(action, files, {1: 13})[2])
        self.assertNotIn("complete", detail_watch_line(action, files[1:], {})[2])
        double = [dict(season[0], episode_end_number=2)] + files[2:]
        self.assertIn("(12/12)", detail_watch_line(action, double, {})[2])

    def test_watched_folder_boundary_without_a_playback_checkpoint(self):
        files = [media(n, season=1, location="tv") for n in range(1, 13)] + [media(1, season=2)]
        action = next_action({}, files, None, None)
        self.assertEqual(detail_watch_line(action, files, {1: 12}),
                         ("In progress", "", "S1 complete (12/12) · Next: S2E1"))
        self.assertNotIn("complete", detail_watch_line(action, files, {1: 14})[2])

    def test_logo_mapped_only_once_and_stale_result_ignored(self):
        self.assertEqual(logo_source({"provider": "tmdb", "provider_id": "21"}, None, "movie"), ("movie", 21))
        heading = Mock(_source=("tv", 22), _requested=False)
        with patch("seru.ui.title_heading.run_in_daemon_thread") as worker:
            heading.get_mapped.return_value = False
            TitleHeading._load(heading)
            worker.assert_not_called()
            heading.get_mapped.return_value = True
            TitleHeading._load(heading)
            TitleHeading._load(heading)
            worker.assert_called_once()
            ready = worker.call_args.args[1]
            heading._source = ("tv", 5)
            ready((Mock(), True))
            heading.set_visible_child.assert_not_called()

    def test_episode_picker_opens_matching_group_after_layout(self):
        tile = SimpleNamespace(media_file_id=9, group=2, flow_child=Mock())
        tile.flow_child.compute_bounds.return_value = (True, SimpleNamespace(get_y=lambda: 400))
        detail = Mock(_episode_tiles=[tile], _episode_selector_values=[1, 2])
        self.assertFalse(AnimeDetailPage.focus_episode(detail, 5))
        self.assertTrue(AnimeDetailPage.focus_episode(detail, 9))
        detail.episodes_heading.set_selected.assert_called_once_with(1)
        for _ in range(2):
            detail.add_tick_callback.call_args.args[0](None, None)
        tile.flow_child.grab_focus.assert_called_once()
        detail.scroll.get_vadjustment().set_value.assert_called_once_with(340)

"""Headless checks for Home navigation, asynchronous work and playback dispatch."""
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from seru.presentation.watch_state import next_action
from seru.ui.continue_card import playback_labels
from seru.ui.home import HomePage, _feature_index, _same_tiles
from seru.ui.library_detail import AnimeDetailPage
from seru.ui.navigation import NavigationMixin
from test_watch_state import media, progress


class HomeRefreshTests(unittest.TestCase):
    card = dict(library_type="tv", title_key="example", title="Example", anime_id=42)

    def test_feature_follows_identity_after_reorder_and_id_reuse(self):
        cards = [dict(self.card, library_type="anime"), dict(self.card, anime_id=99)]
        self.assertEqual(_feature_index(cards, ("tv", "example")), 1)
        self.assertEqual(_feature_index(cards[:1], ("tv", "example")), 0)
        tile = SimpleNamespace(card=self.card)
        self.assertTrue(_same_tiles([tile], [dict(cards[1], progress={"position_ms": 30000})]))
        self.assertFalse(_same_tiles([tile], [cards[0]]))
        self.assertFalse(_same_tiles([tile], [dict(self.card, backdrop_path="changed")]))

    def test_back_from_details_only_refreshes_affected_sections(self):
        window = Mock(active_view="home", library_type="anime")
        window.stack.get_visible_child_name.return_value = "detail"
        NavigationMixin.show_home(window)
        window.home_page.revisit.assert_called_once_with("anime")
        window.home_page.reload.assert_not_called()
        page = Mock(location_id="tv", _needs_reload=False, _errors={}, _pending=set())
        HomePage.revisit(page, "anime")
        page._load_status.assert_called_once()
        page.refresh_continue.assert_called_once()
        page._roll_pick.assert_called_once_with(keep_current=True)
        page.reload.assert_not_called()
        page._needs_reload = True
        HomePage.revisit(page, "anime")
        page.reload.assert_called_once()

    def test_hidden_continue_does_no_work_and_visible_queue_uses_actual_shelf(self):
        page = Mock(_slots={"continue": Mock(), "up_next": Mock()}, _hidden_sections={"continue"},
                    _pending=set(), _continue_cards=[], _session_state=None, _window_active=True)
        HomePage.refresh_continue(page)
        page._load.assert_not_called()
        page.refresh_up_next.assert_called_once()
        repo = Mock()
        for cards, expected in (([], set()), ([self.card], {("tv", "example")})):
            page._continue_cards = cards
            HomePage.refresh_up_next(page)
            page._load.call_args.args[1](repo)
            self.assertEqual(repo.up_next_titles.call_args.kwargs["continued"], expected)

    def test_hidden_and_superseded_jobs_cannot_apply_results(self):
        page = Mock(_generation=1, _requests={}, _jobs={}, _pending=set(), _errors={},
                    _restore_positions={}, _placeholders={}, _hidden_sections={"taste"})
        ready = Mock()
        with patch("seru.ui.home.dashboard_task") as task:
            HomePage._load(page, "taste", Mock(), ready, Mock())
            task.assert_not_called()
            for _ in range(3):
                HomePage._load(page, "recent", Mock(), ready, Mock())
            stale, current, cancelled = [call.args[2] for call in task.call_args_list]
            stale([], None)
            self.assertIn("recent", page._pending)
            current([self.card], None)
            HomePage.stop(page)
            cancelled([], None)
            ready.assert_not_called()
            page._hidden_sections.clear()
            HomePage._load(page, "taste", Mock(), ready, Mock())
            task.call_args.args[2]([self.card], None)
            ready.assert_called_once_with([self.card])

    def test_scroll_restores_after_allocation_and_respects_new_user_input(self):
        page = Mock(_generation=1, _restore_positions={"page": 480, "recent": 123, "rated": 88})
        vertical, row, moved = Mock(), Mock(), Mock()
        vertical.get_value.return_value = row.get_value.return_value = 0
        moved.get_value.return_value = 15
        page.get_vadjustment.return_value = vertical
        page._row.side_effect = lambda key: SimpleNamespace(
            scroller=SimpleNamespace(get_hadjustment=lambda: row if key == "recent" else moved))
        HomePage._restore_after_layout(page)
        tick = page.add_tick_callback.call_args.args[0]
        self.assertTrue(tick())
        vertical.set_value.assert_not_called()
        self.assertFalse(tick())
        vertical.set_value.assert_called_once_with(480)
        row.set_value.assert_called_once_with(123)
        moved.set_value.assert_not_called()

    def test_revisit_replaces_an_unavailable_pick_and_handles_empty_pool(self):
        page = Mock(_pick=self.card, _pick_filter="tv", _pick_side="preferred",
                    _pick_history=[("tv", "example")], _pick_use_favorites=False,
                    _pick_reason=None, _session_state=None, _window_active=True)
        repo = Mock()
        other = dict(self.card, title_key="other", anime_id=90)
        repo.home_title_card.return_value = self.card
        repo._title_cards.return_value = [self.card, other]
        repo._progress_index_files.side_effect = lambda identity: [
            {"location_id": "tv", "title_key": identity[1]}]
        repo._indexed_file_available.side_effect = lambda f: f["title_key"] == "other"
        repo.home_pick_action.return_value = (None, False)
        HomePage._roll_pick(page, keep_current=True)
        query = page._load.call_args.args[1]
        self.assertIs(query(repo)[0], other)
        repo._indexed_file_available.side_effect = lambda f: False
        self.assertIsNone(query(repo)[0])

    def test_gap_caption_and_confirmation_cancel_accept_and_stale_title(self):
        first, third = media(1), media(3)
        result = next_action(self.card, [first, third], progress(first, completed=True), None)
        self.assertEqual(playback_labels(result, None)[0], "Up next · S3 E3 · Episode 2 is unavailable.")
        detail = Mock(watching_identity=("tv", "example"), _next_action=result)
        with patch("seru.ui.library_detail.Adw.AlertDialog") as factory:
            dialog = factory.new.return_value
            for response, stale in (("cancel", False), ("play", True), ("play", False)):
                detail.watching_identity = ("tv", "example")
                AnimeDetailPage._perform_playback_action(detail, result.primary)
                dialog.set_default_response.assert_called_with("cancel")
                detail._play_file.assert_not_called()
                if stale:
                    detail.watching_identity = ("tv", "other")
                dialog.connect.call_args.args[1](dialog, response)
            detail._play_file.assert_called_once_with(third)

"""Playback action changes update existing Continue card controls."""
from types import SimpleNamespace
from unittest.mock import Mock
import unittest

from seru.presentation.watch_state import Action, NextAction
from seru.ui.continue_card import ContinueCard, playback_labels
from seru.ui.watching import watching_groups, _progress_fraction


class Control:
    def set_icon_name(self, value): self.icon = value
    def set_from_icon_name(self, value): self.icon = value
    def set_label(self, value): self.label = value
    def set_tooltip_text(self, value): self.tooltip = value
    def set_visible(self, value): self.visible = value
    def set_sensitive(self, value): self.sensitive = value
    def set_fraction(self, value): self.fraction = value
    def update_property(self, keys, values): self.accessible = values[0]


def card_controls(layout):
    controls = SimpleNamespace(layout=layout, timestamp=Control() if layout == "feature" else None,
                           open_button=Control(), caption=Control(), resume=Control(),
                           action_content=Control(), bar=Control())
    controls._episode_key = None
    controls._names = {}
    controls._show_caption = lambda: ContinueCard._show_caption(controls)
    controls._load_extras = Mock()
    return controls


class ContinueCardUpdateTests(unittest.TestCase):
    def test_action_updates_existing_controls_and_callback_data(self):
        controls = card_controls("grid")
        progress = {"item_kind": "episode", "episode_number": 2, "position_ms": 60000,
                    "duration_ms": 120000, "available": True}
        paused = NextAction("paused", "In progress", "", "Paused, Episode 2, 1:00",
                            Action("resume", "Resume", {"media_file_id": 1}), (),
                            current_label="Episode 2", progress_matches_current=True)
        card = {"title": "Example", "next_action": paused, "progress": progress}
        ContinueCard.update_action(controls, card)
        self.assertIs(controls.card, card)
        self.assertEqual(controls.caption.label, "E2 · Paused · 1:00 / 2:00")
        self.assertEqual(controls.action_content.label, "Resume")
        self.assertTrue(controls.resume.visible)
        self.assertTrue(controls.resume.sensitive)
        self.assertEqual(controls.resume.accessible, "Resume Example")
        self.assertEqual(controls.bar.fraction, .5)

        playing = NextAction("playing", "In progress", "", "Playing Episode 2", None, (),
                             current_label="Episode 2", progress_matches_current=False)
        changed = {**card, "next_action": playing}
        caption, button, bar = controls.caption, controls.resume, controls.bar
        ContinueCard.update_action(controls, changed)
        self.assertIs(controls.card, changed)
        self.assertEqual((controls.caption, controls.resume, controls.bar), (caption, button, bar))
        self.assertEqual(caption.label, "E2 · Playing")
        self.assertFalse(button.visible)
        self.assertFalse(button.sensitive)
        self.assertFalse(bar.visible)
        self.assertEqual(bar.fraction, 0)

    def test_saved_positions_are_visible_but_finished_items_have_no_bar(self):
        controls = card_controls("grid")
        progress = dict(position_ms=60000, duration_ms=120000, available=True)
        for kind, label, item, button in [
                ("continue", "Episode 4–5 of Season 2", "S2 E4–5 · 1:00 / 2:00", "Continue"),
                ("finished_next", "Episode 6 of Cour 2", "Finished Cour 2 E6", "Next"),
                ("finished_next", "Episode 7 of Yorknew Arc", "Finished Yorknew Arc E7", "Next"),
                ("finished", "Example", "Finished Movie", "Replay")]:
            file = {"item_kind": "movie" if kind == "finished" else "episode"}
            action = NextAction(kind, "", "", None, Action("play", "Play", file), (),
                                current_file=file, current_label=label, progress_matches_current=True)
            ContinueCard.update_action(controls, dict(title="Example", next_action=action, progress=progress))
            self.assertEqual((controls.caption.label, controls.action_content.label), (item, button))
            self.assertEqual(controls.bar.visible, kind == "continue")

    def test_live_timestamp_does_not_overwrite_saved_progress(self):
        controls = card_controls("feature")
        action = NextAction("playing", "", "", None, None, (), current_file={"episode_id": 4},
                            current_label="Episode 1 of Season 1")
        card = dict(title="Example", library_type="tv", title_key="example", next_action=action,
                    progress={"position_ms": 33_000})
        snapshot = SimpleNamespace(state="playing", title_ref=("tv", "example"), episode_ref=4,
                                   position_ms=75_000, duration_ms=100_000)
        ContinueCard.update_action(controls, card, snapshot=snapshot)
        self.assertEqual(controls.timestamp.label, "1:15 / 1:40  ·  Less than a minute remaining")
        self.assertEqual(controls.bar.fraction, .75)
        self.assertEqual(card["progress"]["position_ms"], 33_000)

    def test_missing_position_with_duration_is_safe(self):
        controls = card_controls("grid")
        ContinueCard.update_action(controls, {"title": "Example", "progress": {
            "duration_ms": 120000, "position_ms": None}})
        self.assertEqual(controls.bar.fraction, 0)

    def test_feature_labels_preserve_story_units_and_unknown_duration(self):
        action = NextAction("continue", "", "", None, None, (),
                            current_label="Episode 2–3 of Water Arc", progress_matches_current=True)
        self.assertEqual(playback_labels(action, {"position_ms": 3700000}, featured=True),
                         ("Water Arc · Episode 2–3", "1:01:40", "Resume"))
        self.assertEqual(playback_labels(action, {"position_ms": None})[1], "")

    def test_shelf_icon_and_accessible_action_follow_next_episode(self):
        controls = card_controls("shelf")
        action = NextAction("finished_next", "", "", None, Action("play_next", "Play Episode 3", {}),
                            (), current_label="Episode 2 of Cour 1")
        ContinueCard.update_action(controls, dict(title="Example", next_action=action))
        self.assertEqual(controls.action_content.icon, "media-skip-forward-symbolic")
        self.assertEqual(controls.resume.accessible, "Play Episode 3 Example")
        self.assertEqual(controls.caption.label, "Finished Cour 1 E2")

    def test_saved_and_automatic_memberships_are_independent(self):
        def entry(kind, saved=False):
            return dict(next_action=SimpleNamespace(kind=kind), automatic=kind != "unplayed",
                        watching_id="manual" if saved else None)
        current, following = entry("continue", True), entry("finished_next")
        done, missing = entry("finished", True), entry("unplayed", True)
        records = [current, following, done, missing]
        groups = watching_groups(records)
        self.assertEqual(groups["In Progress"], [current, following])
        self.assertEqual(groups["Up Next"], [current, done, missing])
        self.assertEqual(groups["Finished"], [done])
        self.assertEqual(groups["All"], records)
        self.assertIsNot(groups["All"], records)

    def test_progress_sort_handles_unknown_and_completed_files(self):
        self.assertEqual(_progress_fraction({}), 0)
        self.assertEqual(_progress_fraction(dict(progress=dict(position_ms=1, duration_ms=0))), 0)
        self.assertEqual(_progress_fraction(dict(progress=dict(position_ms=10, duration_ms=40))), .25)
        self.assertEqual(_progress_fraction(dict(progress=dict(completed=True))), 1)


if __name__ == "__main__":
    unittest.main()

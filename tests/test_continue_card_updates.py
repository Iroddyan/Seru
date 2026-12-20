"""Playback action changes update existing Continue card controls."""
from types import SimpleNamespace
import unittest

from seru.presentation.watch_state import Action, NextAction
from seru.ui.continue_card import ContinueCard, ContinueTileSlot
from seru.ui.library_gi import Gtk


class Control:
    def set_label(self, value): self.label = value
    def set_tooltip_text(self, value): self.tooltip = value
    def set_visible(self, value): self.visible = value
    def set_sensitive(self, value): self.sensitive = value
    def set_fraction(self, value): self.fraction = value
    def update_property(self, keys, values): self.accessible = values[0]


class ContinueCardUpdateTests(unittest.TestCase):
    def test_action_updates_existing_controls_and_callback_data(self):
        controls = SimpleNamespace(caption=Control(), resume=Control(), bar=Control())
        progress = {"item_kind": "episode", "episode_number": 2, "position_ms": 60000,
                    "duration_ms": 120000, "available": True}
        paused = NextAction("paused", "In progress", "", "Paused, Episode 2, 1:00",
                            Action("resume", "Resume", {"media_file_id": 1}), (),
                            current_label="Episode 2", progress_matches_current=True)
        card = {"title": "Example", "next_action": paused, "progress": progress}
        ContinueCard.update_action(controls, card)
        self.assertIs(controls.card, card)
        self.assertEqual(controls.caption.label, "Paused, Episode 2, 1:00")
        self.assertEqual(controls.resume.label, "Resume")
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
        self.assertEqual(caption.label, "Playing Episode 2")
        self.assertFalse(button.visible)
        self.assertFalse(button.sensitive)
        self.assertFalse(bar.visible)
        self.assertEqual(bar.fraction, 0)

    def test_missing_position_with_duration_is_safe(self):
        controls = SimpleNamespace(caption=Control(), resume=Control(), bar=Control())
        ContinueCard.update_action(controls, {"title": "Example", "progress": {
            "duration_ms": 120000, "position_ms": None}})
        self.assertEqual(controls.bar.fraction, 0)

    def test_tile_height_grows_with_content_and_resizes_its_slot(self):
        class Measured:
            def __init__(self, height): self.height = height
            def measure(self, orientation, width):
                self.asserted_measurement = (orientation, width)
                return self.height, self.height, -1, -1

        class Parent:
            def __init__(self): self.resize_count = 0
            def queue_resize(self): self.resize_count += 1

        parent = Parent()
        controls = SimpleNamespace(shade=Measured(90), resume=Measured(0),
                                   ROW_WIDTH=200, get_parent=lambda: parent)
        controls._measure_tile_height = lambda: ContinueCard._measure_tile_height(controls)
        controls.set_size_request = lambda width, height: setattr(controls, 'request', (width, height))
        ContinueCard._resize_to_fit(controls)
        self.assertEqual(controls.request, (200, 180))
        self.assertEqual(parent.resize_count, 1)

        # A longer status and a larger action can arrive after playback changes.
        controls.shade.height = 150
        controls.resume.height = 60
        ContinueCard._resize_to_fit(controls)
        self.assertEqual(controls.request, (200, 234))
        self.assertEqual(parent.resize_count, 2)
        slot = SimpleNamespace(_child=controls)
        self.assertEqual(ContinueTileSlot.do_measure(slot, Gtk.Orientation.VERTICAL, 200),
                         (234, 234, -1, -1))


if __name__ == "__main__":
    unittest.main()

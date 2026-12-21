"""Scan preferences are independent of the retired Advanced page."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

from seru.config.settings import Settings
from seru.ui.settings import SettingsPage


class ScanPreferenceTests(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "settings.json"

    def test_existing_preferences_and_legacy_pin(self):
        for enabled in (False, True):
            with self.subTest(enabled=enabled):
                original = {"probe_metadata": enabled, "advanced_pin_hash": "legacy",
                            "theatre_root": "/Theatre", "watch_changes": False}
                self.path.write_text(json.dumps(original))
                settings = Settings(self.path)
                self.assertIs(settings.data["probe_metadata"], enabled)
                self.assertEqual(json.loads(self.path.read_text()), original)
                settings.save()
                stored = json.loads(self.path.read_text())
                self.assertNotIn("advanced_pin_hash", stored)
                self.assertIs(stored["probe_metadata"], enabled)
                self.assertFalse(stored["watch_changes"])
                self.assertEqual(stored["theatre_root"], "/Theatre")

    def test_switch_and_default_survive_restart(self):
        settings = Settings(self.path)
        self.assertTrue(settings.data["probe_metadata"])
        page = Mock(settings=settings)
        for enabled in (False, True):
            page.probe_metadata.get_active.return_value = enabled
            SettingsPage._scanning_changed(page)
            self.assertIn("unapplied", page.scanning_status.set_label.call_args.args[0])
            SettingsPage._apply_scanning(page)
            page.on_saved.assert_called_once_with("scanning")
            page.on_saved.reset_mock()
            self.assertIs(Settings(self.path).data["probe_metadata"], enabled)

    def test_write_failure_does_not_apply_or_discard_draft(self):
        settings = Settings(self.path)
        settings.set_probe_metadata(False)
        page = Mock(settings=settings)
        page.probe_metadata.get_active.return_value = True
        with patch.object(settings, "save", side_effect=OSError("Read only")):
            SettingsPage._apply_scanning(page)
        self.assertFalse(settings.data["probe_metadata"])
        self.assertFalse(Settings(self.path).data["probe_metadata"])
        page.on_saved.assert_not_called()
        page.probe_metadata.set_active.assert_not_called()
        self.assertIn("Read only", page.scanning_status.set_label.call_args.args[0])

"""Home section settings survive restarts and tolerate old or damaged values."""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from seru.config.settings import HOME_SECTION_ORDER, Settings


class HomeSectionSettingsTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="seru-home-sections-")
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / "settings.json"
        self.settings = Settings(self.path)

    def test_defaults_and_saved_order_survive_restart(self):
        self.assertEqual(self.settings.home_sections(), (list(HOME_SECTION_ORDER), set()))
        order = list(reversed(HOME_SECTION_ORDER))
        self.settings.set_home_sections(order, {"continue", "pick"})
        self.assertEqual(Settings(self.path).home_sections(), (order, {"continue", "pick"}))

    def test_invalid_duplicate_and_missing_sections_are_normalized(self):
        self.settings.data["home_sections"] = {
            "order": ["pick", "bad", "pick", None, {}, "continue"],
            "hidden": ["recent", "bad", None, []],
        }
        order, hidden = self.settings.home_sections()
        self.assertEqual(order, ["pick", "continue"] + [k for k in HOME_SECTION_ORDER
                                                           if k not in {"pick", "continue"}])
        self.assertEqual(hidden, {"recent"})
        self.settings.data["home_sections"] = {"order": None, "hidden": "continue"}
        self.assertEqual(self.settings.home_sections(), (list(HOME_SECTION_ORDER), set()))

    def test_write_failure_keeps_previous_preferences(self):
        self.settings.set_home_sections(list(HOME_SECTION_ORDER), {"recent"})
        before = self.settings.home_sections()
        with patch.object(self.settings, "save", side_effect=OSError("disk full")):
            with self.assertRaises(OSError):
                self.settings.set_home_sections(list(reversed(HOME_SECTION_ORDER)), {"pick"})
        self.assertEqual(self.settings.home_sections(), before)
        self.assertEqual(Settings(self.path).home_sections(), before)

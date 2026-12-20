"""Theatre root validation, persistence, fallback, and isolated Settings actions."""
import copy
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from seru.config.settings import Settings


class TheatreRootSettingsTests(unittest.TestCase):
    def test_theatre_root_defaults_two_parents_above_unwatched(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "settings.json"
            settings = Settings(path)
            settings.data["unwatched_folder"] = "/mnt/Warehouse/Theatre/Main/Unwatched"
            self.assertEqual(settings.theatre_root(), Path("/mnt/Warehouse/Theatre"))

    def test_explicit_root_persists_and_none_restores_the_default(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "settings.json"
            settings = Settings(path)
            settings.data["unwatched_folder"] = "/mnt/Warehouse/Theatre/Main/Unwatched"
            override = Path(temporary) / "External Theatre"
            override.mkdir()
            settings.set_theatre_root(override)
            settings.save()
            self.assertEqual(Settings(path).theatre_root(), override)
            settings.set_theatre_root(None)
            settings.save()
            self.assertEqual(Settings(path).theatre_root(), Path("/mnt/Warehouse/Theatre"))

    def test_invalid_folder_preserves_previous_override(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            settings = Settings(root / "settings.json")
            settings.set_theatre_root(root)
            file = root / "file.txt"
            file.write_text("not a directory")
            for invalid in (file, root / "missing"):
                with self.subTest(path=invalid), self.assertRaisesRegex(ValueError, "existing folder"):
                    settings.set_theatre_root(invalid)
                self.assertEqual(settings.theatre_root(), root)

    def test_unreadable_folder_is_rejected(self):
        with tempfile.TemporaryDirectory() as temporary:
            settings = Settings(Path(temporary) / "settings.json")
            with patch("seru.config.settings.os.access", return_value=False):
                with self.assertRaisesRegex(ValueError, "readable and accessible"):
                    settings.set_theatre_root(Path(temporary))
            self.assertIsNone(settings.theatre_root())

    def test_expands_home_and_normalizes_path(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "Theatre").mkdir()
            settings = Settings(root / "settings.json")
            with patch("pathlib.Path.home", return_value=root), \
                    patch.dict("os.environ", {"HOME": str(root)}):
                settings.set_theatre_root(Path("~/Theatre/../Theatre"))
            self.assertEqual(settings.theatre_root(), root / "Theatre")


class StorageSettingsActionTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.settings = Settings(self.root / "settings.json")
        self.settings.data["unwatched_folder"] = str(self.root / "Main/Unwatched")
        self.settings.save()
        self.page = SimpleNamespace(settings=self.settings, theatre_root_row=Mock(),
                                    storage_status=Mock(), on_saved=Mock())

    def apply(self, text):
        from seru.ui.settings import SettingsPage
        self.page.theatre_root_row.get_text.return_value = text
        SettingsPage._apply_storage(self.page)

    def test_apply_and_clear_persist_without_changing_other_groups(self):
        before = copy.deepcopy(self.settings.data)
        override = self.root / "External"
        override.mkdir()
        self.apply(f"  {override}  ")
        self.assertEqual(Settings(self.settings.path).theatre_root(), override)
        self.page.on_saved.assert_called_once_with("storage")
        self.assertEqual(self.settings.data, {**before, "theatre_root": str(override)})
        self.apply("")
        self.assertEqual(Settings(self.settings.path).theatre_root(), self.root)
        self.assertEqual(self.settings.data, before)

    def test_invalid_path_does_not_save_or_notify(self):
        before = self.settings.path.read_bytes()
        self.apply(str(self.root / "Missing"))
        self.assertEqual(self.settings.path.read_bytes(), before)
        self.page.on_saved.assert_not_called()
        self.assertIn("existing folder", self.page.storage_status.set_label.call_args.args[0])

    def test_failed_save_rolls_back_in_memory_and_on_disk(self):
        before = copy.deepcopy(self.settings.data)
        saved = self.settings.path.read_bytes()
        with patch.object(self.settings, "save", side_effect=OSError("disk full")):
            self.apply(str(self.root))
        self.assertEqual(self.settings.data, before)
        self.assertEqual(self.settings.path.read_bytes(), saved)
        self.page.on_saved.assert_not_called()
        self.assertIn("disk full", self.page.storage_status.set_label.call_args.args[0])

    def test_clear_without_unwatched_folder_reports_missing_fallback(self):
        self.settings.data.pop("unwatched_folder")
        self.apply("")
        self.assertIsNone(Settings(self.settings.path).theatre_root())
        self.assertIn("Choose an Unwatched Folder", self.page.storage_status.set_label.call_args.args[0])


if __name__ == "__main__":
    unittest.main()

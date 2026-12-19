"""Theatre root follows Downloads by default and permits a future explicit override."""
from pathlib import Path
import tempfile
import unittest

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
            settings.set_theatre_root(Path("/media/External/Theatre"))
            settings.save()
            self.assertEqual(Settings(path).theatre_root(), Path("/media/External/Theatre"))
            settings.set_theatre_root(None)
            self.assertEqual(settings.theatre_root(), Path("/mnt/Warehouse/Theatre"))


if __name__ == "__main__":
    unittest.main()

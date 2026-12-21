"""Offline filmography artwork and navigation tests."""
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

from seru.ui.library_gi import Gdk, GLib
from seru.ui.portraits import load_portrait, portrait_urls
from seru.ui.tag_results import TagResultsPage

ANILIST = "https://s4.anilist.co/file/anilistcdn/staff/medium/"
TMDB = "https://image.tmdb.org/t/p/w185/example.jpg"


class PortraitTests(unittest.TestCase):
    def setUp(self):
        self.root = self.enterContext(TemporaryDirectory())
        self.enterContext(patch.dict("os.environ", XDG_CACHE_HOME=self.root))
        self.request = self.enterContext(patch("seru.ui.portraits.urlopen"))
        pixels = GLib.Bytes.new(b"\x80\x90\xaa\xff" * 16 * 24)
        image = Gdk.MemoryTexture.new(16, 24, Gdk.MemoryFormat.R8G8B8A8, pixels, 64)
        self.data = image.save_to_png_bytes().get_data()

    def test_only_real_provider_images(self):
        profiles = [
            dict(provider="anilist", portrait=ANILIST + "default.jpg"),
            dict(provider="anilist", portrait=ANILIST + "a-9.png"),
            dict(provider="anilist", portrait="https://example.org/image.jpg"),
            dict(provider="tmdb", portrait="/example.jpg"),
            dict(provider="tmdb", portrait="/../example.jpg"),
            dict(provider="tmdb", portrait=""),
        ]
        self.assertEqual(list(portrait_urls(profiles)), [ANILIST + "a-9.png", TMDB])

    def test_download_once_then_use_linked_cache_even_offline(self):
        self.request.return_value = BytesIO(self.data)
        self.assertEqual(load_portrait([TMDB]).get_width(), 16)
        self.assertEqual(self.request.call_args.args[0].full_url, TMDB)
        self.request.side_effect = OSError("offline")
        self.assertEqual(load_portrait([ANILIST + "other.png", TMDB]).get_height(), 24)
        self.request.assert_called_once()

    def test_corrupt_cache_and_failed_request_fall_back_to_other_profile(self):
        self.request.side_effect = [BytesIO(self.data), OSError("offline"), BytesIO(self.data)]
        load_portrait([TMDB])
        next((Path(self.root) / "seru/portraits").iterdir()).write_bytes(b"broken")
        self.assertIsNotNone(load_portrait([TMDB, ANILIST + "a.png"]))
        self.assertEqual(self.request.call_count, 3)

    def test_invalid_image_not_cached(self):
        self.request.return_value = BytesIO(b"<html>Not found</html>")
        self.assertIsNone(load_portrait([TMDB]))
        self.assertFalse((Path(self.root) / "seru/portraits").exists())

    def test_initials_and_stale_callbacks(self):
        page = Mock(_person_generation=5, tag_type="person")
        profile = dict(display_name="Alex Smith", provider="anilist", portrait=ANILIST + "default.jpg")
        with patch("seru.ui.tag_results.run_in_daemon_thread") as worker:
            TagResultsPage._show_portrait(page, [profile], 5)
            page.portrait.set_text.assert_called_once_with("Alex Smith")
            worker.assert_not_called()
            profile["portrait"] = ANILIST + "a.png"
            TagResultsPage._show_portrait(page, [profile], 5)
            ready = worker.call_args.args[1]
            ready("photo")
            page.portrait.set_custom_image.assert_called_with("photo")
            page._person_generation += 1
            ready("late")
            page.portrait.set_custom_image.assert_called_with("photo")

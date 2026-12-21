"""Offline fixture checks for the selected Home title and optional artwork."""
import io
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from seru.metadata import title_logos as logos, episode_titles
from seru.metadata.backdrops import BackdropStore
from seru.presentation.watch_state import next_action
from seru.ui.continue_card import ContinueCard
from seru.ui.home import HomePage
from seru.ui.home_feature import FeatureInfo, episode_key, home_continue, remaining_time
from seru.ui.library_background import fetch_episode_titles
from seru.ui.library_images import local_backdrop
from seru.ui.library_gi import Gdk, GLib
from test_continue_card_updates import card_controls
import test_progress as fixtures
from test_watch_state import media, progress


class FeatureTests(unittest.TestCase):
    def fixture(self, library="tv"):
        f = fixtures.ProgressTests()
        f.setUp()
        self.addCleanup(f.doCleanups)
        title, file, _ = f.index("Example", library=library)
        f.repo.set_title_progress(title, file, position_ms=32000, duration_ms=70000)
        return f.repo

    def test_local_metadata_override_correction_and_plain_synopsis(self):
        repo = self.fixture()
        BackdropStore(repo).save("tv", "example", "tv", 33, None, "none")
        repo.set_metadata_override("tv", "example", "tmdb", "99")
        repo.set_year_correction("tv", "example", 2015)
        repo.cache_metadata("tmdb", "99", json.dumps({
            "first_air_date": "2014-01-01", "vote_average": 8.96,
            "genres": [{"name": g} for g in ("Crime", "Drama", "Action")],
            "overview": "<b>One</b> &amp; two. ~!spoiler!~ (Source: Local)"}))
        with patch("socket.socket", side_effect=AssertionError("network on dashboard")):
            banner = home_continue(repo, None, True)[0]["feature_info"]
        self.assertEqual(banner.tmdb, ("tv", 99))
        self.assertEqual(banner.facts, "TV Shows  ·  2015  ·  Crime  ·  Drama  ·  ★ 9.0")
        self.assertEqual(banner.synopsis, "One & two.")

    def test_anilist_text_uses_independently_matched_tv_art(self):
        repo = self.fixture("anime")
        repo.set_metadata_match("anime", "example", "anilist", "35")
        repo.cache_metadata("anilist", "35", '{"averageScore":84, "description":"A story."}')
        BackdropStore(repo).save("anime", "example", "tv", 32, None, "none")
        info = home_continue(repo, None, True)[0]["feature_info"]
        self.assertEqual(info, FeatureInfo("Anime  ·  ★ 8.4", "A story.", ("tv", 32)))

    def test_separate_anilist_sequel_uses_its_own_art_without_changing_the_match(self):
        repo = self.fixture("anime")
        identity = ("anime", "example")
        store = BackdropStore(repo)
        store.save(*identity, "tv", 105248, "original.jpg", "ok")
        repo.set_metadata_match(*identity, "anilist", "120377")
        self.assertEqual(repo.metadata_backdrop(*identity)["artwork_path"], "original.jpg")
        repo.set_metadata_match(*identity, "anilist", "195539")
        with patch.dict(os.environ, XDG_CACHE_HOME=str(repo.database_path.parent)):
            art = repo.metadata_backdrop(*identity)
            card = home_continue(repo, None, True)[0]
        self.assertEqual(card["feature_info"].tmdb_season, 2)
        self.assertEqual(card["feature_info"].tmdb, ("tv", 105248))
        self.assertEqual(card["backdrop_path"], art["artwork_path"])
        self.assertEqual(card["feature_info"].local_frame, art["local_frame"])
        self.assertNotEqual(card["backdrop_path"], "original.jpg")
        self.assertEqual(store.row(*identity)["artwork_path"], "original.jpg")
        self.assertEqual(card["watch_files"][0]["season_number"], 1)
        frame, dest = art["local_frame"], Path(art["artwork_path"])
        with patch("seru.ui.library_images.generate_episode_thumbnail") as generate:
            self.assertIsNone(local_backdrop(dict(frame, inode=-1), dest))
            generate.assert_not_called()
            local_backdrop(frame, dest)
            generate.assert_called_once_with(Path(frame["root_path"]) / frame["relative_path"],
                                             dest, frame["duration_seconds"], hero=True)
            dest.parent.mkdir(parents=True)
            dest.write_bytes(b"cached")
            self.assertEqual(local_backdrop(frame, dest), dest)
            self.assertEqual(generate.call_count, 1)
        repo.set_metadata_override(*identity, "tmdb", "105248")
        self.assertEqual(repo.metadata_backdrop(*identity)["artwork_path"], "original.jpg")

    def test_episode_names_use_the_mapped_season_without_reusing_the_original(self):
        with patch("seru.metadata.sync.load_tmdb_credential", return_value=""), \
                patch.object(episode_titles, "load_episode_titles") as fetch:
            fetch.return_value = {(2, 1): "Sequel", (0, 2): "Special"}
            self.assertEqual(fetch_episode_titles(105248, {0, 1}, 2),
                             {(1, 1): "Sequel", (0, 2): "Special"})
            fetch.assert_called_once_with(105248, {0, 2}, "")
            fetch.return_value = {}
            self.assertEqual(fetch_episode_titles(105248, {1}, 2), {})
            fetch.assert_called_with(105248, {2}, "")
            fetch_episode_titles(105248, {1})
            fetch.assert_called_with(105248, {1}, "")

    def test_no_metadata_and_bad_movie_payload_fall_back(self):
        repo = self.fixture("movies")
        self.assertEqual(home_continue(repo, None, True)[0]["feature_info"], FeatureInfo("Movies"))
        repo.set_metadata_match("movies", "example", "tmdb", "33")
        repo.cache_metadata("tmdb", "33", "bad")
        info = home_continue(repo, None, True)[0]["feature_info"]
        self.assertEqual(info, FeatureInfo("Movies", "", ("movie", 33)))

    def test_next_names_are_bound_to_the_displayed_episode_and_season(self):
        tile = card_controls("feature")
        first, last = media(2, season=1), media(1, season=2)
        saved = progress(first, completed=True)
        action = next_action({}, [first, last], saved, None)
        ContinueCard.update_action(tile, dict(title="Example", next_action=action, progress=saved))
        ContinueCard._show_names(tile, {(1, 2): "Old episode"})
        self.assertEqual(tile.caption.label, "Up next · Season 2 · Episode 1")
        ContinueCard._show_names(tile, {(2, 1): "The return"})
        self.assertEqual(tile.caption.label, "Up next · Season 2 · Episode 1 · The return")
        self.assertFalse(tile.timestamp.visible)
        self.assertFalse(tile.bar.visible)
        self.assertIsNone(episode_key(next_action({}, [media(movie=True)], None, None)))
        self.assertIsNone(episode_key(next_action({}, [dict(first, episode_end_number=3)], None, None)))

    def test_remaining_time_handles_unknown_and_completed_positions(self):
        self.assertEqual(remaining_time(1934000, 2840000), "15 minutes remaining")
        self.assertEqual(remaining_time(20_000, 80_000), "1 minute remaining")
        for position, duration in [(None, 30000), (2000, None), (32, 0), (100, 100), (110, 100)]:
            self.assertEqual(remaining_time(position, duration), "")

    def test_only_mapped_banner_fetches_once_per_season(self):
        tile = Mock(feature=FeatureInfo(tmdb=("tv", 1)),
                    _requested_seasons=set(), _episode_key=(1, 5))
        with patch("seru.ui.continue_card.run_in_daemon_thread") as worker:
            tile.get_mapped.return_value = False
            ContinueCard._load_extras(tile)
            worker.assert_not_called()
            tile.get_mapped.return_value = True
            ContinueCard._load_extras(tile)
            tile._episode_key = (1, 6)
            ContinueCard._load_extras(tile)
            self.assertEqual(worker.call_count, 1)
            tile._episode_key = (2, 1)
            ContinueCard._load_extras(tile)
            self.assertEqual(worker.call_count, 2)

    def test_saving_after_rotation_targets_original_identity(self):
        original = dict(library_type="tv", title_key="example", anime_id=2)
        hero = Mock(card=dict(original, library_type="anime"))
        shelf = Mock(card=original)
        page = Mock(_continue_widgets=[hero, shelf], _pick=original)
        button = Mock()
        HomePage._toggle_saved(page, original, button)
        button.set_sensitive.assert_called_with(False)
        page._on_toggle_watching.call_args.args[2](True, None)
        button.set_sensitive.assert_called_with(True)
        hero.update_membership.assert_not_called()
        shelf.update_membership.assert_called_once_with(True)
        page._pick_queue_button.set_label.assert_called_once_with("Remove from Up Next")
        page.refresh_up_next.assert_called_once()


class LogoTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        env = patch.dict(os.environ, XDG_CACHE_HOME=temp.name)
        env.start()
        self.addCleanup(env.stop)
        key = patch.object(logos, "load_tmdb_credential", return_value="fixture")
        self.key = key.start()
        self.addCleanup(key.stop)

    @staticmethod
    def png(color=0xffffffff, transparent=True):
        pixel = color.to_bytes(4, "big")
        row = (bytes(32) if transparent else pixel * 8) + pixel * 16
        image = Gdk.MemoryTexture.new(24, 10, Gdk.MemoryFormat.R8G8B8A8,
                                      GLib.Bytes.new(row * 10), 24 * 4)
        return image.save_to_png_bytes().get_data()

    def test_transparent_title_logo_preference_cache_and_offline_reuse(self):
        data = {"logos": [{"file_path": "/ja.png", "iso_639_1": "ja"},
                          {"file_path": "/en.png", "iso_639_1": "en"},
                          {"file_path": "/../bad.png", "iso_639_1": "en", "vote_average": 10}]}
        with patch.object(logos, "_get_json", return_value=data) as query, \
                patch.object(logos.urllib.request, "urlopen", return_value=io.BytesIO(self.png())) as get:
            image, dark = logos.load_title_logo("tv", 25)
            self.assertFalse(dark)
            self.assertEqual(image.get_width(), 24)
            self.assertEqual(query.call_args.args[0], "/tv/25/images")
            self.assertTrue(get.call_args.args[0].endswith("/w500/en.png"))
            self.key.return_value = ""
            self.assertIsNotNone(logos.load_title_logo("tv", 25))
            self.assertIsNone(logos.load_title_logo("movie", 25))
            query.assert_called_once()
            get.assert_called_once()

    def test_opaque_or_empty_images_keep_text_and_dark_lettering_gets_a_plate(self):
        for image in [self.png(transparent=False), self.png(color=0)]:
            self.assertIsNone(logos._decode(image))
        self.assertTrue(logos._decode(self.png(0x101010ff))[1])
        with self.assertRaises(logos.TmdbError):
            logos._decode(b"Not an image")

    def test_corrupt_cache_is_repaired_and_film_and_tv_art_stay_separate(self):
        cache = episode_titles._cache_path(25).parent.parent / "title-logos"
        cache.mkdir(parents=True)
        path = cache / "movie-25.png"
        path.write_bytes(b"truncated")
        data = {"logos": [{"file_path": "/title.png", "iso_639_1": "en"}]}
        with patch.object(logos, "_get_json", return_value=data) as query, \
                patch.object(logos.urllib.request, "urlopen", return_value=io.BytesIO(self.png())):
            self.assertIsNotNone(logos.load_title_logo("movie", 25))
            self.assertEqual(query.call_args.args[0], "/movie/25/images")
            self.assertEqual(path.read_bytes(), self.png())
            self.assertFalse((cache / "tv-25.png").exists())

    def test_temporary_failure_can_retry_and_known_miss_is_cached(self):
        with patch.object(logos, "_get_json", side_effect=[logos.TmdbError("offline"), {"logos": []}]) as query:
            for _ in range(3):
                self.assertIsNone(logos.load_title_logo("movie", 4))
            self.assertEqual(query.call_count, 2)

    def test_expired_episode_names_still_work_without_credential(self):
        path = episode_titles._cache_path(25)
        path.parent.mkdir(parents=True)
        path.write_text('{"seasons":{"2":{"3":"Third"}}}')
        with patch.object(episode_titles, "_get_json", side_effect=AssertionError("network")):
            self.assertEqual(episode_titles.load_episode_titles(25, {2}, ""), {(2, 3): "Third"})

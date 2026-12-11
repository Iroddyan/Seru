"""Offline regressions for optional episode-name failures and cache lifetime."""
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from urllib.error import HTTPError, URLError

from seru.metadata import episode_titles as titles
from seru.metadata.backdrops import TmdbError, _get_json


class EpisodeTitleTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="seru-episode-test-")
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / "episode-titles.json"
        patcher = patch.object(titles, "_cache_path", return_value=self.path)
        patcher.start()
        self.addCleanup(patcher.stop)
        clock = patch.object(titles.time, "time", return_value=10_000_000)
        self.clock = clock.start()
        self.addCleanup(clock.stop)

    def legacy(self, *, timestamp=1, seasons=None):
        self.path.write_text(json.dumps({"fetched_at": timestamp, "seasons": seasons or {"1": {"1": "Cached title"}}}))

    def test_missing_season_does_not_discard_other_seasons_and_is_remembered(self):
        with patch.object(titles, "_get_json", side_effect=[
            {"episodes": [{"episode_number": 1, "name": "First"}]},
            TmdbError("HTTP 404", status_code=404),
            {"episodes": [{"episode_number": 1, "name": "Third"}]},
        ]) as fetch:
            expected = {(1, 1): "First", (3, 1): "Third"}
            self.assertEqual(titles.load_episode_titles(42, {1, 2, 3}, "key"), expected)
            self.assertEqual(fetch.call_count, 3)
            fetch.reset_mock()
            self.assertEqual(titles.load_episode_titles(42, {1, 2, 3}, "key"), expected)
            fetch.assert_not_called()
        self.clock.return_value += titles._MISSING_TTL + 1
        with patch.object(titles, "_get_json", return_value={"episodes": [{"episode_number": 1, "name": "Now available"}]}) as fetch:
            self.assertEqual(titles.load_episode_titles(42, {1, 2, 3}, "key")[(2, 1)], "Now available")
            fetch.assert_called_once()
            self.assertIn("season/2", fetch.call_args.args[0])

    def test_outage_returns_stale_names_fetches_other_seasons_and_can_retry(self):
        self.legacy()
        with patch.object(titles, "_get_json", side_effect=[TmdbError("offline"), {"episodes": [{"episode_number": 1, "name": "Second"}]}]), self.assertLogs(titles.logger, level="WARNING") as logs:
            self.assertEqual(titles.load_episode_titles(42, {1, 2}, "key"), {(1, 1): "Cached title", (2, 1): "Second"})
        self.assertIsNone(logs.records[0].exc_info)
        with patch.object(titles, "_get_json", return_value={"episodes": [{"episode_number": 1, "name": "Recovered"}]}) as fetch:
            self.assertEqual(titles.load_episode_titles(42, {1, 2}, "key")[(1, 1)], "Recovered")
            fetch.assert_called_once()

    def test_http_auth_and_server_failures_are_not_cached_as_missing(self):
        for status in (401, 403, 429, 500):
            with self.subTest(status=status), patch.object(titles, "_get_json", side_effect=TmdbError("failure", status_code=status)) as fetch, self.assertLogs(titles.logger, level="WARNING"):
                self.assertEqual(titles.load_episode_titles(42, {1}, "key"), {})
                self.assertEqual(titles.load_episode_titles(42, {1}, "key"), {})
                self.assertEqual(fetch.call_count, 2)
                self.assertFalse(self.path.exists())

    def test_refreshing_one_season_does_not_extend_another_seasons_lifetime(self):
        self.legacy(timestamp=10_000_000 - titles._CACHE_TTL + 10)
        with patch.object(titles, "_get_json", return_value={"episodes": []}):
            titles.load_episode_titles(42, {2}, "key")
        self.clock.return_value += 11
        with patch.object(titles, "_get_json", return_value={"episodes": []}) as fetch:
            titles.load_episode_titles(42, {1}, "key")
            fetch.assert_called_once()

    def test_malformed_cache_and_episode_entries_do_not_break_lookup(self):
        for raw in ('[]', 'null', '{"seasons":[]}', '{"seasons":{"x":[],"1":[]}}', '{broken'):
            with self.subTest(raw=raw):
                self.path.write_text(raw)
                with patch.object(titles, "_get_json", return_value={"episodes": [None, {}, {"episode_number": "bad", "name": "Bad"}, {"episode_number": 1, "name": " Good "}]}):
                    self.assertEqual(titles.load_episode_titles(42, {1}, "key"), {(1, 1): "Good"})

    def test_missing_resource_preserves_previously_cached_names(self):
        self.legacy()
        with patch.object(titles, "_get_json", side_effect=TmdbError("missing", status_code=404)):
            self.assertEqual(titles.load_episode_titles(42, {1}, "key"), {(1, 1): "Cached title"})

    def test_cache_write_failure_does_not_discard_fetched_names(self):
        self.path.mkdir()
        with patch.object(titles, "_get_json", return_value={"episodes": [{"episode_number": 1, "name": "First"}]}), self.assertLogs(titles.logger, level="WARNING"):
            self.assertEqual(titles.load_episode_titles(42, {1}, "key"), {(1, 1): "First"})
        self.assertFalse(list(self.path.parent.glob("tmp*")))

    def test_invalid_response_preserves_stale_cache(self):
        self.legacy()
        with patch.object(titles, "_get_json", return_value={"episodes": None}), self.assertLogs(titles.logger, level="WARNING"):
            self.assertEqual(titles.load_episode_titles(42, {1}, "key"), {(1, 1): "Cached title"})


class TmdbTransportTests(unittest.TestCase):
    def test_http_status_survives_wrapping(self):
        error = HTTPError("https://example.invalid", 404, "Not Found", None, None)
        with patch("seru.metadata.backdrops.urllib.request.urlopen", side_effect=error), self.assertRaises(TmdbError) as raised:
            _get_json("/tv/42/season/2", "key")
        self.assertEqual(raised.exception.status_code, 404)
        self.assertNotIn("api_key", str(raised.exception))

    def test_network_error_is_not_mislabeled_missing(self):
        with patch("seru.metadata.backdrops.urllib.request.urlopen", side_effect=URLError("offline")), self.assertRaises(TmdbError) as raised:
            _get_json("/tv/42/season/2", "key")
        self.assertIsNone(raised.exception.status_code)

    def test_non_object_response_is_rejected(self):
        with patch("seru.metadata.backdrops.urllib.request.urlopen", return_value=io.StringIO("[]")), self.assertRaises(TmdbError):
            _get_json("/tv/42/season/2", "key")


class ShutdownTests(unittest.TestCase):
    def test_keyboard_interrupt_exits_without_traceback(self):
        from seru.app import main
        with patch("seru.app.SeruApplication") as application:
            application.return_value.run.side_effect = KeyboardInterrupt
            self.assertEqual(main(), 130)

    def test_normal_exit_status_is_preserved(self):
        from seru.app import main
        with patch("seru.app.SeruApplication") as application:
            application.return_value.run.return_value = 0
            self.assertEqual(main(), 0)

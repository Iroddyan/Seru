"""Checks for the final dashboard changes, using local fixtures and no display."""
from datetime import date, datetime, timezone
import json
from pathlib import Path
import unittest
from unittest.mock import Mock, patch

import test_progress
from seru.library.storage_history import last_scanned_label
from seru.media.ffprobe import MediaMetadata, probe_media
from seru.ui.statistics import StatisticsPage, reanalyze_file
from seru.ui.statistics_storage import StorageSection
from seru.ui.statistics_widgets import month_ranges, storage_scale, storage_formatter


class PlotTests(unittest.TestCase):
    def test_month_options_only_offer_distinct_charts(self):
        today = date(2026, 12, 21)
        rows = [("2026-10", 140), ("2026-11", 95), ("2026-12", 20)]
        self.assertFalse(month_ranges([], today))
        self.assertEqual(len(month_ranges(rows, today)), 1)
        rows.append(("2026-08", 1))
        self.assertEqual(len(month_ranges(rows, today)), 2)
        rows.append(("2026-02", 1))
        self.assertEqual(list(month_ranges(rows, today)), ["3 mo", "6 mo", "12 mo"])

    def test_storage_padding_and_readout(self):
        start = 1689 * 1024**3
        end = start + round(4.6 * 1024**3)
        low, high = storage_scale([start, end])
        self.assertTrue(0 < low < start < end < high)
        self.assertLess((end-start)/(high-low), .35)
        fmt = storage_formatter(low, high)
        self.assertEqual(len({fmt(low+(high-low)*i//4) for i in range(5)}), 5)
        self.assertEqual(storage_scale([0, 0])[0], 0)
        section = Mock(_scope="Theatre", _days=30)
        def sample(day, size):
            return datetime(2026, 12, day, 11, 18, tzinfo=timezone.utc), size
        with patch("seru.ui.statistics_storage.storage_samples") as samples:
            for values, expected in [([start, end], "+4.6 GiB"), ([end, start], "−4.6 GiB"),
                                     ([start, start], "0 B"), ([start], ""), ([], "")]:
                samples.return_value = [sample(19 + i, n) for i, n in enumerate(values)]
                StorageSection._render_chart(section)
                self.assertEqual(section.net_change.set_label.call_args.args[0],
                                 f"Net change  {expected}" if expected else "")

    def test_storage_timestamp_names_its_source(self):
        when = datetime(2026, 12, 21, 11, 18).astimezone()
        self.assertEqual(last_scanned_label(when.isoformat()), "Storage scanned · 21 Dec 2026 · 11:18")


class FileActionTests(unittest.TestCase):
    def setUp(self):
        self.fixture = test_progress.ProgressTests()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.repo = self.fixture.repo
        _, self.key, self.path = self.fixture.index("Series", "tv", "Episode 01 [test].mp4")
        self.fixture.index("Series", "tv", "Episode 02.mp4", 2)
        self.entry = self.repo.missing_duration_files()[0]
        self.assertEqual(self.entry["media_file_id"], self.key)
        self.metadata = MediaMetadata("hevc", "aac", 1280, 718, 1234.5)

    def test_reanalyze_targets_one_file_and_updates_totals(self):
        before = self.path.read_bytes()
        with patch("seru.ui.statistics.probe_media", return_value=self.metadata) as probe:
            reanalyze_file(self.repo, self.entry)
            probe.assert_called_once_with(self.path)
        summary = self.repo.statistics_dashboard()["all"]
        self.assertEqual((summary["timed_files"], summary["files"], summary["seconds"]), (1, 2, 1234))
        self.assertEqual(len(self.repo.missing_duration_files()), 1)
        self.assertEqual(self.path.read_bytes(), before)

    def test_probe_uses_video_duration_when_container_time_is_absent(self):
        result = {"format": {"duration": "N/A"},
                  "streams": [{"codec_type": "video", "duration": "42.5"}]}
        with patch("seru.media.ffprobe.subprocess.run", return_value=Mock(stdout=json.dumps(result))):
            self.assertEqual(probe_media(self.path).duration_seconds, 42.5)

    def test_stale_file_neither_opened_nor_written(self):
        def replace(path):
            path.write_bytes(b"replacement media")
            return self.metadata
        with patch("seru.ui.statistics.probe_media", side_effect=replace):
            with self.assertRaisesRegex(ValueError, "unavailable or changed"):
                reanalyze_file(self.repo, self.entry)
        with self.assertRaises(ValueError):
            self.repo.statistics_file_path(self.entry)
        self.assertEqual(len(self.repo.missing_duration_files()), 2)

    def test_missing_result_and_concurrent_index_update(self):
        with self.assertRaisesRegex(ValueError, "No usable duration"):
            self.repo.save_statistics_probe(self.entry, MediaMetadata(None, None, None, None, None))
        self.assertEqual(len(self.repo.missing_duration_files()), 2)
        self.repo.connection.execute("UPDATE media_files SET duration_seconds=50 WHERE media_file_id=?", (self.key,))
        self.repo.commit()
        with self.assertRaisesRegex(ValueError, "index changed"):
            self.repo.save_statistics_probe(self.entry, self.metadata)
        self.assertEqual(self.repo.statistics_dashboard()["all"]["seconds"], 50)

    def test_show_in_folder_passes_exact_file_to_native_launcher(self):
        page = Mock(_closed=False)
        def run(_database, task, done):
            done(task(self.repo), None)
        with patch("seru.ui.statistics.dashboard_task", side_effect=run), patch("seru.ui.statistics.Gtk") as gtk:
            StatisticsPage._show_in_folder(page, self.entry)
            launch = gtk.FileLauncher.new
            self.assertEqual(Path(launch.call_args.args[0].get_path()), self.path)
            launch.return_value.open_containing_folder.assert_called_once()
            self.assertEqual(launch.return_value.open_containing_folder.call_args.args[0], page.get_root())

    def test_no_duplicate_probe_and_recover_from_failure(self):
        page = Mock(_analyzing=set(), _closed=False)
        with patch("seru.ui.statistics.dashboard_task") as schedule:
            StatisticsPage._reanalyze(page, self.entry)
            StatisticsPage._reanalyze(page, self.entry)
            schedule.assert_called_once()
            schedule.call_args.args[2](None, "Unavailable")
            self.assertFalse(page._analyzing)
            page.reload.assert_not_called()
            StatisticsPage._reanalyze(page, self.entry)
            schedule.call_args.args[2](None, None)
            page.reload.assert_called_once()

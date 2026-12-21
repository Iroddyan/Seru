"""Headless statistics checks with fixture data and recorded drawing calls."""
from datetime import date, datetime, timedelta, timezone
from unittest.mock import Mock, patch
import unittest

import test_progress
from seru.library.storage_history import folder_changes
from seru.ui.statistics import _duration_note
from seru.ui.statistics_storage import _tree_store
from seru.ui.statistics_widgets import Trend, month_window, percent, storage_formatter
from seru.ui.window import SeruWindow


class InsightsTests(unittest.TestCase):
    def test_window_trims_only_outer_months_and_handles_one_bar(self):
        points = month_window([("2026-09", 5), ("2026-11", 4)], 12, date(2026, 12, 1))
        self.assertEqual([value for _, value in points], [5, 0, 4])
        self.assertEqual(month_window([], 3, date.today()), [])
        chart = Mock()
        Trend.set_data(chart, points[:1])
        self.assertEqual(chart.offsets, [.5])
        chart.set_visible.assert_called_with(True)

    def test_tib_scale_has_distinct_gridlines(self):
        for diff in (4, 4 * 1024**2, 5 * 1024**3, 110 * 1024**3):
            low = 1690 * 1024**3
            fmt = storage_formatter(low, low + diff)
            self.assertEqual(len({fmt(low + round(diff * i / 4)) for i in range(5)}), 5)

    def test_steps_and_bars_use_distinct_geometry(self):
        chart = Mock(index=0)
        chart.create_pango_layout.return_value.get_pixel_size.return_value = (42, 14)
        points = [("19 Dec 2026", 1), ("21 Dec 2026", 8)]
        with patch("seru.ui.statistics_widgets.PangoCairo.show_layout"), \
                patch("seru.ui.statistics_widgets._color"), patch("seru.ui.statistics_widgets.cairo.LinearGradient"):
            cr = Mock()
            Trend.set_data(chart, points, times=[0, 2])
            Trend._draw(chart, None, cr, 500, 170)
            cr.curve_to.assert_not_called()
            segments = [c.args for c in cr.line_to.call_args_list]
            step = [y for x, y in segments if x == chart.positions[1]]
            self.assertTrue(14 < step[1] < step[0] < 142)
            self.assertGreater(chart.positions[0], 56)
            self.assertLess(chart.positions[1], 476)
            Trend.set_data(chart, points)
            Trend._draw(chart, None, cr, 500, 170)
            self.assertEqual(cr.rectangle.call_count, 2)

    def test_calendar_span_and_nested_changes(self):
        now = datetime(2026, 12, 21, 8, tzinfo=timezone.utc)
        def snapshot(at, size, root="/T"):
            nodes = [{"path": p, "bytes": size} for p in ("/T", "/T/Main", "/T/Main/Anime")]
            return {"root": root, "taken_at": at.isoformat(), "payload": {"nodes": nodes}}
        rows = [snapshot(now - timedelta(days=6), 99, "/other"),
                snapshot(now - timedelta(hours=34), 42), snapshot(now, 30)]
        span, changes = folder_changes(rows, "/T", 7, now)
        self.assertEqual(span, 2)
        self.assertEqual(changes, {"/T/Main": "−12 B", "/T/Main/Anime": "−12 B"})
        _, roots = _tree_store(rows[-1]["payload"]["nodes"], "/T", changes)
        self.assertEqual(roots[0].children.get_item(0).delta, "−12 B")
        self.assertEqual(folder_changes(rows[-1:], "/T", 7, now), (0, {}))

    def test_missing_duration_file_selection_and_stale_index(self):
        self.assertEqual(_duration_note(5790, 5788), "Duration missing for 2 files")
        self.assertEqual(percent(2435, 5790), "42.1%")
        self.assertNotEqual(percent(5788, 5790), "100.0%")
        f = test_progress.ProgressTests()
        f.setUp()
        self.addCleanup(f.doCleanups)
        _, measured, _ = f.index("Measured", "tv", "E1.mkv")
        _, first, _ = f.index("Example", "tv", "E1.mkv")
        _, second, _ = f.index("Example", "tv", "E2.mkv", 2)
        f.repo.connection.execute("UPDATE media_files SET duration_seconds=60 WHERE media_file_id=?", (measured,))
        f.repo.commit()
        files = f.repo.missing_duration_files()
        self.assertEqual([item["media_file_id"] for item in files], [first, second])
        self.assertEqual(f.repo.missing_duration_files(1, 1), files[1:])
        window = Mock()
        window.detail_page.watching_identity = ("tv", "example")
        with patch("seru.ui.window.open_repository") as op, patch("seru.ui.window.Adw.Toast"):
            op.return_value.__enter__.return_value = f.repo
            SeruWindow._play_statistics_file(window, files[1])
            self.assertEqual(window.detail_page._play_file.call_args.args[0]["media_file_id"], second)
            f.repo.connection.execute("UPDATE media_files SET modified_ns=1")
            SeruWindow._play_statistics_file(window, files[1])
            window.detail_page._play_file.assert_called_once()
            window.toasts.add_toast.assert_called_once()

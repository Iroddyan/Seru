"""Dashboard calculations and storage controls, without constructing a display."""
from datetime import date, datetime, timedelta, timezone
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, call, patch

import test_progress
from seru.library.storage_history import archive_nodes, reclaimable_bytes, storage_samples
from seru.ui.statistics import _metric, _title_count_note, watching_counts
from seru.ui.statistics_storage import StorageSection, _tree_store, _create_children, Gtk
from seru.ui.statistics_widgets import month_window, percent, Trend


class StatisticsTests(unittest.TestCase):
    def test_metric_heading_stays_on_one_line_and_shares_row_height(self):
        headings = Mock()
        with patch("seru.ui.statistics.Gtk") as gtk, patch("seru.ui.statistics.column"), \
                patch("seru.ui.statistics.label") as label:
            _metric("Indexed titles", "256", "139 movies", "view-grid-symbolic", 0, headings)
        headings.add_widget.assert_called_once_with(gtk.Box.return_value)
        self.assertIn(call("Indexed titles", "heading", wrap=False), label.call_args_list)

    def test_title_count_note_reports_shared_titles(self):
        self.assertIn("12 titles have files in both Watched and Unwatched", _title_count_note(256, 173, 95))
        self.assertIn("1 title has files", _title_count_note(3, 2, 2))
        self.assertIn("counts once", _title_count_note(3, 1, 2))

    def test_ninety_day_storage_trend_keeps_small_changes_at_large_sizes(self):
        trend = Mock()
        base = 1700 * 1024**3
        points = [(str(i), base + i * 1024**2) for i in range(90)]
        Trend.set_data(trend, points, times=[i * 86400 for i in range(90)])
        self.assertLess(trend.scale[0], base)
        self.assertGreater(trend.scale[1], points[-1][1])
        self.assertEqual((trend.offsets[0], trend.offsets[-1]), (0, 1))
        self.assertEqual(len(set(trend.offsets)), 90)

    def test_months_include_gaps_and_year_boundary(self):
        rows = [("2025-11", 9), ("2025-12", 2), ("2026-02", 5)]
        points = month_window(rows, 3, date(2026, 2, 8))
        self.assertEqual([v for _, v in points], [2, 0, 5])
        self.assertTrue(points[0][0].endswith("2025"))
        self.assertEqual(percent(1, 0), "—")
        self.assertEqual(percent(1, 5000), "<0.1%")
        self.assertEqual(percent(1, 4), "25.0%")

    def test_trend_uses_elapsed_time_and_supports_a_flat_series(self):
        trend = Mock()
        Trend.set_data(trend, [("a", 42), ("b", 42), ("c", 42)], times=[4, 5, 14])
        self.assertEqual(sum(trend.scale) / 2, 42)
        self.assertEqual(trend.offsets, [0, .1, 1])
        trend.select.assert_called_once_with(2)
        Trend.set_data(trend, [("a", 42)], times=[4])
        trend.set_visible.assert_called_with(False)

    def test_watching_links_match_next_episode_and_overlapping_queue(self):
        f = test_progress.ProgressTests()
        f.setUp()
        self.addCleanup(f.doCleanups)
        title, media, _ = f.index("Series", "tv", "E01.mkv")
        f.index("Series", "tv", "E02.mkv", 2)
        f.repo.set_watching(title, True)
        f.repo.set_title_progress(title, media, position_ms=60000, duration_ms=60000, completed=True)
        film, item, _ = f.index("Film", "movies", "Film.mkv")
        f.repo.set_title_progress(film, item, position_ms=60000, duration_ms=60000, completed=True)
        self.assertEqual(watching_counts(f.repo, None),
                         {"In Progress": 1, "Up Next": 1, "Caught Up": 0, "Finished": 1, "All": 2})


class StorageTests(unittest.TestCase):
    def test_topmost_archive_and_trash_only(self):
        payload = {"nodes": [{"path": "/T/Main/Archive/Archive", "bytes": 50},
                             {"path": "/T/Main/Archive", "bytes": 70},
                             {"path": "/T/Sub/archive", "bytes": 20},
                             {"path": "/T/Archived", "bytes": 200},
                             {"path": "/T/Trash(Bin)", "bytes": 30},
                             {"path": "/T/Trash(Bin)/Trash(Bin)", "bytes": 12}]}
        self.assertEqual(sum(node["bytes"] for node in archive_nodes(payload)), 90)
        self.assertEqual(reclaimable_bytes(payload), 30)

    def test_archive_history_excludes_other_roots_and_absent_folders(self):
        now = datetime(2026, 12, 21, tzinfo=timezone.utc)

        def row(days, size, root="/T"):
            nodes = [] if size is None else [{"path": root + "/Archive", "bytes": size}]
            return {"root": root, "taken_at": (now - timedelta(days=days)).isoformat(),
                    "payload": {"apparent_bytes": 500, "nodes": nodes}}

        rows = [row(0, 0), row(2, None), row(31, 10), row(5, 2), row(1, 99, "/X")]
        self.assertEqual([n for _, n in storage_samples(rows, "/T", 30, archive=True, now=now)], [2, 0])
        self.assertEqual([n for _, n in storage_samples(rows, "/T", 30, now=now)], [500] * 3)

    def test_expand_and_collapse_nested_folders(self):
        records = [{"path": path, "bytes": 90} for path in ("/T", "/T/A", "/T/A/B", "/T/A/B/C", "/T/D")]
        model, _ = _tree_store(records, "/T")
        tree = Gtk.TreeListModel.new(model, False, False, _create_children)
        state = SimpleNamespace(_tree=tree, _toggling=False, expand=Mock())
        StorageSection._set_expanded(state, True)
        self.assertEqual(tree.get_n_items(), 4)
        StorageSection._sync_toggle(state, tree)
        state.expand.set_label.assert_called_once_with("Collapse all")
        StorageSection._set_expanded(state, False)
        self.assertEqual(tree.get_n_items(), 2)
        StorageSection._sync_toggle(state, tree)
        state.expand.set_label.assert_called_with("Expand all")

"""Storage refresh and window routing checks without a GTK display."""
from datetime import datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from types import SimpleNamespace
from unittest.mock import Mock, patch
import unittest

from seru.database.repository import LibraryRepository
from seru.library.archive_watcher import ArchiveWatcher, archive_directories
from seru.library.storage_history import archive_nodes
from seru.ui.statistics_storage import StorageSection, _load_or_scan
from seru.ui.window import SeruWindow


class ArchiveRefreshTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.database = Path(tmp.name) / "index.db"
        self.root = Path(tmp.name) / "Theatre"
        self.archive = self.root / "Main/Archive"
        self.anime = self.archive / "Anime/A"
        self.anime.mkdir(parents=True)
        self.other = self.root / "Main/Watched/Anime/A"
        self.other.mkdir(parents=True)

    def test_watch_scope_and_coalescing(self):
        paths, archives, _ = archive_directories(self.root, Event())
        self.assertTrue(paths[self.anime])
        self.assertFalse(paths[self.root / "Main"])
        self.assertNotIn(self.other, paths)
        self.assertEqual(archives, {str(self.archive)})
        with patch.object(ArchiveWatcher, "_discover"), patch("seru.library.archive_watcher.GLib") as loop:
            watcher = ArchiveWatcher(self.root, Mock())
            path = Mock()
            path.get_basename.return_value = "ordinary"
            watcher._changed(None, path, None, 1, False)
            loop.timeout_add.assert_not_called()
            loop.timeout_add.return_value = 11
            watcher._changed(None, path, None, 1, True)
            watcher._changed(None, path, None, 1, True)
            loop.source_remove.assert_called_once_with(11)
            watcher._flush()
            watcher.on_change.assert_called_once()
            watcher.close()
            watcher._flush()
            watcher.on_change.assert_called_once()

    def test_offline_archive_move_invalidates_today_without_touching_files(self):
        source = self.other / "ep.mkv"
        source.write_bytes(b"fixture")
        _load_or_scan(self.database, self.root, True, Event(), Mock())
        moved = source.rename(self.anime / source.name)
        # The fixture move and scan may share a timestamp on fast machines.
        old = (datetime.now().astimezone() - timedelta(minutes=5)).isoformat()
        repo = LibraryRepository(self.database)
        try:
            repo.user_connection.execute("UPDATE storage_snapshots SET taken_at=?", (old,))
            repo.user_connection.commit()
            with patch("seru.ui.statistics_storage.walk_storage_tree") as walk:
                _load_or_scan(self.database, self.root, False, Event(), Mock(), watch_changes=False)
                walk.assert_not_called()
            send = Mock()
            _load_or_scan(self.database, self.root, False, Event(), send)
            send.assert_called_with("done")
            latest = repo.storage_snapshots(str(self.root))[-1]["payload"]
            self.assertEqual(archive_nodes(latest)[0]["bytes"], len(b"fixture"))
            self.assertEqual(archive_nodes(latest)[0]["archive_titles"], {"Anime": 1})
            self.assertEqual(latest["files"], 1)
            self.assertEqual(moved.read_bytes(), b"fixture")
        finally:
            repo.close()

    def test_disconnected_root_keeps_existing_snapshot(self):
        _load_or_scan(self.database, self.root, True, Event(), Mock())
        send = Mock()
        with (patch("seru.ui.statistics_storage.path_available", return_value=False),
              patch("seru.ui.statistics_storage.walk_storage_tree") as walk):
            _load_or_scan(self.database, self.root, True, Event(), send)
            walk.assert_not_called()
            self.assertEqual(send.call_args_list[0].args[0], "history")
            self.assertEqual(send.call_args.args[0], "error")

    def test_running_scan_queues_one_followup_and_ignores_stale_results(self):
        section = Mock(_scanning=True, _rescan_pending=False, _generation=7, _snapshots=[])
        StorageSection.load(section, force=True)
        StorageSection.load(section, force=True)
        self.assertTrue(section._rescan_pending)
        StorageSection._receive(section, 6, "done", None)
        section.load.assert_not_called()
        StorageSection._receive(section, 7, "done", None)
        section.load.assert_called_once_with(force=True)
        self.assertFalse(section._rescan_pending)


class RefreshRoutingTests(unittest.TestCase):
    def test_fixed_refresh_routes_to_storage_and_keeps_pending_index_update(self):
        win = SimpleNamespace(stack=Mock(), statistics_page=Mock(), refresh_view_button=Mock(),
                              _REFRESH_PAGES=SeruWindow._REFRESH_PAGES, _background_refresh_view="statistics")
        win.stack.get_visible_child_name.return_value = "statistics"
        tab = win.statistics_page.stack.get_visible_child_name
        tab.return_value = "Storage"
        SeruWindow._background_view_changed(win)
        win.refresh_view_button.set_visible.assert_called_with(True)
        win.refresh_view_button.set_tooltip_text.assert_called_with("Rescan storage")
        SeruWindow._refresh_background_view(win, None)
        win.statistics_page.storage_section.load.assert_called_once_with(force=True)
        self.assertEqual(win._background_refresh_view, "statistics")
        win.statistics_page.storage_section.can_rescan = False
        SeruWindow._background_view_changed(win)
        win.refresh_view_button.set_sensitive.assert_called_with(False)
        SeruWindow._refresh_background_view(win, None)
        win.statistics_page.storage_section.load.assert_called_once()
        tab.return_value = "Overview"
        SeruWindow._background_view_changed(win)
        win.refresh_view_button.set_visible.assert_called_with(True)
        win._background_view_changed = lambda: SeruWindow._background_view_changed(win)
        SeruWindow._refresh_background_view(win, None)
        win.statistics_page.reload.assert_called_once()
        self.assertIsNone(win._background_refresh_view)

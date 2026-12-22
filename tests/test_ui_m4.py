"""Watching UI integration with temporary files/databases and offline metadata."""
from pathlib import Path
import threading
import time
import unittest
from unittest.mock import patch

from test_ui_m2 import HAS_DISPLAY
import test_watching as watching_fixture

if HAS_DISPLAY:
    from gi.repository import Gdk, GLib, Gtk
    from seru.config.settings import Settings
    from seru.media.player import PlaybackSnapshot
    from seru.ui.window import SeruWindow
    from seru.ui.library_cards import poster_card
    from test_ui_m3 import children


@unittest.skipUnless(HAS_DISPLAY, "M4 UI checks require a GTK display")
class M4InterfaceTests(unittest.TestCase):
    def setUp(self):
        self.fixture = watching_fixture.WatchingTests()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.settings = Settings(self.fixture.root / "settings.json")
        self.settings.data.update(display_name="Tester", watch_changes=False,
                                  scan_on_startup=False, probe_metadata=False,
                                  libraries={key: str(self.fixture.root / "media" / key)
                                             for key in ("anime", "tv", "movies", "cartoons")})
        self.window = SeruWindow(settings=self.settings, database_path=self.fixture.database)
        self.window.present()
        self.page = self.window.watching_page
        self.wait_for(lambda: self.window.get_width() > 0)
        self.addCleanup(self.cleanup_window)
        self.network = patch("seru.ui.library_detail.run_in_daemon_thread")
        self.network.start()
        self.addCleanup(self.network.stop)
        self.pool = patch("seru.ui.library_detail.run_in_pool")
        self.pool.start()
        self.addCleanup(self.pool.stop)

    def cleanup_window(self):
        self.page._generation += 1
        if hasattr(self.page, "picker"):
            self.page.picker.close()
        self.window.destroy()
        self.pump()

    @staticmethod
    def pump():
        while GLib.MainContext.default().pending():
            GLib.MainContext.default().iteration(False)

    def wait_for(self, condition, seconds=5):
        deadline = time.monotonic() + seconds
        while not condition() and time.monotonic() < deadline:
            self.pump()
            time.sleep(.005)
        self.pump()
        self.assertTrue(condition())

    def loaded(self):
        self.wait_for(lambda: self.page.status.get_text() != "Loading Watching…")
        self.assertNotIn("Could not load", self.page.status.get_text())

    def add_fixture(self, title="Example", **kwargs):
        title_id, path = self.fixture.index(title=title, **kwargs)
        self.fixture.repo.set_watching(title_id, True)
        return title_id, path

    def labels(self, widget):
        return [node.get_text() for node in children(widget) if isinstance(node, Gtk.Label)]

    def test_navigation_order_empty_state_and_global_search(self):
        rows = list(children(self.window.home_navigation))
        named = [row.view_name for row in rows if hasattr(row, "view_name")]
        self.assertEqual(named[:3], ["home", "watching", "personal-favorites"])
        self.window.show_watching()
        self.loaded()
        self.assertEqual(self.window.active_view, "watching")
        self.assertTrue(self.window.search.get_visible())
        self.assertEqual(self.page.empty.get_title(), "Nothing in Watching")
        self.assertTrue(self.page.add_button.get_sensitive())

    def test_playback_progress_appears_automatically_and_can_be_resumed(self):
        title_id, _ = self.fixture.index()
        media_id = self.fixture.repo.connection.execute(
            "SELECT m.media_file_id FROM media_files m JOIN episodes e ON e.episode_id=m.episode_id "
            "WHERE e.title_id=?", (title_id,)).fetchone()[0]
        self.fixture.repo.set_title_progress(title_id, media_id, position_ms=60_000, duration_ms=120_000)
        calls = []
        self.page.on_resume = calls.append
        self.window.show_watching()
        self.loaded()
        self.assertEqual(len(self.page.records), 1)
        self.assertIsNone(self.page.records[0]['watching_id'])
        tile = self.page._visible_tiles[('tv', 'example')]
        self.assertTrue(tile.resume.get_sensitive())
        tile.resume.emit('clicked')
        self.assertEqual(calls[0]['title_id'], title_id)
        self.assertFalse(self.fixture.repo.is_watching('tv', 'example'))

    def test_detail_add_remove_and_back_to_watching(self):
        title_id, path = self.fixture.index()
        self.window.show_watching()
        self.loaded()
        self.window.show_title(title_id)
        detail = self.window.detail_page
        self.wait_for(lambda: detail.get_mapped())
        self.assertEqual(self.window.stack.get_visible_child_name(), "detail")
        self.assertEqual(detail.watching_button.get_label(), "Save for Up Next")
        detail.watching_button.emit("clicked")
        self.wait_for(lambda: detail.watching_button.get_label() == "Remove from Up Next")
        self.assertTrue(self.fixture.repo.is_watching("tv", "example"))
        self.assertTrue(path.exists())
        detail.on_back()
        self.loaded()
        self.assertEqual(self.window.stack.get_visible_child_name(), "watching")
        self.assertEqual(len(self.page.records), 1)
        self.window.show_title(title_id)
        detail.watching_button.emit("clicked")
        self.wait_for(lambda: detail.watching_button.get_label() == "Save for Up Next")
        self.assertFalse(self.fixture.repo.is_watching("tv", "example"))

    def test_picker_search_add_and_duplicate_state(self):
        self.fixture.index("First", relative="First/First S01E01.mkv")
        self.fixture.index("Second", relative="Second/Second S01E01.mkv")
        self.window.show_watching()
        self.loaded()
        self.page.open_picker()
        picker = self.page.picker
        self.wait_for(lambda: len(picker.records) == 2)
        picker.search.set_text("Second")
        picker._fill()
        self.assertIn("Second", self.labels(picker.rows))
        self.assertNotIn("First", self.labels(picker.rows))
        add = next(node for node in children(picker.rows) if isinstance(node, Gtk.Button) and node.get_label() == "Save")
        add.emit("clicked")
        self.wait_for(lambda: self.fixture.repo.is_watching("tv", "second") and not picker.busy)
        self.assertIn("Saved", self.labels(picker.rows))
        self.loaded()
        self.assertEqual(len(self.page.records), 1)

    def test_library_availability_search_and_sort_filters(self):
        self.add_fixture("Zebra", relative="Zebra/Zebra S01E01.mkv")
        _title_id, missing = self.add_fixture("Alpha", library="movies", relative="Alpha/Alpha.mkv")
        missing.unlink()
        self.window.show_watching()
        self.loaded()
        self.assertEqual(len(self.page.records), 2)
        self.page.availability_filter.set_selected(2)
        self.assertIn("Unavailable", self.labels(self.page.grid))
        self.assertIn("Alpha", self.labels(self.page.grid))
        self.assertNotIn("Zebra", self.labels(self.page.grid))
        self.page.availability_filter.set_selected(0)
        self.page.library_filter.set_selected(2)  # TV Shows
        self.assertIn("Zebra", self.labels(self.page.grid))
        self.assertNotIn("Alpha", self.labels(self.page.grid))
        self.window.search.set_text("not found")
        self.window._on_search_changed(self.window.search)
        self.assertEqual(self.page.empty.get_title(), "No Matching Titles")
        self.window.search.set_text("")
        self.window._on_search_changed(self.window.search)
        self.page.library_filter.set_selected(0)
        self.page.sort.set_selected(1)
        labels = self.labels(self.page.grid)
        self.assertLess(labels.index("Alpha"), labels.index("Zebra"))

    def test_people_directory_search_and_return(self):
        from seru.metadata.credits import Credit, CreditBatch
        repo = self.fixture.repo
        for number, library in enumerate(("tv", "cartoons"), 1):
            self.fixture.index("Show", library=library)
            repo.set_metadata_match(library, "show", "tmdb", str(number))
            job = repo.credit_job(library, "show", "series")
            staff = [Credit("4", "Alex Smith", "composer", "Music")]
            if number == 1:
                staff.append(Credit("5", "Kim Lee", "other", "Key Animation"))
            repo.save_credits(job, repo.claim_credits(job), CreditBatch(tuple(staff)))
        self.window.show_people()
        page = self.window.people_page
        self.wait_for(lambda: "Alex Smith" in self.labels(page.grid))
        self.assertEqual(self.window.navigation.get_selected_row(), self.window.navigation_rows["people"])
        self.assertNotIn("Kim Lee", self.labels(page.grid))
        self.window.search.set_text("Kim")
        self.wait_for(lambda: "Kim Lee" in self.labels(page.grid))
        page.grid.get_first_child().get_child().emit("clicked")
        self.wait_for(lambda: self.window.tag_results_page.tag_heading.get_label() == "Kim Lee")
        self.window._tag_page_back()
        self.assertEqual(self.window.stack.get_visible_child_name(), "people")
        self.assertEqual(self.window.search.get_text(), "Kim")
        self.assertIn("Kim Lee", self.labels(page.grid))

    def test_credits_dialog_filmography_role_filter_and_back(self):
        from seru.metadata.credits import Credit, CreditBatch
        repo = self.fixture.repo
        for library, title, role in (("movies", "Film", "director"), ("cartoons", "Show", "composer")):
            title_id, _ = self.fixture.index(title, library=library, relative=f"{title}/File.mkv")
            repo.set_metadata_match(library, title.lower(), "tmdb", str(title_id))
            job = repo.credit_job(library, title.lower(), "movie" if library == "movies" else "series")
            batch = CreditBatch((Credit("4", "Alex", role, role.title()),))
            repo.save_credits(job, repo.claim_credits(job), batch)
            repo.cache_metadata("tmdb", str(title_id), '{"seru_details_cached":true,"overview":"Plot text"}', None)
            self.window.show_title(title_id)
            detail = self.window.detail_page
            self.wait_for(lambda: detail.get_mapped() and detail.hero_spacer.get_height() > 0)
            self.assertNotIn("Plot text", self.labels(detail.hero_info))
            self.assertEqual(detail.hero_spacer._links.get_spacing(), detail.hero_info.get_spacing())
            self.assertEqual(detail.hero_spacer._rows[0][2][0].get_label(), "Alex")
        detail.credits_button.emit("clicked")
        self.wait_for(lambda: detail._credit_dialog and detail._credit_dialog.get_mapped())
        dialog = detail._credit_dialog
        dialog.search.set_text("composer")
        dialog._filter()
        dialog.rows.get_first_child().emit("activated")
        page = self.window.tag_results_page
        self.wait_for(lambda: page.get_mapped() and page.role_filter.get_visible())
        self.assertEqual(page.tag_heading.get_label(), "Alex")
        self.assertTrue(page.portrait.get_visible())
        self.assertEqual(page.portrait.get_text(), "Alex")
        self.assertIsNone(page.portrait.get_custom_image())
        self.assertGreater(page.poster_grid.get_margin_start(), 0)
        self.assertEqual(page.poster_grid.get_margin_start(), page.header.get_margin_start())
        self.assertEqual(page.poster_grid.get_margin_end(), page.header.get_margin_end())
        self.assertEqual(sum(isinstance(node, Gtk.FlowBoxChild) for node in children(page.poster_grid)), 2)
        page.role_filter.set_selected(page._roles.index("director"))
        self.assertEqual(sum(isinstance(node, Gtk.FlowBoxChild) for node in children(page.poster_grid)), 1)
        self.window._tag_page_back()
        self.assertEqual(detail.anime_id, title_id)
        self.assertEqual(self.window.stack.get_visible_child_name(), "detail")

    def test_detail_metadata_uses_plain_links_and_hides_duplicate_original(self):
        title_id, _ = self.add_fixture()
        self.window.show_title(title_id)
        detail = self.window.detail_page
        calls = []
        detail.on_open_tag = lambda *args: calls.append(args)
        detail._set_show_metadata({"title": "A Film", "original_title": "a-film",
                                   "genres": [{"name": "Drama"}, {"name": "Comedy"}],
                                   "production_companies": [{"name": "Studio"}]}, "A Film")
        self.assertFalse(detail.original_title.get_visible())
        links = [node for node in children(detail.genre_chips) if isinstance(node, Gtk.Button)]
        self.assertEqual([link.get_label() for link in links], ["Drama", "Comedy"])
        self.assertTrue(all(link.has_css_class("show-tag-link") for link in links))
        self.assertFalse(any(link.has_css_class("show-tag-bar") for link in links))
        links[1].emit("clicked")
        studio = detail.studio_chips.get_first_child()
        self.assertEqual(studio.get_label(), "Studio")
        studio.emit("clicked")
        self.assertEqual(calls, [("genre", "Comedy"), ("studio", "Studio")])
        self.assertTrue(detail.studio_chips.get_parent().get_visible())
        detail._set_show_metadata({"title": "A Film", "genres": [
            {"name": name} for name in ("Drama", "Comedy", "Action", "Mystery", "Sci-Fi", "Fantasy")
        ]}, "A Film")
        self.assertFalse(detail.studio_chips.get_parent().get_visible())
        self.assertEqual(sum(isinstance(node, Gtk.Button)
                             for node in children(detail.genre_chips)), 6)
        self.assertTrue(detail.watching_button.has_css_class("show-detail-control"))

    def test_playback_header_hides_actions_while_playing_and_resumes_when_paused(self):
        title_id, path = self.add_fixture()
        self.window.show_title(title_id)
        detail = self.window.detail_page
        episode = detail._read_title(title_id, None).episodes[0]
        identity = detail.watching_identity
        episode_id = int(episode["episode_id"])
        detail.playback_state_changed(PlaybackSnapshot("playing", path, identity, episode_id))
        self.assertFalse(detail.resume_button.get_visible())
        self.assertFalse(detail.secondary_button.get_visible())
        self.assertEqual(detail.playback_status.get_text(), "Playing Episode 1 of Season 1")
        self.assertNotIn(":", detail.playback_status.get_text())
        detail.playback_state_changed(PlaybackSnapshot(
            "paused", path, identity, episode_id, 1_231_000, 1_450_000))
        self.assertTrue(detail.resume_button.get_visible())
        self.assertEqual(detail.resume_button.get_label(), "Resume")
        self.assertEqual(detail.playback_status.get_text(),
                         "Paused, Episode 1 of Season 1, 20:31 / 24:10")

    def test_closed_progress_actions_are_attached_to_the_primary_button(self):
        title_id, first_path = self.add_fixture(relative="Example/Example S01E01.mkv")
        _, second_path = self.fixture.index("Example", relative="Example/Example S01E02.mkv",
                                            episode_number=2)
        self.window.show_title(title_id)
        detail = self.window.detail_page
        episode = detail._read_title(title_id, None).episodes[0]
        self.fixture.repo.set_title_progress(title_id, int(episode["media_file_id"]),
                                              position_ms=60_000, duration_ms=120_000)
        self.window.show_title(title_id)
        detail = self.window.detail_page
        self.assertEqual(detail.resume_button.get_label(), "Continue")
        self.assertTrue(detail.secondary_button.get_visible())
        actions = [node for node in children(detail.secondary_menu) if isinstance(node, Gtk.Button)]
        self.assertEqual([button.get_label() for button in actions], ["Start Over", "Jump to next episode"])
        calls = []

        class Player:
            def launch(self, path, **kwargs):
                calls.append((path, kwargs))

        detail.player_backend = Player()
        actions[0].emit("clicked")
        actions[1].emit("clicked")
        self.assertEqual([(path, options["resume_ms"]) for path, options in calls],
                         [(first_path, 0), (second_path, 0)])
        self.assertTrue(calls[0][1]["restart"])

    def test_available_card_actions_remove_without_persistent_button(self):
        self.add_fixture()
        self.window.show_watching()
        self.loaded()
        menus = [node for node in children(self.page.grid) if isinstance(node, Gtk.MenuButton)]
        self.assertEqual(len(menus), 1)
        self.assertFalse(any(isinstance(node, Gtk.Button) and node.get_label() == "Remove"
                             for node in children(self.page.grid)))
        action = menus[0].get_popover().get_child()
        self.assertEqual(action.get_label(), "Remove from Up Next")
        action.emit("clicked")
        self.wait_for(lambda: not self.page._busy_ids)
        self.loaded()
        self.assertEqual(self.page.empty.get_title(), "Nothing in Watching")

    def test_watching_read_timeout_shows_retry_and_ignores_stale_result(self):
        callbacks, timers = [], []
        with patch("seru.ui.watching.watching_task",
                   side_effect=lambda _path, _work, done: callbacks.append(done)), \
             patch("seru.ui.watching.GLib.timeout_add_seconds",
                   side_effect=lambda seconds, callback, generation: (timers.append((callback, generation)), 101)[1]), \
             patch("seru.ui.watching.GLib.source_remove"):
            self.page.reload()
            first_generation = self.page._generation
            self.assertEqual(self.page.status.get_text(), "Loading Watching…")
            self.page._watching_timed_out(first_generation)
            self.assertEqual(self.page.status.get_text(), "Could not load Watching")
            self.assertTrue(self.page.retry_button.get_visible())

            self.page.retry_button.emit("clicked")
            self.assertEqual(len(callbacks), 2)
            callbacks[0]([], None)
            self.assertEqual(self.page.status.get_text(), "Loading Watching…")
            callbacks[1]([], None)
            self.assertTrue(self.page.status.get_text().startswith("0 titles"))
            self.assertFalse(self.page.retry_button.get_visible())

    def test_unavailable_entry_can_be_relinked_and_removed(self):
        _title_id, old_path = self.add_fixture()
        original = self.fixture.entry()
        old_path.unlink()
        new_id, _ = self.fixture.index("Replacement", library="cartoons", relative="Replacement/Replacement S01E01.mkv")
        self.window.show_watching()
        self.loaded()
        self.assertIn("Relink Title…", self.labels(self.page.grid))
        self.page.open_picker(original["watching_id"])
        picker = self.page.picker
        self.wait_for(lambda: bool(picker.records))
        record = next(record for record in picker.records if record["title_id"] == new_id)
        picker._choose(record)
        self.wait_for(lambda: not picker.busy)
        self.loaded()
        self.assertEqual(self.page.records[0]["watching_id"], original["watching_id"])
        self.assertIn("Replacement", self.labels(self.page.grid))
        self.page.remove(self.page.records[0])
        self.wait_for(lambda: not self.page._busy_ids)
        self.loaded()
        self.assertEqual(self.page.empty.get_title(), "Nothing in Watching")

    def test_keyboard_card_action_and_write_failure_restore_controls(self):
        title_id, _ = self.fixture.index()
        self.window._select_library("tv", scan=False)
        card = next(node for node in children(self.window.watched_library_page.poster_grid)
                    if isinstance(node, Gtk.Button) and node.has_css_class("poster-card"))
        self.wait_for(lambda: card.get_realized())
        controllers = card.observe_controllers()
        keys = next(controllers.get_item(index) for index in range(controllers.get_n_items())
                    if isinstance(controllers.get_item(index), Gtk.EventControllerKey))
        self.assertTrue(keys.emit("key-pressed", Gdk.KEY_F10, 0, Gdk.ModifierType.SHIFT_MASK))
        menu = next(node for node in children(card) if isinstance(node, Gtk.Popover))
        self.assertEqual(menu.get_child().get_label(), "Save for Up Next")
        menu.get_child().emit("clicked")
        self.wait_for(lambda: self.fixture.repo.is_watching("tv", "example") and not self.window._watching_busy)
        self.window.show_title(title_id)
        detail = self.window.detail_page
        with patch("seru.database.repository.LibraryRepository.set_watching", side_effect=OSError("locked")):
            detail.watching_button.emit("clicked")
            self.wait_for(lambda: not self.window._watching_busy)
        self.assertTrue(detail.watching_button.get_sensitive())
        self.assertEqual(detail.watching_button.get_label(), "Remove from Up Next")
        self.assertTrue(self.fixture.repo.is_watching("tv", "example"))

    def test_loading_ignores_old_results_and_stats_run_off_main_thread(self):
        self.add_fixture()
        from seru.database.watching import WatchingRepositoryMixin
        original = WatchingRepositoryMixin._watching_token
        threads = []
        def token(file):
            threads.append(threading.get_ident())
            return original(file)
        with patch.object(WatchingRepositoryMixin, "_watching_token", side_effect=token):
            self.window.show_watching()
            self.loaded()
        self.assertTrue(threads)
        self.assertNotIn(threading.get_ident(), threads)
        callbacks = []
        with patch("seru.ui.watching.watching_task", side_effect=lambda _path, _work, done: callbacks.append(done)):
            self.page.reload()
            self.page.reload()
        callbacks[1]([], None)
        callbacks[0]([{"bad": "stale"}], None)
        self.assertEqual(self.page.records, [])

    def test_short_window_and_large_text_remain_usable(self):
        self.add_fixture("A Very Long 日本語 Title That Needs Several Lines", relative="Long/Long S01E01.mkv")
        self.window.show_watching()
        self.loaded()
        settings = Gtk.Settings.get_default()
        old = settings.get_property("gtk-xft-dpi")
        self.addCleanup(settings.set_property, "gtk-xft-dpi", old)
        settings.set_property("gtk-xft-dpi", 96 * 1024 * 3 // 2)
        self.window.set_default_size(1120, 520)
        self.wait_for(lambda: self.window.get_height() <= 520)
        self.assertLessEqual(self.window.get_width(), 1120)
        self.assertTrue(self.page.add_button.get_sensitive())
        self.assertIn("A Very Long 日本語 Title That Needs Several Lines", self.labels(self.page.grid))
        self.assertTrue(any("Year Unknown" in label for label in self.labels(self.page.grid)))

    def test_progress_is_recorded_from_player_and_resume_uses_saved_position(self):
        title_id, _path = self.add_fixture()
        self.window.show_title(title_id)
        detail = self.window.detail_page
        calls = []

        class Player:
            def launch(self, path, **kwargs):
                calls.append((path, kwargs))

        detail.player_backend = Player()
        episode = detail._read_title(title_id, None).episodes[0]
        args = (None, int(episode["episode_id"]), str(episode["relative_path"]),
                str(episode["location_id"]), str(episode["root_path"]), int(episode["media_file_id"]))
        self.assertEqual(detail.progress_label.get_text(), "")
        self.assertFalse(detail.progress_label.get_visible())
        self.assertEqual(detail.resume_button.get_label(), "Play")
        self.assertTrue(detail.resume_button.get_sensitive())
        detail._play_episode(*args)
        self.assertIsNone(self.fixture.repo.title_progress("tv", "example"))
        detail.playback_state_changed(PlaybackSnapshot())  # fake player has no live session state
        calls[0][1]["on_progress"](83000, 120000, False)
        self.wait_for(lambda: detail.resume_button.get_label() == "Continue")
        self.assertEqual(detail.playback_status.get_text(), "Last played was Episode 1 of Season 1")
        detail.resume_button.emit("clicked")
        self.assertEqual(calls[-1][1]["resume_ms"], 83000)
        # Old players cannot overwrite a more recently launched session.
        calls[-1][1]["on_progress"](90000, 120000, False)
        calls[0][1]["on_progress"](10000, 120000, False)
        self.assertEqual(self.fixture.repo.title_progress("tv", "example")["position_ms"], 90000)
        self.window.show_watching()
        self.loaded()
        self.assertIn("S1 E1 · 1:30 / 2:00", self.labels(self.page.grid))
        self.assertTrue(self.fixture.repo.is_watching("tv", "example"))
        self.assertTrue(detail.resume_button.has_css_class("hero-watch-button"))

    def test_primary_play_and_whole_episode_tile_activate_the_file(self):
        title_id, path = self.add_fixture()
        self.window.show_title(title_id)
        detail = self.window.detail_page
        calls = []

        class Player:
            def launch(self, filename, **kwargs):
                calls.append((filename, kwargs))

        detail.player_backend = Player()
        self.assertTrue(detail.resume_button.get_sensitive())
        detail.resume_button.emit("clicked")
        self.assertEqual(calls[-1][0], path)
        self.assertEqual(calls[-1][1]["resume_ms"], 0)
        tile = detail._episode_tiles[0]
        self.assertTrue(tile.flow_child.activate())
        self.assertEqual(len(calls), 2)

    def test_special_continue_label_and_completed_progress_returns_to_replay(self):
        title_id, path = self.add_fixture()
        self.fixture.repo.connection.execute(
            "UPDATE episodes SET season_number=0 WHERE title_id=?", (title_id,))
        self.fixture.repo.commit()
        self.window.show_title(title_id)
        episode = self.window.detail_page._read_title(title_id, None).episodes[0]
        self.fixture.repo.set_title_progress(title_id, int(episode["media_file_id"]),
                                              position_ms=30000, duration_ms=120000)
        self.window.show_title(title_id)
        detail = self.window.detail_page
        self.assertEqual(detail.resume_button.get_label(), "Continue")
        self.fixture.repo.set_title_progress(title_id, int(episode["media_file_id"]),
                                              position_ms=120000, duration_ms=120000,
                                              completed=True)
        self.window.show_title(title_id)
        self.assertEqual(detail.resume_button.get_label(), "Replay from start")
        self.assertTrue(detail.resume_button.get_sensitive())
        path.unlink()
        self.window.show_title(title_id)
        self.assertFalse(detail.resume_button.get_visible())
        self.assertFalse(detail.resume_button.get_sensitive())

    def test_single_movie_uses_hero_play_without_a_tile(self):
        title_id, path = self.add_fixture("Movie", library="movies", relative="Movie/Movie.mkv")
        self.window.show_title(title_id)
        detail = self.window.detail_page
        self.assertEqual(detail._episode_tiles, [])
        self.assertEqual(detail.resume_button.get_label(), "Play")
        self.assertTrue(detail.resume_button.get_sensitive())
        path.unlink()
        self.window.show_title(title_id)
        self.assertFalse(detail.resume_button.get_sensitive())

    def test_movie_with_multiple_files_keeps_selectable_tiles(self):
        title_id, _ = self.add_fixture("Movie", library="movies", relative="Movie/First.mkv")
        self.fixture.index("Movie", library="movies", relative="Movie/Second.mkv")
        self.window.show_title(title_id)
        self.assertEqual(len(self.window.detail_page._episode_tiles), 2)

    def test_progress_failure_and_unavailable_file_are_visible(self):
        title_id, path = self.add_fixture()
        self.window.show_title(title_id)
        detail = self.window.detail_page
        calls = []

        class Player:
            def launch(self, _path, **kwargs):
                calls.append(kwargs)

        detail.player_backend = Player()
        episode = detail._read_title(title_id, None).episodes[0]
        args = (None, int(episode["episode_id"]), str(episode["relative_path"]),
                str(episode["location_id"]), str(episode["root_path"]), int(episode["media_file_id"]))
        detail._play_episode(*args)
        calls[0]["on_progress"](20000, 120000, False)
        self.pump()
        worker = threading.Thread(target=calls[0]["on_error"], args=("monitor unavailable",))
        worker.start()
        worker.join()
        self.wait_for(lambda: "monitor unavailable" in detail.playback_status.get_text())
        path.unlink()
        self.window.show_watching()
        self.loaded()
        self.assertIn("Episode 1 · 0:20 of 2:00 · Files moved or archived", self.labels(self.page.grid))

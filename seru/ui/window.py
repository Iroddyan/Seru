"""Primary Seru window with library switching, setup, and event-driven scans."""
from __future__ import annotations

from pathlib import Path
import threading
import uuid
import time
import gi
gi.require_version("Gdk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gdk, Gio, GLib, Gtk, Pango

from .. import __version__
from ..config.settings import LIBRARY_LABELS, LIBRARY_TYPES, Settings
from ..database.repository import (LibraryRepository, is_unwatched_location,
                                   unwatched_location_id)
from ..library.scan import default_database_path
from ..library.scanner import LibraryScanner, ScanResult
from ..library.availability import path_available
from ..library.watcher import LibraryWatcher
from ..library.archive_watcher import ArchiveWatcher
from ..media.player import CelluloidBackend, PlaybackSnapshot
from ..metadata.backdrops import sync_backdrops_library
from ..metadata.detail_backfill import backfill_details
from ..metadata.sync import BackgroundSync, build_providers, default_artwork_dir, load_tmdb_credential
from ..presentation.continue_actions import continue_choices, is_episode, target_file
from ..presentation.wording import ACTIONS
from .appearance import apply_appearance
from .theme import install_theme
from .home import HomePage
from .personal_favorites import PersonalFavoritesPage
from .rankings import RankingsPage
from .genres import GenresPage
from .people import PeoplePage
from .global_search import GlobalSearchPage
from .page_header import PageHeader
from .library import AnimeDetailPage
from .library_data import open_repository
from .downloads_library import DownloadsLibraryPage
from .tag_results import TagResultsPage
from .watched_library import WatchedLibraryPage
from .watching import WatchingPage, watching_task
from .wishlist import WishlistPage
from .sync_controls import SyncControl
from .review import ScanReviewPage
from ..library.organizer import OrganizationPlan, apply_plan, build_plan, manifest_outcomes, undo_manifest
from ..library.migration import (CartoonMigrationPlan, MarkWatchedPlan, apply_cartoon_migration_plan,
                                 apply_mark_watched_plan, build_cartoon_migration_plan,
                                 build_mark_watched_plan, undo_cartoon_migration)
from .setup import SetupPage
from .statistics import StatisticsPage
from .settings import SettingsPage
from .studios import ProductionStudiosPage
from .years import YearsPage
from .collections import CollectionsPage
from .navigation import NavigationMixin

class SeruWindow(NavigationMixin, Adw.ApplicationWindow):
    def __init__(self, *, settings: Settings | None = None,
                 database_path: Path | None = None, **kwargs: object) -> None:
        super().__init__(default_width=1120, default_height=760, title="Seru", **kwargs)
        self._key_controller = Gtk.EventControllerKey()
        self._key_controller.connect("key-pressed", self._on_key_pressed)
        self.add_controller(self._key_controller)
        self.database_path = database_path or default_database_path()
        self.settings = settings or Settings()
        self.playback_backend = CelluloidBackend(
            dispatch=lambda callback: GLib.idle_add(
                lambda: (callback(), GLib.SOURCE_REMOVE)[1]),
            on_state=self._playback_state_changed,
        )
        install_theme()
        self._font_errors = apply_appearance(self.settings.data)
        self.settings_page: SettingsPage | None = None
        self.library_type = "anime"
        self.library_root: Path | None = None
        self.library_roots: list[Path] = []
        self.location_id = "anime"
        self.folder_filter: str | None = "watched"
        self.favorites_only = False
        self.active_view = "library"
        self._rescan_running = False
        self._full_scan_requested = False
        self._metadata_sync_running = False
        self._metadata_sync_worker: BackgroundSync | None = None
        self._metadata_sync_processed = 0
        self._backdrop_sync_running = False
        self._backdrop_sync_worker: BackgroundSync | None = None
        self._details_sync_running = False
        self._details_sync_worker: BackgroundSync | None = None
        self._metadata_cancelled = False
        self._details_cancelled = False
        self._metadata_last_result = ""
        self._organization_preview_running = False
        self._migration_preview_running = False
        self._cartoon_migration_running = False
        self._deferred_paths: dict[tuple[str, str, str], set[Path]] = {}
        self._watchers: dict[str, LibraryWatcher] = {}
        self._archive_watcher = None
        self._root_availability: dict[str, bool] = {}
        self._root_probe_running = False
        self._root_probe_source = 0
        self._last_watcher_retry = 0.0
        self._building_setup = not bool(self.settings.data.get("display_name"))
        self._global_search_origin: str | None = None

        toolbar = Adw.ToolbarView()
        header = Adw.HeaderBar()
        # Browsing stays in the header; all maintenance actions live in Settings.
        self.brand = Gtk.Label(label=f"Seru • v{__version__}", xalign=0,
                          ellipsize=Pango.EllipsizeMode.END, max_width_chars=38)
        self.brand.add_css_class("title-4")
        header.pack_start(self.brand)
        self.search = Gtk.SearchEntry(placeholder_text="Search", hexpand=True)
        self.search.connect("search-changed", self._on_search_changed)
        search_clamp = Adw.Clamp(maximum_size=460, tightening_threshold=320)
        search_clamp.set_child(self.search)
        header.set_title_widget(search_clamp)
        self.details_control = SyncControl(
            ACTIONS["update_details"], "Fetch genres, studios, ratings and credits for every title",
            self._start_details_backfill, self._cancel_details_sync)
        self.metadata_control = SyncControl(
            ACTIONS["match_titles"], "Match new titles and download posters and backdrops",
            self._start_metadata_sync, self._cancel_metadata_sync)
        self.activity_button = Gtk.Button(icon_name="view-list-bullet-symbolic",
                                          tooltip_text="View library activity in Settings")
        self.activity_button.update_property([Gtk.AccessibleProperty.LABEL], ["Library Activity"])
        self.activity_button.connect("clicked", lambda _button: self._open_settings(section="maintenance"))
        header.pack_end(self.activity_button)
        self.refresh_view_button = Gtk.Button(icon_name="view-refresh-symbolic", sensitive=False,
                                              tooltip_text="Refresh this page")
        self.refresh_view_button.connect("clicked", self._refresh_background_view)
        header.pack_end(self.refresh_view_button)
        # Reserve the indicator slot to keep both buttons and the search field stationary.
        self.activity_spinner = Gtk.Spinner(opacity=0, can_target=False)
        header.pack_end(self.activity_spinner)
        self.status = Gtk.Label(xalign=0, wrap=True, wrap_mode=Pango.WrapMode.WORD_CHAR,
                                max_width_chars=60, visible=False, margin_start=12, margin_end=12,
                                margin_top=8, margin_bottom=8)
        self.status.add_css_class("dim-label")
        self.status.add_css_class("caption")
        self.organization_status = Gtk.Label(xalign=0, wrap=True, max_width_chars=60, visible=False,
                                             margin_start=12, margin_end=12)
        self.organization_status.add_css_class("dim-label")
        self.organize_button = Gtk.Button(
            label=ACTIONS["organize_files"],
            tooltip_text="Preview file moves first. Nothing changes until you review and confirm.",
        )
        self.organize_button.connect("clicked", self._organize)
        self.migrate_cartoons_button = Gtk.Button(
            label="Review Cartoons Migration…",
            tooltip_text="Preview Animation-tagged titles and exact file destinations before moving anything.",
        )
        self.migrate_cartoons_button.connect("clicked", self._review_cartoon_migration)
        self.undo_button = Gtk.Button(label=ACTIONS["undo_organization"], tooltip_text="Undo last organization")
        self.undo_button.connect("clicked", self._undo_organization)
        self.undo_button.set_sensitive(bool(self.settings.data.get("last_organization_manifest")))
        self.rescan_button = Gtk.Button(label=ACTIONS["scan_library"],
                                        tooltip_text="Scan the selected library for changes")
        self.rescan_button.connect("clicked", self._start_rescan)
        for button in (self.rescan_button, self.organize_button, self.undo_button):
            button.set_halign(Gtk.Align.START)
            button.set_margin_start(12)
            button.set_margin_end(12)
            button.set_margin_top(8)
            button.set_margin_bottom(8)
        for status in (self.status, self.organization_status,
                       self.metadata_control.status, self.details_control.status):
            status.connect("notify::label", self._refresh_activity)
            status.connect("notify::tooltip-text", self._refresh_activity)
        # Kept for code that sets the library name/subtitle; no longer shown in the bar.
        self.window_title = Adw.WindowTitle(title="Seru", subtitle="")
        toolbar.add_top_bar(header)

        self.stack = Gtk.Stack(vexpand=True, hexpand=True, vhomogeneous=False, hhomogeneous=False,
                               transition_type=Gtk.StackTransitionType.CROSSFADE)
        # Setup previews configured directories. Only first-run windows need it.
        if self._building_setup:
            self.setup_page = SetupPage(self.settings, self._setup_completed)
            self.stack.add_named(self.setup_page, "setup")
        # Wire the page shells now. Navigation loads the selected page's data.
        self.watched_library_page = WatchedLibraryPage(
            self.database_path, self.show_title, self._library_favorites_changed,
            self.show_personal_favorites, settings=self.settings,
        )
        self.downloads_library_page = DownloadsLibraryPage(
            self.database_path, self.show_title, self._library_favorites_changed,
            self.show_personal_favorites, settings=self.settings,
        )
        self._syncing_side_switch = True
        for page in (self.watched_library_page, self.downloads_library_page):
            self._create_side_switch(page)
        self._syncing_side_switch = False
        self.detail_page = AnimeDetailPage(
            self.database_path, Path("/"), self.show_active_view, self.show_tag_page,
            player_backend=self.playback_backend,
            on_open_personal_favorites=self.show_personal_favorites,
            on_mark_watched=self._review_mark_watched,
            on_switch_side=self.show_title,
            on_add_to_collection=lambda identity: self.collections_page.open_add_title_dialog(identity),
        )
        self.people_page = PeoplePage(self.database_path, self.show_tag_page)
        self.tag_results_page = TagResultsPage(
            self.database_path, self.show_title, self._tag_page_back,
            self.show_personal_favorites, on_profiles_changed=self.people_page.invalidate,
        )
        self.global_search_page = GlobalSearchPage(
            self.database_path, self.show_title, self.show_personal_favorites)
        self.statistics_page = StatisticsPage(self.database_path, self.show_title,
                                              self.show_personal_favorites, settings=self.settings,
                                              on_open_watching=self._show_watching_tab,
                                              on_play_file=self._play_statistics_file,
                                              on_scan_state=self._background_view_changed,
                                              on_notice=lambda text: self.toasts.add_toast(Adw.Toast(title=text)),
                                              playback_snapshot=lambda: self.playback_backend.snapshot)
        self.studios_page = ProductionStudiosPage(self.database_path, self.show_tag_page)
        self.home_page = HomePage(
            self.database_path, on_open_title=self.show_title, on_resume_title=self._resume_home_title,
            on_continue_action=self._continue_action, on_arrival=self._open_arrival,
            on_open_personal_favorites=self.show_personal_favorites,
            on_toggle_watching=self.toggle_title_watching,
            on_open_watching=self._show_continue_titles,
            on_open_unwatched=self._show_home_unwatched,
            on_open_review=self._show_home_review,
            session_state=self.playback_backend.snapshot, window_active=self.is_active(),
            settings=self.settings)
        self.review_page = ScanReviewPage(self.database_path, self._update_review_badge)
        self.genres_page = GenresPage(self.show_tag_page, self.database_path)
        self.personal_favorites_page = PersonalFavoritesPage(
            self.database_path, self.show_title, self.show_personal_favorites,
            on_add_wishlist=self._add_missing_favorite_to_wishlist,
        )
        self.rankings_page = RankingsPage(
            self.database_path, self.show_title, self.show_personal_favorites,
        )
        self.years_page = YearsPage(self.database_path, self.show_tag_page)
        self.collections_page = CollectionsPage(
            self.database_path, on_open_title=self._open_collection_title,
            on_continue=self._continue_collection_title,
        )
        self.collections_page.set_playback_snapshot(
            self.playback_backend.snapshot, window_active=self.is_active())
        self.watching_page = WatchingPage(self.database_path, self.show_title, self.show_personal_favorites,
                                          on_resume=self._resume_home_title)
        self.wishlist_page = WishlistPage(self.database_path, self.show_title)
        self.watching_page.set_playback_snapshot(self.playback_backend.snapshot, window_active=self.is_active())
        self.detail_page.set_window_active(self.is_active())
        self.connect("notify::is-active", self._window_active_changed)
        self._watching_busy = set()
        self._closing = False
        self._background_library_refresh_pending = False
        self._background_refresh_source = 0
        self._background_refresh_view: str | None = None
        self.connect("notify::focus-widget", self._background_focus_changed)
        for page in (self.watched_library_page, self.downloads_library_page):
            page.filter_control.popover.connect("notify::visible", self._background_focus_changed)
        self.home_page.display_name = self.settings.data.get("display_name", "")
        self.stack.add_named(self.watched_library_page, "watched-library")
        self.stack.add_named(self.downloads_library_page, "downloads-library")
        self.stack.add_named(self.detail_page, "detail")
        self.stack.add_named(self.tag_results_page, "tag-results")
        self.stack.add_named(self.global_search_page, "global-search")
        self.stack.add_named(self.statistics_page, "statistics")
        self.stack.add_named(self.studios_page, "studios")
        self.stack.add_named(self.home_page, "home")
        self.stack.add_named(self.watching_page, "watching")
        self.stack.add_named(self.wishlist_page, "wishlist")
        self.stack.add_named(self.review_page, "review")
        self.stack.add_named(self.genres_page, "genres")
        self.stack.add_named(self.people_page, "people")
        self.stack.add_named(self.personal_favorites_page, "personal-favorites")
        self.stack.add_named(self.rankings_page, "rankings")
        self.stack.add_named(self.years_page, "years")
        self.stack.add_named(self.collections_page, "collections")
        self.stack.connect("notify::visible-child-name", self._background_view_changed)
        self.statistics_page.stack.connect("notify::visible-child-name", self._background_view_changed)
        self._background_view_changed()
        self.toasts = Adw.ToastOverlay(child=toolbar)
        self.set_content(self.toasts)

        if self._building_setup:
            toolbar.set_content(self.stack)
            self.stack.set_visible_child_name("setup")
            self.search.set_visible(False)
            self.activity_button.set_visible(False)
        else:
            self._build_navigation(toolbar)
            self._select_library(self._restored_library(), scan=False)
            self._reset_watchers()
            if self.settings.data.get("scan_on_startup", True):
                self._start_startup_scans(initial=True)
            self._ensure_root_polling()
            # Initial keyboard focus must not select Home over the restored library.
            self.set_focus(self.search)

    def _on_key_pressed(self, _controller: Gtk.EventControllerKey, keyval: int,
                        _keycode: int, _state: Gdk.ModifierType) -> bool:
        ctrl = bool(_state & Gdk.ModifierType.CONTROL_MASK)
        other_modifiers = _state & (Gdk.ModifierType.ALT_MASK | Gdk.ModifierType.SUPER_MASK)
        focus = self.get_focus()
        slash = keyval == Gdk.KEY_slash and not ctrl and not other_modifiers
        if (ctrl and not other_modifiers and keyval in (Gdk.KEY_f, Gdk.KEY_F)) or (
                slash and not isinstance(focus, (Gtk.Editable, Gtk.TextView))):
            if self.search.get_visible():
                self.search.grab_focus()
                return True
            return False
        if keyval != Gdk.KEY_F11:
            return False
        if self.is_fullscreen():
            self.unfullscreen()
        else:
            self.fullscreen()
        return True

    def _setup_completed(self) -> None:
        self._building_setup = False
        self._build_navigation(self.toasts.get_child())
        self._select_library("anime", scan=False)
        self._reset_watchers()
        self._start_startup_scans()

    def _library_targets(self, kind: str) -> list[tuple[Path, str]]:
        """Every (root, location id) indexed for one library: watched, then unwatched."""
        watched = [(root, self._location_for_root(kind, index))
                   for index, root in enumerate(self.settings.library_scan_paths(kind))]
        unwatched = [(root, unwatched_location_id(kind, root.name))
                     for root in self.settings.unwatched_paths(kind)]
        return watched + unwatched

    @staticmethod
    def _unwatched_folder_removed(root: Path, location: str) -> bool:
        """Whether a subfolder was deleted from an unwatched folder that is still there.

        An empty parent may be a mount point with nothing mounted, and a broken link an
        unplugged target, so neither counts as a deletion.
        """
        if not is_unwatched_location(location) or root.is_symlink() or root.exists():
            return False
        try:
            return any(root.parent.iterdir())
        except OSError:
            return False

    def _watched_empty_description(self) -> str:
        if not self.library_roots:
            return "Choose a folder for this library in Settings to get started."
        states = [self._root_availability.get(self._location_for_root(self.library_type, index))
                  for index, _root in enumerate(self.library_roots)]
        if states and all(state is False for state in states):
            return "The configured library folders are unavailable. Connect their drives and scan again."
        if states and not any(state is True for state in states) and any(state is None for state in states):
            return "Checking the configured library folders…"
        return "This library is empty. Add media to its folder, then scan for changes."

    def _reset_archive_watcher(self) -> None:
        root = self.settings.theatre_root()
        if self._archive_watcher:
            self._archive_watcher.close()
            self._archive_watcher = None
        section = self.statistics_page.storage_section
        if section and section.root != root:
            section.stop()
        if root and root != root.parent and self.settings.data.get("watch_changes", True):
            self._archive_watcher = ArchiveWatcher(root, self.statistics_page.archive_changed)

    def _reset_watchers(self, *, reconcile_locations: bool = True) -> None:
        self._reset_archive_watcher()
        for watcher in self._watchers.values():
            watcher.close()
        self._watchers.clear()
        targets = [(kind, root, location) for kind in LIBRARY_TYPES
                   for root, location in self._library_targets(kind)]
        if self._rescan_running and reconcile_locations:
            # The scan holds the database's write lock; _finish_scan calls this again.
            self._full_scan_requested = True
        elif reconcile_locations:
            threading.Thread(target=self._prune_unconfigured_worker, args=(targets,),
                             name="SeruLocationPrune", daemon=True).start()
        if hasattr(self, "review_badge"):
            self._update_review_badge()
        if self.settings.data.get("watch_changes", True):
            for kind, root, location in targets:
                optional = (root in self.settings.optional_library_paths(kind)
                            or is_unwatched_location(location))
                self._watchers[location] = LibraryWatcher(
                    root,
                    lambda paths, kind=kind, root=root, location=location:
                    self._on_paths_changed(paths, kind, root, location),
                    on_state_changed=lambda _path, available, healthy, location=location, optional=optional:
                    self._on_watcher_state(location, available, healthy, optional),
                    on_error=lambda path, error, location=location:
                    self._on_watcher_error(location, path, error),
                )
        self._ensure_root_polling()

    def _prune_unconfigured_worker(self, targets: list[tuple[str, Path, str]]) -> None:
        try:
            configured = {location: (str(root.resolve()), kind)
                          for kind, root, location in targets}
            repository = LibraryRepository(self.database_path)
            try:
                removed = repository.prune_unconfigured_locations(configured)
            finally:
                repository.close()
        except Exception as error:
            GLib.idle_add(self._show_background_error, "Could not update library locations", str(error))
        else:
            if removed:
                GLib.idle_add(self._refresh_library_in_background)

    def _show_background_error(self, title: str, detail: str) -> bool:
        if not self._closing:
            self.status.set_label(title)
            self.status.set_tooltip_text(detail)
        return GLib.SOURCE_REMOVE

    def _on_watcher_error(self, location: str, path: str, detail: str) -> None:
        if self._closing:
            return
        self.status.set_label("A library folder could not be monitored")
        self.status.set_tooltip_text(f"{path}: {detail}")

    def _on_watcher_state(self, location: str, available: bool, healthy: bool,
                          optional: bool = False) -> None:
        if self._closing:
            return
        previous = self._root_availability.get(location)
        self._root_availability[location] = available
        if not available and not optional and not self._rescan_running:
            self.status.set_label("A library drive is unavailable")
            self.status.set_tooltip_text(f"Connect the drive for {location}; Seru will check again automatically.")
        elif previous is False and available:
            self.status.set_label("Library drive reconnected · refreshing index…")
            self.status.set_tooltip_text(None)
            if self.settings.data.get("watch_changes", True):
                self._reset_watchers(reconcile_locations=False)
                self._start_startup_scans()

    def _ensure_root_polling(self) -> None:
        if not self._root_probe_source and not self._closing:
            self._root_probe_source = GLib.timeout_add_seconds(20, self._poll_roots)

    def _poll_roots(self) -> bool:
        if self._closing:
            self._root_probe_source = 0
            return GLib.SOURCE_REMOVE
        if self._root_probe_running:
            return GLib.SOURCE_CONTINUE
        self._root_probe_running = True
        targets = [(root, location) for kind in LIBRARY_TYPES
                   for root, location in self._library_targets(kind)]
        watchers = {location: watcher for location, watcher in self._watchers.items()}
        retry_after = self._last_watcher_retry + 60

        def probe() -> None:
            result = {}
            for root, location in targets:
                result[location] = path_available(root)
            base = self.settings.unwatched_folder()
            if base is not None:
                result["__unwatched_base__"] = path_available(base)
            GLib.idle_add(self._roots_probed, result, watchers, time.monotonic() >= retry_after)

        threading.Thread(target=probe, name="SeruRootProbe", daemon=True).start()
        return GLib.SOURCE_CONTINUE

    def _roots_probed(self, result: dict[str, bool], watchers: dict[str, LibraryWatcher],
                      retry_due: bool) -> bool:
        self._root_probe_running = False
        if self._closing:
            return GLib.SOURCE_REMOVE
        recovered = []
        for location, available in result.items():
            previous = self._root_availability.get(location)
            self._root_availability[location] = available
            if previous is False and available:
                recovered.append(location)
        unhealthy = any(watcher.available is True and not watcher.healthy and not watcher.starting
                        for watcher in watchers.values())
        if recovered and self.settings.data.get("watch_changes", True):
            self.status.set_label("Library drive reconnected · refreshing index…")
            self._reset_watchers(reconcile_locations=False)
            self._start_startup_scans()
        elif retry_due and unhealthy:
            self._last_watcher_retry = time.monotonic()
            self._reset_watchers(reconcile_locations=False)
        return GLib.SOURCE_REMOVE

    @staticmethod
    def _location_for_root(kind: str, index: int) -> str:
        if index == 0:
            return "default" if kind == "anime" else kind
        return f"{kind}:root:{index}"

    def _play_statistics_file(self, entry: dict) -> None:
        with open_repository(self.database_path) as repository:
            file = repository.resolve_statistics_file(entry)
        if file is None:
            self.toasts.add_toast(Adw.Toast(title="File changed. Refresh Statistics and try again."))
            return
        side = "downloads" if is_unwatched_location(file["location_id"]) else "watched"
        self.show_title(file["title_id"], side)
        if self.detail_page.watching_identity == (file["library_type"], file["title_key"]):
            self.detail_page._play_file(file)

    def _show_watching_tab(self, name: str) -> None:
        self._end_global_search(clear_query=True)
        self.watching_page.show_tab(name)
        self.show_watching()

    def _show_continue_titles(self) -> None:
        self._end_global_search(clear_query=True)
        self.watching_page.show_continue()
        self.show_watching()

    def _continue_action(self, command, card) -> None:
        action = card.get("next_action")
        if command not in dict(continue_choices(action)):
            return
        if command in {"restart", "choose"}:
            self._resume_home_title(card, command=command)
            return
        file = target_file(action)
        if command == "folder":
            def opened(launcher, result):
                try:
                    launcher.open_containing_folder_finish(result)
                except GLib.Error:
                    if not self._closing:
                        self.toasts.add_toast(Adw.Toast(title="Could not open the containing folder."))

            def ready(path, error):
                if self._closing:
                    return
                if error:
                    self.toasts.add_toast(Adw.Toast(title=error))
                    return
                launcher = Gtk.FileLauncher.new(Gio.File.new_for_path(str(path)))
                launcher.open_containing_folder(self, None, opened)

            watching_task(self.database_path, lambda repo: repo.verified_file_path(file, "Home"), ready)
        elif command == "finish":
            # The carousel can rotate or receive live playback updates during confirmation.
            snapshot = dict(card)
            identity = (card["library_type"], card["title_key"])
            item = action.next_label if action.kind == "finished_next" else action.current_label
            kind = "episode" if is_episode(file) else "movie"
            body = " · ".join(filter(None, (card["title"], item)))
            if action.primary.warning:
                body += "\n" + action.primary.warning
            dialog = Adw.AlertDialog.new(f"Mark {kind} as finished?", body + "\nThe file stays in place.")
            dialog.add_response("cancel", "Cancel")
            dialog.add_response("finish", "Mark finished")
            dialog.set_default_response("cancel")
            dialog.set_close_response("cancel")

            def done(_result, error):
                if self._closing:
                    return
                self.toasts.add_toast(Adw.Toast(title=error or "Marked as finished"))
                self.home_page.refresh_continue()

            def respond(_dialog, response):
                if self._closing or response != "finish":
                    return
                player = self.playback_backend.snapshot
                if player.state in {"playing", "paused"} and player.title_ref == identity:
                    done(None, "Close playback for this title before marking it finished.")
                    return
                watching_task(self.database_path, lambda repo: repo.finish_continue_item(snapshot), done)

            dialog.connect("response", respond)
            dialog.present(self)

    def _open_arrival(self, card, play=False):
        """Re-resolve the title and the precise arrival before opening or playing."""
        identity = card["library_type"], card["title_key"]
        with open_repository(self.database_path) as repo:
            row = repo.connection.execute(
                "SELECT title_id FROM titles WHERE library_type=? AND title_key=?", identity).fetchone()
        if not row:
            self.toasts.add_toast(Adw.Toast(title="Title no longer available. Refresh Home."))
            return
        self.show_title(row["title_id"], card["collection"])
        target = card.get("arrival_file")
        if not target:
            return
        keys = ("location_id", "root_path", "relative_path", "season_number", "episode_number",
                "episode_end_number", "device_id", "inode", "file_size", "modified_ns")
        file = next((f for f in self.detail_page._watch_files if f["item_kind"] == "episode"
                     and all(f[key] == target[key] for key in keys)), None)
        if (self.detail_page.watching_identity != identity or not file
                or not self.detail_page.focus_episode(file["media_file_id"])):
            self.toasts.add_toast(Adw.Toast(title="Episode changed. Refresh Home and try again."))
            return
        if play:
            if file["device_id"] is None or file["inode"] is None:
                self.toasts.add_toast(Adw.Toast(title="Rescan the library to verify this episode."))
                return
            self.detail_page._play_file(file)

    def _resume_home_title(self, card, *, command="play") -> None:
        # Resolve identity again: a scan/rebuild can replace index IDs after Home loaded.
        repository = LibraryRepository(self.database_path)
        try:
            title = repository.connection.execute(
                "SELECT title_id FROM titles WHERE library_type=? AND title_key=?",
                (card['library_type'], card['title_key'])).fetchone()
        finally:
            repository.close()
        if title is None:
            self.toasts.add_toast(Adw.Toast(title="This title is no longer available"))
            (self.watching_page if self.active_view == "watching" else self.home_page).reload()
            return
        target = target_file(card.get("next_action")) if "feature_info" in card or command != "play" else None
        side = card.get("collection")
        if target:
            side = "downloads" if is_unwatched_location(target["location_id"]) else "watched"
        self.show_title(int(title['title_id']), side)
        # Detail reloads the saved record and verifies the exact file again before launch.
        identity = (str(card['library_type']), str(card['title_key']))
        if self.detail_page.watching_identity != identity:
            self.toasts.add_toast(Adw.Toast(title="This title is no longer available"))
            (self.watching_page if self.active_view == "watching" else self.home_page).reload()
            return
        action = self.detail_page._next_action
        if target:
            keys = ("location_id", "root_path", "relative_path", "device_id", "inode", "file_size", "modified_ns")
            candidates = self.detail_page._watch_files if command != "play" else (
                (action.primary.file,) if action and action.primary else ())
            verified = next((f for f in candidates if f and all(f[k] == target[k] for k in keys)), None)
            if not verified or (command == "play" and action.kind == "finished"):
                self.toasts.add_toast(Adw.Toast(title="The item changed. Check the episode before playing."))
                return
            if command == "choose":
                if not self.detail_page.focus_episode(verified["media_file_id"]):
                    self.toasts.add_toast(Adw.Toast(title="Episode no longer available."))
                return
            if command == "restart":
                self.detail_page._play_file(verified, restart=True)
                return
        if action and action.primary:
            self.detail_page._primary_playback(None)

    def watching_action_label(self, title_id: int) -> str:
        with open_repository(self.database_path) as repository:
            row = repository.connection.execute(
                "SELECT library_type,title_key FROM titles WHERE title_id=?", (title_id,)).fetchone()
            active = row is not None and repository.is_watching(*row)
        return ACTIONS["remove_from_watching"] if active else ACTIONS["add_to_watching"]

    def toggle_title_watching(self, title_id: int, identity: tuple[str, str] | None = None,
                              on_done=None) -> None:
        if title_id in self._watching_busy:
            if on_done is not None:
                on_done(None, "Already updating")
            return
        self._watching_busy.add(title_id)
        if self.detail_page.anime_id == title_id:
            self.detail_page.watching_button.set_sensitive(False)
        def work(repository):
            row = repository.connection.execute(
                "SELECT library_type,title_key FROM titles WHERE title_id=?", (title_id,)).fetchone()
            if row is None:
                raise ValueError("This title is no longer indexed.")
            return repository.set_watching(title_id, not repository.is_watching(*row), expected_identity=identity)
        def done(active, error):
            self._watching_busy.discard(title_id)
            if self._closing:
                return
            if on_done is not None:
                on_done(active, error)
            if self.detail_page.anime_id == title_id:
                self.detail_page.watching_button.set_sensitive(True)
                if error is None:
                    self.detail_page.watching = active
                    self.detail_page._update_watching_button()
            self.toasts.add_toast(Adw.Toast.new(f"Could not update Watching: {error}" if error else
                                              "Saved for Up Next" if active else "Removed from Up Next"))
            if error is None and self.active_view == "home" and self.home_page._episode_scope == "watching":
                self.home_page.refresh_episodes()
            if error is None and self.active_view == "watching":
                self.watching_page.reload()
        watching_task(self.database_path, work, done)

    def _open_collection_title(self, title_id: int) -> None:
        self.active_view = "collections"
        self.show_title(title_id)

    def _continue_collection_title(self, film: dict[str, object]) -> None:
        identity = (str(film["library_type"]), str(film["title_key"]))
        with open_repository(self.database_path) as repository:
            row = repository.connection.execute(
                "SELECT title_id FROM titles WHERE library_type=? AND title_key=?", identity).fetchone()
        if row is None:
            self.toasts.add_toast(Adw.Toast(title="This title is no longer available"))
            self.collections_page.reload(self.search.get_text())
            return
        self.active_view = "collections"
        action = film.get("next_action")
        primary = getattr(action, "primary", None)
        target = getattr(primary, "file", None)
        location_id = str(target.get("location_id", "")) if target else ""
        side = "downloads" if location_id.startswith("unwatched:") else "watched"
        self.show_title(int(row["title_id"]), side)
        if self.detail_page.watching_identity != identity:
            self.toasts.add_toast(Adw.Toast(title="This title is no longer available"))
            return
        if self.detail_page._next_action and self.detail_page._next_action.primary:
            self.detail_page._primary_playback(None)

    def _update_review_badge(self) -> None:
        if not hasattr(self, "review_badge"):
            return
        repository = LibraryRepository(self.database_path)
        try:
            count = repository.scan_issue_count()
        finally:
            repository.close()
        self.review_badge.set_label(str(count) if count < 100 else "99+")
        self.review_badge.set_visible(count > 0)
        self.review_row.set_visible(True)
        if count:
            self.review_badge.add_css_class("error")
        else:
            self.review_badge.remove_css_class("error")

    def _on_search_changed(self, _entry: Gtk.SearchEntry) -> None:
        visible = self.stack.get_visible_child_name()
        query = self.search.get_text()
        if visible == "watched-library":
            self.watched_library_page.reload(self.search.get_text(), "watched", self.favorites_only)
        elif visible == "downloads-library":
            self.downloads_library_page.reload(self.search.get_text(),
                                                favorites_only=self.favorites_only)
        elif visible == "studios":
            self.studios_page.reload(self.search.get_text())
        elif visible == "watching":
            self.watching_page.set_search(self.search.get_text())
        elif visible == "genres":
            self.genres_page.reload(self.search.get_text())
        elif visible == "people":
            self.people_page.set_search(query)
        elif visible == "years":
            self.years_page.reload(self.search.get_text())
        elif visible == "collections":
            self.collections_page.set_search(self.search.get_text())
        elif visible != "setup":
            if query.strip():
                if self._global_search_origin is None:
                    self._global_search_origin = visible
                self.global_search_page.reload(query)
                self.stack.set_visible_child_name("global-search")
            elif self._global_search_origin:
                origin = self._global_search_origin
                self._end_global_search()
                if visible == "global-search":
                    self.stack.set_visible_child_name(origin)
                    destination = {"home": "home", "statistics": "statistics", "years": "years",
                                   "collections": "collections",
                                   "wishlist": "wishlist",
                                   "personal-favorites": "personal-favorites", "rankings": "rankings",
                                   "review": "review", "settings": "settings"}.get(origin)
                    if destination:
                        self._select_navigation(destination)
                    if origin in {"years", "placeholder"}:
                        self.years_page.reload("")
                    if origin == "collections":
                        self.collections_page.reload("")
                    if origin == "wishlist":
                        self.wishlist_page.reload()

    def _end_global_search(self, *, clear_query: bool = False) -> None:
        self._global_search_origin = None
        self.global_search_page.cancel()
        if clear_query:
            self.search.set_text("")

    def _start_rescan(self, _button: Gtk.Button | None) -> None:
        if self._rescan_running:
            return
        self._rescan_running = True
        self.rescan_button.set_sensitive(False)
        self.status.set_tooltip_text(None)
        self.status.set_label(f"Scanning {LIBRARY_LABELS[self.library_type]}…")
        probe_enabled = bool(self.settings.data.get("probe_metadata", True))
        targets = [(self.library_type, root, location)
                   for root, location in self._library_targets(self.library_type)]
        threading.Thread(target=self._resolve_scan_targets_worker,
                         args=(targets, probe_enabled, "manual"),
                         name="SeruScanPrepare", daemon=True).start()

    def _start_startup_scans(self, *, initial: bool = False) -> None:
        if self._rescan_running:
            # Settings changed mid-scan: scan everything again once this one finishes.
            self._full_scan_requested = True
            return
        targets = [(kind, root, location) for kind in LIBRARY_TYPES
                   for root, location in self._library_targets(kind)]
        if not targets:
            return
        self._rescan_running = True
        self.rescan_button.set_sensitive(False)
        self.status.set_tooltip_text(None)
        self.status.set_label("Scanning libraries…")
        probe_enabled = bool(self.settings.data.get("probe_metadata", True))
        threading.Thread(target=self._resolve_scan_targets_worker,
                         args=(targets, probe_enabled, "initial" if initial else "reconcile"),
                         name="SeruScanPrepare", daemon=True).start()

    def _resolve_scan_targets_worker(self, targets: list[tuple[str, Path, str]],
                                     probe_enabled: bool, reason: str) -> None:
        libraries = []
        for kind, root, location in targets:
            if path_available(root):
                libraries.append((kind, root, location))
            elif (is_unwatched_location(location) and path_available(root.parent)
                  and self._unwatched_folder_removed(root, location)):
                libraries.append((kind, root, location))
        GLib.idle_add(self._scan_targets_ready, libraries, probe_enabled, reason)

    def _scan_targets_ready(self, libraries: list[tuple[str, Path, str]],
                            probe_enabled: bool, reason: str) -> bool:
        if self._closing:
            return GLib.SOURCE_REMOVE
        if not libraries:
            self._rescan_running = False
            self.rescan_button.set_sensitive(True)
            if reason == "manual":
                configured = self._library_targets(self.library_type)
                if not configured:
                    self.status.set_label(
                        f"Choose a {LIBRARY_LABELS[self.library_type]} folder in Settings.")
                else:
                    self.status.set_label("The configured library folders are unavailable. Connect a drive and try again.")
                self.status.set_tooltip_text(None)
            if self._full_scan_requested:
                self._full_scan_requested = False
                self._start_startup_scans()
            return GLib.SOURCE_REMOVE
        threading.Thread(target=self._scan_libraries_worker,
                         args=(libraries, probe_enabled, reason == "reconcile"),
                         name="SeruLibraryScan", daemon=True).start()
        return GLib.SOURCE_REMOVE

    def _scan_libraries_worker(self, libraries: list[tuple[str, Path, str]], probe_enabled: bool,
                               force_refresh: bool = False) -> None:
        # Settings, file operations and drive recovery can change the library
        # before the reconciliation scan starts.
        combined = ScanResult(stale_title_names=[])
        try:
            repository = LibraryRepository(self.database_path)
            try:
                # All roots in this scan form one import, even across library sides.
                repository.discovery_batch = uuid.uuid4().hex
                for kind, root, location in libraries:
                    try:
                        if (not path_available(root) and is_unwatched_location(location)
                                and path_available(root.parent)
                                and self._unwatched_folder_removed(root, location)):
                            names = repository.stale_title_names(location, set())
                            combined.stale_removed += repository.remove_location_files(location)
                            combined.stale_titles += len(names)
                            combined.stale_title_names.extend(names)
                            continue
                        if not path_available(root):
                            combined.errors += 1
                            continue
                        result = LibraryScanner(repository, root, location, kind, probe_enabled).scan()
                        for field in ("scanned", "probed", "reused_metadata", "errors", "stale_removed", "stale_titles"):
                            setattr(combined, field, getattr(combined, field) + getattr(result, field))
                        combined.index_changed |= result.index_changed
                        combined.stale_title_names.extend(result.stale_title_names or [])
                    except Exception:
                        combined.errors += 1
            finally:
                repository.close()
            GLib.idle_add(self._finish_scan, combined, None, force_refresh)
        except Exception as error:
            GLib.idle_add(self._finish_scan, None, str(error))

    def _scan_worker(self, root: Path, kind: str, location: str, probe_enabled: bool) -> None:
        try:
            repository = LibraryRepository(self.database_path)
            try: result = LibraryScanner(repository, root, location, kind, probe_enabled).scan()
            finally: repository.close()
            GLib.idle_add(self._finish_scan, result, None)
        except Exception as error:
            GLib.idle_add(self._finish_scan, None, str(error))

    def _on_paths_changed(self, paths: set[Path], kind: str | None = None,
                          root: Path | None = None, location: str | None = None) -> None:
        kind = kind or self.library_type
        root = root or self.library_root
        location = location or self._location_for_root(kind, 0)
        if root is None:
            return
        context = (kind, str(root), location)
        if self._rescan_running:
            self._deferred_paths.setdefault(context, set()).update(paths)
            return
        self._rescan_running = True
        self.status.set_tooltip_text(None)
        self.status.set_label("Scanning changed files…")
        probe_enabled = bool(self.settings.data.get("probe_metadata", True))
        threading.Thread(target=self._changed_worker, args=(root, kind, location, paths, probe_enabled), daemon=True).start()

    def _changed_worker(self, root: Path, kind: str, location: str, paths: set[Path], probe_enabled: bool) -> None:
        if (not path_available(root) and is_unwatched_location(location)
                and path_available(root.parent) and self._unwatched_folder_removed(root, location)):
            self._scan_libraries_worker([(kind, root, location)], probe_enabled)
            return
        if not path_available(root):
            GLib.idle_add(self._finish_scan, None,
                          "The configured folder became unavailable before Seru could scan it.")
            return
        try:
            repository = LibraryRepository(self.database_path)
            try: result = LibraryScanner(repository, root, location, kind, probe_enabled).refresh_paths(paths)
            finally: repository.close()
            GLib.idle_add(self._finish_scan, result, None)
        except Exception as error:
            GLib.idle_add(self._finish_scan, None, str(error))

    def _finish_scan(self, result: ScanResult | None, error: str | None,
                     force_refresh: bool = False) -> bool:
        self._rescan_running = False
        if self._closing:
            return GLib.SOURCE_REMOVE
        self.rescan_button.set_sensitive(True)
        if error:
            self.status.set_label("Library update failed")
            self.status.set_tooltip_text(error)
        else:
            details = [f"Scanned {result.scanned:,} file{'s' if result.scanned != 1 else ''}"]
            if result.probed: details.append(f"{result.probed:,} analyzed")
            if result.stale_titles:
                title_word = "title" if result.stale_titles == 1 else "titles"
                file_word = "file" if result.stale_removed == 1 else "files"
                details.append(f"{result.stale_titles:,} {title_word} no longer found ({result.stale_removed:,} {file_word})")
                self.status.set_tooltip_text("No current files found for: " + ", ".join(result.stale_title_names or []))
            else:
                self.status.set_tooltip_text(None)
            if result.errors: details.append(f"{result.errors:,} errors")
            self.status.set_label(" · ".join(details))
            self._update_review_badge()
            grid = self.stack.get_visible_child_name() in ("watched-library", "downloads-library")
            if (force_refresh or not grid or result.errors or result.stale_removed
                    or result.index_changed):
                self._refresh_library_in_background()
            else:
                self.home_page.invalidate()
        if self._full_scan_requested:
            self._full_scan_requested = False
            self._deferred_paths.clear()     # the full scan covers them
            self._reset_watchers()
            self._start_startup_scans()
        elif self._deferred_paths:
            context, deferred = self._deferred_paths.popitem()
            kind, root_text, location = context
            GLib.idle_add(self._on_paths_changed, deferred, kind, Path(root_text), location)
        elif result is not None and not error:
            self._start_metadata_sync()
        return GLib.SOURCE_REMOVE

    def _background_focus_changed(self, *_args: object) -> None:
        if self._background_library_refresh_pending and not self._background_refresh_source:
            self._background_refresh_source = GLib.idle_add(self._flush_background_library_refresh)

    def _flush_background_library_refresh(self) -> bool:
        self._background_refresh_source = 0
        if not self._closing and self._background_library_refresh_pending:
            self._refresh_library_in_background()
        return GLib.SOURCE_REMOVE

    def _refresh_library_in_background(self) -> None:
        """Update an unobstructed library without navigating or replacing a focused card.

        Other pages load their data when the user opens them. In particular, a
        title or a nested collection must not be replaced by its parent view.
        """
        if self._closing:
            return
        self.home_page.invalidate()
        visible = self.stack.get_visible_child_name()
        if visible == "home":
            self.home_page.refresh_continue()
            self.home_page.refresh_discovery()
        if visible == "watched-library":
            page = self.watched_library_page
        elif visible == "downloads-library":
            page = self.downloads_library_page
        else:
            self._background_library_refresh_pending = False
            if visible not in {None, "setup", "settings"}:
                self._background_refresh_view = visible
                self._background_view_changed()
            return
        focus = self.get_focus()
        if (page.filter_control.popover.get_visible() or
                (focus is not None and (focus == page.poster_grid or focus.is_ancestor(page.poster_grid)))):
            self._background_library_refresh_pending = True
            return
        self._background_library_refresh_pending = False
        if visible == "watched-library":
            page.reload(self.search.get_text(), "watched", self.favorites_only)
        else:
            page.reload(self.search.get_text(), favorites_only=self.favorites_only)

    _REFRESH_PAGES = {"home": "Home", "watching": "Watching", "wishlist": "Wishlist",
                      "statistics": "Statistics", "people": "People"}

    def _background_view_changed(self, *_args: object) -> None:
        """One current-page action. The Storage tab owns its separate disk scan."""
        visible = self.stack.get_visible_child_name()
        if visible != self._background_refresh_view:
            self._background_refresh_view = None
        pending = bool(visible and self._background_refresh_view == visible)
        storage = visible == "statistics" and self.statistics_page.stack.get_visible_child_name() == "Storage"
        button = self.refresh_view_button
        button.set_visible(visible != "setup")
        if storage:
            section = self.statistics_page.storage_section
            button.set_sensitive(bool(section and section.can_rescan))
            action = "Rescan storage"
            if not section or not section.root:
                action = "Choose a Theatre root to rescan storage"
            elif not section.can_rescan:
                action = "Checking storage…"
        else:
            button.set_sensitive(pending or visible in self._REFRESH_PAGES)
            action = "Refresh " + self._REFRESH_PAGES.get(visible, "this page")
        if pending and not storage:
            button.add_css_class("accent")
            action += " · Library updates available"
        else:
            button.remove_css_class("accent")
        button.set_tooltip_text(action)
        button.update_property([Gtk.AccessibleProperty.LABEL], [action])

    def _refresh_background_view(self, _button: Gtk.Button) -> None:
        visible = self.stack.get_visible_child_name()
        if visible == "statistics" and self.statistics_page.stack.get_visible_child_name() == "Storage":
            section = self.statistics_page.storage_section
            if section and section.can_rescan:
                section.load(force=True)
            return
        if visible not in self._REFRESH_PAGES and visible != self._background_refresh_view:
            return
        self._background_refresh_view = None
        self._background_view_changed()
        if visible in self._REFRESH_PAGES:
            getattr(self, visible + "_page").reload()
            return
        if visible == "detail":
            self.detail_page.show_anime(self.detail_page.anime_id, self.detail_page.folder_filter)
        elif visible == "global-search":
            self.global_search_page.reload(self.search.get_text())
        elif visible == "tag-results":
            self.tag_results_page.reload_tag()
        elif visible == "collections":
            self.collections_page.reload(self.collections_page._search)
        else:
            self.show_active_view()

    def _start_metadata_sync(self) -> None:
        if self._metadata_sync_running or self._backdrop_sync_running:
            return
        self._metadata_cancelled = False
        worker = BackgroundSync(
            self.database_path,
            build_providers(load_tmdb_credential()),
            default_artwork_dir(),
            dispatch=GLib.idle_add,
            on_result=self._metadata_sync_progress,
            on_done=self._metadata_sync_finished,
        )
        if worker.start():
            self._metadata_sync_worker = worker
            self._metadata_sync_running = True
            self._metadata_sync_processed = 0
            self.metadata_control.set_running(
                "Checking…", "Matching titles and downloading artwork in the background.")

    def _metadata_sync_progress(self, title: object, outcome: str, detail: str) -> None:
        self._metadata_sync_processed += 1
        if self._metadata_cancelled:
            return
        self.metadata_control.set_progress(
            f"{self._metadata_sync_processed:,} checked", None, f"{title.title}: {detail}")

    def _metadata_sync_finished(self, report: object | None, error: Exception | None) -> None:
        self._metadata_sync_running = False
        self._metadata_sync_worker = None
        if self._closing:
            return
        if error:
            self.metadata_control.set_idle("Failed", str(error))
            return
        if report is None:
            self.metadata_control.set_idle("Cancelled" if self._metadata_cancelled else "No result")
            return

        text = f"{report.matched:,} matched" if report.matched else "Up to date"
        if report.deferred:
            text += f" · {report.deferred:,} deferred"
        self._metadata_last_result = text
        self.metadata_control.set_idle("Cancelled · " + text if self._metadata_cancelled else text, report.summary())
        if report.matched:
            self._refresh_library_in_background()
        if not self._metadata_cancelled:
            self._start_backdrop_sync()
            self._start_details_backfill()

    def _cancel_metadata_sync(self) -> None:
        self._metadata_cancelled = True
        for worker in (self._metadata_sync_worker, self._backdrop_sync_worker):
            if worker is not None:
                worker.cancel()
        self.metadata_control.cancel_button.set_sensitive(False)
        self.metadata_control.set_progress("Stopping…", tooltip="Waiting for the current title to finish.")

    def _cancel_details_sync(self) -> None:
        self._details_cancelled = True
        if self._details_sync_worker is not None:
            self._details_sync_worker.cancel()
        self.details_control.cancel_button.set_sensitive(False)
        self.details_control.set_progress("Stopping…", tooltip="Waiting for the current title to finish.")

    def _start_backdrop_sync(self) -> None:
        if self._backdrop_sync_running:
            return
        credential = load_tmdb_credential()
        if not credential:
            return
        worker = BackgroundSync(
            self.database_path,
            build_providers(credential),
            default_artwork_dir(),
            credential=credential,
            runner=sync_backdrops_library,
            dispatch=GLib.idle_add,
            on_done=self._backdrop_sync_finished,
        )
        if worker.start():
            self._backdrop_sync_worker = worker
            self._backdrop_sync_running = True
            self.metadata_control.set_running("Updating artwork…", self._metadata_last_result)

    def _start_details_backfill(self) -> None:
        """Cache full genre/studio details for every matched title, not only opened ones."""
        if self._details_sync_running:
            return
        self._details_cancelled = False
        credential = load_tmdb_credential()
        worker = BackgroundSync(
            self.database_path,
            build_providers(credential),
            default_artwork_dir(),
            credential=credential,
            runner=backfill_details,
            dispatch=GLib.idle_add,
            on_result=self._details_sync_progress,
            on_done=self._details_sync_finished,
        )
        if worker.start():
            self._details_sync_worker = worker
            self._details_sync_running = True
            self.details_control.set_running("Checking…", "Fetching genres, studios and credits.")

    def _details_sync_progress(self, title: object, outcome: str, detail: str) -> None:
        if self._details_cancelled:
            return
        job = getattr(title, "credit_job", None)
        if job and self.stack.get_visible_child_name() == "detail":
            self.detail_page.refresh_credit_rows(job)
        # detail looks like "12/87" (optionally followed by an error message).
        position, _, _rest = detail.partition(" ")
        done, _, total = position.partition("/")
        fraction = int(done) / int(total) if done.isdigit() and total.isdigit() and int(total) else None
        self.details_control.set_progress(position, fraction, f"{title.title}: {detail}")

    def _details_sync_finished(self, report: object | None, error: Exception | None) -> None:
        self._details_sync_running = False
        self._details_sync_worker = None
        if self._closing:
            return
        if error:
            self.details_control.set_idle("Failed", f"Detail update failed: {error}")
            return
        if report is None:
            self.details_control.set_idle("Cancelled" if self._details_cancelled else "No result")
            return
        results = [f"{report.fetched:,} details"] if report.fetched else []
        if getattr(report, "credits", 0):
            results.append(f"{report.credits:,} credit updates")
        if getattr(report, "missing_credential", 0):
            results.append("TMDB credential needed")
        if getattr(report, "deferred", 0):
            results.append(f"{report.deferred:,} deferred")
        if report.failed:
            results.append(f"{report.failed:,} failed")
        text = " · ".join(results) or "Up to date"
        self.details_control.set_idle("Cancelled · " + text if self._details_cancelled else text, report.summary())
        if report.fetched:
            self._refresh_library_in_background()
        if getattr(report, "credits", 0):
            self.people_page.invalidate()
        if (getattr(report, "credits", 0) and self.stack.get_visible_child_name() == "tag-results"
                and self.tag_results_page.tag_type == "person"):
            self.tag_results_page.reload_tag()

    def _backdrop_sync_finished(self, report: object | None, error: Exception | None) -> None:
        self._backdrop_sync_running = False
        self._backdrop_sync_worker = None
        if error:
            self.metadata_control.set_idle("Artwork update failed", str(error))
            return
        if report is not None:
            text = self._metadata_last_result or "Up to date"
            if report.deferred:
                text += f" · {report.deferred:,} artwork errors"
            self.metadata_control.set_idle("Cancelled · " + text if self._metadata_cancelled else text,
                                           report.summary())
            if report.fetched and self.stack.get_visible_child_name() == "detail":
                self.detail_page.refresh_backdrop()
        else:
            self.metadata_control.set_idle("Cancelled" if self._metadata_cancelled else self._metadata_last_result)

    def _refresh_activity(self, *_args: object) -> None:
        file_work = (self._rescan_running or self._organization_preview_running or
                     self._migration_preview_running or self._cartoon_migration_running)
        self.rescan_button.set_sensitive(not file_work)
        self.organize_button.set_sensitive(not file_work)
        self.migrate_cartoons_button.set_sensitive(not file_work)
        self.undo_button.set_sensitive(not file_work and bool(self.settings.data.get("last_organization_manifest")))
        busy = (self._rescan_running or self._metadata_sync_running or self._backdrop_sync_running
                or self._details_sync_running or self._organization_preview_running
                or self._migration_preview_running or self._cartoon_migration_running)
        self.activity_spinner.set_spinning(busy)
        self.activity_spinner.set_opacity(1 if busy else 0)
        sources = ((ACTIONS["scan_library"], self.status),
                   ("Organization", self.organization_status),
                   (ACTIONS["match_titles"], self.metadata_control.status),
                   (ACTIONS["update_details"], self.details_control.status))
        lines, has_error = [], False
        for name, label in sources:
            text = label.get_label()
            label.set_visible(bool(text))
            if not text:
                continue
            detail = label.get_tooltip_text()
            lines.append(f"{name}: {text}" + (f"\n{detail}" if detail else ""))
            has_error |= any(word in text.lower() for word in ("failed", "failure", "errors", "partially", "could not", "needs attention"))
        state = "Needs Attention" if has_error else "Updating Library…" if busy else "Library Activity"
        self.activity_button.update_property([Gtk.AccessibleProperty.LABEL], [f"{state} · Open Library Activity"])
        if has_error:
            self.activity_button.add_css_class("error")
        else:
            self.activity_button.remove_css_class("error")
        self.activity_button.set_tooltip_text("\n\n".join([f"{state} · View library activity in Settings", *lines]))

    def _open_settings(self, _button: Gtk.Button | None = None, *, section: str = "basic") -> None:
        self._end_global_search(clear_query=True)
        if self.settings_page is None:
            self.settings_page = SettingsPage(
                self, self.settings, self._settings_saved,
                maintenance_widgets={"scan": self.rescan_button, "status": self.status,
                                     "metadata": self.metadata_control, "details": self.details_control,
                                     "organize": self.organize_button, "undo": self.undo_button,
                                     "migrate_cartoons": self.migrate_cartoons_button,
                                     "organization_status": self.organization_status},
                operations_path=self.database_path.parent / "operations",
                on_recover_operation=self._review_organization_undo)
            self.stack.add_named(self.settings_page, "settings")
        page = self.settings_page
        page.set_library_context(LIBRARY_LABELS[self.library_type])
        page.set_visible_page(page.maintenance if section == "maintenance" else page.basic)
        page.refresh_history()
        self.active_view = "settings"
        self._select_navigation("settings")
        self.search.set_visible(True)
        self.stack.set_visible_child_name("settings")

    def _settings_saved(self, group: str) -> None:
        if group == "libraries":
            in_settings = self.active_view == "settings"
            visible_section = self.settings_page.get_visible_page() if in_settings and self.settings_page else None
            self._reset_watchers()
            self._select_library(self.library_type, scan=False,
                                 navigation_group="downloads" if self.folder_filter == "downloads" else "watched")
            if in_settings:
                self._open_settings()
                if visible_section is not None:
                    self.settings_page.set_visible_page(visible_section)
            self._start_startup_scans()
        elif group == "storage":
            self._reset_archive_watcher()
        elif group == "behavior":
            self._reset_watchers(reconcile_locations=False)
        elif group == "profile":
            self.home_page.display_name = self.settings.data.get("display_name", "")
            if self.active_view == "home":
                self.home_page.reload()
        # Scan preferences take effect on the next scan. Appearance applies in Settings.

    def _organize(self, _button: Gtk.Button) -> None:
        if not self.library_root or self._rescan_running:
            self.status.set_label("Choose a library and finish its scan first.")
            return
        self._organization_preview_running = True
        self.status.set_tooltip_text(None)
        self.status.set_label("Preparing organization preview…")
        self.organize_button.set_sensitive(False)
        # Organizing only ever touches the library's own first folder, never unwatched ones.
        root, kind = self.library_root, self.library_type
        location = self._location_for_root(kind, 0)
        threading.Thread(target=self._organization_plan_worker, args=(root, kind, location), daemon=True).start()

    def _review_cartoon_migration(self, _button: Gtk.Button | None = None) -> None:
        if self._rescan_running or self._migration_preview_running or self._cartoon_migration_running:
            self.status.set_label("Wait for current library work to finish before reviewing a migration.")
            return
        self._migration_preview_running = True
        self.migrate_cartoons_button.set_sensitive(False)
        self.status.set_tooltip_text(None)
        self.status.set_label("Preparing Cartoons migration review…")
        self._refresh_activity()
        threading.Thread(target=self._cartoon_migration_preview_worker, daemon=True).start()

    def _review_mark_watched(self, title_id: int) -> None:
        if self._rescan_running or self._migration_preview_running or self._cartoon_migration_running:
            self.status.set_label("Wait for current library work to finish before reviewing a move.")
            return
        self._migration_preview_running = True
        self.status.set_tooltip_text(None)
        self.status.set_label("Preparing Mark as Watched review…")
        self._refresh_activity()
        threading.Thread(target=self._mark_watched_preview_worker, args=(title_id,), daemon=True).start()

    def _mark_watched_preview_worker(self, title_id: int) -> None:
        try:
            repository = LibraryRepository(self.database_path)
            try:
                row = repository.connection.execute(
                    "SELECT library_type,title_key FROM titles WHERE title_id=?", (title_id,)
                ).fetchone()
                if row is None:
                    raise ValueError("This title is no longer in the library index.")
                plan = build_mark_watched_plan(repository, self.settings,
                                               (str(row["library_type"]), str(row["title_key"])))
            finally:
                repository.close()
            GLib.idle_add(self._show_mark_watched_plan, plan, None)
        except Exception as error:
            GLib.idle_add(self._show_mark_watched_plan, None, str(error))

    def _show_mark_watched_plan(self, plan: MarkWatchedPlan | None, error: str | None) -> bool:
        self._migration_preview_running = False
        self._refresh_activity()
        if error or plan is None:
            self.status.set_label("Could not prepare Mark as Watched review")
            self.status.set_tooltip_text(error or "Unknown error")
            return GLib.SOURCE_REMOVE
        dialog = Adw.Window(transient_for=self, modal=True, title="Mark as Watched",
                            default_width=880, default_height=620)
        content = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12,
                          margin_top=18, margin_bottom=18, margin_start=18, margin_end=18)
        content.append(Gtk.Label(
            label=(f"Review the files that will move for {plan.title}. This moves only its "
                   "Unwatched files into the watched library folder; it does not mark individual "
                   "episodes as complete."), xalign=0, wrap=True,
        ))
        paths = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8, vexpand=True)
        for action in plan.files:
            label = Gtk.Label(label=f"{action.source}\n→ {action.destination}",
                              xalign=0, wrap=True, selectable=True)
            paths.append(label)
        if not plan.files:
            paths.append(Gtk.Label(label="No Unwatched files were found for this title.",
                                   xalign=0, wrap=True))
        if not plan.eligible:
            reason = Gtk.Label(label=plan.reason or "This title needs review before it can be moved.",
                               xalign=0, wrap=True)
            reason.add_css_class("warning")
            paths.append(reason)
        scroll = Gtk.ScrolledWindow(vexpand=True)
        scroll.set_child(paths)
        content.append(scroll)
        actions = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8, halign=Gtk.Align.END)
        cancel = Gtk.Button(label="Cancel")
        move = Gtk.Button(label="Mark as Watched")
        move.add_css_class("destructive-action")
        move.set_sensitive(plan.eligible)
        cancel.connect("clicked", lambda *_: dialog.close())
        move.connect("clicked", self._apply_mark_watched, dialog, plan)
        actions.append(cancel)
        actions.append(move)
        content.append(actions)
        dialog.set_content(content)
        dialog.present()
        self._mark_watched_dialog = dialog
        self.status.set_label("Mark as Watched review ready")
        self.status.set_tooltip_text(plan.reason or f"{len(plan.files)} file(s) will move")
        return GLib.SOURCE_REMOVE

    def _apply_mark_watched(self, _button: Gtk.Button, dialog: Adw.Window,
                            plan: MarkWatchedPlan) -> None:
        if self._rescan_running:
            self.status.set_label("Wait for current library work to finish, then review this move again.")
            return
        dialog.close()
        self._start_reviewed_file_move("Moving title files into Watched…",
                                       self._mark_watched_apply_worker, (plan,))

    def _mark_watched_apply_worker(self, plan: MarkWatchedPlan) -> None:
        try:
            manifest, errors = apply_mark_watched_plan(plan, self.database_path)
            GLib.idle_add(self._cartoon_migration_finished, manifest, errors, None, "Mark as Watched")
        except Exception as error:
            GLib.idle_add(self._cartoon_migration_finished, None, [], str(error), "Mark as Watched")

    def _start_reviewed_file_move(self, status: str, worker: object, args: tuple) -> None:
        self._migration_preview_running = False
        self._cartoon_migration_running = True
        self._rescan_running = True
        for watcher in self._watchers.values():
            watcher.close()
        self._watchers.clear()
        self.status.set_tooltip_text(None)
        self.status.set_label(status)
        self.organization_status.set_label(status)
        self.organization_status.set_tooltip_text(None)
        self._refresh_activity()
        threading.Thread(target=worker, args=args, daemon=True).start()

    def _cartoon_migration_preview_worker(self) -> None:
        try:
            repository = LibraryRepository(self.database_path)
            try:
                plan = build_cartoon_migration_plan(repository, self.settings)
            finally:
                repository.close()
            GLib.idle_add(self._show_cartoon_migration_plan, plan, None)
        except Exception as error:
            GLib.idle_add(self._show_cartoon_migration_plan, None, str(error))

    def _show_cartoon_migration_plan(self, plan: CartoonMigrationPlan | None,
                                     error: str | None) -> bool:
        self._migration_preview_running = False
        self.migrate_cartoons_button.set_sensitive(not self._rescan_running)
        self._refresh_activity()
        if error or plan is None:
            self.status.set_label("Could not prepare Cartoons migration review")
            self.status.set_tooltip_text(error or "Unknown error")
            return GLib.SOURCE_REMOVE

        dialog = Adw.Window(transient_for=self, modal=True, title="Review Cartoons Migration",
                            default_width=920, default_height=720)
        content = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12,
                          margin_top=18, margin_bottom=18, margin_start=18, margin_end=18)
        content.append(Gtk.Label(
            label=("Review each title and every source and destination path. Nothing moves until you "
                   "choose Move Selected Titles. Seru suggests titles only when cached metadata says "
                   "Animation; uncertain titles stay untouched."),
            xalign=0, wrap=True,
        ))
        roots = []
        for label, root in (("Cartoons · Watched", plan.watched_root),
                            ("Cartoons · Unwatched", plan.unwatched_root)):
            value = str(root) if root else "Not configured"
            roots.append(f"{label}: {value}")
        root_label = Gtk.Label(label="\n".join(roots), xalign=0, wrap=True, selectable=True)
        root_label.add_css_class("dim-label")
        content.append(root_label)

        scroll = Gtk.ScrolledWindow(vexpand=True, hexpand=True)
        rows = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10,
                       margin_top=6, margin_bottom=6, margin_start=6, margin_end=6)
        selected: dict[str, Gtk.CheckButton] = {}
        for candidate in plan.candidates:
            card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6,
                           margin_top=6, margin_bottom=6, margin_start=8, margin_end=8)
            side = " + ".join(dict.fromkeys(
                "Unwatched" if action.destination_location.startswith("unwatched:") else "Watched"
                for action in candidate.files
            )) or "No files"
            check = Gtk.CheckButton(label=(f"{candidate.title} · {candidate.library_type.upper()} · "
                                           f"{side} · {len(candidate.files)} file"
                                           f"{'s' if len(candidate.files) != 1 else ''}"))
            check.set_sensitive(candidate.eligible)
            check.set_active(candidate.eligible)
            selected[candidate.candidate_id] = check
            card.append(check)
            for action in candidate.files:
                mapping = Gtk.Label(label=f"{action.source}\n→ {action.destination}",
                                    xalign=0, wrap=True, selectable=True)
                mapping.add_css_class("caption")
                mapping.set_margin_start(28)
                card.append(mapping)
            if not candidate.eligible:
                reason = Gtk.Label(label=candidate.reason or "Needs review; no files will move.",
                                   xalign=0, wrap=True)
                reason.add_css_class("warning")
                reason.set_margin_start(28)
                card.append(reason)
            rows.append(card)

        if not plan.candidates:
            rows.append(Gtk.Label(label="No cached Animation-tagged titles were found outside Cartoons.",
                                  xalign=0, wrap=True, margin_top=8, margin_bottom=8,
                                  margin_start=8, margin_end=8))
        if plan.unclassified:
            lines = [f"{library.upper()} · {title}" for library, title in plan.unclassified[:40]]
            suffix = (f"\n…and {len(plan.unclassified) - 40} more" if len(plan.unclassified) > 40 else "")
            uncertain = Gtk.Label(
                label=(f"Needs review · {len(plan.unclassified)} title(s) have no usable cached genre. "
                       "They will not be moved automatically.\n" + "\n".join(lines) + suffix),
                xalign=0, wrap=True, selectable=True, margin_top=10, margin_start=8, margin_end=8,
            )
            uncertain.add_css_class("dim-label")
            rows.append(uncertain)
        scroll.set_child(rows)
        content.append(scroll)

        actions = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8, halign=Gtk.Align.END)
        cancel = Gtk.Button(label="Cancel")
        move = Gtk.Button(label="Move Selected Titles")
        move.add_css_class("destructive-action")
        move.set_sensitive(any(check.get_active() for check in selected.values()))
        for candidate_id, check in selected.items():
            check.connect("toggled", lambda _check, button=move, checks=selected:
                          button.set_sensitive(any(item.get_active() for item in checks.values())))
        cancel.connect("clicked", lambda *_: dialog.close())
        move.connect("clicked", self._apply_cartoon_migration, dialog, plan, selected)
        actions.append(cancel)
        actions.append(move)
        content.append(actions)
        dialog.set_content(content)
        dialog.present()
        self._cartoon_migration_dialog = dialog
        self.status.set_label("Cartoons migration review ready")
        self.status.set_tooltip_text(f"{len(plan.eligible)} eligible · {len(plan.unclassified)} need genre review")
        return GLib.SOURCE_REMOVE

    def _apply_cartoon_migration(self, _button: Gtk.Button, dialog: Adw.Window,
                                 plan: CartoonMigrationPlan,
                                 selected: dict[str, Gtk.CheckButton]) -> None:
        selected_ids = {candidate_id for candidate_id, check in selected.items() if check.get_active()}
        if not selected_ids:
            return
        if self._rescan_running:
            self.status.set_label("Wait for current library work to finish, then review the migration again.")
            return
        dialog.close()
        self._start_reviewed_file_move("Moving reviewed titles into Cartoons…",
                                       self._cartoon_migration_apply_worker, (plan, selected_ids))

    def _cartoon_migration_apply_worker(self, plan: CartoonMigrationPlan,
                                        selected_ids: set[str]) -> None:
        try:
            manifest, errors = apply_cartoon_migration_plan(plan, selected_ids, self.database_path)
            GLib.idle_add(self._cartoon_migration_finished, manifest, errors, None, "Cartoons Migration")
        except Exception as error:
            GLib.idle_add(self._cartoon_migration_finished, None, [], str(error), "Cartoons Migration")

    def _cartoon_migration_finished(self, manifest: Path | None, errors: list[str],
                                    error: str | None, operation_name: str = "Cartoons Migration") -> bool:
        self._cartoon_migration_running = False
        self._rescan_running = False
        self.migrate_cartoons_button.set_sensitive(True)
        if manifest:
            self.settings.data["last_organization_manifest"] = str(manifest)
            self.settings.save()
            self.undo_button.set_sensitive(True)
        if error:
            label = operation_name + " failed"
            detail = error
        elif errors:
            label = operation_name + " needs attention · see Operation History"
            detail = "\n".join(errors[:20])
        else:
            label = operation_name + " complete"
            detail = str(manifest or "")
        self.status.set_label(label)
        self.status.set_tooltip_text(detail or None)
        self.organization_status.set_label(label)
        self.organization_status.set_tooltip_text(detail or None)
        if self.settings_page:
            self.settings_page.refresh_history()
        self._deferred_paths.clear()
        self._reset_watchers(reconcile_locations=False)
        if self.settings.data.get("scan_on_startup", True):
            self._start_startup_scans()
        self._refresh_activity()
        return GLib.SOURCE_REMOVE

    def _organization_plan_worker(self, root: Path, kind: str, location: str) -> None:
        try:
            repository = LibraryRepository(self.database_path)
            try: plan = build_plan(repository, root, kind, location)
            finally: repository.close()
            GLib.idle_add(self._show_organization_plan, plan, root, None)
        except Exception as error:
            GLib.idle_add(self._show_organization_plan, None, root, str(error))

    def _show_organization_plan(self, plan: OrganizationPlan | None, root: Path, error: str | None) -> bool:
        self._organization_preview_running = False
        self.organize_button.set_sensitive(True)
        if error or plan is None:
            self.status.set_label("Could not prepare organization preview")
            self.status.set_tooltip_text(error or "Unknown error")
            return GLib.SOURCE_REMOVE
        if not plan.actions and not plan.skipped:
            self.status.set_label("No confident organization changes found")
            self.status.set_tooltip_text("Uncertain files remain unchanged.")
            return GLib.SOURCE_REMOVE
        self.status.set_label("Organization preview ready")
        dialog = Adw.Window(transient_for=self, modal=True, title="Organize Files",
                            default_width=820, default_height=680)
        content = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12,
                          margin_top=18, margin_bottom=18, margin_start=18, margin_end=18)
        content.append(Gtk.Label(label=f"Review {len(plan.actions)} proposed file changes. Nothing has been changed yet.", xalign=0, wrap=True))
        preview = Gtk.TextView(editable=False, cursor_visible=False, monospace=True, wrap_mode=Gtk.WrapMode.NONE)
        lines = [f"{action.source.relative_to(root)}\n    → {action.destination.relative_to(root)}" for action in plan.actions]
        if plan.skipped:
            lines.extend(["", f"Left unchanged for review ({len(plan.skipped)}):"])
            lines.extend(plan.skipped[:80])
            if len(plan.skipped) > 80:
                lines.append(f"…and {len(plan.skipped) - 80} more")
        preview.get_buffer().set_text("\n".join(lines))
        scroll = Gtk.ScrolledWindow(vexpand=True, hexpand=True)
        scroll.set_child(preview)
        content.append(scroll)
        actions = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8, halign=Gtk.Align.END)
        cancel = Gtk.Button(label="Cancel")
        cancel.connect("clicked", lambda _button: dialog.close())
        actions.append(cancel)
        if plan.actions:
            apply_button = Gtk.Button(label=f"Apply {len(plan.actions)} Changes")
            apply_button.add_css_class("destructive-action")
            apply_button.connect("clicked", self._apply_organization, dialog, plan, root)
            actions.append(apply_button)
        content.append(actions)
        dialog.set_content(content)
        dialog.present()
        return GLib.SOURCE_REMOVE

    def _apply_organization(self, _button: Gtk.Button, dialog: Adw.Window,
                            plan: OrganizationPlan, root: Path) -> None:
        dialog.close()
        self._rescan_running = True
        self.organize_button.set_sensitive(False)
        self.rescan_button.set_sensitive(False)
        self.status.set_label("Organizing files…")
        self.organization_status.set_label("Organizing files…")
        self.organization_status.set_tooltip_text(None)
        threading.Thread(target=self._organization_apply_worker, args=(plan, root), daemon=True).start()

    def _organization_apply_worker(self, plan: OrganizationPlan, root: Path) -> None:
        try:
            manifest, errors = apply_plan(plan, root)
            GLib.idle_add(self._organization_applied, manifest, errors, None)
        except Exception as error:
            GLib.idle_add(self._organization_applied, None, [], str(error))

    def _organization_applied(self, manifest: Path | None, errors: list[str], error: str | None) -> bool:
        self._rescan_running = False
        self.organize_button.set_sensitive(True)
        self.rescan_button.set_sensitive(True)
        if error:
            self.status.set_label("Organization failed")
            self.status.set_tooltip_text(error)
        else:
            if manifest:
                self.settings.data["last_organization_manifest"] = str(manifest)
                self.settings.save()
                self.undo_button.set_sensitive(True)
            label = f"Organization complete · {manifest.name if manifest else ''}"
            if errors:
                try:
                    outcome = manifest_outcomes(manifest) if manifest else {}
                    label = (f"Organization needs attention · {outcome.get('moved', 0)} moved, "
                             f"{outcome.get('failed', 0)} failed, "
                             f"{outcome.get('uncertain', 0)} need recovery, "
                             f"{outcome.get('pending', 0)} not attempted")
                except (OSError, ValueError):
                    label = "Organization needs attention · see operation history"
                self.status.set_tooltip_text("\n".join(errors[:20]))
            self.status.set_label(label)
            self.organization_status.set_label(label)
            self.organization_status.set_tooltip_text("\n".join(errors[:20]) if errors else str(manifest or ""))
            if self.settings_page:
                self.settings_page.refresh_history()
            self._start_rescan(None)
        if error:
            self.organization_status.set_label("Organization failed")
            self.organization_status.set_tooltip_text(error)
            # A journal or settings failure can occur after a successful move.
            self._start_rescan(None)
        return GLib.SOURCE_REMOVE

    def _undo_organization(self, _button: Gtk.Button) -> None:
        value = self.settings.data.get("last_organization_manifest")
        manifest = Path(value) if value else None
        self._review_organization_undo(manifest)

    def _review_organization_undo(self, manifest: Path | None) -> None:
        if not manifest or not manifest.is_file() or self._rescan_running:
            self.status.set_label("No available organization operation to undo.")
            return
        dialog = Adw.MessageDialog(transient_for=self, heading="Undo File Operation?",
                                   body=(f"Record: {manifest.name}\n\nSeru will move recorded files back only "
                                         "when their identities and original locations can be verified. "
                                         "Conflicts remain unchanged and can be reviewed in the result."))
        dialog.add_response("cancel", "Cancel")
        dialog.add_response("undo", "Undo")
        dialog.set_response_appearance("undo", Adw.ResponseAppearance.DESTRUCTIVE)
        dialog.set_default_response("cancel")
        dialog.connect("response", self._undo_response, manifest)
        dialog.present()

    def _undo_response(self, _dialog: Adw.MessageDialog, response: str, manifest: Path) -> None:
        if response != "undo":
            return
        self._rescan_running = True
        self.undo_button.set_sensitive(False)
        self.status.set_label("Undoing file operation…")
        self.organization_status.set_label("Undoing file operation…")
        self.organization_status.set_tooltip_text(None)
        threading.Thread(target=self._undo_worker, args=(manifest,), daemon=True).start()

    def _undo_worker(self, manifest: Path) -> None:
        try:
            errors = undo_cartoon_migration(manifest, self.database_path)
            GLib.idle_add(self._undo_finished, errors, None, manifest)
        except Exception as error:
            GLib.idle_add(self._undo_finished, [], str(error), manifest)

    def _undo_finished(self, errors: list[str], error: str | None, manifest: Path | None = None) -> bool:
        self._rescan_running = False
        self.undo_button.set_sensitive(True)
        if error or errors:
            self.status.set_label("Undo could not finish" if errors else "Undo failed")
            self.status.set_tooltip_text(error or "\n".join(errors[:20]))
            self.organization_status.set_label(self.status.get_label())
            self.organization_status.set_tooltip_text(self.status.get_tooltip_text())
            # Other moves may already have been restored before a conflict occurred.
            if manifest and manifest.name.startswith(("migration-", "mark-watched-")):
                self._reset_watchers(reconcile_locations=False)
                self._start_startup_scans()
            else:
                self._start_rescan(None)
        else:
            if manifest is None or self.settings.data.get("last_organization_manifest") == str(manifest):
                self.settings.data.pop("last_organization_manifest", None)
                self.settings.save()
            self.undo_button.set_sensitive(bool(self.settings.data.get("last_organization_manifest")))
            label = ("File operation undone" if manifest and manifest.name.startswith(("migration-", "mark-watched-"))
                     else "Organization undone")
            self.status.set_label(label)
            self.organization_status.set_label(label)
            if self.settings_page:
                self.settings_page.refresh_history()
            if manifest and manifest.name.startswith(("migration-", "mark-watched-")):
                self._reset_watchers(reconcile_locations=False)
                self._start_startup_scans()
            else:
                self._start_rescan(None)
        return GLib.SOURCE_REMOVE

    def do_close_request(self) -> bool:
        if self._closing:
            return False
        self._closing = True
        wait_for_playback = self.playback_backend.has_session
        if wait_for_playback:
            self.playback_backend.shutdown(on_done=lambda: GLib.idle_add(self.close))
        if self._root_probe_source:
            GLib.source_remove(self._root_probe_source)
            self._root_probe_source = 0
        self.global_search_page.cancel()
        self.watching_page.stop()
        self.wishlist_page.stop()
        self.home_page.stop()
        self.personal_favorites_page.stop()
        if self._archive_watcher:
            self._archive_watcher.close()
        self.statistics_page.stop()
        self.years_page.stop()
        self.people_page.stop()
        self.collections_page.stop()
        for worker in (self._metadata_sync_worker, self._backdrop_sync_worker, self._details_sync_worker):
            if worker is not None:
                worker.cancel()
        for watcher in self._watchers.values():
            watcher.close()
        self._watchers.clear()
        return wait_for_playback

    def _playback_state_changed(self, snapshot: PlaybackSnapshot) -> None:
        """Receive player state and refresh active title surfaces on GTK's main thread."""
        detail = getattr(self, "detail_page", None)
        if detail is not None:
            detail.playback_state_changed(snapshot)
        active = self.is_active()
        home = getattr(self, "home_page", None)
        if home is not None:
            home.set_playback_snapshot(snapshot, window_active=active)
            if self.active_view == "home" and snapshot.state == "ended":
                home.refresh_continue()
        watching = getattr(self, "watching_page", None)
        if watching is not None:
            watching.set_playback_snapshot(snapshot, window_active=active)
            if self.active_view == "watching" and snapshot.state == "ended":
                watching.reload()
        collections = getattr(self, "collections_page", None)
        if collections is not None:
            collections.set_playback_snapshot(snapshot, window_active=active)
            if self.stack.get_visible_child_name() == "collections" and snapshot.state == "ended":
                collections.reload(self.search.get_text())

    def _window_active_changed(self, *_args: object) -> None:
        active = self.is_active()
        snapshot = self.playback_backend.snapshot
        detail = getattr(self, "detail_page", None)
        if detail is not None:
            detail.set_window_active(active)
        home = getattr(self, "home_page", None)
        if home is not None:
            home.set_playback_snapshot(snapshot, window_active=active)
        watching = getattr(self, "watching_page", None)
        if watching is not None:
            watching.set_playback_snapshot(snapshot, window_active=active)
        collections = getattr(self, "collections_page", None)
        if collections is not None:
            collections.set_playback_snapshot(snapshot, window_active=active)

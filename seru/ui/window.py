"""Primary Seru window with library switching, setup, and event-driven scans."""
from __future__ import annotations

from pathlib import Path
import threading
import time
import gi
gi.require_version("Gdk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gdk, GLib, Gtk, Pango

from ..config.settings import LIBRARY_LABELS, LIBRARY_TYPES, Settings
from ..database.repository import (LibraryRepository, is_unwatched_location,
                                   unwatched_location_id)
from ..library.scan import default_database_path
from ..library.scanner import LibraryScanner
from ..library.availability import path_available
from ..library.watcher import LibraryWatcher
from ..media.player import CelluloidBackend, PlaybackSnapshot
from ..metadata.backdrops import sync_backdrops_library
from ..metadata.detail_backfill import backfill_details
from ..metadata.sync import BackgroundSync, build_providers, default_artwork_dir, load_tmdb_credential
from ..presentation.wording import ACTIONS, DESTINATIONS
from .appearance import apply_appearance
from .theme import install_theme
from .home import HomePage
from .personal_favorites import PersonalFavoritesPage
from .rankings import RankingsPage
from .genres import GenresPage
from .global_search import GlobalSearchPage
from .page_header import PageHeader
from .library import AnimeDetailPage
from .library_data import open_repository
from .downloads_library import (DownloadsLibraryPage,
                                empty_description as downloads_empty_description)
from .tag_results import TagResultsPage
from .watched_library import WatchedLibraryPage
from .watching import WatchingPage, watching_task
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

APP_ICON_PATH = Path(__file__).resolve().parents[2] / "seru-icon.svg"
_navigation_css_provider: Gtk.CssProvider | None = None


class SeruWindow(Adw.ApplicationWindow):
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
        self._root_availability: dict[str, bool] = {}
        self._root_probe_running = False
        self._root_probe_source = 0
        self._last_watcher_retry = 0.0
        self._building_setup = not bool(self.settings.data.get("display_name"))
        self._global_search_origin: str | None = None

        toolbar = Adw.ToolbarView()
        header = Adw.HeaderBar()
        # Browsing stays in the header; all maintenance actions live in Settings.
        self.logo = Gtk.Image.new_from_file(str(APP_ICON_PATH.with_suffix(".png")))
        self.logo.set_pixel_size(30)
        self.logo.set_tooltip_text("Seru")
        header.pack_start(self.logo)
        self.brand = Gtk.Label(label=str(self.settings.data.get("library_name") or "").strip() or "Seru", xalign=0,
                          ellipsize=Pango.EllipsizeMode.END, max_width_chars=38)
        self.brand.add_css_class("title-4")
        header.pack_start(self.brand)
        self.search = Gtk.SearchEntry(placeholder_text="Search", hexpand=True)
        self.search.connect("search-changed", self._on_search_changed)
        search_clamp = Adw.Clamp(maximum_size=460, tightening_threshold=320)
        search_clamp.set_child(self.search)
        header.set_title_widget(search_clamp)
        self.details_control = SyncControl(
            ACTIONS["update_details"], "Fetch genres, studios and ratings for every title",
            self._start_details_backfill, self._cancel_details_sync)
        self.metadata_control = SyncControl(
            ACTIONS["match_titles"], "Match new titles and download posters and backdrops",
            self._start_metadata_sync, self._cancel_metadata_sync)
        self.activity_spinner = Gtk.Spinner()
        self.activity_spinner.set_visible(False)
        self.activity_icon = Gtk.Image.new_from_icon_name("view-refresh-symbolic")
        self.activity_label = Gtk.Label(label="Library Activity", max_width_chars=20,
                                         ellipsize=Pango.EllipsizeMode.END)
        self.activity_label.set_visible(False)
        activity_content = Gtk.Box(spacing=6)
        activity_content.append(self.activity_icon)
        activity_content.append(self.activity_spinner)
        activity_content.append(self.activity_label)
        self.activity_button = Gtk.Button(child=activity_content, tooltip_text="View library activity in Settings")
        self.activity_button.update_property([Gtk.AccessibleProperty.LABEL], ["Library Activity"])
        self.activity_button.add_css_class("flat")
        self.activity_button.connect("clicked", lambda _button: self._open_settings(section="maintenance"))
        header.pack_end(self.activity_button)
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
        self.setup_page = SetupPage(self.settings, self._setup_completed)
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
        self.tag_results_page = TagResultsPage(
            self.database_path, self.show_title, self._tag_page_back,
            self.show_personal_favorites,
        )
        self.global_search_page = GlobalSearchPage(
            self.database_path, self.show_title, self.show_personal_favorites)
        self.statistics_page = StatisticsPage(self.database_path, self.show_title,
                                              self.show_personal_favorites, settings=self.settings)
        self.studios_page = ProductionStudiosPage(self.database_path, self.show_tag_page)
        self.home_page = HomePage(
            self.database_path, on_open_title=self.show_title, on_resume_title=self._resume_home_title,
            on_open_personal_favorites=self.show_personal_favorites,
            on_toggle_watching=self.toggle_title_watching,
            on_open_unwatched=self._show_home_unwatched,
            on_open_review=self._show_home_review,
            session_state=self.playback_backend.snapshot, window_active=self.is_active())
        self.review_page = ScanReviewPage(self.database_path, self._update_review_badge)
        self.genres_page = GenresPage(self.show_tag_page, self.database_path)
        self.personal_favorites_page = PersonalFavoritesPage(
            self.database_path, self.show_title, self.show_personal_favorites,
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
        self.watching_page = WatchingPage(self.database_path, self.show_title, self.show_personal_favorites)
        self.watching_page.set_playback_snapshot(self.playback_backend.snapshot, window_active=self.is_active())
        self.detail_page.set_window_active(self.is_active())
        self.connect("notify::is-active", self._window_active_changed)
        self._watching_busy = set()
        self._closing = False
        self.home_page.display_name = self.settings.data.get("display_name", "")
        self.stack.add_named(self.setup_page, "setup")
        self.stack.add_named(self.watched_library_page, "watched-library")
        self.stack.add_named(self.downloads_library_page, "downloads-library")
        self.stack.add_named(self.detail_page, "detail")
        self.stack.add_named(self.tag_results_page, "tag-results")
        self.stack.add_named(self.global_search_page, "global-search")
        self.stack.add_named(self.statistics_page, "statistics")
        self.stack.add_named(self.studios_page, "studios")
        self.stack.add_named(self.home_page, "home")
        self.stack.add_named(self.watching_page, "watching")
        self.stack.add_named(self.review_page, "review")
        self.stack.add_named(self.genres_page, "genres")
        self.stack.add_named(self.personal_favorites_page, "personal-favorites")
        self.stack.add_named(self.rankings_page, "rankings")
        self.stack.add_named(self.years_page, "years")
        self.stack.add_named(self.collections_page, "collections")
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
                self._start_startup_scans()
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

    def _build_navigation(self, toolbar: Adw.ToolbarView) -> None:
        global _navigation_css_provider
        # Clear ToolbarView's content property before reusing the stack. Calling
        # Widget.unparent() here leaves ToolbarView's internal content child
        # stale, so the stack gets detached again and the main pane stays blank.
        if self.stack.get_parent() is toolbar:
            toolbar.set_content(None)
        root = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, hexpand=True, vexpand=True)
        sidebar = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12, width_request=230,
                          margin_top=12, margin_bottom=12, margin_start=12, margin_end=6)
        sidebar.set_hexpand(False)
        sidebar.set_halign(Gtk.Align.START)
        sidebar_scroll = Gtk.ScrolledWindow(vexpand=True, hscrollbar_policy=Gtk.PolicyType.NEVER)
        sidebar_content = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        sidebar_scroll.set_child(sidebar_content)
        sidebar.append(sidebar_scroll)
        self.sidebar = sidebar
        self.sidebar_scroll = sidebar_scroll
        sidebar_content.set_valign(Gtk.Align.START)
        sidebar.add_css_class("seru-sidebar")
        display = Gdk.Display.get_default()
        if display is not None and _navigation_css_provider is None:
            _navigation_css_provider = Gtk.CssProvider()
            _navigation_css_provider.load_from_string("""
              .seru-sidebar .navigation-sidebar { padding: 0; background: transparent; }
              .seru-sidebar row { padding: 0; margin: 2px 0; border-radius: 8px; }
            """)
            Gtk.StyleContext.add_provider_for_display(display, _navigation_css_provider,
                                                      Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
        self.activity_button.set_visible(True)

        self.home_navigation = Gtk.ListBox(selection_mode=Gtk.SelectionMode.SINGLE)
        self.home_navigation.add_css_class("navigation-sidebar")
        self.home_navigation.connect("row-selected", self._on_navigation_selected)
        home_row = self._navigation_row(DESTINATIONS["home"], "go-home-symbolic")
        home_row.view_name = "home"
        self.home_navigation.append(home_row)
        watching_row = self._navigation_row(DESTINATIONS["watching"], "media-playback-start-symbolic")
        watching_row.view_name = "watching"
        self.home_navigation.append(watching_row)
        personal_row = self._navigation_row(DESTINATIONS["personal-favorites"], "starred-symbolic")
        personal_row.view_name = "personal-favorites"
        self.home_navigation.append(personal_row)
        self.home_navigation.connect("row-activated", self._activate_selected_navigation)
        sidebar_content.append(self.home_navigation)
        sidebar_content.append(Gtk.Separator())

        self.library_navigation = Gtk.ListBox(selection_mode=Gtk.SelectionMode.SINGLE)
        self.library_navigation.add_css_class("navigation-sidebar")
        self._syncing_library_navigation = False
        self.library_rows = {}
        for kind in LIBRARY_TYPES:
            row = self._navigation_row(DESTINATIONS[kind])
            row.library_kind = kind
            self.library_navigation.append(row)
            self.library_rows[kind] = row
        self.library_navigation.connect("row-selected", self._on_library_row_selected)
        self.library_navigation.connect("row-activated", self._activate_selected_library)
        sidebar_content.append(self.library_navigation)
        sidebar_content.append(Gtk.Separator())

        navigation = Gtk.ListBox(selection_mode=Gtk.SelectionMode.SINGLE)
        navigation.add_css_class("navigation-sidebar")
        self._syncing_navigation = False
        self.navigation_rows = {}
        for view, label, icon in (
            ("studio", DESTINATIONS["studio"], "applications-graphics-symbolic"),
            ("genres", DESTINATIONS["genres"], "tag-symbolic"),
            ("years", DESTINATIONS["years"], "x-office-calendar-symbolic"),
            ("collections", "Collections", "folder-symbolic"),
            ("rankings", DESTINATIONS["rankings"], "view-list-ordered-symbolic"),
        ):
            row = self._navigation_row(label, icon)
            row.view_name = view
            navigation.append(row)
            self.navigation_rows[view] = row
        navigation.connect("row-selected", self._on_navigation_selected)
        navigation.connect("row-activated", self._activate_selected_navigation)
        self.navigation_rows["home"] = home_row
        self.navigation_rows["watching"] = watching_row
        self.navigation_rows["personal-favorites"] = personal_row
        sidebar_content.append(navigation)
        statistics = self._navigation_row(DESTINATIONS["statistics"], "utilities-system-monitor-symbolic")
        statistics.view_name = "statistics"
        navigation.append(statistics)
        self.navigation_rows["statistics"] = statistics
        self.review_row = self._navigation_row(DESTINATIONS["review"], "dialog-warning-symbolic")
        self.review_row.view_name = "review"
        self.review_badge = Gtk.Label()
        self.review_badge.add_css_class("error")
        self.review_badge.add_css_class("caption")
        self.review_row.get_child().append(self.review_badge)
        self.review_row.set_visible(True)
        navigation.append(self.review_row)
        self.navigation_rows["review"] = self.review_row
        for view, label, icon in (("settings", DESTINATIONS["settings"], "emblem-system-symbolic"),):
            row = self._navigation_row(label, icon)
            row.view_name = view
            row.set_header(Gtk.Separator(margin_top=8, margin_bottom=8))
            navigation.append(row)
            self.navigation_rows[view] = row
        root.append(sidebar)
        root.append(Gtk.Separator(orientation=Gtk.Orientation.VERTICAL))
        self.stack.set_hexpand(True)
        self.stack.set_vexpand(True)
        root.append(self.stack)
        toolbar.set_content(root)
        self.navigation = navigation
        self._update_review_badge()

    @staticmethod
    def _navigation_row(title: str, icon: str | None = None) -> Gtk.ListBoxRow:
        row = Gtk.ListBoxRow(activatable=True)
        content = Gtk.Box(spacing=12, height_request=40, margin_start=12, margin_end=12)
        display = Gdk.Display.get_default()
        theme = Gtk.IconTheme.get_for_display(display) if display is not None else None
        if icon == "utilities-system-monitor-symbolic" and theme is not None and not theme.has_icon(icon):
            image = Gtk.Image.new_from_file(str(APP_ICON_PATH.parent / "assets/icons/seru-statistics-symbolic.svg"))
        elif icon == "view-list-ordered-symbolic" and theme is not None and not theme.has_icon(icon):
            image = Gtk.Image(icon_name="starred-symbolic")
        else:
            image = Gtk.Image(icon_name=icon) if icon else Gtk.Image()
        image.set_size_request(16, -1)
        content.append(image)
        label = Gtk.Label(label=title, xalign=0, hexpand=True)
        content.append(label)
        row.set_child(content)
        row.update_property([Gtk.AccessibleProperty.LABEL], [title])
        return row

    def _setup_completed(self) -> None:
        self._building_setup = False
        self._build_navigation(self.get_content())
        self._select_library("anime", scan=False)
        self._reset_watchers()
        self._start_startup_scans()

    @staticmethod
    def _normalize_side(side: object) -> str:
        return "downloads" if side in ("downloads", "unwatched") else "watched"

    def _restored_library(self) -> str:
        """Restore old kind-only settings and tolerate older kind/side selections."""
        selection = self.settings.data.get("last_selection", self.settings.data.get("last_library", "anime"))
        side = None
        if isinstance(selection, (list, tuple)) and len(selection) == 2:
            kind, side = selection
        elif isinstance(selection, dict):
            kind = selection.get("library", selection.get("kind", "anime"))
            side = selection.get("side")
        else:
            kind = selection
        kind = kind if isinstance(kind, str) and kind in LIBRARY_TYPES else "anime"
        sides = self.settings.data.get("library_sides")
        if not isinstance(sides, dict):
            sides = {}
        self.settings.data["library_sides"] = {
            key: self._normalize_side(value) for key, value in sides.items() if key in LIBRARY_TYPES
        }
        if side is not None and kind not in self.settings.data["library_sides"]:
            self.settings.data["library_sides"][kind] = self._normalize_side(side)
        self.settings.data.pop("last_selection", None)
        return kind

    def _remember_side(self, kind: str, side: str) -> None:
        sides = self.settings.data.get("library_sides")
        if not isinstance(sides, dict):
            sides = {}
            self.settings.data["library_sides"] = sides
        if sides.get(kind) != side:
            sides[kind] = side
            self.settings.save()

    def _create_side_switch(self, page: Gtk.Widget) -> None:
        page.side_switch = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL)
        page.side_switch.add_css_class("linked")
        page.watched_toggle = Gtk.ToggleButton(label="Watched")
        page.unwatched_toggle = Gtk.ToggleButton(label="Unwatched")
        page.unwatched_toggle.set_group(page.watched_toggle)
        for button, side in ((page.watched_toggle, "watched"), (page.unwatched_toggle, "downloads")):
            button.connect("toggled", self._on_side_toggled, side)
            page.side_switch.append(button)
        page.watched_toggle.set_active(True)
        page.header.actions.prepend(page.side_switch)

    def _on_side_toggled(self, button: Gtk.ToggleButton, side: str) -> None:
        if not self._syncing_side_switch and button.get_active():
            self.show_collection(side, self.favorites_only)

    def _sync_side_switches(self, side: str) -> None:
        self._syncing_side_switch = True
        try:
            for page in (self.watched_library_page, self.downloads_library_page):
                button = page.unwatched_toggle if side == "downloads" else page.watched_toggle
                button.set_active(True)
        finally:
            self._syncing_side_switch = False

    def _select_library_row(self, kind: str, group: str = "watched") -> None:
        if not hasattr(self, "library_navigation"):
            return
        self._syncing_navigation = True
        self.home_navigation.select_row(None)
        self.navigation.select_row(None)
        self._syncing_navigation = False
        row = self.library_rows.get(kind)
        if row is None:
            return
        self._syncing_library_navigation = True
        self.library_navigation.select_row(row)
        self._syncing_library_navigation = False

    def _on_library_row_selected(self, _box: Gtk.ListBox, row: Adw.ActionRow | None) -> None:
        if self._syncing_library_navigation or row is None:
            return
        self._end_global_search(clear_query=True)
        self._select_library(str(row.library_kind), scan=True)

    def _activate_selected_library(self, box: Gtk.ListBox, row: Gtk.ListBoxRow) -> None:
        if self.stack.get_visible_child_name() in {"detail", "tag-results", "global-search"}:
            self._on_library_row_selected(box, row)

    def _select_library(self, kind: str, scan: bool = False,
                        navigation_group: str | None = None) -> None:
        if kind not in LIBRARY_TYPES:
            kind = "anime"
        sides = self.settings.data.get("library_sides", {})
        saved_side = sides.get(kind) if isinstance(sides, dict) else None
        navigation_group = self._normalize_side(navigation_group if navigation_group is not None else saved_side)
        self.library_type = kind
        # Query by library type so every configured root of that library is included.
        self.location_id = kind
        self.library_roots = self.settings.library_scan_paths(kind)
        self.library_root = self.library_roots[0] if self.library_roots else None
        self.settings.data["last_library"] = kind
        self.settings.save()
        self._select_library_row(kind, navigation_group)
        title = LIBRARY_LABELS[kind]
        self.watched_library_page.header.set_title(title)
        self.downloads_library_page.header.set_title(title)
        name = self.settings.data.get("display_name", "")
        self.window_title.set_title("Seru")
        self.window_title.set_subtitle(str(name) if name else "")
        self.watched_library_page.location_id = self.location_id
        self.downloads_library_page.location_id = self.location_id
        self.detail_page.library_root = self.library_root or Path("/")
        self.detail_page.location_id = self.location_id
        self.statistics_page.location_id = self.location_id
        self.home_page.location_id = self.location_id
        self.home_page.display_name = self.settings.data.get("display_name", "")
        self.favorites_only = False
        if navigation_group == "downloads":
            self.show_collection("downloads", False)
        else:
            self.show_library()
        if scan:
            self._start_rescan(None)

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

    def _reset_watchers(self, *, reconcile_locations: bool = True) -> None:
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
                repository.prune_unconfigured_locations(configured)
            finally:
                repository.close()
        except Exception as error:
            GLib.idle_add(self._show_background_error, "Could not update library locations", str(error))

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

    def show_library(self) -> None:
        self.show_collection("watched", False)

    def show_collection(self, folder_filter: str | None, favorites_only: bool) -> None:
        side = "downloads" if folder_filter == "downloads" else "watched"
        self.active_view, self.folder_filter, self.favorites_only = "library", side, favorites_only
        self._remember_side(self.library_type, side)
        self._sync_side_switches(side)
        if not favorites_only:
            self._select_library_row(self.library_type, side)
        self.search.set_visible(True)
        if side == "downloads":
            page = self.downloads_library_page
            available = self._root_availability.get("__unwatched_base__")
            page.empty_description = downloads_empty_description(
                self.settings, self.library_type, available)
            page.reload(self.search.get_text(), favorites_only=favorites_only)
            self.stack.set_visible_child_name("downloads-library")
        else:
            self.watched_library_page.empty_description = self._watched_empty_description()
            self.watched_library_page.reload(self.search.get_text(), side, favorites_only)
            self.stack.set_visible_child_name("watched-library")

    def _library_favorites_changed(self, active: bool) -> None:
        self.favorites_only = active
        self.show_collection(self.folder_filter, active)

    def _select_navigation(self, view: str) -> None:
        if not hasattr(self, "navigation"):
            return
        row = self.navigation_rows.get(view)
        if row is None:
            return
        parent = row.get_parent()
        if not isinstance(parent, Gtk.ListBox):
            return
        self._syncing_library_navigation = True
        self.library_navigation.select_row(None)
        self._syncing_library_navigation = False
        self._syncing_navigation = True
        self.home_navigation.select_row(None)
        self.navigation.select_row(None)
        parent.select_row(row)
        self._syncing_navigation = False

    def _resume_home_title(self, card) -> None:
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
            self.home_page.reload()
            return
        self.show_title(int(title['title_id']), card.get('collection'))
        # Detail reloads the saved record and verifies the exact file again before launch.
        identity = (str(card['library_type']), str(card['title_key']))
        if self.detail_page.watching_identity != identity:
            self.toasts.add_toast(Adw.Toast(title="This title is no longer available"))
            self.home_page.reload()
            return
        if self.detail_page._next_action and self.detail_page._next_action.primary:
            self.detail_page._primary_playback(None)

    def show_title(self, title_id: int, collection: str | None = None) -> None:
        """Open a title page showing one side of it: "watched" or "downloads" (unwatched).

        `collection` asks for a side. Without it, a library page keeps its own side and
        anywhere else shows watched files. A side with no files falls back to the other.
        """
        repository = LibraryRepository(self.database_path)
        try:
            identity = repository.connection.execute(
                "SELECT library_type FROM titles WHERE title_id=?", (title_id,)
            ).fetchone()
            if identity is None:
                return
            title_library = str(identity["library_type"])
            if collection is None and self.active_view == "library" \
                    and title_library == self.library_type:
                collection = self.folder_filter
            side = repository.title_side(title_id, collection)
        finally:
            repository.close()
        self.library_type = title_library
        self.location_id = title_library
        self.library_roots = self.settings.library_scan_paths(title_library)
        self.library_root = self.library_roots[0] if self.library_roots else None
        self.folder_filter = side
        self.settings.data["last_library"] = title_library
        self._remember_side(title_library, side)
        self.settings.save()
        self.watched_library_page.location_id = title_library
        self.downloads_library_page.location_id = title_library
        self.watched_library_page.header.set_title(LIBRARY_LABELS[title_library])
        self.downloads_library_page.header.set_title(LIBRARY_LABELS[title_library])
        self._sync_side_switches(side)
        self.search.set_visible(True)
        self.detail_page.location_id = title_library
        roots = self.settings.library_scan_paths(title_library)
        self.detail_page.library_root = roots[0] if roots else Path("/")
        self._select_library_row(title_library, side)
        self.detail_page.show_anime(title_id, side)
        self.stack.set_visible_child_name("detail")

    def show_tag_page(self, tag_type: str, tag_value: str,
                      highlight_title_id: int | None = None) -> None:
        if tag_type not in {"genre", "studio", "year", "rating"} or not tag_value.strip():
            return
        self._tag_origin_title_id = self.detail_page.anime_id
        self._tag_origin_side = self.detail_page.folder_filter
        self._tag_origin_view = self.active_view
        self.active_view = "tag"
        self._select_library_row(self.library_type,
                                 "downloads" if self.folder_filter == "downloads" else "watched")
        self.search.set_visible(True)
        self.tag_results_page.show_tag(tag_type, tag_value.strip(), highlight_title_id)
        self.stack.set_visible_child_name("tag-results")

    def _tag_page_back(self) -> None:
        origin_id = getattr(self, "_tag_origin_title_id", None)
        origin_view = getattr(self, "_tag_origin_view", "library")
        self.active_view = "library"
        self._tag_origin_title_id = None
        self._tag_origin_view = "library"
        if origin_view == "studios":
            self.show_studios()
        elif origin_view == "genres":
            self.show_genres()
        elif origin_view == "years":
            self.show_years()
        elif origin_id is not None:
            self.show_title(origin_id, getattr(self, "_tag_origin_side", None))
        else:
            self.show_library()

    def show_active_view(self) -> None:
        if self._global_search_origin and self.search.get_text().strip():
            self.global_search_page.reload(self.search.get_text())
            self.stack.set_visible_child_name("global-search")
            return
        if self.active_view == "tag":
            self.search.set_visible(True)
            self.tag_results_page.reload_tag()
            self.stack.set_visible_child_name("tag-results")
        elif self.active_view == "home":
            self.show_home()
        elif self.active_view == "watching":
            self.show_watching()
        elif self.active_view == "statistics":
            self.show_statistics()
        elif self.active_view == "studios":
            self.show_studios()
        elif self.active_view == "review":
            self.show_review()
        elif self.active_view == "genres":
            self.show_genres()
        elif self.active_view in {"years", "placeholder"}:
            self.show_years()
        elif self.active_view == "collections":
            self.show_collections()
        elif self.active_view == "personal-favorites":
            self.show_personal_favorites()
        elif self.active_view == "rankings":
            self.show_rankings()
        elif self.active_view == "settings":
            self._select_navigation("settings")
            self.search.set_visible(True)
            self.stack.set_visible_child_name("settings")
        else:
            self.show_collection(self.folder_filter, self.favorites_only)

    def show_statistics(self) -> None:
        self.active_view = "statistics"
        self._select_navigation("statistics")
        self.search.set_visible(True)
        self.statistics_page.reload()
        self.stack.set_visible_child_name("statistics")

    def show_studios(self) -> None:
        self.active_view = "studios"
        self._select_navigation("studio")
        self.search.set_visible(True)
        self.studios_page.reload(self.search.get_text())
        self.stack.set_visible_child_name("studios")

    def show_home(self) -> None:
        self.active_view = "home"
        self._select_navigation("home")
        self.search.set_visible(True)
        self.home_page.location_id = self.library_type
        self.home_page.reload()
        self.stack.set_visible_child_name("home")

    def _show_home_unwatched(self) -> None:
        self._end_global_search(clear_query=True)
        self.downloads_library_page.filter_control.clear_all(notify=False)
        self.show_collection('downloads', False)

    def _show_home_review(self) -> None:
        self._end_global_search(clear_query=True)
        self.show_review()

    def show_watching(self) -> None:
        self.active_view = "watching"
        self._select_navigation("watching")
        self.search.set_visible(True)
        self.watching_page.set_search(self.search.get_text())
        self.watching_page.reload()
        self.stack.set_visible_child_name("watching")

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
                                              "Added to Watching" if active else "Removed from Watching"))
            if error is None and self.active_view == "watching":
                self.watching_page.reload()
        watching_task(self.database_path, work, done)

    def show_personal_favorites(self) -> None:
        self.active_view = "personal-favorites"
        self._select_navigation("personal-favorites")
        self.search.set_visible(True)
        self.personal_favorites_page.reload()
        self.stack.set_visible_child_name("personal-favorites")

    def show_rankings(self) -> None:
        self.active_view = "rankings"
        self._select_navigation("rankings")
        self.search.set_visible(True)
        self.rankings_page.reload()
        self.stack.set_visible_child_name("rankings")

    def show_review(self) -> None:
        self.active_view = "review"
        self._select_navigation("review")
        self.search.set_visible(True)
        self.review_page.reload()
        self._update_review_badge()
        self.stack.set_visible_child_name("review")

    def show_genres(self) -> None:
        self.active_view = "genres"
        self._select_navigation("genres")
        self.search.set_visible(True)
        self.genres_page.reload(self.search.get_text())
        self.stack.set_visible_child_name("genres")

    def show_placeholder(self, title: str) -> None:
        # Retain compatibility with older in-process callers while replacing the stub.
        self.show_years()

    def show_years(self) -> None:
        self.active_view = "years"
        self._select_navigation("years")
        self.search.set_visible(True)
        self.years_page.reload(self.search.get_text())
        self.stack.set_visible_child_name("years")

    def show_collections(self) -> None:
        self.active_view = "collections"
        self._select_navigation("collections")
        self.search.set_visible(True)
        self.collections_page.reload(self.search.get_text())
        self.stack.set_visible_child_name("collections")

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

    def _on_navigation_selected(self, _box: Gtk.ListBox, row: Adw.ActionRow | None) -> None:
        if self._syncing_navigation:
            return
        if row is None:
            return
        self._end_global_search(clear_query=True)
        view = row.view_name
        if view == "home":
            self.show_home()
        elif view == "watching":
            self.show_watching()
        elif view == "personal-favorites":
            self.show_personal_favorites()
        elif view == "studio":
            self.show_studios()
        elif view == "statistics":
            self.show_statistics()
        elif view == "review":
            self.show_review()
        elif view == "genres":
            self.show_genres()
        elif view == "settings":
            self._open_settings(None)
        elif view == "rankings":
            self.show_rankings()
        elif view == "years":
            self.show_years()
        elif view == "collections":
            self.show_collections()

    def _activate_selected_navigation(self, box: Gtk.ListBox, row: Gtk.ListBoxRow) -> None:
        if self.stack.get_visible_child_name() in {"detail", "tag-results", "global-search"}:
            self._on_navigation_selected(box, row)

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
                                   "personal-favorites": "personal-favorites", "rankings": "rankings",
                                   "review": "review", "settings": "settings"}.get(origin)
                    if destination:
                        self._select_navigation(destination)
                    if origin in {"years", "placeholder"}:
                        self.years_page.reload("")
                    if origin == "collections":
                        self.collections_page.reload("")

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

    def _start_startup_scans(self) -> None:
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
                         args=(targets, probe_enabled, "startup"),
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
                         args=(libraries, probe_enabled), name="SeruLibraryScan", daemon=True).start()
        return GLib.SOURCE_REMOVE

    def _scan_libraries_worker(self, libraries: list[tuple[str, Path, str]], probe_enabled: bool) -> None:
        combined = type("CombinedResult", (), {"scanned": 0, "probed": 0, "reused_metadata": 0,
                                               "errors": 0, "stale_removed": 0,
                                               "stale_titles": 0, "stale_title_names": []})()
        try:
            repository = LibraryRepository(self.database_path)
            try:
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
                        combined.stale_title_names.extend(result.stale_title_names or [])
                    except Exception:
                        combined.errors += 1
            finally:
                repository.close()
            GLib.idle_add(self._finish_scan, combined, None)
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

    def _finish_scan(self, result: object | None, error: str | None) -> bool:
        self._rescan_running = False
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
            self.show_active_view()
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
            self.show_active_view()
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
            self.details_control.set_running("Checking…", "Fetching genres and studios.")

    def _details_sync_progress(self, title: object, outcome: str, detail: str) -> None:
        if self._details_cancelled:
            return
        # detail looks like "12/87" (optionally followed by an error message).
        position, _, _rest = detail.partition(" ")
        done, _, total = position.partition("/")
        fraction = int(done) / int(total) if done.isdigit() and total.isdigit() and int(total) else None
        self.details_control.set_progress(position, fraction, f"{title.title}: {detail}")

    def _details_sync_finished(self, report: object | None, error: Exception | None) -> None:
        self._details_sync_running = False
        self._details_sync_worker = None
        if error:
            self.details_control.set_idle("Failed", f"Detail update failed: {error}")
            return
        if report is None:
            self.details_control.set_idle("Cancelled" if self._details_cancelled else "No result")
            return
        text = f"{report.fetched:,} cached" if report.fetched else "Up to date"
        if report.failed:
            text = f"{report.failed:,} failed" if not report.fetched else f"{text} · {report.failed} failed"
        self.details_control.set_idle("Cancelled · " + text if self._details_cancelled else text, report.summary())
        if report.fetched:
            self.studios_page.reload(self.studios_page._search)
            if self.tag_results_page.tag_value:
                self.tag_results_page.reload_tag()
            if self.active_view == "home":
                self.home_page.reload()   # the "missing details" count just changed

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
        self.activity_spinner.set_visible(busy)
        self.activity_icon.set_visible(not busy)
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
        self.activity_label.set_label("Needs Attention" if has_error else
                                       "Updating Library…" if busy else "Library Activity")
        self.activity_label.set_visible(busy or has_error)
        if has_error:
            self.activity_button.add_css_class("error")
        else:
            self.activity_button.remove_css_class("error")
        self.activity_button.set_tooltip_text("\n\n".join(lines) if lines else "View library activity in Settings")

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
        elif group == "behavior":
            self._reset_watchers(reconcile_locations=False)
        elif group == "profile":
            self.brand.set_label(str(self.settings.data.get("library_name") or "").strip() or "Seru")
            self.home_page.display_name = self.settings.data.get("display_name", "")
            if self.active_view == "home":
                self.home_page.reload()
        # Appearance applies in Settings; Advanced affects future probes only.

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
        self.home_page.stop()
        self.personal_favorites_page.stop()
        self.statistics_page.stop()
        self.years_page.stop()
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
            watching.set_playback_snapshot(snapshot, window_active=active, refresh=False)
        collections = getattr(self, "collections_page", None)
        if collections is not None:
            collections.set_playback_snapshot(snapshot, window_active=active)

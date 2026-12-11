"""Primary Seru window with library switching, setup, and event-driven scans."""
from __future__ import annotations

from pathlib import Path
import threading
import gi
gi.require_version("Gdk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gdk, GLib, Gtk, Pango

from ..config.settings import LIBRARY_LABELS, LIBRARY_TYPES, Settings
from ..database.repository import (LibraryRepository, is_unwatched_location,
                                   unwatched_location_id)
from ..library.scan import default_database_path
from ..library.scanner import LibraryScanner
from ..library.watcher import LibraryWatcher
from ..metadata.backdrops import sync_backdrops_library
from ..metadata.detail_backfill import backfill_details
from ..metadata.sync import BackgroundSync, build_providers, default_artwork_dir, load_tmdb_credential
from .home import HomePage
from .personal_favorites import PersonalFavoritesPage
from .rankings import RankingsPage
from .genres import GenresPage
from .library import AnimeDetailPage
from .downloads_library import (DownloadsLibraryPage,
                                empty_description as downloads_empty_description)
from .tag_results import TagResultsPage
from .watched_library import WatchedLibraryPage
from .sync_controls import SyncControl
from .review import ScanReviewPage
from ..library.organizer import OrganizationPlan, apply_plan, build_plan, undo_manifest
from .setup import SetupPage
from .statistics import StatisticsPage
from .settings import SettingsWindow
from .studios import ProductionStudiosPage

APP_ICON_PATH = Path(__file__).resolve().parents[2] / "seru-icon.svg"


class SeruWindow(Adw.ApplicationWindow):
    def __init__(self, **kwargs: object) -> None:
        super().__init__(default_width=1120, default_height=760, title="Seru", **kwargs)
        self._key_controller = Gtk.EventControllerKey()
        self._key_controller.connect("key-pressed", self._on_key_pressed)
        self.add_controller(self._key_controller)
        self._font_provider = Gtk.CssProvider()
        self._font_provider.load_from_data(b"* { font-family: 'Adwaita Sans', sans-serif; }")
        display = Gdk.Display.get_default()
        if display is not None:
            Gtk.StyleContext.add_provider_for_display(
                display, self._font_provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION
            )
        self.database_path = default_database_path()
        self.settings = Settings()
        theme = self.settings.data.get("theme", "system")
        Adw.StyleManager.get_default().set_color_scheme({
            "system": Adw.ColorScheme.DEFAULT, "light": Adw.ColorScheme.FORCE_LIGHT,
            "dark": Adw.ColorScheme.FORCE_DARK,
        }.get(theme, Adw.ColorScheme.DEFAULT))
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
        self._deferred_paths: dict[tuple[str, str, str], set[Path]] = {}
        self._watchers: dict[str, LibraryWatcher] = {}
        self._building_setup = not bool(self.settings.data.get("display_name"))

        toolbar = Adw.ToolbarView()
        header = Adw.HeaderBar()
        # Top bar: search in the middle, the two background syncs on the right. Everything
        # else (scan, organize, settings) lives in the sidebar.
        brand = Gtk.Label(label="Iroddyan Cinematic Universe (ICU)", xalign=0,
                          ellipsize=Pango.EllipsizeMode.END, max_width_chars=38)
        brand.add_css_class("title-4")
        header.pack_start(brand)
        self.search = Gtk.SearchEntry(placeholder_text="Search", hexpand=True)
        self.search.connect("search-changed", self._on_search_changed)
        search_clamp = Adw.Clamp(maximum_size=460, tightening_threshold=320)
        search_clamp.set_child(self.search)
        header.set_title_widget(search_clamp)
        self.details_control = SyncControl(
            "Details", "Fetch genres, studios and ratings for every title",
            self._start_details_backfill)
        self.metadata_control = SyncControl(
            "Metadata", "Match new titles and download posters and backdrops",
            self._start_metadata_sync)
        header.pack_end(self.details_control)
        header.pack_end(Gtk.Separator(orientation=Gtk.Orientation.VERTICAL, margin_top=10,
                                      margin_bottom=10))
        header.pack_end(self.metadata_control)
        # Scan status and the maintenance actions are shown at the bottom of the sidebar.
        self.status = Gtk.Label(xalign=0, wrap=True, wrap_mode=Pango.WrapMode.WORD_CHAR,
                                max_width_chars=26)
        self.status.add_css_class("dim-label")
        self.status.add_css_class("caption")
        self.organize_button = Gtk.Button(
            label="Preview Organize…",
            tooltip_text="Preview file moves first. Nothing changes until you review and confirm.",
        )
        self.organize_button.connect("clicked", self._organize)
        self.undo_button = Gtk.Button(label="Undo organization", tooltip_text="Undo last organization")
        self.undo_button.connect("clicked", self._undo_organization)
        self.undo_button.set_visible(bool(self.settings.data.get("last_organization_manifest")))
        self.rescan_button = Gtk.Button(label="Scan for changes",
                                        tooltip_text="Scan the selected library for changes")
        self.rescan_button.connect("clicked", self._start_rescan)
        # Kept for code that sets the library name/subtitle; no longer shown in the bar.
        self.window_title = Adw.WindowTitle(title="Seru", subtitle="")
        toolbar.add_top_bar(header)

        self.stack = Gtk.Stack(vexpand=True, hexpand=True, transition_type=Gtk.StackTransitionType.CROSSFADE)
        self.setup_page = SetupPage(self.settings, self._setup_completed)
        self.watched_library_page = WatchedLibraryPage(
            self.database_path, self.show_title, self._library_favorites_changed,
            self.show_personal_favorites,
        )
        self.downloads_library_page = DownloadsLibraryPage(
            self.database_path, self.show_title, self._library_favorites_changed,
            self.show_personal_favorites,
        )
        self.detail_page = AnimeDetailPage(
            self.database_path, Path("/"), self.show_active_view, self.show_tag_page,
            on_open_personal_favorites=self.show_personal_favorites,
        )
        self.tag_results_page = TagResultsPage(
            self.database_path, self.show_title, self._tag_page_back,
            self.show_personal_favorites,
        )
        self.statistics_page = StatisticsPage(self.database_path)
        self.studios_page = ProductionStudiosPage(self.database_path, self.show_tag_page)
        self.home_page = HomePage(
            self.database_path, on_open_title=self.show_title, on_show_review=self.show_review,
            on_match_metadata=self._start_metadata_sync, on_fetch_details=self._start_details_backfill,
            on_open_personal_favorites=self.show_personal_favorites)
        self.review_page = ScanReviewPage(self.database_path)
        self.genres_page = GenresPage(self.show_tag_page)
        self.personal_favorites_page = PersonalFavoritesPage(
            self.database_path, self.show_title, self.show_personal_favorites,
        )
        self.rankings_page = RankingsPage(
            self.database_path, self.show_title, self.show_personal_favorites,
        )
        self.placeholder_page = Adw.StatusPage(
            title="Coming soon", description="This section is a placeholder for now.",
            icon_name="view-list-symbolic",
        )
        self.home_page.display_name = self.settings.data.get("display_name", "")
        self.stack.add_named(self.setup_page, "setup")
        self.stack.add_named(self.watched_library_page, "watched-library")
        self.stack.add_named(self.downloads_library_page, "downloads-library")
        self.stack.add_named(self.detail_page, "detail")
        self.stack.add_named(self.tag_results_page, "tag-results")
        self.stack.add_named(self.statistics_page, "statistics")
        self.stack.add_named(self.studios_page, "studios")
        self.stack.add_named(self.home_page, "home")
        self.stack.add_named(self.review_page, "review")
        self.stack.add_named(self.genres_page, "genres")
        self.stack.add_named(self.personal_favorites_page, "personal-favorites")
        self.stack.add_named(self.rankings_page, "rankings")
        self.stack.add_named(self.placeholder_page, "placeholder")
        self.set_content(toolbar)

        if self._building_setup:
            toolbar.set_content(self.stack)
            self.stack.set_visible_child_name("setup")
            self.search.set_visible(False)
            self.metadata_control.set_visible(False)
            self.details_control.set_visible(False)
            self.organize_button.set_visible(False)
            self.undo_button.set_visible(False)
            self.rescan_button.set_visible(False)
        else:
            self._build_navigation(toolbar)
            self._select_library(str(self.settings.data.get("last_library", "anime")), scan=False)
            self._reset_watchers()
            if self.settings.data.get("scan_on_startup", True):
                self._start_startup_scans()

    def _on_key_pressed(self, _controller: Gtk.EventControllerKey, keyval: int,
                        _keycode: int, _state: Gdk.ModifierType) -> bool:
        if keyval != Gdk.KEY_F11:
            return False
        if self.is_fullscreen():
            self.unfullscreen()
        else:
            self.fullscreen()
        return True

    def _build_navigation(self, toolbar: Adw.ToolbarView) -> None:
        # Clear ToolbarView's content property before reusing the stack. Calling
        # Widget.unparent() here leaves ToolbarView's internal content child
        # stale, so the stack gets detached again and the main pane stays blank.
        if self.stack.get_parent() is toolbar:
            toolbar.set_content(None)
        root = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, hexpand=True, vexpand=True)
        sidebar = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8, width_request=240,
                          margin_top=12, margin_bottom=12, margin_start=12, margin_end=6)
        sidebar.set_hexpand(False)
        sidebar.set_halign(Gtk.Align.START)
        sidebar_scroll = Gtk.ScrolledWindow(vexpand=True, hscrollbar_policy=Gtk.PolicyType.NEVER)
        sidebar_content = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        sidebar_scroll.set_child(sidebar_content)
        sidebar.append(sidebar_scroll)
        footer = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        for widget in (self.status, self.rescan_button, self.organize_button, self.undo_button):
            parent = widget.get_parent()
            if parent is not None:
                parent.remove(widget)
            if isinstance(widget, Gtk.Button):
                widget.add_css_class("flat")
                widget.set_halign(Gtk.Align.FILL)
            footer.append(widget)
        sidebar.append(footer)
        for widget in (self.metadata_control, self.details_control, self.organize_button,
                       self.rescan_button):
            widget.set_visible(True)

        self.home_navigation = Gtk.ListBox(selection_mode=Gtk.SelectionMode.SINGLE)
        self.home_navigation.add_css_class("navigation-sidebar")
        self.home_navigation.connect("row-selected", self._on_navigation_selected)
        home_row = Adw.ActionRow(title="Home", icon_name="go-home-symbolic", activatable=True)
        home_row.view_name = "home"
        self.home_navigation.append(home_row)
        personal_row = Adw.ActionRow(title="Personal Favorites", icon_name="starred-symbolic",
                                     activatable=True)
        personal_row.view_name = "personal-favorites"
        self.home_navigation.append(personal_row)
        sidebar_content.append(self.home_navigation)

        self.library_navigation = Gtk.ListBox(selection_mode=Gtk.SelectionMode.SINGLE)
        self.library_navigation.add_css_class("navigation-sidebar")
        self._syncing_library_navigation = False
        self.library_rows = {}
        for kind in LIBRARY_TYPES:
            row = Adw.ActionRow(title=LIBRARY_LABELS[kind], activatable=True)
            row.library_kind = kind
            self.library_navigation.append(row)
            self.library_rows[kind] = row
        self.library_navigation.connect("row-selected", self._on_library_row_selected)
        self.watched_expander = self._sidebar_expander("Watched Library", self.library_navigation,
                                                       expanded=True)
        sidebar_content.append(self.watched_expander)

        self.download_navigation = Gtk.ListBox(selection_mode=Gtk.SelectionMode.SINGLE)
        self.download_navigation.add_css_class("navigation-sidebar")
        self._syncing_download_navigation = False
        self.download_rows = {}
        for kind in LIBRARY_TYPES:
            row = Adw.ActionRow(title=LIBRARY_LABELS[kind], activatable=True)
            row.library_kind = kind
            self.download_navigation.append(row)
            self.download_rows[kind] = row
        self.download_navigation.connect("row-selected", self._on_download_row_selected)
        self.downloads_expander = self._sidebar_expander("Downloads & Unwatched",
                                                         self.download_navigation, expanded=False)
        sidebar_content.append(self.downloads_expander)
        sidebar_content.append(Gtk.Separator())

        navigation = Gtk.ListBox(selection_mode=Gtk.SelectionMode.SINGLE)
        navigation.add_css_class("navigation-sidebar")
        self._syncing_navigation = False
        self.navigation_rows = {}
        for view, label, icon in (
            ("studio", "Production Studio", "applications-graphics-symbolic"),
            ("genres", "Genres", "tag-symbolic"),
            ("years", "Release Years", "x-office-calendar-symbolic"),
            ("rankings", "Rankings", "view-list-symbolic"),
        ):
            row = Adw.ActionRow(title=label, icon_name=icon, activatable=True)
            row.view_name = view
            navigation.append(row)
            self.navigation_rows[view] = row
        navigation.connect("row-selected", self._on_navigation_selected)
        self.navigation_rows["home"] = home_row
        self.navigation_rows["personal-favorites"] = personal_row
        sidebar_content.append(navigation)
        sidebar_content.append(Gtk.Separator())

        self.review_row = Adw.ActionRow(title="Needs Review", icon_name="dialog-warning-symbolic",
                                        activatable=True)
        self.review_row.view_name = "review"
        self.review_badge = Gtk.Label()
        self.review_badge.add_css_class("error")
        self.review_badge.add_css_class("caption")
        self.review_row.add_suffix(self.review_badge)
        self.review_row.set_visible(False)
        navigation.append(self.review_row)
        self.navigation_rows["review"] = self.review_row
        for view, label, icon in (
            ("statistics", "Statistics", "view-list-symbolic"),
            ("settings", "Settings", "emblem-system-symbolic"),
        ):
            row = Adw.ActionRow(title=label, icon_name=icon, activatable=True)
            row.view_name = view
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
    def _sidebar_expander(title: str, rows: Gtk.ListBox, *, expanded: bool) -> Gtk.Expander:
        expander = Gtk.Expander(label=title, expanded=expanded)
        expander.add_css_class("heading")
        rows.set_margin_start(12)
        expander.set_child(rows)
        return expander

    def _setup_completed(self) -> None:
        self._building_setup = False
        self._build_navigation(self.get_content())
        self._select_library("anime", scan=False)
        self._reset_watchers()
        self._start_startup_scans()

    def _select_library_row(self, kind: str, group: str = "watched") -> None:
        if not hasattr(self, "library_navigation"):
            return
        is_downloads = group == "downloads"
        self._syncing_navigation = True
        self.home_navigation.select_row(None)
        self.navigation.select_row(None)
        self._syncing_navigation = False
        rows = self.download_rows if is_downloads else self.library_rows
        row = rows.get(kind)
        if row is None:
            return
        if is_downloads:
            self._syncing_library_navigation = True
            self.library_navigation.select_row(None)
            self._syncing_library_navigation = False
            self._syncing_download_navigation = True
            self.download_navigation.select_row(row)
            self._syncing_download_navigation = False
            self.downloads_expander.set_expanded(True)
        else:
            self._syncing_download_navigation = True
            self.download_navigation.select_row(None)
            self._syncing_download_navigation = False
            self._syncing_library_navigation = True
            self.library_navigation.select_row(row)
            self._syncing_library_navigation = False
            self.watched_expander.set_expanded(True)

    def _on_library_row_selected(self, _box: Gtk.ListBox, row: Adw.ActionRow | None) -> None:
        if self._syncing_library_navigation or row is None:
            return
        self._select_library(str(row.library_kind), scan=True)

    def _on_download_row_selected(self, _box: Gtk.ListBox, row: Adw.ActionRow | None) -> None:
        if self._syncing_download_navigation or row is None:
            return
        self._select_library(str(row.library_kind), scan=True, navigation_group="downloads")

    def _select_library(self, kind: str, scan: bool = False,
                        navigation_group: str = "watched") -> None:
        if kind not in LIBRARY_TYPES:
            kind = "anime"
        self.library_type = kind
        # Query by library type so every configured root of that library is included.
        self.location_id = kind
        self.library_roots = self.settings.library_paths(kind)
        self.library_root = self.library_roots[0] if self.library_roots else None
        self.settings.data["last_library"] = kind
        self.settings.save()
        self._select_library_row(kind, navigation_group)
        title = LIBRARY_LABELS[kind]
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
                   for index, root in enumerate(self.settings.library_paths(kind))]
        unwatched = [(root, unwatched_location_id(kind, root.name))
                     for root in self.settings.unwatched_paths(kind)]
        return watched + unwatched

    def _scan_targets(self, kind: str) -> list[tuple[str, Path, str]]:
        """Roots a scan should visit.

        That includes an unwatched subfolder that has been deleted while its parent is
        still there, so that its old entries get cleared.
        """
        return [(kind, root, location) for root, location in self._library_targets(kind)
                if root.is_dir() or self._unwatched_folder_removed(root, location)]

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
        if not any(root.is_dir() for root in self.library_roots):
            return "The configured library folders are unavailable. Connect their drives and scan again."
        return "This library is empty. Add media to its folder, then scan for changes."

    def _reset_watchers(self) -> None:
        for watcher in self._watchers.values():
            watcher.close()
        self._watchers.clear()
        configured = {
            location: (str(root.resolve()), kind)
            for kind in LIBRARY_TYPES
            for root, location in self._library_targets(kind)
        }
        if self._rescan_running:
            # The scan holds the database's write lock; _finish_scan calls this again.
            self._full_scan_requested = True
        else:
            repository = LibraryRepository(self.database_path)
            try:
                repository.prune_unconfigured_locations(configured)
            finally:
                repository.close()
        if hasattr(self, "review_badge"):
            self._update_review_badge()
        if not self.settings.data.get("watch_changes", True):
            return
        for kind in LIBRARY_TYPES:
            for root, location in self._library_targets(kind):
                if root.is_dir():
                    self._watchers[location] = LibraryWatcher(
                        root, lambda paths, kind=kind, root=root, location=location:
                        self._on_paths_changed(paths, kind, root, location)
                    )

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
        if not favorites_only:
            self._select_library_row(self.library_type, side)
        self.search.set_visible(True)
        if side == "downloads":
            page = self.downloads_library_page
            page.empty_description = downloads_empty_description(self.settings, self.library_type)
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
        self._syncing_download_navigation = True
        self.download_navigation.select_row(None)
        self._syncing_download_navigation = False
        self._syncing_navigation = True
        self.home_navigation.select_row(None)
        self.navigation.select_row(None)
        parent.select_row(row)
        self._syncing_navigation = False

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
        self.search.set_visible(False)
        self.detail_page.location_id = title_library
        roots = self.settings.library_paths(title_library)
        self.detail_page.library_root = roots[0] if roots else Path("/")
        if self.active_view != "tag":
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
        self.search.set_visible(False)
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
        elif origin_id is not None:
            self.show_title(origin_id, getattr(self, "_tag_origin_side", None))
        else:
            self.show_library()

    def show_active_view(self) -> None:
        if self.active_view == "tag":
            self.search.set_visible(False)
            self.tag_results_page.reload_tag()
            self.stack.set_visible_child_name("tag-results")
        elif self.active_view == "home":
            self.show_home()
        elif self.active_view == "statistics":
            self.show_statistics()
        elif self.active_view == "studios":
            self.show_studios()
        elif self.active_view == "review":
            self.show_review()
        elif self.active_view == "genres":
            self.show_genres()
        elif self.active_view == "placeholder":
            self.show_placeholder(self.placeholder_page.get_title())
        elif self.active_view == "personal-favorites":
            self.show_personal_favorites()
        elif self.active_view == "rankings":
            self.show_rankings()
        else:
            self.show_collection(self.folder_filter, self.favorites_only)

    def show_statistics(self) -> None:
        self.active_view = "statistics"
        self._select_navigation("statistics")
        self.search.set_visible(False)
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
        self.search.set_visible(False)
        self.home_page.reload()
        self.stack.set_visible_child_name("home")

    def show_personal_favorites(self) -> None:
        self.active_view = "personal-favorites"
        self._select_navigation("personal-favorites")
        self.search.set_visible(False)
        self.personal_favorites_page.reload()
        self.stack.set_visible_child_name("personal-favorites")

    def show_rankings(self) -> None:
        self.active_view = "rankings"
        self._select_navigation("rankings")
        self.search.set_visible(False)
        self.rankings_page.reload()
        self.stack.set_visible_child_name("rankings")

    def show_review(self) -> None:
        self.active_view = "review"
        self._select_navigation("review")
        self.search.set_visible(False)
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
        self.active_view = "placeholder"
        self.placeholder_page.set_title(title)
        self.placeholder_page.set_description("This section is a placeholder for now.")
        self.search.set_visible(False)
        self.stack.set_visible_child_name("placeholder")

    def _on_navigation_selected(self, _box: Gtk.ListBox, row: Adw.ActionRow | None) -> None:
        if self._syncing_navigation:
            return
        if row is None:
            return
        view = row.view_name
        if view == "home":
            self.show_home()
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
            self.show_placeholder("Release Years")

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
        self.review_row.set_visible(count > 0)
        if count:
            self.review_badge.add_css_class("error")
        else:
            self.review_badge.remove_css_class("error")

    def _on_search_changed(self, _entry: Gtk.SearchEntry) -> None:
        if self.stack.get_visible_child_name() == "watched-library":
            self.watched_library_page.reload(self.search.get_text(), "watched", self.favorites_only)
        elif self.stack.get_visible_child_name() == "downloads-library":
            self.downloads_library_page.reload(self.search.get_text(),
                                                favorites_only=self.favorites_only)
        elif self.stack.get_visible_child_name() == "studios":
            self.studios_page.reload(self.search.get_text())
        elif self.stack.get_visible_child_name() == "genres":
            self.genres_page.reload(self.search.get_text())

    def _start_rescan(self, _button: Gtk.Button | None) -> None:
        if self._rescan_running:
            return
        libraries = self._scan_targets(self.library_type)
        if not libraries:
            return
        self._rescan_running = True
        self.rescan_button.set_sensitive(False)
        self.status.set_label(f"Scanning {LIBRARY_LABELS[self.library_type]}…")
        probe_enabled = bool(self.settings.data.get("probe_metadata", True))
        threading.Thread(target=self._scan_libraries_worker,
                         args=(libraries, probe_enabled), daemon=True).start()

    def _start_startup_scans(self) -> None:
        if self._rescan_running:
            # Settings changed mid-scan: scan everything again once this one finishes.
            self._full_scan_requested = True
            return
        libraries = [target for kind in LIBRARY_TYPES for target in self._scan_targets(kind)]
        if not libraries:
            return
        self._rescan_running = True
        self.rescan_button.set_sensitive(False)
        self.status.set_label("Scanning libraries…")
        probe_enabled = bool(self.settings.data.get("probe_metadata", True))
        threading.Thread(target=self._scan_libraries_worker,
                         args=(libraries, probe_enabled), daemon=True).start()

    def _scan_libraries_worker(self, libraries: list[tuple[str, Path, str]], probe_enabled: bool) -> None:
        combined = type("CombinedResult", (), {"scanned": 0, "probed": 0, "reused_metadata": 0,
                                               "errors": 0, "stale_removed": 0,
                                               "stale_titles": 0, "stale_title_names": []})()
        try:
            repository = LibraryRepository(self.database_path)
            try:
                for kind, root, location in libraries:
                    try:
                        if self._unwatched_folder_removed(root, location):
                            names = repository.stale_title_names(location, set())
                            combined.stale_removed += repository.remove_location_files(location)
                            combined.stale_titles += len(names)
                            combined.stale_title_names.extend(names)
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
        self.status.set_label("Scanning changed files…")
        probe_enabled = bool(self.settings.data.get("probe_metadata", True))
        threading.Thread(target=self._changed_worker, args=(root, kind, location, paths, probe_enabled), daemon=True).start()

    def _changed_worker(self, root: Path, kind: str, location: str, paths: set[Path], probe_enabled: bool) -> None:
        if self._unwatched_folder_removed(root, location):
            self._scan_libraries_worker([(kind, root, location)], probe_enabled)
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
            details = [f"Scanned {result.scanned:,} files"]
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
        if self._metadata_sync_running:
            return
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
        self.metadata_control.set_progress(
            f"{self._metadata_sync_processed:,} checked", None, f"{title.title}: {detail}")

    def _metadata_sync_finished(self, report: object | None, error: Exception | None) -> None:
        self._metadata_sync_running = False
        self._metadata_sync_worker = None
        if error:
            self.metadata_control.set_idle("Failed", str(error))
            return

        text = f"{report.matched:,} matched" if report.matched else "Up to date"
        if report.deferred:
            text += f" · {report.deferred:,} deferred"
        self.metadata_control.set_idle(text, report.summary())
        if report.matched:
            self.show_active_view()
        self._start_backdrop_sync()
        self._start_details_backfill()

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

    def _start_details_backfill(self) -> None:
        """Cache full genre/studio details for every matched title, not only opened ones."""
        if self._details_sync_running:
            return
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
            self.details_control.set_idle("")
            return
        text = f"{report.fetched:,} cached" if report.fetched else "Up to date"
        if report.failed:
            text = f"{report.failed:,} failed" if not report.fetched else f"{text} · {report.failed} failed"
        self.details_control.set_idle(text, report.summary())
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
            self.metadata_control.status.set_tooltip_text(f"Backdrop update failed: {error}")
            return
        if report is not None:
            self.metadata_control.status.set_tooltip_text(report.summary())
            if report.fetched and self.stack.get_visible_child_name() == "detail":
                self.detail_page.refresh_backdrop()

    def _open_settings(self, _button: Gtk.Button | None) -> None:
        dialog = SettingsWindow(self, self.settings, self._settings_saved)
        dialog.present()

    def _settings_saved(self) -> None:
        self._reset_watchers()
        self._select_library(self.library_type, scan=False)
        self._start_startup_scans()

    def _organize(self, _button: Gtk.Button) -> None:
        if not self.library_root or not self.library_root.is_dir() or self._rescan_running:
            self.status.set_label("Choose an available library and finish its scan first.")
            return
        self.status.set_label("Preparing organization preview…")
        self.organize_button.set_sensitive(False)
        # Organizing only ever touches the library's own first folder, never unwatched ones.
        root, kind = self.library_root, self.library_type
        location = self._location_for_root(kind, 0)
        threading.Thread(target=self._organization_plan_worker, args=(root, kind, location), daemon=True).start()

    def _organization_plan_worker(self, root: Path, kind: str, location: str) -> None:
        try:
            repository = LibraryRepository(self.database_path)
            try: plan = build_plan(repository, root, kind, location)
            finally: repository.close()
            GLib.idle_add(self._show_organization_plan, plan, root, None)
        except Exception as error:
            GLib.idle_add(self._show_organization_plan, None, root, str(error))

    def _show_organization_plan(self, plan: OrganizationPlan | None, root: Path, error: str | None) -> bool:
        self.organize_button.set_sensitive(True)
        if error or plan is None:
            self.status.set_label("Could not prepare organization preview")
            self.status.set_tooltip_text(error or "Unknown error")
            return GLib.SOURCE_REMOVE
        if not plan.actions:
            self.status.set_label("No confident organization changes found")
            self.status.set_tooltip_text("Uncertain files remain unchanged.")
            return GLib.SOURCE_REMOVE
        dialog = Adw.Window(transient_for=self, modal=True, title="Review file organization",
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
        apply_button = Gtk.Button(label=f"Apply {len(plan.actions)} changes")
        apply_button.add_css_class("destructive-action")
        apply_button.connect("clicked", self._apply_organization, dialog, plan, root)
        actions.append(cancel)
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
                self.undo_button.set_visible(True)
            label = f"Organization complete · {manifest.name if manifest else ''}"
            if errors:
                label = f"Partially complete · {len(errors)} changes failed"
                self.status.set_tooltip_text("\n".join(errors[:20]))
            self.status.set_label(label)
            self._start_rescan(None)
        return GLib.SOURCE_REMOVE

    def _undo_organization(self, _button: Gtk.Button) -> None:
        value = self.settings.data.get("last_organization_manifest")
        manifest = Path(value) if value else None
        if not manifest or not manifest.is_file() or self._rescan_running:
            self.status.set_label("No available organization operation to undo.")
            return
        dialog = Adw.MessageDialog(transient_for=self, heading="Undo file organization?",
                                   body="Seru will move the files back to their recorded locations if those locations are still available.")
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
        self.status.set_label("Undoing file organization…")
        threading.Thread(target=self._undo_worker, args=(manifest,), daemon=True).start()

    def _undo_worker(self, manifest: Path) -> None:
        try:
            errors = undo_manifest(manifest)
            GLib.idle_add(self._undo_finished, errors, None)
        except Exception as error:
            GLib.idle_add(self._undo_finished, [], str(error))

    def _undo_finished(self, errors: list[str], error: str | None) -> bool:
        self._rescan_running = False
        self.undo_button.set_sensitive(True)
        if error or errors:
            self.status.set_label("Undo could not finish" if errors else "Undo failed")
            self.status.set_tooltip_text(error or "\n".join(errors[:20]))
        else:
            self.settings.data.pop("last_organization_manifest", None)
            self.settings.save()
            self.undo_button.set_visible(False)
            self.status.set_label("Organization undone")
            self._start_rescan(None)
        return GLib.SOURCE_REMOVE

    def do_close_request(self) -> bool:
        for watcher in self._watchers.values():
            watcher.close()
        self._watchers.clear()
        return False

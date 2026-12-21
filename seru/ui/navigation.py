"""Sidebar construction and destination navigation for the primary window."""
from __future__ import annotations

from pathlib import Path

import gi
gi.require_version("Gdk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gdk, Gio, Gtk

from ..config.settings import LIBRARY_LABELS, LIBRARY_TYPES
from ..database.repository import LibraryRepository
from ..presentation.wording import DESTINATIONS
from .downloads_library import empty_description as downloads_empty_description

APP_ICON_PATH = Path(__file__).resolve().parents[2] / "seru-icon.svg"
LIBRARY_ICONS = {kind: APP_ICON_PATH.parent / "assets/icons" / f"seru-{kind}-symbolic.svg"
                 for kind in LIBRARY_TYPES}
_navigation_css_provider: Gtk.CssProvider | None = None

# Keep the view-to-handler mapping here alongside the sidebar that emits it.
VIEW_HANDLERS = {
    "home": "show_home",
    "watching": "show_watching",
    "wishlist": "show_wishlist",
    "personal-favorites": "show_personal_favorites",
    "studio": "show_studios",
    "statistics": "show_statistics",
    "review": "show_review",
    "genres": "show_genres",
    "people": "show_people",
    "settings": "_open_settings",
    "rankings": "show_rankings",
    "years": "show_years",
    "collections": "show_collections",
}


class NavigationMixin:
    """Navigation behavior shared with the primary application window."""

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
        wishlist_row = self._navigation_row(DESTINATIONS["wishlist"], "list-add-symbolic")
        wishlist_row.view_name = "wishlist"
        self.home_navigation.append(wishlist_row)
        self.home_navigation.connect("row-activated", self._activate_selected_navigation)
        sidebar_content.append(self.home_navigation)
        sidebar_content.append(Gtk.Separator())

        self.library_navigation = Gtk.ListBox(selection_mode=Gtk.SelectionMode.SINGLE)
        self.library_navigation.add_css_class("navigation-sidebar")
        self._syncing_library_navigation = False
        self.library_rows = {}
        for kind in LIBRARY_TYPES:
            row = self._navigation_row(DESTINATIONS[kind], LIBRARY_ICONS[kind])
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
            ("people", DESTINATIONS["people"], "system-users-symbolic"),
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
        self.navigation_rows["wishlist"] = wishlist_row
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
    def _navigation_row(title: str, icon: str | Path) -> Gtk.ListBoxRow:
        row = Gtk.ListBoxRow(activatable=True)
        content = Gtk.Box(spacing=12, height_request=40, margin_start=12, margin_end=12)
        display = Gdk.Display.get_default()
        theme = Gtk.IconTheme.get_for_display(display) if display is not None else None
        if icon == "utilities-system-monitor-symbolic" and theme is not None and not theme.has_icon(icon):
            icon = APP_ICON_PATH.parent / "assets/icons/seru-statistics-symbolic.svg"
        elif icon == "view-list-ordered-symbolic" and theme is not None and not theme.has_icon(icon):
            icon = "starred-symbolic"
        if isinstance(icon, Path):
            paintable = Gtk.IconPaintable.new_for_file(Gio.File.new_for_path(str(icon)), 16, row.get_scale_factor())
            image = Gtk.Image.new_from_paintable(paintable)
        else:
            image = Gtk.Image(icon_name=icon)
        image.set_size_request(16, -1)
        content.append(image)
        label = Gtk.Label(label=title, xalign=0, hexpand=True)
        content.append(label)
        row.set_child(content)
        row.update_property([Gtk.AccessibleProperty.LABEL], [title])
        return row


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
                      highlight_title_id: int | None = None, *, library: str = "") -> None:
        if tag_type not in {"genre", "studio", "year", "rating", "person"} or not tag_value.strip():
            return
        self._tag_origin_title_id = self.detail_page.anime_id
        self._tag_origin_side = self.detail_page.folder_filter
        self._tag_origin_view = self.active_view
        self.active_view = "tag"
        if self._tag_origin_view != "people":
            self._select_library_row(self.library_type,
                                     "downloads" if self.folder_filter == "downloads" else "watched")
        self.search.set_visible(True)
        self.tag_results_page.show_tag(tag_type, tag_value.strip(), highlight_title_id, library=library)
        self.stack.set_visible_child_name("tag-results")
        if self._tag_origin_view == "people":
            self.search.set_text("")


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
        elif origin_view == "people":
            self.show_people(restore=True)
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
        elif self.active_view == "wishlist":
            self.show_wishlist()
        elif self.active_view == "statistics":
            self.show_statistics()
        elif self.active_view == "studios":
            self.show_studios()
        elif self.active_view == "review":
            self.show_review()
        elif self.active_view == "genres":
            self.show_genres()
        elif self.active_view == "people":
            self.show_people(restore=True)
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
        returning = self.active_view == "home" and self.stack.get_visible_child_name() == "detail"
        self.active_view = "home"
        self._select_navigation("home")
        self.search.set_visible(True)
        if returning:
            self.home_page.revisit(self.library_type)
        else:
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


    def show_personal_favorites(self) -> None:
        self.active_view = "personal-favorites"
        self._select_navigation("personal-favorites")
        self.search.set_visible(True)
        self.personal_favorites_page.reload()
        self.stack.set_visible_child_name("personal-favorites")

    def show_wishlist(self) -> None:
        self.active_view = "wishlist"
        self._select_navigation("wishlist")
        self.search.set_visible(True)
        self.wishlist_page.reload()
        self.stack.set_visible_child_name("wishlist")

    def _add_missing_favorite_to_wishlist(self, title: str) -> None:
        self._end_global_search(clear_query=True)
        self.show_wishlist()
        self.wishlist_page.open_add_dialog(title)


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


    def show_people(self, *, restore: bool = False) -> None:
        self.active_view = "people"
        self._select_navigation("people")
        self.stack.set_visible_child_name("people")
        self.search.set_visible(True)
        if restore:
            self.search.set_text(self.people_page.search)
            if self.people_page.dirty:
                self.people_page.reload()
        elif self.people_page.search != self.search.get_text():
            self.people_page.set_search(self.search.get_text())
        else:
            self.people_page.reload()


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


    def _on_navigation_selected(self, _box: Gtk.ListBox, row: Adw.ActionRow | None) -> None:
        if self._syncing_navigation:
            return
        if row is None:
            return
        self._end_global_search(clear_query=True)
        handler = VIEW_HANDLERS.get(row.view_name)
        if handler is not None:
            getattr(self, handler)()


    def _activate_selected_navigation(self, box: Gtk.ListBox, row: Gtk.ListBoxRow) -> None:
        if self.stack.get_visible_child_name() in {"detail", "tag-results", "global-search"}:
            self._on_navigation_selected(box, row)

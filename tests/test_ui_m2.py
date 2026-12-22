"""M2 integration checks. Run with a display and GSETTINGS_BACKEND=memory.

All Seru settings, media fixtures, operation records, and databases are temporary.
Network workers are mocked; headless environments skip this module's cases.
"""
from datetime import date
from pathlib import Path
import tempfile
import time
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

try:
    import gi
    gi.require_version("Gtk", "4.0")
    gi.require_version("Adw", "1")
    gi.require_version("PangoCairo", "1.0")
    from gi.repository import Adw, Gdk, GLib, Gtk, Pango, PangoCairo
    Gtk.init_check()
    HAS_DISPLAY = Gdk.Display.get_default() is not None
    if HAS_DISPLAY:
        Adw.init()
except (ImportError, ValueError):
    HAS_DISPLAY = False


@unittest.skipUnless(HAS_DISPLAY, "M2 UI checks require a GTK display")
class M2InterfaceTests(unittest.TestCase):
    def setUp(self) -> None:
        from seru.config.settings import Settings
        from seru.ui.window import SeruWindow
        self.temp = tempfile.TemporaryDirectory(prefix="seru-m2-test-")
        self.root = Path(self.temp.name)
        self.settings = Settings(self.root / "settings.json")
        self.settings.data.update(display_name="Tester", watch_changes=False,
                                  scan_on_startup=False, probe_metadata=False)
        self.window = SeruWindow(settings=self.settings, database_path=self.root / "index.db")
        self.window.present()
        self.initial_state = (self.window.active_view, self.window.stack.get_visible_child_name(),
                              self.window.library_navigation.get_selected_row(),
                              self.window.home_navigation.get_selected_row())
        self.window._open_settings()
        self.dialog = self.window.settings_page
        self.wait_for(lambda: self.window.get_width() > 0 and
                      self.window.sidebar_scroll.get_vadjustment().get_page_size() > 0)

    def tearDown(self) -> None:
        self.wait_for(lambda: not self.dialog._history_loading)
        self.window.destroy()
        self.pump()
        self.temp.cleanup()

    @staticmethod
    def pump() -> None:
        while GLib.MainContext.default().pending():
            GLib.MainContext.default().iteration(False)

    def wait_for(self, condition, seconds: float = 4) -> None:
        deadline = time.monotonic() + seconds
        while not condition() and time.monotonic() < deadline:
            self.pump()
            time.sleep(0.005)
        self.pump()
        self.assertTrue(condition(), "UI condition did not finish")

    @staticmethod
    def is_inside(widget, parent) -> bool:
        while widget is not None:
            if widget is parent:
                return True
            widget = widget.get_parent()
        return False

    def test_maintenance_is_in_settings_and_reopens_with_same_state(self) -> None:
        for widget in (self.window.rescan_button, self.window.organize_button,
                       self.window.undo_button, self.window.metadata_control,
                       self.window.details_control):
            self.assertTrue(self.is_inside(widget, self.dialog.maintenance))
            self.assertFalse(self.is_inside(widget, self.window.sidebar))
        self.window.show_library()
        self.pump()
        self.assertEqual(self.window.stack.get_visible_child_name(), "watched-library")
        self.window.navigation.select_row(self.window.navigation_rows["settings"])
        self.assertEqual(self.window.stack.get_visible_child_name(), "settings")
        self.assertIs(self.window.navigation.get_selected_row(), self.window.navigation_rows["settings"])
        self.assertIsNone(self.window.library_navigation.get_selected_row())
        self.assertEqual(self.window.library_type, "anime")
        self.window.show_library()
        self.window.activity_button.emit("clicked")
        self.assertIs(self.window.settings_page, self.dialog)
        self.assertIs(self.dialog.get_visible_page(), self.dialog.maintenance)
        self.window.show_active_view()
        self.assertEqual(self.window.stack.get_visible_child_name(), "settings")
        self.assertIs(self.dialog.get_visible_page(), self.dialog.maintenance)

    def test_applying_libraries_stays_on_settings(self) -> None:
        self.dialog.rows["anime"].set_text(str(self.root / "anime"))
        self.dialog.set_visible_page(self.dialog.maintenance)
        with patch.object(self.window, "_start_startup_scans"):
            self.dialog._apply_locations()
        self.assertEqual(self.window.stack.get_visible_child_name(), "settings")
        self.assertEqual(self.window.active_view, "settings")
        self.assertIs(self.window.navigation.get_selected_row(), self.window.navigation_rows["settings"])
        self.assertEqual(self.settings.library_paths("anime"), [self.root / "anime"])
        self.assertIs(self.dialog.get_visible_page(), self.dialog.maintenance)

    def test_invalid_unwatched_home_rolls_back_all_pending_library_roots(self) -> None:
        from copy import deepcopy
        from seru.config.settings import Settings
        self.settings.save()
        original = deepcopy(self.settings.data)
        self.dialog.rows["anime"].set_text(str(self.root / "pending-anime"))
        self.dialog.rows["unwatched"].set_text("~seru_test_missing_user_729417/unwatched")
        with patch.object(self.window, "_start_startup_scans") as scan:
            self.dialog._apply_locations()
            scan.assert_not_called()
        self.assertEqual(self.settings.data, original)
        self.assertTrue(self.dialog.library_status.get_label())
        self.dialog._apply_profile()
        self.assertEqual(Settings(self.settings.path).data["libraries"], original["libraries"])

    def test_library_locations_and_storage_are_in_the_library_section(self) -> None:
        self.assertTrue(self.is_inside(self.dialog.rows["anime"], self.dialog.maintenance))
        self.assertTrue(self.is_inside(self.dialog.theatre_root_row, self.dialog.maintenance))
        self.assertTrue(self.is_inside(self.dialog.library_status, self.dialog.maintenance))

    def test_clearing_library_paths_is_pending_until_apply(self) -> None:
        from seru.config.settings import Settings
        saved_path = self.root / "anime"
        self.settings.set_library_paths("anime", [saved_path])
        self.settings.save()
        self.dialog.rows["anime"].set_text(str(saved_path))
        with patch.object(self.dialog, "on_saved") as saved:
            self.dialog._reset_locations()
            self.assertEqual(self.settings.library_paths("anime"), [saved_path])
            self.assertEqual(Settings(self.settings.path).library_paths("anime"), [saved_path])
            self.assertEqual(self.dialog.rows["anime"].get_text(), "")
            self.assertIn("Apply Libraries", self.dialog.library_status.get_label())
            saved.assert_not_called()
            self.dialog._apply_locations()
            saved.assert_called_once_with("libraries")
        self.assertEqual(Settings(self.settings.path).library_paths("anime"), [])

    def test_location_availability_is_debounced_and_ignores_stale_results(self) -> None:
        import weakref
        from seru.ui.settings import LocationRow
        row = self.dialog.rows["anime"]
        missing = str(self.root / "disconnected")
        row.set_text(missing)
        self.wait_for(lambda: "Folder unavailable" in row.get_subtitle())
        missing_serial = row._availability_serial
        with patch("seru.ui.settings.Path.is_dir", autospec=True, return_value=True) as probe:
            row.set_text(str(self.root / "one"))
            row.set_text(str(self.root / "two"))
            row.set_text(str(self.root))
            self.wait_for(lambda: row.get_subtitle() == str(self.root))
            probe.assert_called_once()
        LocationRow._show_availability(weakref.ref(row), missing, missing_serial, False)
        self.assertEqual(row.get_subtitle(), str(self.root))
        row.set_text("")
        self.assertEqual(row.get_subtitle(), "Not set")
        self.assertEqual(self.settings.library_paths("anime"), [])

    def test_profile_behavior_and_scanning_save_failures_roll_back(self) -> None:
        import copy
        before = copy.deepcopy(self.settings.data)
        self.dialog.name.set_text("Pending name")
        self.dialog.watch.set_active(True)
        self.dialog.probe_metadata.set_active(True)
        with patch.object(self.settings, "save", side_effect=OSError("Read-only settings")), \
                patch.object(self.dialog, "on_saved") as saved:
            for apply, status in ((self.dialog._apply_profile, self.dialog.profile_status),
                                  (self.dialog._apply_behavior, self.dialog.behavior_status),
                                  (self.dialog._apply_scanning, self.dialog.scanning_status)):
                apply()
                self.assertEqual(self.settings.data, before)
                self.assertIn("Read-only settings", status.get_label())
            saved.assert_not_called()
        self.assertEqual(self.dialog.name.get_text(), "Pending name")
        self.assertTrue(self.dialog.probe_metadata.get_active())

    def test_read_media_details_is_in_library_and_applies_independently(self) -> None:
        from seru.config.settings import Settings
        self.assertIsNone(self.dialog.sections.get_child_by_name("advanced"))
        self.dialog.set_visible_page(self.dialog.maintenance)
        self.assertTrue(self.is_inside(self.dialog.probe_metadata, self.dialog.maintenance))
        self.assertFalse(self.dialog.probe_metadata.get_active())
        self.dialog.rows["tv"].set_text(str(self.root))
        with patch.object(self.window, "_start_startup_scans") as scan, \
                patch.object(self.window, "_reset_watchers") as monitor:
            self.dialog.probe_metadata.set_active(True)
            self.dialog._apply_scanning()
            scan.assert_not_called()
            monitor.assert_not_called()
        stored = Settings(self.settings.path)
        self.assertTrue(stored.data["probe_metadata"])
        self.assertEqual(stored.library_paths("tv"), [])

    def test_settings_navigation_accepts_additional_sections(self) -> None:
        about = Adw.PreferencesPage()
        info = Adw.PreferencesPage()
        self.dialog.add_settings_section(about, "test-about", "About", "help-about-symbolic")
        self.dialog.add_settings_section(info, "test-info", "App Info", "dialog-information-symbolic")
        self.dialog.set_visible_page(info)
        self.pump()
        self.assertIs(self.dialog.get_visible_page(), info)
        self.assertEqual(self.dialog.sections.get_page(info).get_title(), "App Info")
        self.assertIs(self.dialog.switcher.get_stack(), self.dialog.sections)
        self.assertIs(self.dialog.switcher_bar.get_stack(), self.dialog.sections)
        self.assertEqual(self.dialog.switcher_bar.get_reveal(), self.dialog.switcher.get_title_visible())
        self.dialog.set_visible_page(self.dialog.maintenance)
        self.assertIs(self.dialog.get_visible_page(), self.dialog.maintenance)

    def test_about_is_available_in_settings_navigation(self) -> None:
        self.dialog.set_visible_page(self.dialog.about)
        self.pump()
        self.assertIs(self.dialog.get_visible_page(), self.dialog.about)
        self.assertEqual(self.dialog.sections.get_page(self.dialog.about).get_title(), "About")
        self.assertEqual(self.dialog.about.creator_row.get_title(), "Iroddyan Waykins")

    def test_app_info_is_available_in_settings_navigation(self) -> None:
        self.dialog.set_visible_page(self.dialog.app_info)
        self.pump()
        self.assertIs(self.dialog.get_visible_page(), self.dialog.app_info)
        self.assertEqual(self.dialog.sections.get_page(self.dialog.app_info).get_title(), "App Info")
        self.wait_for(lambda: self.dialog.app_info.info is not None)
        from seru import __version__
        self.assertEqual(self.dialog.app_info.info.running_version, __version__)

    def test_settings_row_can_be_focused_and_activated(self) -> None:
        self.window.show_library()
        row = self.window.navigation_rows["settings"]
        self.assertTrue(row.grab_focus())
        self.assertTrue(row.activate())
        self.assertEqual(self.window.stack.get_visible_child_name(), "settings")
        self.assertIs(self.window.navigation.get_selected_row(), row)

    def test_settings_sections_scroll_in_a_short_window_with_large_text(self) -> None:
        gtk_settings = Gtk.Settings.get_default()
        original = gtk_settings.get_property("gtk-xft-dpi")
        self.window.set_default_size(1120, 520)
        try:
            gtk_settings.set_property("gtk-xft-dpi", round(96 * 1024 * 1.5))
            self.wait_for(lambda: self.window.get_height() <= 560)
            for section in (self.dialog.basic, self.dialog.maintenance):
                self.dialog.set_visible_page(section)
                self.pump()
                pending = [section]
                scrollers = []
                while pending:
                    widget = pending.pop()
                    if isinstance(widget, Gtk.ScrolledWindow):
                        scrollers.append(widget)
                    child = widget.get_first_child()
                    while child is not None:
                        pending.append(child)
                        child = child.get_next_sibling()
                self.assertTrue(scrollers)
                adjustment = scrollers[0].get_vadjustment()
                self.wait_for(lambda: adjustment.get_upper() > adjustment.get_page_size() > 0)
                adjustment.set_value(adjustment.get_upper() - adjustment.get_page_size())
                self.assertGreater(adjustment.get_value(), 0)
        finally:
            gtk_settings.set_property("gtk-xft-dpi", original)

    def test_font_preview_is_pending_until_apply_and_does_not_scan(self) -> None:
        from seru.config.settings import Settings
        self.dialog.name.set_text("Unapplied profile")
        with patch.object(self.window, "_start_startup_scans") as scan, \
                patch.object(self.window, "_reset_watchers") as watch, \
                patch.object(self.window, "_start_metadata_sync") as sync:
            self.dialog.font.set_selected(2)
            self.assertEqual(self.settings.data["font"], "cantarell")
            self.assertIn("unapplied", self.dialog.appearance_note.get_label())
            self.dialog._apply_appearance()
            self.wait_for(lambda: "Ubuntu" in self.window.brand.get_pango_context()
                          .get_font_description().get_family())
            self.assertEqual(self.settings.data["font"], "ubuntu")
            self.assertEqual(Settings(self.settings.path).data["font"], "ubuntu")
            self.assertEqual(self.settings.data["display_name"], "Tester")
            self.assertEqual(self.dialog.name.get_text(), "Unapplied profile")
            self.assertIn("Ubuntu", self.window.brand.get_pango_context()
                          .get_font_description().get_family())
            scan.assert_not_called()
            watch.assert_not_called()
            sync.assert_not_called()

    def test_appearance_reset_restores_defaults_without_resetting_other_groups(self) -> None:
        self.dialog.font.set_selected(3)
        self.dialog.theme.set_selected(2)
        self.dialog._apply_appearance()
        self.dialog._reset_appearance()
        self.assertEqual((self.settings.data["font"], self.settings.data["theme"]),
                         ("cantarell", "system"))
        self.assertFalse(self.settings.data["watch_changes"])
        self.assertEqual(self.settings.data["display_name"], "Tester")

    def test_profile_and_behavior_apply_without_scanning_or_applying_font_draft(self) -> None:
        self.dialog.font.set_selected(1)
        self.dialog.name.set_text("Updated profile")
        with patch.object(self.window, "_start_startup_scans") as scan, \
                patch.object(self.window, "_reset_watchers") as watch:
            self.dialog._apply_profile()
            watch.assert_not_called()
            self.dialog._apply_behavior()
            watch.assert_called_once_with(reconcile_locations=False)
            scan.assert_not_called()
        self.assertEqual(self.settings.data["font"], "cantarell")
        self.assertEqual(self.settings.data["display_name"], "Updated profile")

    def test_settings_feedback_changes_when_saved_values_are_edited(self) -> None:
        self.dialog._apply_profile()
        self.assertEqual(self.dialog.profile_status.get_label(), "Profile applied.")
        self.dialog.name.set_text("Pending profile")
        self.assertIn("unapplied", self.dialog.profile_status.get_label())
        self.assertEqual(self.settings.data["display_name"], "Tester")
        self.dialog.name.set_text("Tester")
        self.assertEqual(self.dialog.profile_status.get_label(), "")
        self.dialog.library_name.set_text("Pending library name")
        self.assertIn("unapplied", self.dialog.profile_status.get_label())

        self.dialog._apply_behavior()
        self.assertEqual(self.dialog.behavior_status.get_label(), "Behavior applied.")
        self.dialog.watch.set_active(True)
        self.assertIn("unapplied", self.dialog.behavior_status.get_label())
        self.assertFalse(self.settings.data["watch_changes"])
        self.dialog.watch.set_active(False)
        self.assertEqual(self.dialog.behavior_status.get_label(), "")
        self.dialog.startup.set_active(True)
        self.assertIn("unapplied", self.dialog.behavior_status.get_label())

        self.dialog._apply_scanning()
        self.assertEqual(self.dialog.scanning_status.get_label(), "Scan preferences saved for the next scan.")
        self.dialog.probe_metadata.set_active(True)
        self.assertIn("unapplied", self.dialog.scanning_status.get_label())
        self.dialog.probe_metadata.set_active(False)
        self.assertEqual(self.dialog.scanning_status.get_label(), "")

        self.dialog._apply_appearance()
        self.assertEqual(self.dialog.basic_status.get_label(), "Appearance applied.")
        self.dialog.theme.set_selected(2)
        self.assertIn("unapplied", self.dialog.basic_status.get_label())
        self.assertEqual(self.settings.data["theme"], "system")
        self.dialog.theme.set_selected(0)
        self.assertEqual(self.dialog.basic_status.get_label(), "")

    def test_library_name_profile_persists_without_changing_versioned_brand(self) -> None:
        from seru import __version__
        brand = f"Seru • v{__version__}"
        self.assertEqual(self.window.brand.get_label(), brand)
        self.assertFalse(hasattr(self.window, "logo"))
        self.dialog.library_name.set_text("  My Library  ")
        self.dialog._apply_profile()
        self.assertEqual(self.window.brand.get_label(), brand)
        from seru.config.settings import Settings
        self.assertEqual(Settings(self.settings.path).data["library_name"], "My Library")
        self.dialog.library_name.set_text("A" * 200)
        self.dialog._apply_profile()
        self.assertEqual(self.window.brand.get_max_width_chars(), 38)
        self.assertEqual(self.window.get_title(), "Seru")
        self.dialog._reset_profile()
        self.assertEqual(self.window.brand.get_label(), brand)
        self.assertEqual(Settings(self.settings.path).data["library_name"], "")

    def test_accent_tokens_change_without_recoloring_gold(self) -> None:
        display = Gdk.Display.get_default()
        provider = Gtk.CssProvider()
        Gtk.StyleContext.add_provider_for_display(display, provider,
                                                  Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION + 100)
        self.addCleanup(Gtk.StyleContext.remove_provider_for_display, display, provider)
        context = self.window.brand.get_style_context()
        gold_before = context.lookup_color("seru_gold")[1].to_string()
        seen = []
        for color in ("#8000ff", "#e5c800"):
            provider.load_from_string(f"@define-color accent_bg_color {color};")
            self.pump()
            seen.append(context.lookup_color("accent_bg_color")[1].to_string())
            self.assertEqual(context.lookup_color("seru_gold")[1].to_string(), gold_before)
        self.assertNotEqual(*seen)

    def test_activity_idle_busy_and_error(self) -> None:
        self.window._refresh_activity()
        self.assertEqual(self.window.activity_spinner.get_opacity(), 0)
        self.assertEqual(self.window.activity_button.get_icon_name(), "view-list-bullet-symbolic")
        self.window._rescan_running = True
        self.window._refresh_activity()
        self.assertIn("Updating Library…", self.window.activity_button.get_tooltip_text())
        self.assertTrue(self.window.activity_spinner.get_visible())
        self.window._rescan_running = False
        self.window.status.set_label("Scan failed")
        self.window._refresh_activity()
        self.assertIn("Needs Attention", self.window.activity_button.get_tooltip_text())
        self.assertTrue(self.window.activity_button.has_css_class("error"))

    def test_failed_appearance_save_keeps_current_font_and_preferences(self) -> None:
        self.dialog.font.set_selected(3)
        with patch.object(self.settings, "save", side_effect=OSError("Read-only settings")):
            self.dialog._apply_appearance()
        self.assertEqual(self.settings.data["font"], "cantarell")
        self.assertIn("Could not save", self.dialog.basic_status.get_label())

    def test_every_font_loads_regular_bold_and_japanese_fallback(self) -> None:
        from seru.presentation.fonts import bundled_fonts
        from seru.ui.appearance import register_fonts
        self.assertEqual(register_fonts(), ())
        font_map = PangoCairo.FontMap.get_default()
        for i, family in enumerate(bundled_fonts()):
            with self.subTest(family=family.label):
                self.dialog.font.set_selected(i)
                self.dialog._apply_appearance()
                self.wait_for(lambda: family.family in self.window.brand.get_pango_context()
                              .get_font_description().get_family())
                for weight in (Pango.Weight.NORMAL, Pango.Weight.BOLD):
                    description = Pango.FontDescription.from_string(family.family + " 12")
                    description.set_weight(weight)
                    font = font_map.load_font(font_map.create_context(), description)
                    self.assertIsNotNone(font)
                    self.assertIn(family.family, font.describe().get_family())
                self.assertEqual(self.dialog.font_preview.get_layout().get_unknown_glyphs_count(), 0)

    def test_sidebar_names_row_sizes_and_short_window_scrolling(self) -> None:
        expected = {"studio": "Studios", "years": "Years", "rankings": "Top Rated",
                    "settings": "Settings"}
        for key, label in expected.items():
            row = self.window.navigation_rows[key]
            self.assertEqual(row.get_child().get_first_child().get_next_sibling().get_label(), label)
            self.assertEqual(row.get_child().get_size_request().height, 40)
        self.window.set_default_size(1120, 520)
        self.wait_for(lambda: self.window.get_height() <= 560)
        adjustment = self.window.sidebar_scroll.get_vadjustment()
        self.wait_for(lambda: adjustment.get_upper() > adjustment.get_page_size() > 0)
        self.assertGreater(adjustment.get_upper(), adjustment.get_page_size())
        adjustment.set_value(adjustment.get_upper() - adjustment.get_page_size())
        self.pump()
        self.assertGreater(adjustment.get_value(), 0)

    def test_initial_focus_preserves_the_restored_library_selection(self) -> None:
        view, page, library, home = self.initial_state
        self.assertEqual(view, "library")
        self.assertEqual(page, "watched-library")
        self.assertIs(library, self.window.library_rows["anime"])
        self.assertIsNone(home)
        self.assertEqual(self.window.folder_filter, "watched")

    def test_library_rows_and_side_switch_remember_each_library(self) -> None:
        from seru.config.settings import LIBRARY_TYPES, Settings
        labels = []
        row = self.window.library_navigation.get_first_child()
        while row is not None:
            labels.append(row.library_kind)
            row = row.get_next_sibling()
        self.assertEqual(labels, list(LIBRARY_TYPES))
        self.window._select_library("anime")
        self.window.watched_library_page.unwatched_toggle.set_active(True)
        self.assertEqual(self.window.stack.get_visible_child_name(), "downloads-library")
        self.assertIs(self.window.library_navigation.get_selected_row(), self.window.library_rows["anime"])
        self.window._select_library("movies")
        self.assertEqual(self.window.folder_filter, "watched")
        self.window._select_library("anime")
        self.assertEqual(self.window.folder_filter, "downloads")
        self.assertTrue(self.window.downloads_library_page.unwatched_toggle.get_active())
        self.assertEqual(Settings(self.settings.path).data["library_sides"]["anime"], "downloads")
        self.assertTrue(self.window.downloads_library_page.watched_toggle.grab_focus())
        self.window.downloads_library_page.watched_toggle.set_active(True)
        self.assertEqual(self.window.folder_filter, "watched")

    def test_legacy_last_selection_migrates_without_losing_side(self) -> None:
        self.settings.data["last_selection"] = ["movies", "unwatched"]
        self.settings.data.pop("library_sides", None)
        self.assertEqual(self.window._restored_library(), "movies")
        self.window._select_library("movies")
        self.assertEqual(self.window.folder_filter, "downloads")
        self.assertNotIn("last_selection", self.settings.data)

    def test_deep_link_selects_title_library_and_actual_side(self) -> None:
        from seru.database.repository import LibraryRepository, unwatched_location_id
        root = self.root / "unwatched"
        path = root / "Example.mkv"
        root.mkdir()
        path.write_bytes(b"fixture")
        location = unwatched_location_id("movies", "Movies")
        repo = LibraryRepository(self.root / "index.db")
        try:
            repo.begin_scan(location, root, "movies")
            repo.save_file(location, path.name, title="Example", title_key="example",
                           season_number=None, episode_number=None, episode_end_number=None,
                           is_movie=True, needs_review=False, review_reason=None,
                           file_size=path.stat().st_size, modified_ns=path.stat().st_mtime_ns,
                           device_id=path.stat().st_dev, inode=path.stat().st_ino,
                           metadata=None, probe_status="pending", probe_error=None,
                           library_type="movies")
            repo.commit()
            title_id = repo.connection.execute("SELECT title_id FROM titles WHERE title_key='example'").fetchone()[0]
        finally:
            repo.close()
        self.window.show_home()
        with patch.object(self.window.detail_page, "show_anime"):
            self.window.show_title(title_id)
        self.assertIs(self.window.library_navigation.get_selected_row(), self.window.library_rows["movies"])
        self.assertEqual(self.window.folder_filter, "downloads")
        self.assertTrue(self.window.downloads_library_page.unwatched_toggle.get_active())
        self.assertEqual(self.settings.data["last_library"], "movies")

    def test_text_scaling_and_keyboard_navigation_remain_usable(self) -> None:
        gtk_settings = Gtk.Settings.get_default()
        original = gtk_settings.get_property("gtk-xft-dpi")
        self.dialog.set_visible_page(self.dialog.basic)
        normal_height = self.window.brand.get_layout().get_pixel_size().height
        try:
            gtk_settings.set_property("gtk-xft-dpi", round(96 * 1024 * 1.5))
            self.wait_for(lambda: self.window.brand.get_layout().get_pixel_size().height > normal_height)
            self.assertEqual(self.dialog.font_preview.get_layout().get_unknown_glyphs_count(), 0)
            self.wait_for(lambda: self.dialog.name.get_mapped() and self.dialog.name.get_width() > 0)
            self.assertTrue(self.dialog.name.grab_focus())
            self.pump()
            self.assertTrue(self.dialog.child_focus(Gtk.DirectionType.TAB_FORWARD))
        finally:
            gtk_settings.set_property("gtk-xft-dpi", original)

    def test_settings_scan_button_runs_a_temporary_library(self) -> None:
        from seru.database.repository import LibraryRepository
        library = self.root / "media"
        media = library / "Example" / "Season 1" / "Example - S01E01.mkv"
        media.parent.mkdir(parents=True)
        media.write_bytes(b"fixture")
        self.settings.set_library_path("anime", library)
        with patch.object(self.window, "_start_metadata_sync") as sync:
            self.window.rescan_button.emit("clicked")
            self.assertFalse(self.window.rescan_button.get_sensitive())
            self.assertFalse(self.window.organize_button.get_sensitive())
            self.assertFalse(self.window.undo_button.get_sensitive())
            self.wait_for(lambda: not self.window._rescan_running)
            self.assertIn("Scanned 1 file", self.window.status.get_label())
            self.assertFalse(self.window.activity_spinner.get_spinning())
            self.assertTrue(self.is_inside(self.window.status, self.dialog))
            self.assertTrue(self.window.rescan_button.get_sensitive())
        repository = LibraryRepository(self.root / "index.db")
        try:
            self.assertEqual(repository.counts("default")["files"], 1)
        finally:
            repository.close()

    def test_cancel_matching_keeps_status_and_suppresses_followup_jobs(self) -> None:
        fake = Mock()
        fake.start.return_value = True
        with patch("seru.ui.window.BackgroundSync", return_value=fake):
            self.window.metadata_control.button.emit("clicked")
        self.assertTrue(self.window.activity_spinner.get_spinning())
        self.window.show_library()
        self.window.metadata_control.cancel_button.emit("clicked")
        fake.cancel.assert_called_once()
        report = SimpleNamespace(matched=0, deferred=0, summary=lambda: "Stopped after current title")
        with patch.object(self.window, "_start_backdrop_sync") as backdrops, \
                patch.object(self.window, "_start_details_backfill") as details:
            self.window._metadata_sync_finished(report, None)
            backdrops.assert_not_called()
            details.assert_not_called()
        self.assertIn("Cancelled", self.window.metadata_control.status.get_label())
        self.assertFalse(self.window.activity_spinner.get_spinning())
        self.window.activity_button.emit("clicked")
        self.assertIs(self.dialog.get_visible_page(), self.dialog.maintenance)

    def test_cancel_details_waits_for_worker_and_keeps_last_result(self) -> None:
        fake = Mock()
        fake.start.return_value = True
        with patch("seru.ui.window.BackgroundSync", return_value=fake):
            self.window.details_control.button.emit("clicked")
        self.window.details_control.cancel_button.emit("clicked")
        fake.cancel.assert_called_once()
        self.assertEqual(self.window.details_control.status.get_label(), "Stopping…")
        self.window._details_sync_finished(None, None)
        self.assertEqual(self.window.details_control.status.get_label(), "Cancelled")

    def test_errors_remain_visible_and_history_lists_existing_records(self) -> None:
        operations = self.root / "operations"
        operations.mkdir()
        manifest = operations / "organization-20261211-010203-example.jsonl"
        manifest.write_text('{"type":"organization"}\n')
        self.settings.data["last_organization_manifest"] = str(manifest)
        self.wait_for(lambda: not self.dialog._history_loading)
        self.dialog.refresh_history()
        self.wait_for(lambda: not self.dialog._history_loading)
        row = self.dialog.history_list.get_first_child()
        month = date(2026, 12, 11).strftime("%b")
        self.assertEqual(row.get_title(), f"Organization · 11 {month} 2026 · 01:02")
        self.assertEqual(row.get_subtitle(), "Latest operation")
        self.window._metadata_sync_finished(None, RuntimeError("Provider unavailable"))
        self.assertIn("Needs Attention", self.window.activity_button.get_tooltip_text())
        self.assertIn("Provider unavailable", self.window.activity_button.get_tooltip_text())
        self.window.organization_status.set_label("Partially complete · 1 change failed")
        self.window.status.set_label("Scanned 1 file")
        self.assertIn("Needs Attention", self.window.activity_button.get_tooltip_text())

    def test_interrupted_operation_is_available_from_history(self) -> None:
        operations = self.root / "operations"
        operations.mkdir()
        manifest = operations / "organization-20261211-010203-interrupted.jsonl"
        manifest.write_text('{"type":"organization"}\n')
        self.wait_for(lambda: not self.dialog._history_loading)
        self.dialog.refresh_history()
        self.wait_for(lambda: not self.dialog._history_loading)
        row = self.dialog.history_list.get_first_child()
        buttons = []
        def visit(widget):
            if isinstance(widget, Gtk.Button) and widget.get_label() == "Review Undo…":
                buttons.append(widget)
            child = widget.get_first_child()
            while child:
                visit(child)
                child = child.get_next_sibling()
        visit(row)
        self.assertEqual(len(buttons), 1)
        callback = Mock()
        self.dialog.on_recover_operation = callback
        buttons[0].emit("clicked")
        callback.assert_called_once_with(manifest)

    def test_undoing_an_older_record_preserves_the_latest_record(self) -> None:
        self.settings.data["last_organization_manifest"] = str(self.root / "newer.jsonl")
        with patch.object(self.window, "_start_rescan"):
            self.window._undo_finished([], None, self.root / "older.jsonl")
        self.assertEqual(self.settings.data["last_organization_manifest"], str(self.root / "newer.jsonl"))
        self.assertTrue(self.window.undo_button.get_sensitive())

    def test_saved_corrections_keep_review_navigation_visible(self) -> None:
        from seru.database.repository import LibraryRepository
        from seru.database.corrections import _TABLE
        repository = LibraryRepository(self.root / "index.db")
        try:
            repository.user_connection.execute(_TABLE)
            repository.user_connection.execute(
                "INSERT INTO file_corrections(location_id,root_path,relative_path,device_id,inode,"
                "file_size,modified_ns,title,item_kind) VALUES(?,?,?,?,?,?,?,?,?)",
                ("tv", str(self.root), "one.mkv", 1, 2, 3, 4, "Title", "movie"))
            repository.user_connection.commit()
        finally:
            repository.close()
        self.window._update_review_badge()
        self.assertTrue(self.window.review_row.get_visible())
        self.assertFalse(self.window.review_badge.get_visible())


if __name__ == "__main__":
    unittest.main()

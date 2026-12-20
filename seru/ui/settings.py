"""Settings navigation and PIN-gated advanced preferences."""
from __future__ import annotations

import copy
from datetime import datetime
import hashlib
import hmac
import secrets
import threading
import weakref
from pathlib import Path
import gi
gi.require_version("Adw", "1")
from gi.repository import Adw, GLib, Gtk, Pango

from ..config.settings import LIBRARY_LABELS, LIBRARY_TYPES, Settings
from ..presentation.fonts import DEFAULT_FONT_KEY, bundled_fonts
from ..presentation.wording import ACTIONS, DESTINATIONS, SETTINGS_GROUPS
from .about import AboutPage
from .app_info import AppInfoPage
from .appearance import apply_appearance
from .page_header import PageHeader


def _pin_hash(pin: str, salt: bytes | None = None) -> str:
    salt = salt or secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac("sha256", pin.encode(), salt, 180_000)
    return f"{salt.hex()}:{digest.hex()}"


def _pin_matches(pin: str, stored: str) -> bool:
    try:
        salt_hex, digest_hex = stored.split(":", 1)
        return hmac.compare_digest(_pin_hash(pin, bytes.fromhex(salt_hex)).split(":", 1)[1], digest_hex)
    except (ValueError, TypeError):
        return False


class LocationRow(Adw.ActionRow):
    """A pending library path, with an explicit editable overflow control."""
    def __init__(self, title: str, value: str, choose: object,
                 *, empty_subtitle: str = "Not set") -> None:
        super().__init__(title=title, use_markup=False)
        self.empty_subtitle = empty_subtitle
        self._availability_serial = 0
        self._availability_timer: int | None = None
        self.entry = Gtk.Entry(hexpand=True, placeholder_text="Folder path")
        self.entry.connect("changed", self._changed)
        choose_button = Gtk.Button(label="Choose…", valign=Gtk.Align.CENTER)
        choose_button.connect("clicked", lambda button: choose(button))
        self.add_suffix(choose_button)
        menu = Gtk.MenuButton(label="Edit…", valign=Gtk.Align.CENTER,
                              tooltip_text=f"Edit or clear the {title} path")
        menu.update_property([Gtk.AccessibleProperty.LABEL], [f"Edit or clear the {title} path"])
        popover = Gtk.Popover()
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6,
                      margin_top=8, margin_bottom=8, margin_start=8, margin_end=8)
        edit = Gtk.Button(label="Edit Path")
        edit.connect("clicked", lambda *_: self._edit_path())
        box.append(edit)
        self.entry.set_visible(False)
        box.append(self.entry)
        self.reset_button = Gtk.Button(label="Reset")
        self.reset_button.connect("clicked", lambda *_: self.set_text(""))
        box.append(self.reset_button)
        popover.set_child(box)
        menu.set_popover(popover)
        self.add_suffix(menu)
        self.set_text(value)

    def _edit_path(self) -> None:
        self.entry.set_visible(True)
        self.entry.grab_focus()

    def _changed(self, _entry: Gtk.Entry) -> None:
        value = self.entry.get_text()
        self._availability_serial += 1
        if self._availability_timer is not None:
            GLib.source_remove(self._availability_timer)
            self._availability_timer = None
        if value.strip():
            self.set_subtitle(f"{value} · Checking availability…")
            self._availability_timer = GLib.timeout_add(
                400, self._check_availability, value, self._availability_serial)
        else:
            self.set_subtitle(self.empty_subtitle)
        self.reset_button.set_sensitive(bool(value))

    def _check_availability(self, value: str, serial: int) -> bool:
        self._availability_timer = None
        row_ref = weakref.ref(self)

        def check() -> None:
            try:
                available = Path(value.strip()).expanduser().is_dir()
            except (OSError, ValueError, RuntimeError):
                available = False
            GLib.idle_add(LocationRow._show_availability, row_ref, value, serial, available)

        threading.Thread(target=check, name="SeruLocationAvailability", daemon=True).start()
        return GLib.SOURCE_REMOVE

    @staticmethod
    def _show_availability(row_ref: weakref.ReferenceType, value: str,
                           serial: int, available: bool) -> bool:
        row = row_ref()
        if row is not None and row._availability_serial == serial and row.entry.get_text() == value:
            row.set_subtitle(value if available else f"{value} · Folder unavailable")
        return GLib.SOURCE_REMOVE

    def get_text(self) -> str:
        return self.entry.get_text()

    def set_text(self, value: str) -> None:
        self.entry.set_text(value)
        self._changed(self.entry)


class SettingsPage(Gtk.Box):
    def __init__(self, parent: Gtk.Window, settings: Settings, on_saved: object,
                 maintenance_widgets: dict[str, Gtk.Widget] | None = None,
                 operations_path: Path | None = None, on_recover_operation: object = None) -> None:
        super().__init__(orientation=Gtk.Orientation.VERTICAL)
        self.parent_window = parent
        self.settings, self.on_saved = settings, on_saved
        self.operations_path = operations_path
        self.on_recover_operation = on_recover_operation
        self._history_loading = False
        self.rows: dict[str, LocationRow] = {}
        self.header = PageHeader(DESTINATIONS["settings"])
        self.append(self.header)
        self.sections = Adw.ViewStack(vexpand=True)
        # The title widget replaces its tabs with a title when they no longer
        # fit.  Its companion bar keeps every destination reachable on narrow
        # windows, including after more sections are added.
        self.switcher = Adw.ViewSwitcherTitle(stack=self.sections, title="Sections",
                                              margin_bottom=12)
        self.switcher_bar = Adw.ViewSwitcherBar(stack=self.sections)
        self.switcher.connect("notify::title-visible", self._switcher_visibility_changed)
        self.append(self.switcher)
        self.append(self.sections)
        self.append(self.switcher_bar)
        self.basic = Adw.PreferencesPage()
        self.basic.set_title("General")
        self.basic.set_icon_name("preferences-system-symbolic")
        self.advanced = Adw.PreferencesPage()
        self.advanced.set_title("Advanced")
        self.advanced.set_icon_name("applications-engineering-symbolic")
        self.add_settings_section(self.basic, "basic", "General", "preferences-system-symbolic")
        self.maintenance = Adw.PreferencesPage(title="Library", icon_name="folder-symbolic")
        self.add_settings_section(self.maintenance, "maintenance", "Library", "folder-symbolic")
        self.add_settings_section(self.advanced, "advanced", "Advanced", "applications-engineering-symbolic")
        self.about = AboutPage()
        self.add_settings_section(self.about, "about", "About", "help-about-symbolic")
        self.app_info = AppInfoPage()
        self.add_settings_section(self.app_info, "app_info", "App Info", "dialog-information-symbolic")
        profile = Adw.PreferencesGroup(
            title=SETTINGS_GROUPS["profile"],
            description="Library Name is saved for future use and is not currently displayed elsewhere.")
        self.name = Adw.EntryRow(title="Display Name")
        self.name.set_text(settings.data.get("display_name", ""))
        self.name.add_suffix(self._reset_button(lambda: self.name.set_text("")))
        profile.add(self.name)
        self.library_name = Adw.EntryRow(title="Library Name")
        self.library_name.set_tooltip_text("Saved for future use; it is not currently displayed elsewhere.")
        self.library_name.set_text(settings.data.get("library_name", ""))
        self.library_name.add_suffix(self._reset_button(lambda: self.library_name.set_text("")))
        profile.add(self.library_name)
        profile.add(self._action_row("Apply Profile", self._apply_profile))
        profile.add(self._action_row("Reset Profile", self._reset_profile))
        self.profile_status = self._status_label()
        profile.add(self.profile_status)
        self.name.connect("changed", self._profile_changed)
        self.library_name.connect("changed", self._profile_changed)
        self.basic.add(profile)
        locations = Adw.PreferencesGroup(title=SETTINGS_GROUPS["libraries"], description=(
            "Choose a folder for each library. The unwatched folder holds new downloads in "
            "Anime, TV Shows, Movies, Animated Movies or Cartoons subfolders. Seru lists them "
            "under Unwatched. Scanning never moves files. Location changes take effect after scanning."))
        for kind in LIBRARY_TYPES:
            selected = settings.library_paths(kind)
            row = LocationRow(LIBRARY_LABELS[kind], str(selected[0]) if selected else "",
                              lambda button, kind=kind: self._choose_folder(button, kind))
            self.rows[kind] = row
            locations.add(row)
        movie_roots = settings.library_paths("movies")
        animated_movies = LocationRow(DESTINATIONS["animated_movies"],
                                      str(movie_roots[1]) if len(movie_roots) > 1 else "",
                                      lambda button: self._choose_folder(button, "movies_animated"))
        self.rows["movies_animated"] = animated_movies
        locations.add(animated_movies)
        folder = settings.unwatched_folder()
        unwatched = LocationRow("Unwatched Folder", str(folder) if folder else "",
                                lambda button: self._choose_folder(button, "unwatched"))
        self.rows["unwatched"] = unwatched
        locations.add(unwatched)
        locations.add(self._action_row("Apply Libraries", self._apply_locations))
        locations.add(self._action_row("Clear Library Paths", self._reset_locations))
        self.library_status = self._status_label()
        locations.add(self.library_status)
        self.maintenance.add(locations)
        for row in self.rows.values():
            row.entry.connect("changed", self._locations_changed)
        storage = Adw.PreferencesGroup(title="Storage Statistics", description=(
            "Choose the folder Statistics measures. Leave Theatre Root blank to use the "
            "folder two levels above Unwatched Folder. Changes apply when you next open Statistics."))
        self.theatre_root_row = LocationRow(
            "Theatre Root", str(settings.data.get("theatre_root") or ""),
            lambda button: self._choose_folder(button, "theatre_root"),
            empty_subtitle="Automatic (from Unwatched Folder)")
        storage.add(self.theatre_root_row)
        storage.add(self._action_row("Apply Storage", self._apply_storage))
        self.storage_status = self._status_label()
        storage.add(self.storage_status)
        self.maintenance.add(storage)
        self.theatre_root_row.entry.connect("changed", self._storage_changed)
        behavior = Adw.PreferencesGroup(title="Behavior")
        self.watch = Adw.SwitchRow(title="Watch for Changes", subtitle="Monitor folders while Seru is open.")
        self.watch.set_active(bool(settings.data.get("watch_changes", True)))
        self.watch.add_suffix(self._reset_button(lambda: self.watch.set_active(True)))
        self.startup = Adw.SwitchRow(title="Scan on Startup", subtitle="Reconcile libraries when Seru opens.")
        self.startup.set_active(bool(settings.data.get("scan_on_startup", True)))
        self.startup.add_suffix(self._reset_button(lambda: self.startup.set_active(True)))
        behavior.add(self.watch)
        behavior.add(self.startup)
        behavior.add(self._action_row("Apply Behavior", self._apply_behavior))
        behavior.add(self._action_row("Reset Behavior", self._reset_behavior))
        self.behavior_status = self._status_label()
        behavior.add(self.behavior_status)
        self.watch.connect("notify::active", self._behavior_changed)
        self.startup.connect("notify::active", self._behavior_changed)
        self.basic.add(behavior)
        appearance = Adw.PreferencesGroup(title=SETTINGS_GROUPS["appearance"],
                                          description="Preview changes, then apply them to every window.")
        self.appearance_group = appearance
        self.theme = Adw.ComboRow(title="Theme")
        self.theme.set_model(Gtk.StringList.new(["System", "Light", "Dark"]))
        self.theme.set_selected({"system": 0, "light": 1, "dark": 2}.get(settings.data.get("theme", "system"), 0))
        self.theme.add_suffix(self._reset_button(lambda: self.theme.set_selected(0)))
        appearance.add(self.theme)
        self.font_families = bundled_fonts()
        self.font = Adw.ComboRow(title="Font", model=Gtk.StringList.new(
            [family.label for family in self.font_families]))
        self.font.set_selected(next((i for i, family in enumerate(self.font_families)
                                     if family.key == settings.data.get("font", DEFAULT_FONT_KEY)), 0))
        self.font.add_suffix(self._reset_button(lambda: self.font.set_selected(0)))
        appearance.add(self.font)
        self.font_preview = Gtk.Label(label="The quick brown fox jumps over the lazy dog.\nセル · 日本語 · 0123456789",
                                      xalign=0, wrap=True, margin_top=12, margin_bottom=12,
                                      margin_start=12, margin_end=12)
        self.font_preview.update_property([Gtk.AccessibleProperty.LABEL], ["Font preview"])
        self.appearance_note = Gtk.Label(xalign=0, wrap=True, margin_start=12, margin_end=12)
        self.appearance_note.add_css_class("dim-label")
        self.appearance_note.set_margin_bottom(12)
        preview = Adw.PreferencesRow(selectable=False, activatable=False)
        preview_content = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        preview_content.append(self.font_preview)
        preview_content.append(self.appearance_note)
        preview.set_child(preview_content)
        appearance.add(preview)
        self.font.connect("notify::selected", self._appearance_changed)
        self.theme.connect("notify::selected", self._appearance_changed)
        self._appearance_changed()
        appearance.add(self._action_row("Apply Appearance", self._apply_appearance))
        appearance.add(self._action_row("Reset Appearance", self._reset_appearance))
        self.basic_status = self._status_label()
        appearance.add(self.basic_status)
        self.basic.add(appearance)
        self._build_maintenance(maintenance_widgets or {})
        gate = Adw.PreferencesGroup(title="Advanced Settings", description="Protected by a local six-digit PIN.")
        self.pin = Adw.PasswordEntryRow(title="Six-Digit PIN")
        gate.add(self.pin)
        self.pin_status = Gtk.Label(label="", xalign=0, wrap=True)
        gate.add(self.pin_status)
        gate.add(self._action_row("Unlock Advanced Settings", self._unlock))
        self.advanced.add(gate)
        self.advanced_group = Adw.PreferencesGroup(title="Advanced")
        self.advanced_group.set_visible(False)
        self.probe_metadata = Adw.SwitchRow(title="Read Media Details", subtitle="Use ffprobe to read technical metadata.")
        self.probe_metadata.set_active(bool(settings.data.get("probe_metadata", True)))
        self.probe_metadata.add_suffix(self._reset_button(lambda: self.probe_metadata.set_active(True)))
        self.advanced_group.add(self.probe_metadata)
        self.advanced_pin = Adw.PasswordEntryRow(title="New Six-Digit PIN")
        self.advanced_group.add(self.advanced_pin)
        self.advanced_group.add(self._action_row("Apply Advanced Settings", self._apply_advanced))
        self.advanced_group.add(self._action_row("Reset Advanced Settings", self._reset_advanced))
        self.advanced.add(self.advanced_group)
        self.probe_metadata.connect("notify::active", self._advanced_changed)
        self.advanced_pin.connect("changed", self._advanced_changed)

    def _switcher_visibility_changed(self, *_args: object) -> None:
        self.switcher_bar.set_reveal(self.switcher.get_title_visible())

    def add_settings_section(self, page: Gtk.Widget, name: str, title: str, icon: str) -> None:
        """Add a section to both wide and compact Settings navigation."""
        self.sections.add_titled_with_icon(page, name, title, icon)

    def set_visible_page(self, page: Gtk.Widget) -> None:
        self.sections.set_visible_child(page)

    def get_visible_page(self) -> Gtk.Widget | None:
        return self.sections.get_visible_child()

    def _build_maintenance(self, widgets: dict[str, Gtk.Widget]) -> None:
        self.maintenance_group = Adw.PreferencesGroup(title=SETTINGS_GROUPS["maintenance"])
        self.maintenance.add(self.maintenance_group)
        for key in ("scan", "status", "metadata", "details"):
            if key in widgets:
                self.maintenance_group.add(widgets[key])
        organization = Adw.PreferencesGroup(title=SETTINGS_GROUPS["organization"], description=(
            "Review proposed file changes before applying them. Undo uses the recorded operation history."))
        for key in ("organize", "migrate_cartoons", "undo", "organization_status"):
            if key in widgets:
                organization.add(widgets[key])
        self.maintenance.add(organization)
        history = Adw.PreferencesGroup(title="Operation History",
                                       description="Review or undo a recorded operation, including one interrupted when Seru closed.")
        self.history_list = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE)
        self.history_list.add_css_class("boxed-list")
        history.add(self.history_list)
        history.add(self._action_row("Refresh History", self.refresh_history))
        self.maintenance.add(history)

    def set_library_context(self, library: str) -> None:
        self.maintenance_group.set_description(
            f"Scan Library checks watched and unwatched folders for {library}. "
            "Organize Files uses its primary watched folder. "
            "Match Titles and Update Details cover all libraries.")

    def refresh_history(self, *_args: object) -> None:
        if self._history_loading:
            return
        self._history_loading = True
        def work() -> None:
            try:
                paths = sorted((path for pattern in ("organization-*", "migration-*", "mark-watched-*")
                                for path in self.operations_path.glob(pattern) if path.is_file()),
                               key=lambda path: path.name, reverse=True)[:20] if self.operations_path else []
                error = None
            except OSError as problem:
                paths, error = [], str(problem)
            GLib.idle_add(self._show_history, paths, error)
        threading.Thread(target=work, name="SeruOperationHistory", daemon=True).start()

    def _show_history(self, paths: list[Path], error: str | None) -> bool:
        self._history_loading = False
        while child := self.history_list.get_first_child():
            self.history_list.remove(child)
        if not paths:
            self.history_list.append(Adw.ActionRow(
                title="History unavailable" if error else "No organization history",
                subtitle=error or "Completed and partial operations will appear here.", use_markup=False))
        for path in paths:
            try:
                parts = path.stem.split("-")
                stamp = datetime.strptime(parts[1] + parts[2], "%Y%m%d%H%M%S")
                if path.name.startswith("migration-"):
                    prefix = "Cartoons Migration"
                elif path.name.startswith("mark-watched-"):
                    prefix = "Mark as Watched"
                else:
                    prefix = "Organization"
                title = prefix + " · " + stamp.strftime("%b %d, %Y at %H:%M")
            except (ValueError, IndexError):
                title = "Organization"
            row = Adw.ActionRow(title=title, subtitle="Latest operation" if str(path) ==
                               self.settings.data.get("last_organization_manifest") else "Operation record",
                               use_markup=False)
            row.set_tooltip_text(str(path))
            if self.on_recover_operation is not None:
                recover = Gtk.Button(label="Review Undo…", valign=Gtk.Align.CENTER)
                recover.connect("clicked", lambda _button, record=path: self.on_recover_operation(record))
                row.add_suffix(recover)
            self.history_list.append(row)
        return GLib.SOURCE_REMOVE

    def _appearance_changed(self, *_args: object) -> None:
        family = self.font_families[min(self.font.get_selected(), len(self.font_families) - 1)]
        attributes = Pango.AttrList()
        attributes.insert(Pango.attr_family_new(family.family))
        self.font_preview.set_attributes(attributes)
        theme = ("system", "light", "dark")[min(self.theme.get_selected(), 2)]
        pending = (family.key != self.settings.data.get("font", DEFAULT_FONT_KEY)
                   or theme != self.settings.data.get("theme", "system"))
        self.appearance_note.set_label("You have unapplied appearance changes." if pending
                                       else "Appearance is up to date.")
        if hasattr(self, "basic_status"):
            self.basic_status.set_label("Appearance has unapplied changes." if pending else "")

    @staticmethod
    def _status_label() -> Gtk.Label:
        label = Gtk.Label(xalign=0, wrap=True, margin_start=12, margin_end=12,
                          margin_top=6, margin_bottom=6)
        label.add_css_class("dim-label")
        return label

    @staticmethod
    def _reset_button(callback: object) -> Gtk.Button:
        button = Gtk.Button(label="Reset", tooltip_text=ACTIONS["reset"], valign=Gtk.Align.CENTER)
        button.connect("clicked", lambda _button: callback())
        return button

    @staticmethod
    def _action_row(title: str, callback: object) -> Adw.ActionRow:
        row = Adw.ActionRow(title=title, activatable=True)
        row.add_suffix(Gtk.Image.new_from_icon_name("go-next-symbolic"))
        row.connect("activated", callback)
        return row

    def _locations_changed(self, *_args: object) -> None:
        self.library_status.set_label("Library paths have unapplied changes.")

    def _storage_changed(self, *_args: object) -> None:
        self.storage_status.set_label("Storage has unapplied changes.")

    def _profile_changed(self, *_args: object) -> None:
        pending = (self.name.get_text().strip() != self.settings.data.get("display_name", "") or
                   self.library_name.get_text().strip() != self.settings.data.get("library_name", ""))
        self.profile_status.set_label("Profile has unapplied changes." if pending else "")

    def _behavior_changed(self, *_args: object) -> None:
        pending = (self.watch.get_active() != bool(self.settings.data.get("watch_changes", True)) or
                   self.startup.get_active() != bool(self.settings.data.get("scan_on_startup", True)))
        self.behavior_status.set_label("Behavior has unapplied changes." if pending else "")

    def _advanced_changed(self, *_args: object) -> None:
        pending = (self.probe_metadata.get_active() != bool(self.settings.data.get("probe_metadata", True))
                   or bool(self.advanced_pin.get_text().strip()))
        self.pin_status.set_label("Advanced settings have unapplied changes." if pending else "")

    def _apply_locations(self, *_args: object) -> None:
        previous = copy.deepcopy(self.settings.data)
        try:
            roots: dict[str, list[Path]] = {}
            for kind in LIBRARY_TYPES:
                value = self.rows[kind].get_text().strip()
                roots[kind] = [Path(value).expanduser()] if value else []
            value = self.rows["movies_animated"].get_text().strip()
            if value:
                roots["movies"].append(Path(value).expanduser())
            for kind, paths in roots.items():
                for path in paths:
                    if path.exists() and not path.is_dir():
                        raise ValueError(f"{path} is not a folder")
                self.settings.set_library_paths(kind, paths)
            value = self.rows["unwatched"].get_text().strip()
            self.settings.set_unwatched_folder(Path(value) if value else None)
            self.settings.save()
        except (OSError, ValueError, RuntimeError) as error:
            self.settings.data.clear()
            self.settings.data.update(previous)
            self.library_status.set_label(str(error))
            return
        self.on_saved("libraries")
        self.library_status.set_label("Library locations applied.")

    def _choose_folder(self, _button: Gtk.Button, kind: str) -> None:
        label = {"movies_animated": "Animated Movies", "unwatched": "Unwatched",
                 "theatre_root": "Theatre Root"}.get(
            kind) or LIBRARY_LABELS[kind]
        chooser = Gtk.FileChooserNative(title=f"Choose {label} folder",
                                        action=Gtk.FileChooserAction.SELECT_FOLDER)
        chooser.set_transient_for(self.parent_window)
        def response(dialog: Gtk.FileChooserNative, response_id: int) -> None:
            if response_id == Gtk.ResponseType.ACCEPT:
                selected = dialog.get_file()
                if selected and selected.get_path():
                    row = self.theatre_root_row if kind == "theatre_root" else self.rows[kind]
                    row.set_text(selected.get_path())
            dialog.destroy()
        chooser.connect("response", response)
        chooser.show()

    def _apply_storage(self, *_args: object) -> None:
        previous = copy.deepcopy(self.settings.data)
        try:
            value = self.theatre_root_row.get_text().strip()
            self.settings.set_theatre_root(Path(value) if value else None)
            self.settings.save()
        except (OSError, ValueError, RuntimeError) as error:
            self.settings.data.clear()
            self.settings.data.update(previous)
            self.storage_status.set_label(f"Could not apply storage settings: {error}")
            return
        self.theatre_root_row.set_text(str(self.settings.data.get("theatre_root") or ""))
        root = self.settings.theatre_root()
        self.storage_status.set_label(
            f"Storage settings applied. Statistics will measure {root}." if root else
            "Storage settings applied. Choose an Unwatched Folder to infer the Theatre Root.")
        self.on_saved("storage")

    def _apply_profile(self, *_args: object) -> bool:
        previous = copy.deepcopy(self.settings.data)
        self.settings.data["display_name"] = self.name.get_text().strip()
        self.settings.data["library_name"] = self.library_name.get_text().strip()
        try:
            self.settings.save()
        except OSError as error:
            self.settings.data.clear()
            self.settings.data.update(previous)
            self.profile_status.set_label(f"Could not save profile: {error}")
            return False
        self.on_saved("profile")
        self.profile_status.set_label("Profile applied.")
        return True

    def _reset_profile(self, *_args: object) -> None:
        self.name.set_text("")
        self.library_name.set_text("")
        if self._apply_profile():
            self.profile_status.set_label("Profile reset.")

    def _reset_locations(self, *_args: object) -> None:
        for row in self.rows.values():
            row.set_text("")
        self.library_status.set_label("Paths cleared. Select Apply Libraries to save these changes.")

    def _apply_behavior(self, *_args: object) -> bool:
        previous = copy.deepcopy(self.settings.data)
        self.settings.data["watch_changes"] = self.watch.get_active()
        self.settings.data["scan_on_startup"] = self.startup.get_active()
        try:
            self.settings.save()
        except OSError as error:
            self.settings.data.clear()
            self.settings.data.update(previous)
            self.behavior_status.set_label(f"Could not save behavior: {error}")
            return False
        self.on_saved("behavior")
        self.behavior_status.set_label("Behavior applied.")
        return True

    def _reset_behavior(self, *_args: object) -> None:
        self.watch.set_active(True)
        self.startup.set_active(True)
        if self._apply_behavior():
            self.behavior_status.set_label("Behavior reset.")

    def _apply_appearance(self, *_args: object) -> None:
        previous = copy.deepcopy(self.settings.data)
        choice = min(self.theme.get_selected(), 2)
        self.settings.data["theme"] = ("system", "light", "dark")[choice]
        self.settings.data["font"] = self.font_families[
            min(self.font.get_selected(), len(self.font_families) - 1)].key
        try:
            self.settings.save()
        except OSError as error:
            self.settings.data.clear()
            self.settings.data.update(previous)
            self.basic_status.set_label(f"Could not save appearance: {error}")
            return
        errors = apply_appearance(self.settings.data)
        self.on_saved("appearance")
        self._appearance_changed()
        self.basic_status.set_label("Appearance applied." if not errors else
                                   "Appearance applied with font fallback: " + "; ".join(errors))

    def _reset_appearance(self, *_args: object) -> None:
        self.theme.set_selected(0)
        self.font.set_selected(0)
        self._apply_appearance()

    def _unlock(self, *_args: object) -> None:
        pin = self.pin.get_text().strip()
        if not (pin.isascii() and pin.isdigit() and len(pin) == 6):
            self.pin_status.set_label("Enter exactly six digits.")
            return
        stored = self.settings.data.get("advanced_pin_hash", "")
        if stored and not _pin_matches(pin, stored):
            self.pin_status.set_label("That PIN did not match.")
            return
        if not stored:
            previous = copy.deepcopy(self.settings.data)
            self.settings.data["advanced_pin_hash"] = _pin_hash(pin)
            try:
                self.settings.save()
            except OSError as error:
                self.settings.data.clear()
                self.settings.data.update(previous)
                self.pin_status.set_label(f"Could not save PIN: {error}")
                return
        self.advanced_group.set_visible(True)
        self.pin_status.set_label("Advanced settings unlocked for this session.")

    def _apply_advanced(self, *_args: object) -> None:
        pin = self.advanced_pin.get_text().strip()
        if pin and not (pin.isascii() and pin.isdigit() and len(pin) == 6):
            self.pin_status.set_label("A new PIN must contain exactly six digits.")
            return
        previous = copy.deepcopy(self.settings.data)
        if pin:
            self.settings.data["advanced_pin_hash"] = _pin_hash(pin)
        self.settings.data["probe_metadata"] = self.probe_metadata.get_active()
        try:
            self.settings.save()
        except OSError as error:
            self.settings.data.clear()
            self.settings.data.update(previous)
            self.pin_status.set_label(f"Could not save advanced settings: {error}")
            return
        self.on_saved("advanced")
        self.advanced_pin.set_text("")
        self.pin_status.set_label("Advanced settings applied.")

    def _reset_advanced(self, *_args: object) -> None:
        previous = copy.deepcopy(self.settings.data)
        self.settings.data["advanced_pin_hash"] = ""
        self.settings.data["probe_metadata"] = True
        try:
            self.settings.save()
        except OSError as error:
            self.settings.data.clear()
            self.settings.data.update(previous)
            self.pin_status.set_label(f"Could not reset advanced settings: {error}")
            return
        self.probe_metadata.set_active(True)
        self.advanced_pin.set_text("")
        self.on_saved("advanced")
        self.pin_status.set_label("Advanced settings reset. Choose a new PIN when you unlock them.")

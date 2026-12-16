"""File-level queue for media the scanner could not confidently classify."""
from __future__ import annotations

from pathlib import Path

import gi
gi.require_version("Adw", "1")
from gi.repository import Adw, GLib, Gtk

from ..database.repository import LibraryRepository
from ..database.corrections import save_file_correction, saved_file_corrections
from ..config.settings import LIBRARY_LABELS
from ..library.scanner import LibraryScanner
from .library_background import run_in_pool


class ScanReviewPage(Gtk.Box):
    def __init__(self, database_path: Path, on_changed=None) -> None:
        super().__init__(orientation=Gtk.Orientation.VERTICAL)
        self.database_path = database_path
        self.on_changed = on_changed
        self.count_label = Gtk.Label(xalign=0, margin_top=18, margin_bottom=8,
                                     margin_start=18, margin_end=18)
        self.count_label.add_css_class("dim-label")
        self.append(self.count_label)
        self.stack = Gtk.Stack(vexpand=True)
        self.list_box = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE)
        self.list_box.add_css_class("boxed-list")
        clamp = Adw.Clamp(maximum_size=960, tightening_threshold=600)
        clamp.set_child(self.list_box)
        self.stack.add_named(Gtk.ScrolledWindow(vexpand=True, child=clamp), "results")
        self.stack.add_named(Adw.StatusPage(
            icon_name="emblem-ok-symbolic", title="Nothing needs review",
            description="Files that Seru cannot parse confidently will appear here after a scan.",
        ), "empty")
        self.append(self.stack)

    def reload(self) -> None:
        while child := self.list_box.get_first_child():
            self.list_box.remove(child)
        repository = LibraryRepository(self.database_path)
        try:
            issues = repository.list_scan_issues()
            for issue in issues:
                identity = repository.connection.execute(
                    "SELECT device_id,inode,file_size,modified_ns FROM media_files WHERE media_file_id=?",
                    (issue["media_file_id"],),
                ).fetchone()
                issue["expected_identity"] = tuple(identity) if identity else None
            saved = saved_file_corrections(repository)
        finally:
            repository.close()

        if not issues and not saved:
            self.count_label.set_label("No files to review")
            self.stack.set_visible_child_name("empty")
            return

        self.count_label.set_label(f"{len(issues)} file{'s' if len(issues) != 1 else ''} need review · {len(saved)} saved correction{'s' if len(saved) != 1 else ''}")
        self.stack.set_visible_child_name("results")
        for issue in issues + saved:
            library = LIBRARY_LABELS.get(issue["library_type"], issue["library_type"].title())
            title = str(issue["candidate_title"])
            if issue["issue_kind"] == "episode":
                if issue["episode_number"] is not None:
                    title += f" · Episode {issue['episode_number']:03d}"
                else:
                    title += " · Episode number unknown"
            path = str(Path(str(issue["root_path"])) / str(issue["relative_path"]))
            details = f"{library} · {path} · {issue['reason']}"
            row = Adw.ActionRow(title=title, subtitle=details, use_markup=False)
            button = Gtk.Button(label="Edit…" if issue.get("reason") == "Saved correction" else "Correct…", valign=Gtk.Align.CENTER)
            button.connect("clicked", lambda _button, selected=issue: self._correct(selected))
            row.add_suffix(button)
            self.list_box.append(row)

    def _correct(self, issue: dict[str, object]) -> None:
        self.correction_dialog = CorrectionDialog(self.database_path, issue, self._corrected)
        self.correction_dialog.present(self)

    def _corrected(self) -> None:
        self.reload()
        if self.on_changed:
            self.on_changed()


class CorrectionDialog(Adw.Dialog):
    """Let the user describe one reviewed file without moving or guessing it."""
    def __init__(self, database_path: Path, issue: dict[str, object], on_saved) -> None:
        super().__init__(title="Correct File", content_width=600, content_height=600)
        self.database_path, self.issue, self.on_saved = database_path, issue, on_saved
        body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12,
                       margin_start=18, margin_end=18, margin_top=12, margin_bottom=18)
        path = Path(str(issue["root_path"])) / str(issue["relative_path"])
        body.append(Gtk.Label(label=f"{path}\n\nOnly this file will be corrected. Other files and title associations stay unchanged; the file will not be moved or assigned to another library.",
                              wrap=True, selectable=True, xalign=0))
        group = Adw.PreferencesGroup()
        self.title_entry = Adw.EntryRow(title="Title")
        candidate = str(issue["candidate_title"])
        self.title_entry.set_text("" if candidate == "Unknown / Needs Review" else candidate)
        group.add(self.title_entry)
        self.kind = Adw.ComboRow(title="File Type", model=Gtk.StringList.new(["Episode", "Movie"]))
        self.kind.set_selected(1 if issue["issue_kind"] == "movie" or issue["library_type"] == "movies" else 0)
        self.kind.set_sensitive(issue["library_type"] != "movies")
        group.add(self.kind)
        self.season = Adw.EntryRow(title="Season (optional)")
        self.episode = Adw.EntryRow(title="Episode")
        self.episode_end = Adw.EntryRow(title="Last episode (optional)")
        for entry, key in ((self.season, "season_number"), (self.episode, "episode_number"),
                           (self.episode_end, "episode_end_number")):
            entry.set_input_purpose(Gtk.InputPurpose.DIGITS)
            if issue[key] is not None:
                entry.set_text(str(issue[key]))
            group.add(entry)
        self.kind.connect("notify::selected", self._kind_changed)
        self._kind_changed()
        body.append(group)
        self.status = Gtk.Label(label="", wrap=True, xalign=0)
        body.append(self.status)
        self.save_button = Gtk.Button(label="Save Correction", halign=Gtk.Align.END)
        self.save_button.add_css_class("suggested-action")
        self.save_button.connect("clicked", self._save)
        body.append(self.save_button)
        scroll = Gtk.ScrolledWindow(vexpand=True, hscrollbar_policy=Gtk.PolicyType.NEVER, child=body)
        view = Adw.ToolbarView(content=scroll)
        view.add_top_bar(Adw.HeaderBar())
        self.set_child(view)

    def _kind_changed(self, *_args) -> None:
        is_episode = self.kind.get_selected() == 0
        for entry in (self.season, self.episode, self.episode_end):
            entry.set_sensitive(is_episode)

    @staticmethod
    def _number(entry: Adw.EntryRow) -> int | None:
        text = entry.get_text().strip()
        if not text:
            return None
        if not text.isascii() or not text.isdigit():
            raise ValueError("Use whole numbers for season and episode fields.")
        return int(text)

    def _save(self, *_args) -> None:
        try:
            is_episode = self.kind.get_selected() == 0
            values = {"title": self.title_entry.get_text(), "item_kind": "episode" if is_episode else "movie",
                      "season_number": self._number(self.season) if is_episode else None,
                      "episode_number": self._number(self.episode) if is_episode else None,
                      "episode_end_number": self._number(self.episode_end) if is_episode else None}
        except ValueError as error:
            self.status.set_label(str(error))
            return
        self.save_button.set_sensitive(False)
        self.status.set_label("Saving correction…")
        issue = self.issue
        expected_file = (str(Path(str(issue["root_path"])).resolve()), str(issue["relative_path"]),
                         issue["expected_identity"])
        def work():
            repository = None
            saved = False
            try:
                repository = LibraryRepository(self.database_path)
                root, location_id, library_type = save_file_correction(
                    repository, int(issue["media_file_id"]), expected_file=expected_file, **values)
                saved = True
                result = LibraryScanner(repository, root, location_id, library_type, probe_metadata=False).refresh_paths(
                    {root / str(issue["relative_path"])})
                if result.errors or not result.scanned:
                    return (False, "Correction saved, but the file could not be refreshed. Scan the library again.")
                return (True, "")
            except Exception as error:
                message = f"Correction saved, but refresh failed: {error}" if saved else str(error)
                return (False, message)
            finally:
                if repository:
                    repository.close()
        run_in_pool(work, self._saved, "File correction")

    def _saved(self, result: tuple[bool, str]) -> None:
        self.save_button.set_sensitive(True)
        if not result[0]:
            self.status.set_label(result[1])
            return
        self.on_saved()
        self.close()

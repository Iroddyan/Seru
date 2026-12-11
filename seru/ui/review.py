"""File-level queue for media the scanner could not confidently classify."""
from __future__ import annotations

from pathlib import Path

import gi
gi.require_version("Adw", "1")
from gi.repository import Adw, GLib, Gtk

from ..database.repository import LibraryRepository
from ..config.settings import LIBRARY_LABELS


class ScanReviewPage(Gtk.Box):
    def __init__(self, database_path: Path) -> None:
        super().__init__(orientation=Gtk.Orientation.VERTICAL)
        self.database_path = database_path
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
        finally:
            repository.close()

        if not issues:
            self.count_label.set_label("No files to review")
            self.stack.set_visible_child_name("empty")
            return

        self.count_label.set_label(f"{len(issues)} file{'s' if len(issues) != 1 else ''} need review")
        self.stack.set_visible_child_name("results")
        for issue in issues:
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
            self.list_box.append(row)

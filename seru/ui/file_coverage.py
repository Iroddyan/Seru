"""Display indexed anime coverage without conflating it with viewing progress."""
from __future__ import annotations

from ..database.coverage import FileCoverage, number_ranges
from .library_gi import Adw, Gtk


class FileCoverageDialog(Adw.Dialog):
    def __init__(self, title: str, coverage: FileCoverage) -> None:
        super().__init__(title="Library File Coverage", content_width=600, content_height=500)
        body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=14,
                       margin_top=18, margin_bottom=18, margin_start=18, margin_end=18)
        heading = Gtk.Label(label=title, xalign=0, wrap=True)
        heading.add_css_class("title-2")
        body.append(heading)
        total = len(coverage.present) + len(coverage.missing)
        body.append(Gtk.Label(label=f"{len(coverage.present)} of {total} curated canon episodes indexed",
                              xalign=0, wrap=True))
        body.append(Gtk.Label(label="Both Watched and Unwatched folders are included. "
                              "This describes indexed library files, not viewing progress.",
                              xalign=0, wrap=True))
        if coverage.uncertain_files:
            body.append(Gtk.Label(label=f"{coverage.uncertain_files} file(s) have uncertain or season-relative "
                                  "numbering and were not counted; apparent gaps may be incomplete.",
                                  xalign=0, wrap=True))
        for label, values in (("Indexed canon episodes", coverage.present),
                              ("Not identified in indexed files", coverage.missing)):
            heading = Gtk.Label(label=label, xalign=0)
            heading.add_css_class("heading")
            body.append(heading)
            body.append(Gtk.Label(label=number_ranges(values), xalign=0, wrap=True, selectable=True))
        scroll = Gtk.ScrolledWindow(hscrollbar_policy=Gtk.PolicyType.NEVER,
                                    vscrollbar_policy=Gtk.PolicyType.AUTOMATIC, child=body)
        toolbar = Adw.ToolbarView(content=scroll)
        toolbar.add_top_bar(Adw.HeaderBar())
        self.set_child(toolbar)

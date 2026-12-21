"""Episode details and per-title coverage preferences."""
from __future__ import annotations

import sqlite3

from ..metadata.episode_coverage import MODES, Policy, number_ranges
from .library_gi import Adw, Gtk


class FileCoverageDialog(Adw.Dialog):
    def __init__(self, title, report, library, on_save):
        super().__init__(title="Episode Coverage", content_width=570, content_height=590)
        body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12,
                       margin_top=18, margin_bottom=18, margin_start=18, margin_end=18)

        def line(text, style=None, selectable=False):
            label = Gtk.Label(label=text, xalign=0, wrap=True, selectable=selectable)
            if style:
                label.add_css_class(style)
            body.append(label)
            return label

        line(title, "title-2")
        line(report.summary, "heading")
        if report.verified and report.total:
            body.append(Gtk.ProgressBar(fraction=1 - report.missing / report.total))
        line(f"{MODES[report.mode]} · {report.note}", "dim-label")
        if report.mode in ("canon", "custom") and report.units and report.units[0].verified:
            line(f"{report.excluded:,} intentionally excluded from the numbered run.")
        if report.mixed:
            line(f"Mixed episodes included · {number_ranges(report.mixed)}", "dim-label")
        if report.uncertain:
            line(f"{report.uncertain} file(s) or numbering conflicts need review. "
                 "Check season-relative numbering before treating gaps as missing.", "warning")
        for unit in report.units:
            line(unit.label, "heading")
            if unit.verified:
                label = "canon episodes indexed" if report.mode == "canon" else "required episodes indexed"
                line(f"{len(unit.present):,} of {unit.total:,} {label}")
            if report.mode == "canon" and unit.verified:
                line("Indexed canon episodes", "dim-label")
            else:
                line("Indexed episodes", "dim-label")
            line(number_ranges(unit.present), selectable=True)
            if unit.missing:
                line("Not identified in indexed files" if report.uncertain else "Missing episodes", "warning")
                line(number_ranges(unit.missing), selectable=True)
        if report.stories:
            line("Indexed by story unit", "heading")
            for name, numbers in report.stories:
                line(f"{name} · {numbers}", selectable=True)
        line("Watched and Unwatched folders are combined. This shows indexed files, not viewing progress. "
             "OVAs, specials and movies are excluded.", "dim-label")
        body.append(Gtk.Separator())
        line("Coverage for this title", "heading")
        modes = [m for m in MODES if library == "anime" or m in ("default", "custom", report.policy.mode)]
        self.mode = Gtk.DropDown.new_from_strings([MODES[m] for m in modes])
        self.mode.set_selected(modes.index(report.policy.mode))
        self.mode.update_property([Gtk.AccessibleProperty.LABEL], ["Coverage policy"])
        body.append(self.mode)
        if library == "anime":
            line("The default includes canon and mixed episodes. One Piece and Bleach also include filler.",
                 "dim-label")
        custom = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        custom.append(Gtk.Label(label="List all required episodes, including mixed episodes. "
                                "Use 1–25, 27 or separate seasons with S1=1–12 | S2=1–4.",
                                wrap=True, xalign=0))
        self.entry = Gtk.Entry(text=report.policy.ranges, max_length=2000)
        self.entry.update_property([Gtk.AccessibleProperty.LABEL], ["Required episode ranges"])
        custom.append(self.entry)
        self.ongoing = Gtk.CheckButton(label="Ongoing series · ranges cover released episodes only",
                                       active=bool(report.policy.ongoing))
        custom.append(self.ongoing)
        body.append(custom)
        self.error = line("", "error")
        self.save = Gtk.Button(label="Apply", halign=Gtk.Align.END)
        self.save.add_css_class("suggested-action")
        body.append(self.save)

        def changed(*_):
            custom.set_visible(modes[self.mode.get_selected()] == "custom")
            self.error.set_visible(False)

        def save(*_):
            try:
                on_save(Policy(modes[self.mode.get_selected()], self.entry.get_text().strip(),
                               self.ongoing.get_active()))
            except (ValueError, OSError, sqlite3.Error) as error:
                self.error.set_label(str(error))
                self.error.set_visible(True)
                return
            self.close()

        changed()
        self.mode.connect("notify::selected", changed)
        self.save.connect("clicked", save)
        scroll = Gtk.ScrolledWindow(hscrollbar_policy=Gtk.PolicyType.NEVER,
                                    vscrollbar_policy=Gtk.PolicyType.AUTOMATIC, child=body)
        toolbar = Adw.ToolbarView(content=scroll)
        toolbar.add_top_bar(Adw.HeaderBar())
        self.set_child(toolbar)

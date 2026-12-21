"""Shared Home and detail title treatment with a readable text fallback."""
from __future__ import annotations

from ..metadata.title_logos import load_title_logo
from .library_background import run_in_daemon_thread
from .library_gi import Gtk


def logo_source(source, backdrop, kind):
    if source and source["provider"] == "tmdb" and str(source["provider_id"]).isdigit():
        return ("movie" if kind == "movie" else "tv", int(source["provider_id"]))
    if backdrop and backdrop["tmdb_kind"] in {"tv", "movie"} and backdrop["tmdb_id"]:
        return backdrop["tmdb_kind"], int(backdrop["tmdb_id"])
    return None


class TitleHeading(Gtk.Stack):
    def __init__(self, label):
        super().__init__(height_request=72, halign=Gtk.Align.START, hhomogeneous=False)
        self.label = label
        self.logo = Gtk.Picture(content_fit=Gtk.ContentFit.CONTAIN, can_shrink=True)
        self.frame = Gtk.Overlay(child=Gtk.Box(), height_request=72, valign=Gtk.Align.CENTER)
        self.frame.add_overlay(self.logo)
        self.add_child(label)
        self.add_child(self.frame)
        self._source = None
        self.connect("map", self._load)
        self._requested = False

    def set_source(self, source):
        if self._source == source:
            return
        self._source = source
        self._requested = False
        self.set_visible_child(self.label)
        self.logo.set_paintable(None)
        self.logo.remove_css_class("feature-dark-logo")
        self._load()

    def _load(self, *_args):
        if not self._source or self._requested or not self.get_mapped():
            return
        source = self._source
        self._requested = True

        def ready(result):
            if self._source != source:
                return
            image, dark = result
            width = min(380, round(72 * image.get_width() / image.get_height()))
            self.frame.set_size_request(width, 72)
            self.logo.set_paintable(image)
            if dark:
                self.logo.add_css_class("feature-dark-logo")
            self.set_visible_child(self.frame)

        run_in_daemon_thread(lambda: load_title_logo(*source), ready, "Title logo")

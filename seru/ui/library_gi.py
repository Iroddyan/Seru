"""GObject-introspection imports, with versions pinned in one place."""
import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Gdk", "4.0")
gi.require_version("GdkPixbuf", "2.0")
gi.require_version("Adw", "1")
gi.require_version("Pango", "1.0")
gi.require_version("Graphene", "1.0")

from gi.repository import Adw, Gdk, GdkPixbuf, Gio, GLib, GObject, Graphene, Gtk, Pango  # noqa: E402

__all__ = ["Adw", "GLib", "Gdk", "GdkPixbuf", "Gio", "GObject", "Graphene", "Gtk", "Pango"]

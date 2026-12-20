"""The app's identity, creator credits and local license information."""
from __future__ import annotations

from pathlib import Path

import gi
gi.require_version("Adw", "1")
from gi.repository import Adw, Gtk


_ROOT = Path(__file__).resolve().parents[2]
_LICENSES = (
    ("Seru application", "GPL-3.0-or-later", (_ROOT / "LICENSE", Path("/usr/share/licenses/seru/LICENSE"))),
    ("Cantarell font", "SIL Open Font License 1.1", (_ROOT / "assets/fonts/Cantarell/OFL.txt",)),
    ("Dosis font", "SIL Open Font License 1.1", (_ROOT / "assets/fonts/Dosis/OFL.txt",)),
    ("Comic Relief font", "SIL Open Font License 1.1", (_ROOT / "assets/fonts/Comic_Relief/OFL.txt",)),
    ("Ubuntu font", "Ubuntu Font Licence 1.0", (_ROOT / "assets/fonts/Ubuntu/UFL.txt",)),
)

_CREDITS = (
    ("Primary Coding Assistant", "OpenAI Codex (GPT-6.1 Terra • Ultra & GPT-6 Luna • Extra High)"),
    ("Secondary Coding Assistant", "Claude 5.5 • High"),
    ("UI & Design Assistance", "Claude 5.5 • High"),
    ("Secondary Assistant", "Gemini • Hydrogen & Helium"),
)


def _license_text(paths: tuple[Path, ...]) -> str:
    """Read an available bundled license without using the network."""
    for path in paths:
        try:
            return path.read_text(encoding="utf-8")
        except (OSError, UnicodeError):
            continue
    return "License text is not available in this installation."


class AboutPage(Adw.PreferencesPage):
    """A separate Settings page for Seru and the people and tools behind it."""

    def __init__(self) -> None:
        super().__init__(title="About", icon_name="help-about-symbolic")
        identity = Adw.PreferencesGroup()
        introduction = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8,
                               halign=Gtk.Align.CENTER, margin_top=12, margin_bottom=12)
        self.logo = Gtk.Image.new_from_file(str(_ROOT / "seru-icon.svg"))
        self.logo.set_pixel_size(80)
        self.logo.update_property([Gtk.AccessibleProperty.LABEL], ["Seru logo"])
        introduction.append(self.logo)
        name = Gtk.Label(label="Seru")
        name.add_css_class("title-1")
        introduction.append(name)
        description = Gtk.Label(label="A native GNOME application for local media libraries.",
                                wrap=True, justify=Gtk.Justification.CENTER)
        description.add_css_class("dim-label")
        introduction.append(description)
        identity.add(introduction)
        self.add(identity)

        # PreferencesGroup headings accept Pango markup.
        creator = Adw.PreferencesGroup(title="Creator &amp; Product Owner")
        self.creator_row = Adw.ActionRow(title="Iroddyan Waykins", use_markup=False)
        creator.add(self.creator_row)
        self.email_link = Gtk.LinkButton.new_with_label("mailto:iroddyan@gmail.com", "iroddyan@gmail.com")
        self.email_link.set_valign(Gtk.Align.CENTER)
        email_row = Adw.ActionRow(title="Email", use_markup=False)
        email_row.add_suffix(self.email_link)
        creator.add(email_row)
        self.github_link = Gtk.LinkButton.new_with_label("https://github.com/Iroddyan", "GitHub")
        self.github_link.set_valign(Gtk.Align.CENTER)
        github_row = Adw.ActionRow(title="GitHub", use_markup=False)
        github_row.add_suffix(self.github_link)
        creator.add(github_row)
        self.add(creator)

        credits = Adw.PreferencesGroup(title="AI Assistance")
        self.credit_rows: list[Adw.ActionRow] = []
        for role, assistant in _CREDITS:
            # Set use-markup before the text so ampersands are always literal.
            row = Adw.ActionRow(use_markup=False)
            row.set_title(role)
            row.set_subtitle(assistant)
            row.set_subtitle_lines(0)
            credits.add(row)
            self.credit_rows.append(row)
        self.add(credits)

        licenses = Adw.PreferencesGroup(title="Licenses", description="View the license texts included with Seru.")
        self.license_buttons: list[Gtk.Button] = []
        self._license_window: Gtk.Window | None = None
        for component, name, paths in _LICENSES:
            row = Adw.ActionRow(title=component, subtitle=name, use_markup=False)
            button = Gtk.Button(label="View", valign=Gtk.Align.CENTER,
                                tooltip_text=f"View {component} license")
            button.update_property([Gtk.AccessibleProperty.LABEL], [f"View {component} license"])
            button.connect("clicked", self._show_license, component, paths)
            row.add_suffix(button)
            licenses.add(row)
            self.license_buttons.append(button)
        self.add(licenses)

    def _show_license(self, _button: Gtk.Button, component: str, paths: tuple[Path, ...]) -> None:
        if self._license_window is not None:
            self._license_window.destroy()
        root = self.get_root()
        window = Gtk.Window(title=f"{component} license", default_width=720, default_height=560)
        if isinstance(root, Gtk.Window):
            window.set_transient_for(root)
        scroll = Gtk.ScrolledWindow(vexpand=True, hexpand=True)
        text = Gtk.TextView(editable=False, cursor_visible=False, wrap_mode=Gtk.WrapMode.WORD_CHAR,
                            left_margin=16, right_margin=16, top_margin=16, bottom_margin=16)
        text.get_buffer().set_text(_license_text(paths))
        scroll.set_child(text)
        window.set_child(scroll)
        self._license_window = window
        window.present()

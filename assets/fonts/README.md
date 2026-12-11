# Bundled Fonts

M1 prepared the following unmodified fonts. M2 loads them into Seru's Pango font
map and adds the Appearance selector, preview, Apply, and reset controls. Fonts
are not installed system-wide; system fonts remain available for missing glyphs.

| Choice | Family name | Included weights/styles | License |
| --- | --- | --- | --- |
| Cantarell (default) | Cantarell | Regular, italic, bold, bold italic | [SIL OFL 1.1](Cantarell/OFL.txt) |
| Dosis | Dosis | Regular, medium, semibold, bold | [SIL OFL 1.1](Dosis/OFL.txt) |
| Ubuntu | Ubuntu | Regular, italic, medium, medium italic, bold, bold italic | [Ubuntu Font Licence 1.0](Ubuntu/UFL.txt) |
| Comic Relief | Comic Relief | Regular, bold | [SIL OFL 1.1](Comic_Relief/OFL.txt) |

`catalog.json` is the asset manifest. It records family identifiers, real family
names, face weights/styles, license paths, source-archive hash, and face/license
SHA-256 hashes. `seru.presentation.fonts.bundled_fonts()` exposes the paths used by
`seru.ui.appearance.register_fonts()`.
Each embedded family name was checked with Fontconfig during preparation.

The user supplied `Cantarell,Comic_Relief,Dosis,Ubuntu.zip`. It is retained locally
and ignored by Git; selected fonts and full license texts are versioned instead.
All extracted files retain their original bytes and names. Dosis uses selected
static weights without also shipping its variable font. Missing styles may be
synthesized by the platform; fallback fonts must continue to cover Japanese and
other glyphs absent from these families. M2 verified all four families,
regular/bold loading, Japanese fallback, persisted selection, and increased text
scaling, and visually inspected their previews. The app-wide provider changes
only the family, leaving font sizes and scaling to the existing controls.

Bundled loading uses [Pango's application-font API](https://docs.gtk.org/Pango/method.FontMap.add_font_file.html),
available since Pango 1.56. If loading fails, Seru logs the problem and retains
normal font fallback; Apply Appearance also reports the issue in Settings.

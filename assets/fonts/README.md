# Bundled Fonts

M1 prepares the following unmodified fonts for app-local use. M2 will register
them in Seru's process and add the Appearance selector. No system-wide font
installation or font-cache mutation is required by this preparation.

| Choice | Family name | Included weights/styles | License |
| --- | --- | --- | --- |
| Cantarell (default) | Cantarell | Regular, italic, bold, bold italic | [SIL OFL 1.1](Cantarell/OFL.txt) |
| Dosis | Dosis | Regular, medium, semibold, bold | [SIL OFL 1.1](Dosis/OFL.txt) |
| Ubuntu | Ubuntu | Regular, italic, medium, medium italic, bold, bold italic | [Ubuntu Font Licence 1.0](Ubuntu/UFL.txt) |
| Comic Relief | Comic Relief | Regular, bold | [SIL OFL 1.1](Comic_Relief/OFL.txt) |

`catalog.json` is the asset manifest. It records family identifiers, real family
names, face weights/styles, license paths, source-archive hash, and face/license
SHA-256 hashes. `seru.presentation.fonts.bundled_fonts()` exposes paths for M2.
Each embedded family name was checked with Fontconfig during preparation.

The user supplied `Cantarell,Comic_Relief,Dosis,Ubuntu.zip`. It is retained locally
and ignored by Git; selected fonts and full license texts are versioned instead.
All extracted files retain their original bytes and names. Dosis uses selected
static weights without also shipping its variable font. Missing styles may be
synthesized by the platform; fallback fonts must continue to cover Japanese and
other glyphs absent from these families. Family/style selection, actual rendering,
text scaling, and fallback behavior are to be checked during M2.

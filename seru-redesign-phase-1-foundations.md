# Seru Redesign, Phase 1: Foundations

Design track **D1**. Written December 16, 2026 against the handoff bundle (Commit-022 plus the playback-progress work).
Phases 2 and 3 depend on this one. Do not start them first.

## Goal

Make the interface consistent and legible **without changing navigation or page layout**. This phase fixes the visible defects, collapses the color system to a few meanings, and gives the library its own name. Most of the visible polish in the whole redesign comes from this phase.

## Read this first

- Seru is the **app name**. "Iroddyan Cinematic Universe (ICU)" is the user's **personal library name**. It currently ships hardcoded in `window.py` as the header brand label. The repository is public, so that string must leave the source (task 1.9).
- The design track is separate from milestones M5 to M7 (organization safety, library migration, Years and stabilization). Nothing here touches scanning, schema, organization or file moves.
- The reviewer saw only the files in the handoff bundle: `ui/window.py`, `home.py`, `library_cards.py`, `library_detail.py`, `library_style.py`, `library_widgets.py`, `watching.py`, `watched_library.py`, `downloads_library.py`, `studios.py`, `genres.py`, `rankings.py`, `personal_favorites.py`, `appearance.py`, `database/progress.py`, `database/schema.py`, plus the docs. Anything outside that list (for example `library/summary.py`, `presentation/wording.py`, the Statistics page) must be read from the repository before editing. Where this brief names a symbol it did not see, it says so.

## Ground rules (same in all three phases)

- Native GTK4 and libadwaita only. GTK CSS has no backdrop blur, so do not design anything that needs it.
- Target hardware is i5-4590, 8 GB RAM, Intel HD 4600. Keep slow work off the GTK main thread. Do not decode artwork larger than its display size.
- Respect the existing contracts in `docs/DESIGN_FOUNDATIONS.md`: `TitleCardData`, `facts` versus `details`, artwork variants, the wording table, the capitalization rule (title-style for destinations, buttons and menu items; sentence-style for prose, status and counts).
- The four bundled fonts (Cantarell default, Dosis, Ubuntu, Comic Relief) are a shipped decision. Do not add a family. Check every change under all four, and at 150% text size.
- Follow the repository workflow: `Commit-NNN: <description>` continuing the latest number, small reviewable commits, and update `README.md` and `SERU_PRODUCT_PLAN.md` to record design track D1 as planned, then implemented, then verified (kept separate).
- Never touch media files, live settings or live databases in tests. Use temporary fixtures.

## Design principles for this track

1. **Posters carry the color.** Chrome stays quiet.
2. **Each color means one thing.**
   - Accent (the system accent): interaction, selection, primary action, progress.
   - Gold: merit. Ratings, Personal Favorites rank, Top Rated rank.
   - Warning: needs attention (Review, errors).
   - Charts get their own categorical palette (Phase 3). They do not borrow accent or gold.
3. **Follow the system accent.** Do not hardcode the app's accent. The user wants purple, and GNOME Settings → Appearance offers a purple accent. Once the hardcoded oranges are gone, the whole app follows whatever accent is chosen.
4. **One metadata separator:** the middle dot (` · `). Remove pipe separators in titles' metadata lines.

## Tasks

### 1.0 Inventory (no code change)

Run `grep -rn "CssProvider\|load_from_string\|load_from_data" seru/ui/` and list every embedded stylesheet in the commit message. The bundle shows at least these: `window.py` (sidebar), `home.py`, `library_style.py`, `studios.py`, `personal_favorites.py`, `downloads_library.py`, `library_cards.py` (`_install_compact_card_css`). Also grep for hex literals: `grep -rnE "#[0-9a-fA-F]{6}" seru/ui/`.

### 1.1 Token stylesheet

Create `seru/ui/theme.py` that installs one provider at startup, before any page builds, using `@define-color` tokens. Required tokens:

| Token | Value | Used for |
| --- | --- | --- |
| `seru_gold` | one gold, for example `#e5a50a` | ratings, Personal Favorites rank, Top Rated rank |
| `seru_gold_fg` | dark text for gold fills | the "elite" rank chip |
| `seru_scrim_*` | black or window-bg alphas | hero scrims (keep existing values) |

Everything else must use libadwaita names (`@accent_bg_color`, `@accent_fg_color`, `@accent_color`, `@warning_bg_color`, `@card_bg_color`, `@window_fg_color`, `@headerbar_bg_color`).

Replace each hardcoded color as follows:

| Where | Currently | Becomes |
| --- | --- | --- |
| `library_style.py` `.hero-watch-button` (+ `:hover`) | `#f47521`, `#ff842f`, dark text | `@accent_bg_color` / `@accent_fg_color`; use the libadwaita `suggested-action` styling if simpler |
| `library_style.py` `.episode-progress progress` | `#f47521` | `@accent_bg_color` |
| `library_style.py` `.poster-card.rating-highlight`, `.rating-selected-label` | `#f47521` | `@accent_bg_color` / `@accent_color` |
| `library_style.py` `.ranking-position`, `.personal-rank > link` | `@accent_color` | `@seru_gold` |
| `library_cards.py` rating label (CSS class `accent`) | system accent | `@seru_gold` via a new class, for example `.poster-rating` |
| `personal_favorites.py` border `#d9ad45`, gradient `#f7dc8a` to `#cf9d2e`, text `#2a1e00` | hardcoded gold | `@seru_gold` and `@seru_gold_fg` (a gradient is optional; keep it only if it still reads well) |
| `home.py` `.home-seg-4` `#e5a50a` | amber chart segment | leave for Phase 3, which replaces the chart palette; add a `TODO(D3)` |
| `downloads_library.py` `.in-library` | `alpha(@accent_bg_color, 0.35)` | keep the accent tint (it is a status badge); wording changes in 1.6 |

**Acceptance**
- A test scans `seru/ui/*.py` CSS strings and fails on any `#rrggbb` literal outside `theme.py` and the documented chart exception.
- With the GNOME accent set to purple and then to yellow, buttons, progress and selection follow it while ratings and ranks stay gold.
- Dark and light system themes both look correct (check contrast of gold on both).

### 1.2 Watching card structure

Currently `WatchingPage._fill` builds a vertical box of `poster_card(...)` plus separate library label, progress label, progress bar and a `Remove` button, all *outside* the card button. That is why the library tag and the button float below the gray card block, and why cards of different height leave the buttons staggered.

- Add an optional keyword-only `progress` argument (fraction 0 to 1, default `None`) to the shared `poster_card` in `library_cards.py`. When given, draw a 3 px progress bar overlaid on the **bottom edge of the artwork**. Other callers must be unchanged. The reviewer did not read `poster_card`'s body, so confirm how the artwork frame is built before choosing the overlay approach.
- Keep the library label ("Anime") and the progress text as dim caption rows, but inside the same visual container as the card, not as loose siblings.
- Remove the always-visible `Remove` button from **available** cards. Removal stays reachable through the existing card menu (secondary click, Menu key, Shift+F10) which M4 already provides. Add a small `⋯` menu button on the card (shown on hover and keyboard focus) so mouse users can find it.
- **Unavailable** entries have no title ID and no card menu, so they keep visible `Relink Title…` and `Remove` controls, grouped inside their own card.
- After removing, show an `Adw.Toast` with an Undo only if the repository can re-add the entry **with its original added date**. If it cannot, skip Undo and keep removal direct. Do not change the schema in this phase.
- Keep the busy-state guard (`_busy_ids`) and the failure message behavior.

**Acceptance:** no loose siblings under any Watching card; no persistent button row; the progress bar is on the poster; keyboard removal still works; a display-backed test covers card menu removal and the unavailable-card controls.

### 1.3 Browse-card metadata

`TitleCardData` exposes `facts` (year, kind, counts) and `details` (adds storage). Disk size is administrative information and should not appear on browse surfaces.

- Use `facts` only on: Watching, Top Rated, Home Recently Added, Home Recently Opened, Personal Favorites tiles, genre, studio and year results.
- Keep `details` (with storage) on: Unwatched cards, Home Largest Titles, and any surface where storage is the point.
- Where cards in one grid row still differ in height because of wrapped metadata, make the row cells equal height (for example homogeneous `Gtk.FlowBox` children or a shared minimum footer height). Do **not** switch to hard truncation: M3 decided that metadata wraps and honors larger text sizes.

**Acceptance:** screenshots of Watching, Top Rated and a library grid at normal and 150% text size show aligned card bottoms; the M3 text-scaling tests still pass.

### 1.4 Detail-page fixes (`library_detail.py`, `library_style.py`)

1. **Add to Watching contrast.** `watching_button` is packed into the header with no background and becomes unreadable on bright backdrops (for example The Shawshank Redemption). Give it the same treatment as `.show-detail-control` (solid `alpha(@window_bg_color, 0.86)` background) or a stronger dedicated class. Check the back and favorite buttons too. Test against a bright, a dark and a missing backdrop.
2. **Duplicate original title.** Hide the original-title line when it equals the title after case-folding and normalizing whitespace and punctuation. Put the comparison in a small pure function with unit tests (examples: "Ludwig" and "Ludwig"; "The Shawshank Redemption" twice).
3. **Genre chips.** `_build_tag_bar` renders all genres as links inside **one** pill joined by pipes. Render each genre as its own chip, still clickable, wrapping on narrow widths. Apply the same to the studio row. Keep accessible names.

**Acceptance:** all three verified visually; the pure function has tests.

### 1.5 Header activity indicator (`window.py`)

`activity_label` permanently shows "Library Activity". Change the idle state to an **icon-only** flat button (pick a symbolic icon that exists in the installed theme; verify with `Gtk.IconTheme.has_icon`) with a tooltip carrying the last result. Busy: spinner plus short label ("Updating Library…", as today). Error: keep the `error` style and visible label. The button still opens Settings → Library. Keep one constant accessible name.

**Acceptance:** idle, busy and error states checked; keyboard activation works.

### 1.6 Wording and counts

- `.in-library` badge text "In library" becomes **"Also in Watched"** (add it to `presentation/wording.py`; the vocabulary table is the contract).
- Unwatched cards show the count twice (`2013 · 195 episodes` then `S1-S4 | 195 Episodes`). The second line comes from `summary.show_line` / `movie_line` in `library/summary.py` (not in the bundle). Drop the trailing "| N Episodes" when N equals the count already shown, use ` · ` as the separator, and use lowercase "episodes" in counts per the capitalization rule.
- Add unit tests for the line builder (full range, partial seasons, comma ranges such as `S3 | Episodes 1-15, 17-24`, a single episode).

### 1.7 Sidebar icons

Statistics and Top Rated share `view-list-symbolic`. Give each its own, checked against the installed theme. Suggested candidates: Top Rated `view-list-ordered-symbolic`, Statistics `utilities-system-monitor-symbolic`. Verify availability at runtime and fall back to a bundled SVG under `assets/` if needed.

### 1.8 Hero Watch/Resume button

`.hero-watch-button` exists but was not visible in the review screenshots (no saved progress yet). Confirm where it is shown, and verify its new accent styling in the progress-present state, using a fixture with saved progress.

### 1.9 Library name versus app name

- Add a **Library name** field under Settings → Basic → Profile, stored in settings (suggested key `library_name`). Follow exactly how `display_name` is read, saved, applied and reset, including the existing independent Apply/reset behavior.
- Header: show the library name when set; otherwise show **Seru**. Remove the hardcoded string from `window.py`.
- The Gtk window title (Overview, Alt-Tab) stays **Seru**. Verify that `set_title` is not using the library name.
- Do **not** hardcode "Iroddyan Cinematic Universe (ICU)" anywhere in the repository. The user will type it into the new field once.
- Optional: an optional "Name your library" field on first-run setup.
- Settings copy that says "Seru lists them under Unwatched" is correct and stays.

**Acceptance:** tests for set, unset (falls back to "Seru"), empty string, very long name (ellipsized, as the current label is), and persistence through the existing Settings class.

## Out of scope for Phase 1

Navigation structure, page headers, search behavior, Home layout, Statistics, Studios and Genres pages, Settings dialog layout, episode tile contents, genre normalization, synopsis support, anything touching schema or scanning.

## Verification checklist

- Existing suite passes (122 tests at last report), plus the new tests above.
- Display-backed tests run under `GSK_RENDERER=gl GSETTINGS_BACKEND=memory`.
- Screenshots (temporary fixtures only): Watching, Top Rated, one library grid, one Unwatched grid, one series detail, one movie detail on a bright backdrop, header in idle/busy/error. Each in dark and light, with all four fonts, at 100% and 150% text.
- README and product plan updated; D1 status recorded as implemented, with verification stated separately.

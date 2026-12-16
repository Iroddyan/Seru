# Seru Redesign, Phase 2: Structure

Design track **D2**. Written December 16, 2026. **Requires Phase 1 (D1) to be merged first**, because it relies on the color tokens, the shared card changes and the library-name setting.

**Status:** Implemented for Commit-028 / v2.8. Settings was delivered early in Commit-027; D2 includes the remaining structure changes below. Home's existing fixed layout at 150% text remains D3 work, and Years retains placeholder content.

**Verification:** 198 tests passed with display-backed checks and temporary data. Screenshot matrices cover both themes, four bundled fonts, short windows at 150%, and detail/directory content at 100%. The updated M2 tests retain restored-selection, keyboard and short-sidebar coverage for the new navigation. No live data was changed; live-library validation remains pending.

## Goal

Fix the information architecture: one navigation model, a real header on every page, a Watched/Unwatched switch instead of duplicated sidebar groups, search that works everywhere, and detail pages with a clear primary action. This phase **changes navigation you finished in M2**. Several M2 tests will need deliberate updates (task 2.2).

## Read this first

- Seru is the app name. The header shows the user's library name (D1 task 1.9), falling back to "Seru".
- The reviewer saw only the files in the handoff bundle (`ui/window.py`, `home.py`, `library_cards.py`, `library_detail.py`, `library_style.py`, `library_widgets.py`, `watching.py`, `watched_library.py`, `downloads_library.py`, `studios.py`, `genres.py`, `rankings.py`, `personal_favorites.py`, `appearance.py`, database `progress.py`/`schema.py`, and the docs). Not seen, and must be read before editing: `library/summary.py`, `presentation/wording.py`, `tag_results.py`, the Statistics page, the Settings dialog implementation, and the repository query layer.
- Same ground rules as Phase 1: native GTK4/libadwaita, no blur, four bundled fonts only, check 150% text, `Commit-NNN` style, update README and product plan, no live data in tests, nothing here touches scanning, schema or file moves.

## Facts the design depends on

- **Watched and Unwatched are folder sides, not a property of a title.** A title can exist on both (the "Also in Watched" badge). The Unwatched card is file-centric (episode ranges, quality, size) while the Watched card is catalog-centric. Therefore they **cannot** be merged into one list with filter chips. They stay two views; only the way you reach them changes.
- `window.py` already tracks the active side in `self.folder_filter` (`"watched"` or `"downloads"`), and `on_open(title_id, side)` already carries a side. A switch is therefore not a new concept.
- Current sidebar: 19 rows (Home, Watching, Personal Favorites, two expanders with four children each, Studios, Genres, Years, Top Rated, Statistics, Settings), plus a hidden Review row.

## Target navigation

```
Home
Watching
Personal Favorites
────────────
Anime
TV Shows
Movies
Cartoons
────────────
Studios
Genres
Years
Top Rated
Statistics
(Review, when items need it or saved corrections exist, with its badge)
────────────
⚙ Settings   (selectable in-window page)
```

13 selectable rows instead of 19, including Settings as a page. Review remains conditional.

## Tasks

### 2.1 Shared page header

Create a `PageHeader` widget (title, optional subtitle or count line, optional trailing actions) and use it on **every** destination. Watching and Top Rated already have ad hoc versions; copy that look.

- Library pages: title is the library ("Anime"), subtitle is the count ("84 titles").
- Studios, Genres, Years, Statistics, Personal Favorites, Review: same pattern.
- Sort and Favorites controls from the library pages move into the header's trailing area.
- The **Favorites** control is currently a plain button with no visible on/off state. Make it a `Gtk.ToggleButton` with a pressed state.

**Acceptance:** every page shows what it is at a glance; the same widget class is used everywhere (no per-page title labels left).

### 2.2 Sidebar and the Watched | Unwatched switch

- Replace the two expanders (`watched_expander`, `downloads_expander`, and the parallel `library_navigation` / `download_navigation` list boxes with their `_syncing_*` flags) with **one** list of four library rows.
- On each library page, put a two-option switch in the page header: **Watched** and **Unwatched**. Use a linked pair of toggle buttons (the project minimum is libadwaita 1, so do not rely on `Adw.ToggleGroup`, which needs a newer version). If counts are cheap to get, show them in the labels, for example "Watched 84 · Unwatched 42". Otherwise omit them.
- Remember the last chosen side per library type, and keep the default Watched.
- Deep links keep working: opening a title from Home, Watching, favorites or search selects the correct library row **and** the correct side.
- Migrate the stored "last selection" setting: an old value of (library kind, side) maps onto the new structure without losing the restored selection.
- Keep the Review row and its badge.
- Keep the short-window behavior: the sidebar still scrolls and does not impose a minimum height.

**M2 tests to update on purpose (do not delete them):** restored selection, keyboard traversal, short scrollable sidebar. Describe each change in the commit message.

**Acceptance:** all previous destinations are reachable; side switch preserves scroll position per side if practical; keyboard users can reach the switch and the four rows; no duplicate row labels remain in the sidebar.

### 2.3 Settings page

**Updated request, delivered in Commit-027:** Settings is an in-window page and participates in navigation selection. This supersedes the earlier proposal for a non-selectable footer button that opened a dialog. Preserve the existing Settings sections, keyboard access and the "open Settings to section" calls used by the header activity button.

### 2.4 Search on every page

Today the header search is hidden on Home, Top Rated and Statistics, and library-scoped elsewhere.

- Show the search entry on every page. Add Ctrl+F and `/` to focus it (check for conflicts with existing shortcuts first).
- On pages with their own list (library pages, Watching, Studios, Genres) keep the current scoped filtering.
- On pages without one (Home, Top Rated, Statistics, Personal Favorites), typing opens a results view across all libraries, reusing the existing results page (`TagResultsPage`-style grid) rather than building a new one.
- This is the **riskiest task** in the phase because search routing depends on `active_view` and `_on_search_changed`, which the reviewer only partly read. If it grows, split it into its own commit and ship it last.

### 2.5 Detail pages

1. **Primary action in the hero.** Always show one accent-styled button: **Resume** (with the item, for example "Resume S2 E5") when an available incomplete item has saved progress, otherwise **Play** (first unwatched or first available item). Add to Watching and Favorite remain secondary controls. Reuse the existing resume logic and `.hero-watch-button` (restyled in D1).
2. **Movie pages.** For a single-file movie, drop the lone episode-style tile. Play comes from the hero button, and the technical facts go on one facts line ("1080p · HEVC · AAC · 2h 23m"). Keep tiles when there are several files or versions.
3. **Episode tiles.**
   - Make the whole tile activatable if it is not already (the play button is only `min-width: 26px`). Keep the button as a visual cue.
   - The technical chips (`720p HEVC AAC 24m`) repeat on every tile. Show the dominant video/audio specification once in the hero meta line, and show a chip on a tile **only when it differs** from the title's dominant value. Duration stays on the tile.
   - `.episode-chip` uses `font-size: 9px`, below a readable minimum. Raise any chip that remains to at least 11px.
   - Do not add per-episode watched state. The database stores one progress record per title; this phase must not imply otherwise.
4. Season selector, hero scrim and artwork rules stay as in `docs/DETAIL_PAGES.md`. Reconcile any intentional change with that document.

### 2.6 Unwatched page parity

With page headers and the switch in place, check that the Unwatched grid uses the same header, sort and Favorites control as Watched, and that the "Also in Watched" badge (D1) sits cleanly in the wide card without breaking its fixed width.

### 2.7 Studios page

- Default sort becomes **Title Count** (descending). Keep Name as an option.
- Add a **Hide Single-Title Studios** toggle, **on by default**, with a visible line such as "Showing 41 of 370". The user can turn it off. The default-on recommendation was adopted for D2 under the user's instruction to make review decisions and report them.
- **Logo plate:** TMDB logos are a mix of black, white and colored PNGs, so one fixed plate color cannot work. When `_cached_logo` caches a logo, compute its alpha-weighted mean luminance once (GdkPixbuf is acceptable) and store it beside the file. Choose a **light plate** for dark logos and a **dark plate** for light logos; use the light plate when unsure. Compute it off the main thread. Plate colors come from tokens in `theme.py`.
- Studios with no logo: a compact text-only tile (name and count), without the empty logo well or initials block. This also makes the grid denser.

### 2.8 Genres page

- Show a title count on each tile and sort by count by default, with an alphabetical option.
- The icons currently render dark on a dark tile. Make them legible: if they are plain SVG strokes, make them recolorable (`currentColor` / symbolic) or apply an icon filter; verify visually in dark and light themes.
- **Do not** merge duplicate genres here (Action / Action & Adventure; Sci-Fi / Sci-Fi & Fantasy / Science Fiction; War / War & Politics). That is data normalization, parked for after M5 (listed in Phase 3).

### 2.9 Settings → Libraries rows (lower priority; do last)

Currently six rows each show a pencil, **Reset** and **Choose…**. Change to: the path (or "Not set" for an unconfigured library, which today reads like a disabled row), a **Choose…** button, and an overflow menu with Edit Path and Reset (Reset enabled only when the value differs from its default). Remove empty side gutters from the page content. Keep the independent Apply/reset behavior.

## Out of scope for Phase 2

Home layout, the Continue hero, Statistics content, genre normalization, synopsis support, next-episode logic, schema changes, scanning, organization, anything under M5 to M7.

## Verification checklist

- The full suite passes, with the M2 navigation tests updated (not removed) and new tests for: side persistence per library type, deep-link side selection, last-selection migration, Settings page selection, search focus shortcuts, and the dominant-spec logic for episode chips (pure function with unit tests: all same, one outlier, mixed).
- Display-backed tests under `GSK_RENDERER=gl GSETTINGS_BACKEND=memory`, including a short window (about 1120×520) at 150% text.
- Screenshots on temporary fixtures: all sidebar destinations, both sides of one library, a series detail with and without saved progress, a movie detail, Studios (with light and dark logos), Genres, Settings → Libraries. Dark and light, four fonts.
- README and product plan updated, D2 recorded as implemented and verified separately.

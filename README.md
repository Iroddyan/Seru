# セル / Seru

Current version: **v2.8** (Commit-028).

Seru is a native GNOME desktop app for browsing, organizing, and opening local media in Celluloid. It supports Anime, TV Shows, Movies, and Cartoons. Animated Movies is a separate folder within the Movies library.

Core browsing and indexing use local files and cached data. Optional online services provide artwork, matches, ratings, and other details.

## Current status

Original reviewed baseline: **Commit-017** (`62b529b`); M1–M4 were subsequently implemented through Commit-022. Status updated **December 16, 2026**.

Implemented areas include first-run setup, configurable library roots, Watched Library and Downloads & Unwatched views, search, sorting, Home, title details, episode thumbnails, genres, studios, ratings-based rankings, statistics, starred favorites, an editable Personal Favorites ranking, and a user-managed Watching page.

Seru launches Celluloid, records launches, and captures playback progress for monitored sessions while Seru remains open. It supports incremental scanning, startup reconciliation, event-driven monitoring while open, optional metadata sync, an in-window Settings page with Basic, Library and PIN-gated Advanced sections, and organization preview/confirmation/manifests/undo. The media index and durable user database are separate.

Known gaps include the Release Years placeholder, cross-library migration integration, and further responsiveness work. Playback in Celluloid outside Seru, or after Seru closes, is not tracked. Features present in the source still require complete interaction validation.

The baseline review passed 18 tests, database integrity checks, and imports of all 30 UI modules. Reconciliation against temporary database copies matched 5,838 real media files without new probes, errors, or stale removals. This is a dated verification snapshot, not a permanent collection size or performance guarantee.

## Current planning cycle

[SERU_PRODUCT_PLAN.md](SERU_PRODUCT_PLAN.md) records detailed requirements, recommendations, implementation order, and acceptance criteria. Update both documents as work proceeds, distinguishing planned, implemented, and verified behavior.

| Area | Direction | Status |
| --- | --- | --- |
| Watching | A persistent list the user manages | Implemented and verified in M4 |
| Playback progress | Capture an observed item and position, show it in Watching, and resume an available incomplete item | Implemented; see playback progress below |
| Naming | Concise Apple-style names and action labels throughout the interface | Applied to navigation, Settings, and commands in M2 |
| Movie cards | Show `Movie` for one film; retain meaningful multi-film/mixed-title counts | Implemented and verified in M3 |
| Release years | Show the release year on every title-card surface | Implemented and verified in M3 |
| Artwork | Equal padding on all four sides, or edge-to-edge artwork | Implemented and verified in M3 |
| Animation folders | Cartoon series → Cartoons; non-Anime animated films → Animated Movies; preserve Watched/Unwatched placement; Anime stays in Anime | Confirmed; reviewed migration pending |
| Fonts | Cantarell by default; Dosis, Ubuntu, and Comic Relief selectable in Settings | Implemented and verified in M2 |
| Navigation | One row per library with a Watched/Unwatched switch; shared page headers and in-window Settings | M2 foundation; D2 structure applied |

M1 through M5 are implemented. Fonts, navigation, Settings maintenance controls,
shared title-card rules, and the user-managed Watching list are active.
Media migration remains planned.

### Milestones

| Milestone | Focus | Status |
| --- | --- | --- |
| M1 — Design Foundations | Naming, shared card rules, release-year handling, artwork variants, font preparation | Implemented and verified |
| M2 — Appearance and Navigation | Font selection, sidebar alignment, maintenance controls in Settings | Implemented and verified |
| M3 — Consistent Title Cards | Release years, Movie labels, and artwork spacing on every card surface | Implemented and verified |
| M4 — Watching | Durable user-managed collection, page, filters, and add/remove actions | Implemented and verified |
| M5 — Safe Organization | Parser routing, overwrite prevention, recovery, undo, and file corrections | Implemented; cross-library integration remains M6 |
| M6 — Library Organization | Reviewed Cartoon/animated-film migration and optional Mark as Watched workflow | Planned |
| M7 — Browsing and Stabilization | Years page and agreed data-storage, availability, performance, and accessibility improvements | Planned |

M6 depends on M5 for safe file operations and on M4 for any Watching completion workflow. Suggested additions remain recommendations until agreed. Deliver each future D or M phase in its own commit and push; update both documents with implementation and validation progress.

### Settings page

Settings now opens inside the main Seru window as a selectable destination. Basic, Library and Advanced remain separate sections; Library Activity opens the Library section directly, and maintenance dialogs use the main window. The Settings page conversion was delivered ahead of the remaining D2 redesign.

Verification: **165 tests passed** with display-backed GTK checks and temporary data. The Settings checks include navigation and focused activation, activity shortcuts, applying library locations, background refresh, and scrolling the Basic and Library sections in a short window at 150% text size. No live settings, media or databases were changed during validation.

### D1 — Redesign Foundations

D1 is implemented: shared colors follow the application accent, rankings use theme-aware gold, Watching cards show progress on artwork and use an accessible overflow action, and browse cards omit storage details except where storage is the point. Detail controls, metadata chips, library naming, activity status and sidebar icons have been refined. Watching membership and file placement remain unchanged. Remove is direct: the existing repository cannot restore a removed entry with its original identity and date, so an inaccurate Undo is not offered.

Verification: 131 automated tests passed, including display-backed GTK tests using temporary data. Fixture screenshots cover light and dark, four bundled fonts, 100% and 150% text size, and the requested page and activity states. A token-override test checks two accent colors without modifying desktop settings; switching the real GNOME accent and exercising the changes with the user's live library remain unverified.

### D2 — Structure

- The sidebar has one entry per library. Its page header provides Watched/Unwatched controls, Sort and a pressed-state Favorites toggle. Each library remembers its last side, older selections migrate, and opening a title selects its actual library and available side. Both sides retain their separate card layouts and scroll state.
- Shared page headers identify destinations, including Settings and the Years placeholder. Search remains available throughout the app: library, Watching, Studios and Genres filter locally; other pages open title results across all libraries. Ctrl+F and `/` focus search, while `/` remains editable text inside fields. Search queries use a separate worker from optional artwork work, and stale results are ignored.
- Title details offer Play or an item-labelled Resume action. Single-file movies use the hero action and a technical facts line; other files retain fully activatable tiles. Common specs appear once, outliers stay on tiles, and completion is not inferred for individual episodes.
- Studios and Genres default to title-count order with a Name option. Hide Single-Title Studios starts on and can be switched off. Studios use cached luminance to choose logo plates or compact text-only cards; genre icons follow the theme without merging genre names.
- Settings library rows show the path or Not set, Choose…, and an overflow menu for Edit Path and Reset. Edits retain the existing independent Apply behavior. Settings remains an in-window page.

Home's existing fixed layout still requires a wider window at 150% text and belongs to D3. The Years destination still has placeholder content; D2 supplies its shared header. The new structure has not been exercised against the user's live library.

D2 verification: **198 tests passed**, including display-backed GTK checks using temporary data. Coverage includes remembered/migrated library sides, deep links, keyboard and search routing, stale queries, Favorites parity, dominant media specifications, hero playback actions, movie layouts, directory counts and artwork tokens. Fixture screenshots were inspected in both themes and all four fonts; changed destination layouts were checked at 1120×520 with 150% text, and detail/directory content also at 100%. No live media, settings or databases were modified.

### M1 delivery

- Added a [design reference and card-surface inventory](docs/DESIGN_FOUNDATIONS.md), with settled wording for M2 and explicit M3 adoption points.
- Added GTK-independent presentation contracts for title identity, cached release-year resolution/provenance, distinct item counts, optional ratings/favorites, and artwork variants. Existing count/size formatting reuses the shared helpers without changing its output.
- Defined `Year Unknown` for missing years, portrait 2:3 and wide 16:9 artwork, edge-to-edge defaults, and equal four-sided insets.
- Prepared 16 unmodified font faces across all four families, preserving full licenses and recording integrity hashes. Embedded family names were verified with Fontconfig.
- Added automated checks for metadata failures and precedence, stable identities, count compatibility, artwork rules, and packaged font/license integrity. Font activation and selection were delivered in M2; shared card rendering was delivered in M3.

M1 verification: **34 tests passed**, all **30 UI modules imported**, and the new card contract accepted **259 existing cached title records** through a read-only check. The year resolver returned 257 provider years and two explicit unknowns. No live media, settings, or databases were modified.

### M2 delivery

- Cantarell is the default. Settings → Basic → Appearance offers all four bundled families, a sample preview, pending-change feedback, Apply, and reset. Changes persist and apply to existing/new windows without restarting Seru or installing fonts system-wide.
- The sidebar uses consistent top/left alignment, row spacing, and scrollable groups. Short windows no longer inherit the minimum height of hidden pages, and startup preserves the restored library selection.
- Scan Library, Match Titles, Update Details, Organize Files…, and Undo Organization… now live under Settings → Library, outside the Advanced PIN. That page includes session results and recent operation records, and explains each action's scope.
- A compact header activity indicator opens Library settings. It shows ongoing work and errors even while Settings is closed. Title/artwork matching and detail updates can be cancelled after the current title; scans and file moves do not claim mid-operation cancellation.
- Profile and appearance saves do not trigger scans or sync. Behavior changes refresh monitoring without starting a scan; library-location changes reconcile the affected configuration. Advanced probe preferences apply on a subsequent scan.
- Canonical names such as Watched, Unwatched, Studios, Years, Top Rated, and Compare Titles are applied. Card metadata and artwork changes were delivered in M3.

M2 verification: **47 tests passed**, including **13 display-backed integration tests** using temporary settings/databases/media and mocked network workers. Checks cover all fonts, regular/bold loading, Japanese fallback, persistence/reset, failed saves, independent preferences, cancellation, activity/errors, operation history, an actual fixture scan, initial selection, keyboard access, and a short scrollable sidebar. Font previews and maintenance layouts were rendered and visually inspected, including increased text scaling. No live library data or settings were changed during verification.

### M3 delivery

- Every current title-card surface uses the shared release year, with `Year Unknown` when no reliable year is available. Existing manual provider matches take precedence over automatic matches; cached provider data precedes the index and an unambiguous filename year. Browsing stays offline.
- Single-film titles show `Movie`, including Anime films. Distinct multi-film and mixed episode/film counts remain meaningful; duplicate encodings and copies on both sides do not inflate film counts.
- Home rows/random picks, Watched and Unwatched, Favorites and Personal Favorites, Top Rated, comparisons, and filtered/search results share these rules. Missing ranked titles and unmatched dropped entries show explicit unknown/unavailable facts without invented identities.
- Poster cards share one renderer. Artwork keeps its aspect ratio and placeholder size; posters and backdrops are edge to edge or use equal image-well insets. Unwatched retains episode ranges, quality, size, and availability information.
- Years have a dedicated line on compact portrait/backdrop cards. Metadata wraps within fixed card widths, and card text honors larger system text sizes. Detail heroes and episode thumbnails retain their existing layouts.

M3 verification: **60 tests passed**, including **19 display-backed interface cases**. Populated fixtures were rendered and inspected at normal and 150% text size with long/Japanese titles, missing artwork, mixed content, inset backdrops, and comparison choices. A read-only check accepted **259 existing titles** (257 cached provider years, two unknowns), plus Home/favorites/ranking records. Validation used temporary app fixtures and did not modify live settings, databases, or media. The dedicated Years page and year-correction controls remain scheduled for M7.

### M4 delivery

- Watching sits directly after Home. Add titles through **Add Titles…**, **Add to Watching** on title details, or the card menu (secondary click, Menu key, or Shift+F10). Remove membership from details/card menus or the Watching page; media files stay in place.
- The page reuses shared title cards and provides search, library/availability filters, Recently Added/Title sorting, and clear empty, filtered-empty, loading, error, and unavailable states. The searchable picker covers all indexed libraries and displays up to 200 matches at once.
- Membership is explicit and separate from Favorites, Personal Favorites, launches, and Watched/Unwatched placement. The initial list is empty. Opening titles and moving files between sides do not add or remove membership.
- User database schema 5 stores stable membership IDs, saved title facts, identity aliases, and file associations. The existing migration path backs up an older user database before upgrading it. Index rebuilds and missing roots retain entries and their original added dates; unavailable entries show last-known facts and remain removable.
- Unambiguous moves/renames/reclassification reconnect through unchanged file identity while preserving membership. **Relink Title…** explicitly reconnects unavailable entries after a copy to another filesystem or an ambiguous change. Similar names alone do not merge titles; relinking refuses a title already in another Watching entry.
- Watching page/picker loading, availability checks, and membership writes run outside the interface thread. Search/filter changes use loaded records; stale results are ignored, duplicate actions are guarded, and failed writes preserve membership and restore controls.

M4 verification: **95 tests passed**, including **27 display-backed interface cases** under OpenGL. New coverage includes schema-4 upgrades/backups, explicit/idempotent membership, an actual scanner run, rebuilds with changed index IDs, missing roots, side changes, rename/reclassification, ambiguous hardlinks, explicit relinking/conflicts, stale-ID protection, picker/search/filter/sort behavior, keyboard card actions, failed writes, background availability checks, stale results, and a short window at 150% text size. Populated page/picker/detail/unavailable previews were inspected. A migration check on temporary copies accepted all **259 existing titles**, created the expected upgrade backup, and verified two available test memberships; live database modification times stayed unchanged. No live settings, caches, media, or membership were changed by validation. The file-moving **Mark as Watched…** workflow remains M6 work.

### M5 delivery

- Organization uses the selected library's parser, shows uncertain files even when no changes are proposed, and binds each previewed source to its device, inode, size and modification time. Execution uses Linux's atomic no-replace rename; an occupied destination, changed source, unsupported filesystem or cross-filesystem move is left unchanged and reported.
- A durable per-file operation journal records intent and outcomes. Settings → Library → Operation History exposes records for reviewed undo, including interrupted operations. Undo checks identities and original locations, handles partial success and can be retried; old manifests without sufficient identity evidence require manual review. Failed or partial operations trigger a library rescan.
- Review offers editable per-file title and episode/movie corrections stored in the durable user database. They do not move or reclassify a file into a different library, and only apply to the reviewed file identity. User schema 7 adds the corrections table using the existing pre-upgrade backup path.
- A separately tested whole-title transfer building block can preserve database-backed favorites, Watching, playback progress, launch history and metadata after a verified same-filesystem move and rescan; it rejects conflicts, hardlinks, changed or incomplete title sets, and supports reversal. It is not connected to organization or a migration interface yet.

M6 must wire and validate association transfer and recovery end to end before moving titles across libraries. Ranked Personal Favorites and its history remain separate name/alias-based JSON; a renamed title may lose its link. The index's existing added-date matching uses size and modification time and is not collision-proof. Those gaps must be resolved or explicitly reviewed before migration. File fingerprints are not content hashes and cannot detect content changes that preserve all recorded attributes; safeguards do not make concurrent manipulation of paths during a move safe. No real library migration was performed.

M5 verification: **162 tests passed** with display-backed GTK checks and temporary settings, databases and media. Coverage includes occupied destinations, changed sources, interrupted journal writes and undo, partial outcomes, cross-device refusal, parser routing, corrections and edits, the schema-6 upgrade and backup, and transactional association transfer and reversal. One earlier full run had an intermittent existing short-window Watching test fail; the following full runs passed. No live library, settings, databases or media were modified during validation; the recovery and correction interfaces have automated interaction coverage but were not manually reviewed against the user's library.

### Playback progress

For playback started in Seru, a private Celluloid/mpv connection observes the actual item and playback position while Seru is open. Watching displays the last recorded item and, when duration is known, a progress bar. The title detail page offers **Resume** for an available incomplete item with a saved position. Completion is recorded only when the player reports the file finished; it does not advance to another episode, change Watching membership, or move files. A launch alone is not progress.

The saved item and position live in the durable user database, separately from the rebuildable index. Unambiguous moves on the same filesystem can reconnect by file identity; missing, replaced, cross-filesystem, or ambiguous files are not guessed. A tracking or save failure is reported in the detail page. Progress stops updating when Seru closes, and playback launched elsewhere is not tracked.

Verification on December 16: **122 automated tests passed**, including display-backed GTK tests. An isolated Celluloid 0.30 test with a synthetic file confirmed real position reporting and resume in two simultaneous windows. It did not exercise the user's media or full library. Celluloid's instance-isolation option was tested on 0.30; compatibility with older versions is unverified. An abrupt shutdown can lose the most recent unsaved interval.

## Run locally

Requirements: Python 3, PyGObject, GTK 4.12+, libadwaita 1, Pango 1.56+ for bundled fonts, FFmpeg tools including `ffprobe`, and Celluloid. `requirements.txt` lists the Python binding; the other runtime components are system dependencies.

From the project directory:

```bash
python -m seru
```

`python main.py` is an alternative entry point. First-run setup asks for a local display name and library locations. Configure only the libraries you need; locations remain configurable for removable drives.

Command-line indexing:

```bash
python -m seru.library.scan "/path/to/library" --library-type anime --location-id default
```

Types are `anime`, `tv`, `movies`, and `cartoons`. Reuse the configured location ID for an existing root; do not give the same root a second identity. `SERU_LIBRARY_ROOT` is an Anime fallback for older setups.

### Episode metadata and graphics diagnostics

Episode names from TMDB are optional. A missing show/season (HTTP 404) now leaves local or cached names in place and does not stop other seasons from loading. Missing resources are remembered for one day; successful season names stay fresh for 90 days. Network/authentication/server failures retain stale names without being saved as missing seasons. Cache freshness is tracked per season, and existing caches are read automatically. Cache write failures do not prevent fetched names from appearing.

Ctrl+C exits without a Python traceback and returns status 130.

The `MESA-INTEL` Haswell Vulkan messages are graphics-driver warnings, separate from episode metadata. To test Seru with GTK's OpenGL renderer for this launch:

```bash
GSK_RENDERER=gl python -m seru
```

This launch option leaves system settings and the normal app renderer selection unchanged. GTK documents the available renderer overrides in its [running/debugging guide](https://docs.gtk.org/gtk4/running.html#gsk_renderer).

Runtime follow-up verification: **73 tests passed**, including all **19 interface checks**, with `GSK_RENDERER=gl` and temporary app data. New offline checks reproduce season 404s, partial success, expired/malformed caches, outages/authentication failures, cache write errors, typed HTTP errors, and clean interruption. Live metadata services were mocked; no live settings, databases, media, or caches were changed by these checks.

## Development and validation

```bash
python -m unittest discover -s tests -v
```

Tests use temporary folders and databases. They cover parser regressions, migrations, index rebuilds, and selected multi-library workflows. They do not replace visual and interaction checks. The 27 M2–M4 interface cases skip automatically when no display is available. To run them with an in-memory desktop-settings backend:

```bash
GSETTINGS_BACKEND=memory python -m unittest discover -s tests -v
```

`verify_library.py` is a read-only inventory helper; pass configured roots when its defaults do not match your layout.

| Location | Purpose |
| --- | --- |
| `seru/ui/` | Windows, pages, cards, artwork, and shared interface helpers |
| `seru/library/` | Parsing, scanning, monitoring, summaries, and organization |
| `seru/database/` | Index/user schemas, migrations, and repository queries |
| `seru/metadata/` | Optional metadata, artwork, and episode-title services |
| `seru/media/` | Technical probing and Celluloid launch |
| `seru/config/` | Settings and configured roots |
| `seru/presentation/` | Shared wording, title-card data, year/count/artwork contracts, and font catalog |
| `seru/favorites.py` | Ordered Personal Favorites and editing history |
| `assets/` | Artwork, genre icons, and supplied fonts |
| `tests/` | Regression checks |
| `docs/DETAIL_PAGES.md` | Existing Anime detail-page rules |

## Local data and assets

Seru honors XDG directory variables. Defaults are:

- Settings: `~/.config/seru/settings.json`.
- Rebuildable index: `~/.local/share/seru/index.db`.
- Durable user data: `~/.local/share/seru/user.db` (schema 6 includes Watching membership and playback progress, with identity/file associations).
- Organization manifests: `~/.local/share/seru/operations/`.
- Artwork: `~/.local/share/seru/artwork/`.
- Episode thumbnails and titles: `~/.cache/seru/`.

Personal Favorites and its history currently live in JSON files inside `seru/`. Moving these to the user-data directory with migration and backup is a proposed stabilization task.

Selected faces and licenses are prepared under `assets/fonts/`, with a [catalog and license guide](assets/fonts/README.md). The original `Cantarell,Comic_Relief,Dosis,Ubuntu.zip` is retained locally and ignored by Git. Runtime registration and font selection are implemented in M2.

## Engineering rules

- Media on disk defines existence, paths, and current Watched/Unwatched placement. Keep user-managed Watching membership distinct from placement.
- Scanning never renames, moves, overwrites, or deletes media. File changes need a preview and explicit confirmation.
- Protect destinations at execution time, record partial outcomes durably, reconcile affected roots, and support undo where possible.
- Keep scans, probes, network work, directory walks, and expensive queries off the GTK main thread. Marshal interface updates through GLib.
- Reuse metadata for unchanged files. Isolate per-file errors and send uncertain classifications to review.
- Preserve index entries when roots are unavailable or directory walks are incomplete.
- Preserve favorites, activity, preferences, overrides, corrections, and Watching membership across index rebuilds and moves between libraries.
- Use subprocess argument arrays, never shell strings.
- Preserve Anime parsing regressions: absolute numbering, optional season tokens, forced-movie exceptions, arc/cour grouping, and manual-review exclusions. Renamer-only skip rules must not exclude titles from indexing.
- Keep core browsing and scanning independent of online services.

App ID: `com.iroddyan.Seru`. Target hardware: i5-4590, 8 GB RAM, Intel HD Graphics 4600. Retain native GTK/libadwaita behavior while applying the agreed naming, typography, and layout changes.

## Repository workflow

Repository: [Iroddyan/Seru](https://github.com/Iroddyan/Seru).

Follow the established commit style, continuing the sequence from the latest repository commit: `Commit-NNN: <clear description>`. The version corresponds to the commit number divided into a major number and its final digit: Commit-023 is v2.3, Commit-024 is v2.4, and Commit-134 is v13.4. Update `seru.__version__` and the current version above in each numbered commit. Keep changes reviewable and update the README and product plan whenever implementation status or behavior changes.

Obsolete patches, snapshots, duplicate assets, and one-off scripts are archived outside the project at `/home/iroddyan/Projects/Trash/Seru`. Its `_cleanup-manifest.json` records original paths and verification hashes. Earlier build milestones remain available in Git history.

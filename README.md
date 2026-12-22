# セル / Seru

Current version: **v11.7** (Commit-117).

Seru is a native GNOME desktop app for browsing, organizing, and opening local media in Celluloid. It supports Anime, TV Shows, Movies, and Cartoons. Cartoons groups non-Anime animated films, cartoon series and compilations. Existing Animated Movies folders remain supported as Movies roots; the current policy does not automatically migrate their contents. Anime, including Anime films, stays in Anime.

Core browsing and indexing use local files and cached data. Optional online services provide artwork, matches, ratings, and other details.

## Current status

**Commit-117 (v11.7)** — Library grids reuse episode folder labels and wait until Filter opens to build its checkboxes. [GTK reload measurements](SERU_PRODUCT_PLAN.md#p5-grid-reload-follow-up-commit-117)

**Commit-116 (v11.6)** — Watched and Unwatched grids load card metadata, year corrections, Watching and Favorites in batches. Recent arrivals and compact cards share the same loader. [Card measurements and verification](SERU_PRODUCT_PLAN.md#p5-library-card-retrieval-commit-116)

**Commit-115 (v11.5)** — Genres, Studios and Years read the library in batches. A title on both sides of a library still counts once. [Directory measurements and verification](SERU_PRODUCT_PLAN.md#p4-directory-queries-commit-115)

**Commit-114 (v11.4)** — Scans clean up the index once per library folder or batch of changes. Unchanged scans keep the current library cards in place. [Scanner measurements and verification](SERU_PRODUCT_PLAN.md#p3-scanner-optimization-commit-114)

**Commit-113 (v11.3)** — Regression tests cover startup loading, page SQL budgets and widget lifetimes. RPM builds compare the candidate with the previous release and flag median slowdowns above 20%. [Performance checks](#performance-checks-before-packaging)

**Commit-112 (v11.2)** — Home releases replaced sections and Continue cards when you refresh the page or rotate the featured title. [Verification](SERU_PRODUCT_PLAN.md#home-widget-lifetime-commit-112)

**Commit-111 (v11.1)** — Rebuilding a grid releases removed cards. The Watching menu still supports secondary click, Shift+F10 and the Menu key.

**Commit-110 (v11.0)** — Top Rated now loads cards in batches. Rankings, library filters and the Home selection use the same ordering and rating rules as v10.9. [Comparison and verification](SERU_PRODUCT_PLAN.md#top-rated-batch-retrieval-commit-110)

**Commit-109 (v10.9)** — At launch, Seru loads the saved library and its Watched or Unwatched side. Top Rated, Genres and Years wait until you open them. On first run, Setup comes first. [Startup measurements and verification](SERU_PRODUCT_PLAN.md#startup-page-loading-commit-109)

**Commit-108 (v10.8)** — Watching now shows how many episodes you’ve finished across the whole series. The separate time bar still tracks the current file. Switch between grid and list or sort by **Progress** to compare titles. [Rules and verification](SERU_PRODUCT_PLAN.md#watching-and-series-progress-commit-108)

- **In Progress** includes active rewatches, titles with more episodes to watch and series whose completion Seru cannot verify.
- **Caught Up** means every required episode released so far has a recorded finish and the series is ongoing. A new required release can return it to In Progress before you download it.
- **Finished** covers completed movies and verified final runs. Finishing the last file alone cannot establish a series finish.
- **Up Next** keeps your saved titles in any state. **All** counts each title once.

**Commit-108 verification** — All 721 tests passed with GTK Broadway. The headless run passed 551 and skipped 170 display-dependent tests. Live GNOME and Celluloid checks remain pending for v10.8.

**Commit-107** — Seru now keeps [playback history for each episode file](#playback-progress). Moving to episode 3 preserves the saved position for episode 2. Replaying an episode preserves its first completion. Continue still follows the latest item for the title.

**Database upgrade.** Versions 10.7 through 11.7 back up an older user database and upgrade it to schema 13. Seru v10.6 uses schema 12 and cannot open the upgraded database. Use a disposable profile if you plan to keep running v10.6.

**[Verification](SERU_PRODUCT_PLAN.md#verification-of-commit-107)** — All 712 tests passed under GTK Broadway, including ten new regression tests for the [four review fixes](SERU_PRODUCT_PLAN.md#review-fixes-for-commit-107). The headless run passed 543 tests and skipped 169 display-dependent cases. A schema 12 upgrade on a disposable copy preserved all 28 application tables and imported nine eligible episode checkpoints.

In an earlier GNOME Wayland check with Celluloid and two synthetic episodes, Home resumed episode 2 after a restart. Replaying episode 1 preserved its completion and episode 2’s position. This live check preceded the review fixes.

**Commit-106** adds **Episode coverage** to series pages. Choose **Filter → Missing episodes** in either library view or hover over a missing count to see the gaps. Open **Statistics → Overview → Library coverage** for totals. Coverage combines the latest Watched and Unwatched index, counts overlapping files once and leaves playback history and files unchanged.

Anime defaults to canon and mixed episodes. **One Piece** and **Bleach** include numbered filler. OVAs, specials and films are excluded. Seru uses curated ranges for Naruto, Naruto Shippuden, Black Clover and Death Note, plus the regular runs of Bleach and One Piece. Titles without a reliable canon map show **Unverified**. Open **Episode coverage → Custom required episodes** to enter absolute numbers such as `1–25, 27–96` or seasonal lists such as `S1=1–12 | S2=1–4`. For an ongoing title, mark the list as released episodes only. **Use library default** clears the override. These preferences survive rescans and index rebuilds.

**Up to date** refers to the last verified release in the catalogue, cached details or manual list. Seru makes no network requests to compute coverage. Ambiguous numbering shows **Needs review**. Only verified runs contribute to the collection percentage. Continue Watching applies the same anime preferences when warning about gaps.

**Commit-105** separates new titles from new episodes on Home. **New Episodes** groups the last 14 days of local arrivals by series and defaults to Unwatched. The first import of a series stays out of this shelf. Choose **Filters** to change library, state or list (Watching or Personal Favorites). Select a card to find the earliest new episode in its group, or use Play to start it. The default shelf hides when empty.

**Recently Added** ranks titles by the first time Seru indexed them. Adding a season or moving a file between Watched and Unwatched keeps the original title date. **See All** opens a paged grid with the same filters. Both shelves show up to 15 cards on Home. You can hide or reorder them independently in **Customize Home**.

On upgrade, Seru uses the earliest available index dates and treats existing episodes as the starting collection. The discovery history lives in `user.db` and survives an index rebuild. The release also includes library filtering and card layout improvements for People.

**Commit-104** adds **People** between Genres and Years. Browse creative leads with two or more local titles, open a filmography from a portrait, or search for anyone in the saved credits. Use **Filters** to choose a library and role, include single titles or show all staff. Sort by most titles, name or highest average rating. Use **Settings → Library → Update Details** to fill missing credits.

Opening a person keeps the selected library. Choose **All Libraries** on the profile to expand the results, or filter by role. Back restores the original People view. Filmography cards distinguish episodes in your library from episodes credited to the person. Hover over a card to see the full title and all roles. Titles with only a Special Thanks credit appear last.

**Commit-103** adds playback states and a menu to Home’s Continue cards. Resume, start over, mark the displayed file finished, choose an episode or show the file in its folder. Hide a title with Undo or restore it later in Customize Home. Title pages now share the banner’s logo and text styling and show one compact playback summary.

**Commit-102** redesigns the Home banner. The featured title shows its library, year, genres, rating, episode name, a two-line synopsis and remaining time when available. Use the dots or arrows to change titles. The **More actions** menu saves or removes the title from Up Next and opens Watching.

**Commit-101** keeps your place on Home when you return from a title. Hidden shelves skip their queries and Up Next reuses the visible Continue list. Pick for me and Because You Ranked check local files. When Next would jump over missing episode numbers, Seru shows the destination and asks before playing.

**Commit-100** adds title counts to the Archive shortcut, Drive capacity and the Theatre folder tree. Each Archive subfolder has its own count. A title folder with supported videos counts once across all its seasons. Loose videos are grouped by filename. Subtitles and other sidecars still count toward files and storage. Archived titles stay outside the active library index.

**Commit-099** keeps Refresh and Library Activity in fixed header positions. On Storage, Refresh rescans Theatre. The chart leaves space around the steps and shows the net change for the selected period. Library and storage scan times are labeled separately. Titles added hides redundant ranges. Under Video quality, expand the missing-duration count and choose **Re-analyze**, **Show in Folder** or **Play** for an individual file.

**Commit-098** gives Anime, TV Shows, Movies and Cartoons their own sidebar symbols. The existing labels, order and library selections stay the same.

**Commit-097** rescans Theatre after Archive changes when **Watch for Changes** is on. Statistics also checks for moves made while Seru was closed. Folder totals show the scan time. Use the title bar arrow to refresh the current page, the list icon to open Library Activity and **Rescan storage** to measure Theatre again.

**Commit-096** shows monthly additions as bars and storage as dated steps. Overview explains overlapping Watched and Unwatched titles. In Video quality, expand the missing-duration count to play any affected file.

**Commit-095** keeps the Statistics overview headings on one line and aligns their values. Hover over or select the info icon beside **Indexed titles** to see how many titles have files in both Watched and Unwatched. The overall total counts each title once.

**Commit-094** moves **Read Media Details** to **Settings → Library → Scanning** and removes the Advanced page and PIN prompt. Select **Apply Scan Preferences** to save the switch independently of library paths. The next library scan uses the new preference. Turning it off keeps existing technical details. The old PIN hash is discarded on the next settings save.

**Commit-093** separates Statistics into Overview, Video quality and Storage. Overview shows title counts, measured runtime, monthly growth, indexed sizes, the largest titles and shortcuts to Watching. Select a library beside the ring to see its Watched and Unwatched sizes. Select it again to return to the total. Video quality pairs counts with percentages, including unknown files.

Storage covers the whole Theatre folder, including non-media files. Compare Theatre and Archive over 7, 30 or 90 days. Archive is part of Theatre. Select a chart point or use the arrow keys to inspect it. Expand the folder tree to see parent shares, sizes and file counts. The Change column covers all visible folders and uses the actual interval between scans. On Storage, the title bar refresh button rescans Theatre in the background. Cancel keeps the last complete result.

**Commit-092** brings a featured playback carousel to Home and adds tabs and grid/list views to Watching. The app still uses the shared search field and the existing title and Celluloid playback paths. The new layouts were checked on an isolated GTK display with fixture artwork. Live desktop playback remains unverified.

Original reviewed baseline: **Commit-017** (`62b529b`); M1–M4 were subsequently implemented through Commit-022. Status updated **December 21, 2026**.

Implemented areas include first-run setup, configurable library roots, Watched Library and Downloads & Unwatched views, search, per-library sorting with direction, Genre/year/studio/resolution filters, Home, title details, episode thumbnails, genres, studios, people, ratings-based rankings, statistics, cached TMDB movie collections with durable manual groups, starred favorites, an editable Personal Favorites ranking, and a Watching page populated from playback. Title details show clickable Studios and Genres rows when metadata is available. Watch status sits beside the playback actions. Title-page heroes omit the synopsis for every library. The episode selector appears only when there are multiple groups.

Personal Favorites keeps the Taste summary and Share of library panels at a compact width, shrinking them when necessary on narrow windows. Their height follows their contents.

**Creative credits** appear on Anime, TV Shows, Movies and Cartoons title pages. A ⦁ separates names on the same row. Select a name for a filterable filmography of your local titles. The heading shows a cached provider portrait when available and initials otherwise. Open **⋯ → Full Credits** to search all saved staff. **Linked Profiles** lets you confirm or undo a link between an AniList and a TMDB profile.

Opening a matched title refreshes missing or stale credits in the background. Use **Settings → Library → Update Details** to fill the cache across libraries. TMDB uses your existing credential. Unmatched and local-only titles need a provider match for credits. The Home carousel keeps its own synopsis.

Seru launches one monitored Celluloid session, records launches, and captures playback progress while Seru remains open. Later Play actions replace the current item in that window over mpv IPC. Watched state is derived per file from its library side and matching saved progress; Home, Watching and title details share one next-action function. It supports incremental scanning, startup reconciliation, event-driven monitoring while open, optional metadata sync, an in-window Settings page with General, Library, About and App Info sections, and organization preview/confirmation/manifests/undo. The media index and durable user database are separate.

Anime cards and title details recognize the canon episode runs for Naruto and Naruto: Shippuden. They show the canon total and mark the run complete only when all expected absolute episode numbers are indexed; filler files do not inflate that count.

Years now groups indexed titles by the shared release-year value, including `Year Unknown`. Personal Favorites and its edit history migrate to the user's Seru data directory on first use while retaining the original files. Playback in Celluloid outside Seru, or after Seru closes, is not tracked. The owner closed M7's visual review on December 18, 2026, reporting no issues encountered so far; any later issue can be handled as follow-up.

The baseline review passed 18 tests, database integrity checks, and imports of all 30 UI modules. Reconciliation against temporary database copies matched 5,838 real media files without new probes, errors, or stale removals. This is a dated verification snapshot, not a permanent collection size or performance guarantee.

## Current planning cycle

[SERU_PRODUCT_PLAN.md](SERU_PRODUCT_PLAN.md) records detailed requirements, recommendations, implementation order, and acceptance criteria. Update both documents as work proceeds, distinguishing planned, implemented, and verified behavior.

| Area | Direction | Status |
| --- | --- | --- |
| Watching | In Progress, Up Next, Caught Up, Finished and All tabs, grid and list views | Implemented and tested with GTK fixtures |
| Playback progress | Capture an observed item and position, show it in Watching, and resume an available incomplete item | Implemented; see playback progress below |
| Naming | Concise Apple-style names and action labels throughout the interface | Applied to navigation, Settings, and commands in M2 |
| Movie cards | Show `Movie` for one film; retain meaningful multi-film/mixed-title counts | Implemented and verified in M3 |
| Release years | Show the release year on every title-card surface | Implemented and verified in M3 |
| Artwork | Equal padding on all four sides, or edge-to-edge artwork | Implemented and verified in M3 |
| Animation folders | Non-Anime animated films, cartoon series and compilations together in Cartoons; preserve Watched/Unwatched placement; Anime stays in Anime | Confirmed December 16; focused Cartoons setup/renaming completed December 17; reviewed migration completed and verified in M6 |
| Fonts | Cantarell by default; Dosis, Ubuntu, and Comic Relief selectable in Settings | Implemented and verified in M2 |
| Navigation | One row per library with a Watched/Unwatched switch; shared page headers and in-window Settings | M2 foundation; D2 structure applied |

M1–M7 and D1–D3 are implemented. M7 was delivered in Commit-033; its visual review was closed by the owner on December 18, 2026, with no issues reported so far. Fonts, navigation, Settings maintenance controls, and shared title-card rules are active. The original manual Watching list is now preserved as the optional Up Next queue alongside the automatic playback view. D3 includes the separately authorized Cartoons source/documentation changes. The follow-on Handoff 03 watch-state work is implemented in Commit-042 and refined in Commit-048; the detail-page restyle is in Commit-043 with refinements in Commit-047 and Commit-048. Handoff 06 storage statistics/history is implemented in Commit-049, and Handoff 07 Collections in Commit-050.

### Milestones

| Milestone | Focus | Status |
| --- | --- | --- |
| M1 — Design Foundations | Naming, shared card rules, release-year handling, artwork variants, font preparation | Implemented and verified |
| M2 — Appearance and Navigation | Font selection, sidebar alignment, maintenance controls in Settings | Implemented and verified |
| M3 — Consistent Title Cards | Release years, Movie labels, and artwork spacing on every card surface | Implemented and verified |
| M4 — Watching | Durable user-managed collection, page, filters, and add/remove actions | Implemented and verified |
| M5 — Safe Organization | Parser routing, overwrite prevention, recovery, undo, and file corrections | Implemented; cross-library integration delivered in M6 |
| M6 — Library Organization | Reviewed cross-library migration, association preservation, recovery, and Mark as Watched | Implemented; reviewed live outcomes verified December 18 |
| M7 — Browsing and Stabilization | Years page and agreed data-storage, availability, performance, and accessibility improvements | Implemented; automated checks pass; owner visual review closed with no issues reported so far |

M6 used M5's safe file operations and preserves the user-managed Watching model established in M4. M7 is implemented in Commit-033; its visual review is closed per the owner's report, while the skipped automated GTK checks remain recorded below. Suggested additions remain recommendations until agreed. Deliver each lettered roadmap item, design phase, or product milestone in its own commit and push; update both documents with implementation and validation progress.

### Settings page

Settings now opens inside the main Seru window as a selectable destination. General, Library, About and App Info are separate sections; Library Activity opens the Library section directly, and maintenance dialogs use the main window. The Settings page conversion was delivered ahead of the remaining D2 redesign.

Verification: **165 tests passed** with display-backed GTK checks and temporary data. The Settings checks include navigation and focused activation, activity shortcuts, applying library locations, background refresh, and scrolling the Basic and Library sections in a short window at 150% text size. No live settings, media or databases were changed during validation.

### D1 — Redesign Foundations

D1 is implemented: shared colors follow the application accent, rankings use theme-aware gold, Watching cards show progress on artwork and use an accessible overflow action, and browse cards omit storage details except where storage is the point. Detail controls, metadata chips, library naming, activity status and sidebar icons have been refined. Watching membership and file placement remain unchanged. Remove is direct: the existing repository cannot restore a removed entry with its original identity and date, so an inaccurate Undo is not offered.

Verification: 131 automated tests passed, including display-backed GTK tests using temporary data. Fixture screenshots cover light and dark, four bundled fonts, 100% and 150% text size, and the requested page and activity states. A token-override test checks two accent colors without modifying desktop settings; switching the real GNOME accent and exercising the changes with the user's live library remain unverified.

### D2 — Structure

- The sidebar has one entry per library. Its page header provides Watched/Unwatched controls, Sort, direction, Filter and a pressed-state Favorites toggle. Each library remembers its last side and sort key/direction; filters apply to its current side and reset on restart or library change. Both sides retain their separate card layouts and scroll state.
- Shared page headers identify destinations, including Settings and the Years placeholder. Search remains available throughout the app: library, Watching, Studios and Genres filter locally; other pages open title results across all libraries. Ctrl+F and `/` focus search, while `/` remains editable text inside fields. Search queries use a separate worker from optional artwork work, and stale results are ignored.
- Title details offer Play or an item-labelled Resume action. Single-file movies use the hero action and a technical facts line; other files retain fully activatable tiles. Common specs appear once, outliers stay on tiles, and completion is not inferred for individual episodes.
- Studios and Genres default to title-count order with a Name option. Hide Single-Title Studios starts on and can be switched off. Studios use cached luminance to choose logo plates or compact text-only cards; genre icons follow the theme, and known provider genre aliases share one title-counted category.
- Settings library rows show the path or Not set, Choose…, and Edit… controls. Clearing library paths is a pending change until Apply Libraries is selected; other groups retain their independent Apply behavior. Settings remains an in-window page.

At D2 delivery, Home still needed a wider window at 150% text; D3 replaces that layout. The Years destination remains a placeholder with a shared header. D3's dashboard validation uses temporary fixtures, separately from the live Cartoons prerequisite below.

D2 verification: **198 tests passed**, including display-backed GTK checks using temporary data. Coverage includes remembered/migrated library sides, deep links, keyboard and search routing, stale queries, Favorites parity, dominant media specifications, hero playback actions, movie layouts, directory counts and artwork tokens. Fixture screenshots were inspected in both themes and all four fonts; changed destination layouts were checked at 1120×520 with 150% text, and detail/directory content also at 100%. No live media, settings or databases were modified.

### D3 — Home, Watching and Statistics

- Home defaults to **Continue**, **Up Next**, **New Episodes**, **Recently Added**, **Pick for me**, **Personal Favorites**, **Because You Ranked…** and **Top Rated**. Customize Home still controls section order and visibility. The header shortcut picks a new title using your existing filters and takes you to the recommendation.
- Continue features the latest eligible title. Select a dot or a navigation button to feature another title. Up to six other titles appear in the scrolling row. **See all** opens the unfiltered In Progress tab. Empty sections stay hidden.
- Select artwork or **More info** for details. The separate playback control opens the title, verifies its identity and the latest file state, and runs the primary action. Cards show saved or live positions when known. A completed episode offers **Next** when another file follows. The poster is the fallback when backdrop art is unavailable.
- **Watching** opens on In Progress when available. Up Next keeps manually saved entries, including those with playback history. Caught Up and Finished use the series rules above. All includes each title once. Search and filters update tab counts. Grid and list views share playback actions, removal and relinking. More filters contains availability and the original incomplete-position filter. Progress sorting joins Continue Order, Title and Recently Watched.
- Dashboard queries run off GTK in a dedicated pool, with independent sections, stale-result guards and Refresh on errors. Slow artwork or Favorites work does not block Continue.
- Statistics reads **all libraries and both folder sides**. Runtime sums measured file durations. The Watching shortcuts use the same unfiltered groups as Watching. Saved titles can overlap any viewing state. Indexed storage and whole-folder usage have separate views.
- Recently Watched keeps titles without playback history last. Unavailable saved titles remain filterable under Up Next and All.

D3 passed **217 tests** with GTK display access and temporary data. Fixture screenshot coverage and local timing results are recorded separately from the earlier Cartoons prerequisite in the [product plan](SERU_PRODUCT_PLAN.md#design-track). D3 makes no schema changes, next-episode inference, per-episode watched history or broader M6 migration.

### D3 scope addition — Cartoons prerequisite

On December 16, the user supplied the watched root `/mnt/Warehouse/Theatre/Cartoons` and the unwatched root `/mnt/Warehouse/Theatre/Telegram Downloads/Organized Titles/Cartoons`, and authorized configuring them and renaming their files. They confirmed that animated films and cartoon compilations should stay together under Cartoons. This supersedes the earlier series-only Cartoons / Animated Movies split.

Completed locally on December 17 and tracked in the [D3 scope](seru-redesign-phase-3-home-and-watching.md): Cartoons now accepts films/compilations alongside explicitly numbered episodes and season folders. Numeric sequels keep their full titles; movie metadata queries use the film category. Both supplied roots are configured and indexed: **7 Watched and 5 Unwatched titles**. Six watched filenames were cleaned using existing cached release years and probed codec/resolution facts; the other six were already consistent. No year was invented for either compilation.

Verification: **204 tests passed with display access**, including six mixed-Cartoons regression tests. A copied-database rehearsal preceded the authorized live maintenance. All 12 files retained their device/inode, size, modification time and original added date; all 12 poster matches (including two manual posters) and two launch events were preserved. The two erroneous auto-matches to Toy Story Treats and Zootopia+ were removed. These titles had no Favorites, ranked Favorites, Watching or progress associations to transfer. SQLite integrity and foreign-key checks passed. Both populated library pages were rendered from copies of the updated databases and visually checked for correct titles and posters. Backups and the no-overwrite rename journal are under Seru's local operations directory. The broader cross-library review was completed separately under M6.

The user subsequently authorized implementing and publishing D3 with these Cartoons code/documentation changes in **Commit-029 / v2.9**. The earlier hold is superseded.

### M1 delivery

- Added a [design reference and card-surface inventory](docs/DESIGN_FOUNDATIONS.md), with settled wording for M2 and explicit M3 adoption points.
- Added GTK-independent presentation contracts for title identity, cached release-year resolution/provenance, distinct item counts, optional ratings/favorites, and artwork variants. Existing count/size formatting reuses the shared helpers without changing its output.
- Defined `Year Unknown` for missing years, portrait 2:3 and wide 16:9 artwork, edge-to-edge defaults, and equal four-sided insets.
- Prepared 16 unmodified font faces across all four families, preserving full licenses and recording integrity hashes. Embedded family names were verified with Fontconfig.
- Added automated checks for metadata failures and precedence, stable identities, count compatibility, artwork rules, and packaged font/license integrity. Font activation and selection were delivered in M2; shared card rendering was delivered in M3.

M1 verification: **34 tests passed**, all **30 UI modules imported**, and the new card contract accepted **259 existing cached title records** through a read-only check. The year resolver returned 257 provider years and two explicit unknowns. No live media, settings, or databases were modified.

### M2 delivery

- Cantarell is the default. Settings → General → Appearance offers all four bundled families, a sample preview, pending-change feedback, Apply, and reset. Changes persist and apply to existing/new windows without restarting Seru or installing fonts system-wide.
- The sidebar uses consistent top/left alignment, row spacing, and scrollable groups. Short windows no longer inherit the minimum height of hidden pages, and startup preserves the restored library selection.
- Scan Library, Match Titles, Update Details, Organize Files…, and Undo Organization… now live under Settings → Library. That page includes session results and recent operation records, and explains each action's scope.
- A compact header activity indicator opens Library settings. It shows ongoing work and errors even while Settings is closed. Title/artwork matching and detail updates can be cancelled after the current title; scans and file moves do not claim mid-operation cancellation.
- Profile and appearance saves do not trigger scans or sync. Behavior changes refresh monitoring without starting a scan; library-location changes reconcile the affected configuration. Read Media Details applies on the next scan.
- Canonical names such as Watched, Unwatched, Studios, Years, Top Rated, and Compare Titles are applied. Card metadata and artwork changes were delivered in M3.

M2 verification: **47 tests passed**, including **13 display-backed integration tests** using temporary settings/databases/media and mocked network workers. Checks cover all fonts, regular/bold loading, Japanese fallback, persistence/reset, failed saves, independent preferences, cancellation, activity/errors, operation history, an actual fixture scan, initial selection, keyboard access, and a short scrollable sidebar. Font previews and maintenance layouts were rendered and visually inspected, including increased text scaling. No live library data or settings were changed during verification.

### M3 delivery

- Every current title-card surface uses the shared release year, with `Year Unknown` when no reliable year is available. Existing manual provider matches take precedence over automatic matches; cached provider data precedes the index and an unambiguous filename year. Browsing stays offline.
- Single-film titles show `Movie`, including Anime films. Distinct multi-film and mixed episode/film counts remain meaningful; duplicate encodings and copies on both sides do not inflate film counts.
- Home rows/random picks, Watched and Unwatched, Favorites and Personal Favorites, Top Rated, comparisons, and filtered/search results share these rules. Missing ranked titles and unmatched dropped entries show explicit unknown/unavailable facts without invented identities.
- Poster cards share one renderer. Artwork keeps its aspect ratio and placeholder size; posters and backdrops are edge to edge or use equal image-well insets. Unwatched retains episode ranges, quality, size, and availability information.
- Years have a dedicated line on compact portrait/backdrop cards. Metadata wraps within fixed card widths, and card text honors larger system text sizes. Detail heroes and episode thumbnails retain their existing layouts.

M3 verification: **60 tests passed**, including **19 display-backed interface cases**. Populated fixtures were rendered and inspected at normal and 150% text size with long/Japanese titles, missing artwork, mixed content, inset backdrops, and comparison choices. A read-only check accepted **259 existing titles** (257 cached provider years, two unknowns), plus Home/favorites/ranking records. Validation used temporary app fixtures and did not modify live settings, databases, or media. The dedicated Years page was delivered in M7; a year-correction interface remains a separate proposed addition.

### M4 delivery (historical manual-list design)

The original M4 manual list is now the optional Up Next queue. Watching also includes automatic Continue entries, using the same playback rules as Home without its seven-title limit; opening it does not add those titles to the saved queue.

- Watching sits directly after Home and shows playback progress automatically. Its saved Up Next entries can also be managed through **Save for Up Next** on title details or the card menu (secondary click, Menu key, or Shift+F10). Removing a saved entry does not delete progress or media.
- The page provides playback cards, search, library/availability filters, Continue Order/Title/Recently Watched sorting, and empty, filtered-empty, loading, error, and unavailable states. The searchable Up Next picker covers all indexed libraries and displays up to 200 matches at once.
- The Up Next queue is explicit and separate from Favorites, playback progress, and Watched/Unwatched placement. Playback does not add or remove saved entries.
- User database schema 5 stores stable membership IDs, saved title facts, identity aliases, and file associations. The existing migration path backs up an older user database before upgrading it. Index rebuilds and missing roots retain entries and their original added dates; unavailable entries show last-known facts and remain removable.
- Unambiguous moves/renames/reclassification reconnect through unchanged file identity while preserving membership. **Relink Title…** explicitly reconnects unavailable entries after a copy to another filesystem or an ambiguous change. Similar names alone do not merge titles; relinking refuses a title already in another Watching entry.
- Watching page/picker loading, availability checks, and membership writes run outside the interface thread. Search/filter changes use loaded records; stale results are ignored, duplicate actions are guarded, and failed writes preserve membership and restore controls.

M4 verification: **95 tests passed**, including **27 display-backed interface cases** under OpenGL. New coverage includes schema-4 upgrades/backups, explicit/idempotent membership, an actual scanner run, rebuilds with changed index IDs, missing roots, side changes, rename/reclassification, ambiguous hardlinks, explicit relinking/conflicts, stale-ID protection, picker/search/filter/sort behavior, keyboard card actions, failed writes, background availability checks, stale results, and a short window at 150% text size. Populated page/picker/detail/unavailable previews were inspected. A migration check on temporary copies accepted all **259 existing titles**, created the expected upgrade backup, and verified two available test memberships; live database modification times stayed unchanged. No live settings, caches, media, or membership were changed by validation. The file-moving **Mark as Watched…** workflow was deferred then and is now implemented in M6.

### M5 delivery

- Organization uses the selected library's parser, shows uncertain files even when no changes are proposed, and binds each previewed source to its device, inode, size and modification time. Execution uses Linux's atomic no-replace rename; an occupied destination, changed source, unsupported filesystem or cross-filesystem move is left unchanged and reported.
- A durable per-file operation journal records intent and outcomes. Settings → Library → Operation History exposes records for reviewed undo, including interrupted operations. Undo checks identities and original locations, handles partial success and can be retried; old manifests without sufficient identity evidence require manual review. Failed or partial operations trigger a library rescan.
- Review offers editable per-file title and episode/movie corrections stored in the durable user database. They do not move or reclassify a file into a different library, and only apply to the reviewed file identity. User schema 7 adds the corrections table using the existing pre-upgrade backup path.
- A separately tested whole-title transfer building block preserves database-backed favorites, Watching, playback progress, launch history, metadata, file corrections, and original added dates after a verified same-filesystem move and rescan; it rejects conflicts, hardlinks, changed or incomplete title sets, and supports reversal. M6 uses it for reviewed Cartoons moves.

### M6 — Library Organization

- Settings → Library → **Review Cartoons Migration…** builds a no-write inventory from cached title metadata and previews exact source and destination paths. Only titles with a usable Animation genre match are eligible; Anime, uncertain genres, unavailable roots, changed files, occupied destinations, cross-filesystem moves, hardlinks, and conflicting user associations stay untouched and are reported for review.
- The user selects whole titles before applying. Files keep their Watched or Unwatched placement, and the title name/key stays stable. After a verified rescan, the move retains database-backed Favorites, Watching, progress, launch history, metadata, file corrections, and original added dates. Ranked Personal Favorites JSON and its history are not rewritten; retaining title identity keeps their existing name/alias references stable.
- **Mark as Watched…** is available on a title opened from Downloads & Unwatched. It previews and confirms moving only that title's Unwatched files to its watched root; mixed titles retain their already-watched files. This changes file placement only and does not claim per-episode viewing completion.
- Both workflows use durable per-file journals and the operation-history undo review. A preview alone never moves media. Cross-filesystem moves and path/identity changes after review are refused. File fingerprints are not content hashes, and concurrent path manipulation during execution is not protected.

M6 verification: **148 tests passed; 77 display-dependent GTK tests were skipped** (225 tests total) in the headless validation session. Focused migration tests passed for Watched/Unwatched routing, association transfer, added dates, recovery and undo. The live review completed on December 18: **Avatar Aang - The Last Airbender (2026)** and **Predator - Killer of Killers (2025)** moved from Movies/Watched to Cartoons/Watched; **Coyote vs Acme (2026)** moved from Movies/Unwatched to Cartoons/Unwatched. Only these three approved files were moved. Their device, inode, size, modification time and original added dates match the pre-move records; the Cartoons index points to each destination, the old Movies paths are absent, and the existing metadata match and backdrop entries remain attached to each title. A missing source-index commit was corrected and the one remaining stale source row was cleared. Final SQLite integrity and foreign-key checks passed. The operation journal remains in Seru's local operations directory.

### M7 — Browsing and Stabilization

Years now lists the unique titles in each indexed release-year group across Anime, TV Shows, Movies, and Cartoons. It uses the shared resolver's display label, places `Year Unknown` last, supports the global search field, and opens the existing year-filtered results. Personal Favorites and edit history move to `$XDG_DATA_HOME/seru` on first use (or `~/.local/share/seru` when XDG_DATA_HOME is unset). Valid legacy JSON is copied without overwriting an existing user copy; first-migration backups are retained and the package-side originals are preserved. Invalid legacy data is left untouched and edits refuse to overwrite it.

Library availability checks recognize mounted paths before scanning, so an unplugged `/mnt`, `/media`, or `/run/media` drive is not mistaken for an empty folder and used to remove indexed files. Watcher tree walks, mount probes, root resolution, scans, and location pruning run in workers. Monitor setup failures are surfaced, and periodic checks retry after a drive reconnects or a monitor fails. Unconfigured optional and Unwatched roots do not produce false unavailable warnings.

M7 verification: **232 tests total; 154 passed and 78 were skipped** in this headless session. The focused storage, year-data, mount detection, and watcher traversal tests passed. The new narrow-window Years interaction test was skipped, along with existing display-dependent tests, because no GTK display was available. The owner closed the visual review on December 18, 2026, reporting no issues encountered so far; any later issue report can reopen follow-up.

M5 verification: **162 tests passed** with display-backed GTK checks and temporary settings, databases and media. Coverage includes occupied destinations, changed sources, interrupted journal writes and undo, partial outcomes, cross-device refusal, parser routing, corrections and edits, the schema-7 upgrade and backup, and transactional association transfer and reversal. One earlier full run had an intermittent existing short-window Watching test fail; the following full runs passed. No live library, settings, databases or media were modified during validation; the recovery and correction interfaces have automated interaction coverage but were not manually reviewed against the user's library.

### Playback progress

Seru keeps one history record per played or explicitly finished episode file, even when it covers multiple episodes. Opening a title, launching a file or moving it into a Watched folder does not by itself create viewing history. Clearing a title’s progress also clears its episode records.

The upgrade can recover only the last eligible episode checkpoint for each title. Earlier episodes stay unknown. A replacement file starts with its own history, even if it has the same name. After a verified move, another title can reuse the old name without inheriting the moved title’s history.

Choosing **Mark finished** for a previously played episode keeps its last position. If the player omits the duration, Seru uses the last known duration for that file to check the 95% completion threshold. A later position beyond that estimate invalidates it.

For playback started in Seru, one long-lived Celluloid session owns a private mpv connection and reports the actual item, position, duration, and `none` / `playing` / `paused` / `ended` state. Playing another episode flushes the outgoing position before `loadfile ... replace`; it keeps the same player window and associates later progress with the new file. Resume on the paused current item raises the existing player and unpauses it over IPC. UI state changes are dispatched on GTK's main thread.

Watching counts distinct required episodes from verified files on both library sides. A double episode can add two to the count. Alternate copies and overlapping ranges count once. **Local episodes watched** uses the indexed episode count when the release total is uncertain. Even a full local bar leaves the series unverified. Check **Episode coverage** on the title page to review numbering or set required ranges.

Watching displays the current item and, when duration is known, its time bar. One shared next-action function drives Home, Watching and detail status. A saved position is resumable from 30 seconds; at 95% it counts as finished, while a Watched-folder file is watched by placement. Saved positions remain usable on Watched-folder files when rewatching. Celluloid reports `end-file` reason `eof` as durable completion; `stop` and `quit` do not. Playback does not advance automatically, change Watching membership, or move files. A launch alone is not progress.

The saved item and position live in the durable user database, separately from the rebuildable index. Unambiguous moves on the same filesystem can reconnect by file identity; missing, replaced, cross-filesystem, or ambiguous files are not guessed. A tracking or save failure is reported in the detail page. When Celluloid exits or its socket closes, Seru flushes the last known position and marks that session ended; the next Play starts a fresh session. Closing Seru flushes and detaches monitoring while leaving Celluloid running. Playback launched outside Seru, or after Seru closes, is not tracked.

Commit-041 verification: **243 tests total; 164 passed and 79 display-dependent GTK tests were skipped** in the headless environment. Four fake-IPC session tests cover one-window replacement and progress re-keying, paused current-item resume, stop versus EOF completion, process-exit flush, fresh-session restart, IPC-failure fallback, and GTK-thread state dispatch. Existing progress and persistence tests also pass. This phase did not re-run the live Celluloid spike; no real media was opened during automated verification. The prior December 16 live test used Celluloid 0.30 and synthetic media; compatibility with older versions remains unverified.

Commit-042 verification: **256 tests total; 176 passed and 80 display-dependent GTK tests were skipped** because no usable display was available. Table-driven tests cover the shared action cases, Watched/Unwatched splits, the 30-second and 95% thresholds, movies, gaps, arc ordering, repeated arcs across seasons, and misleading filenames. Fake IPC checks that a paused item at position zero resumes without replacement. The display-backed Watching timeout and retry check was added but skipped in this headless run.

### Handoff 04 — Detail page

The detail hero now uses a fixed 216×324 poster beside a same-height information column, aligned to the episode grid margin. Header facts, tag links, watch state, and status use plain text with shared left alignment; a single diagonal scrim keeps text readable over light or dark backdrops. Genre and studio links remain clickable and underline on hover. Playback status and available actions come directly from the shared `next_action` result: a playing title has no Play/Resume control, an active paused session offers Resume, and secondary actions sit in a dropdown. The header's top-right actions, episode tiles, and season selector are unchanged.

Handoff 04 verification: **259 tests total; 177 passed and 82 display-dependent GTK tests were skipped** because no usable display was available. Helper tests check the detail grid's existing 6-to-8 column limit, and display-backed tests cover plain tag links and shared playback action states; those GTK cases were skipped here. Manual review remains for poster/text alignment and contrast on Ace of the Diamond's light banner and Re:ZERO. At the same window width, Katanagatari selects 6 columns while Re:ZERO selects 8 because the existing layout targets about two rows, capped at 8; FlowBox can reduce columns when the window narrows. No episode grid or season-selector behavior was changed.

### Handoff 05 — Library sorting and filters

Anime, TV Shows, Movies and Cartoons now offer Title, Recently Added, Most Episodes, Largest, Release Year, Rating, Total Runtime and Recently Watched sorting with an ascending/descending control. The watched and Downloads & Unwatched pages share a Filter popover for Genre, resolved release-year range, Studio and the current side's available resolutions. Values combine with OR inside a facet and AND across facets; unknown years are excluded while a year range is active. Ratings use the Top Rated score, runtime sums known file durations on the current side, and Recently Watched uses the latest durable progress timestamp. Unknown year, rating, runtime and progress values stay last whichever direction is selected. Sort key and direction persist per library in settings; filters reset on restart and when switching libraries. Watching also has a direction control for its existing three sorts.

Handoff 05 verification: **271 tests total; 189 passed and 82 display-dependent GTK tests were skipped** because this environment has no usable display. Automated tests cover ascending/descending unknown-last ordering, facet combination, per-library settings persistence, runtime/resolution aggregation, and progress aliases. Live display review is still needed for the new GTK popover and header controls.

### Commit-047 — Detail hero refinement

The detail hero now places Watched/Unwatched state, progress, or playback status beside its Play/Resume action. Hero spacing and metadata text size were increased. Single-movie details show a cleaned synopsis from cached AniList or TMDB metadata when available, clamped to three lines with the full text in a tooltip; series pages do not show a synopsis.

Commit-047 verification: **277 tests total; 195 passed and 82 display-dependent GTK tests were skipped** because no usable display was available. Tests cover synopsis cleanup for AniList and TMDB text, spoiler/markup removal, trailing credits, and the existing detail-page behavior.

### Commit-048 — Play target, season heading, and library-side switch

When no item can be resumed, Play now starts the first file that is not yet watched and names it when it is not the title's first file. If every file is already watched, Play falls back to the first file. The detail hero shows linked Watched and Unwatched file counts when a title exists on both sides, letting the user open the same title on the other side. A lone season is named above its episodes when needed, including a lone later season and Season 1 on the Downloads side.

Commit-048 verification: **284 tests total; 202 passed and 82 display-dependent GTK tests were skipped** because no usable display was available. Tests cover first-unwatched selection and labels, the watched fallback, side counts, and season-heading visibility.

### Commit-049 — Whole-Theatre storage statistics and history

Statistics keeps the existing index-based figures clearly labeled as indexed media and adds a separate expandable storage tree for the configured Theatre root. The read-only walker includes hidden files and all file types, skips symlinked directories, aggregates paths below the visible depth, and reports each folder's apparent bytes, file count, and share of its parent. Trash(Bin) appears as Reclaimable. Statistics shows drive capacity and free space, last scan time, progress, Refresh and Cancel. Opening Statistics checks for missing or stale snapshots. Commit-097 also checks for Archive changes.

Daily snapshots live in `user.db` and retain the tree, disk capacity/free bytes, and indexed title/episode counts per library. Same-day scans replace that day's snapshot; older days remain. The 7/30/90-day selector controls each top-level folder's change label and one Theatre-total sparkline. A `theatre_root` setting can override the default inferred from `unwatched_folder`; Settings → Library → Storage Statistics lets you choose and validate the root or clear it to return to the inferred location.

Commit-049 verification: **294 tests total; 212 passed and 82 display-dependent GTK tests were skipped** because this environment has no display. The copied real `user.db` migrated from schema 7 to 8 with all existing rows preserved; the live database remained unchanged. The actual walker completed the full Theatre tree in **24.0 seconds** (849 directories, 7,759 files) and matched `du --apparent-size` exactly for Main and Sub. Live visual interaction, including Cancel during a scan, remains to be checked in a display session.

### Commit-050 — Added cached and manual movie collections

Collections groups currently indexed Movies and Cartoons films by cached TMDB `belongs_to_collection` data without making network requests. Automatic groups appear once at least two owned films are indexed, unless a manual collection references that group. Manual collections and their title/group memberships, ordering, rename overrides, and hidden flags are stored in durable `user.db`; title members use stable library type/title key identity. Nested collections are limited to one child level. Collection cards show a local poster fallback, film count, and effective watched count. Details show films in release order, child groups as sections, and a Continue action based on shared next-action logic. Movie detail pages offer “Add to collection…”. Unmatched local films can also be added to manual collections.

Commit-050 verification: **300 tests total; 218 passed and 82 display-dependent GTK tests were skipped** because this environment has no usable GTK display. A backup copy of the real `user.db` migrated from schema 8 to 9; favorites, playback progress, launch history, metadata cache, and storage history row counts were preserved, while the live database remained at schema 8. The current cached library produced the expected 12 automatic groups, all in Movies with the expected counts. GTK page construction could not be smoke-tested because the isolated GTK process had no default display.

### Commit-051 — Consolidated project rules

Added the tracked [Project Rules](PROJECT_RULES.md) reference for commit scope, durable data and media safety, GTK runtime work, and handoff reporting. Updated Seru to v5.1 to match Commit-051.

### Commit-055 — Theatre root in Settings

Settings → Basic → Storage Statistics now has a Theatre Root folder row and Apply Storage action. An explicit path must resolve to an existing readable directory. Clearing the field restores the root inferred as two levels above Unwatched Folder. Statistics uses the selected root on its next open, and its missing-root message points to the new control. Validation checks were added for persistence, fallback, rejected files and missing paths, failed saves, and preservation of unrelated settings. They were not run locally in this change; the next GitHub Actions run on Commit-055 records the automated result. Live desktop interaction remains to be checked.

### Commit-056 — Genre alias map

Genre reads now merge Action & Adventure into Action, Science Fiction and Sci-Fi & Fantasy into Sci-Fi, and War & Politics into War. The directory, title-detail chips, Personal Favorites Taste panel, library filters, and genre result pages share the same read-time mapping; directory search still finds a category by any known alias. Provider metadata and index rows are not rewritten. The directory regression checks were updated for the merged counts and alias search. The test suite was not run locally; GitHub Actions will report the pushed result. Live GTK interaction remains to be checked.

### Commit-086 — Verify Batch F

Batch F includes display-backed navigation and App Info checks, along with follow-up fixes for settings feedback, invalid paths and plain-text package details. The full suite passed 506 tests with isolated data; normal-desktop visual and screen-reader review remains open.

### Commit-085 — Settings feedback and path editing

Library path editing is easier to find, unavailable folders are indicated without blocking Settings, and clearing paths is pending until applied. Settings groups show save feedback, with failed saves retaining the prior settings.

### Commit-084 — App Info

Settings → App Info reads installed RPM details locally in the background and distinguishes them from the running app. It can copy a report, omitting install date and build host unless explicitly included; unavailable package data is labeled.

### Commit-083 — About Seru

Settings → About presents creator and AI assistance credits, contact links, and the application and bundled font licenses.

### Commit-082 — Settings navigation and library controls

Settings uses adaptive navigation, with library locations and storage settings grouped under Library. General retains personal preferences and the saved Library Name. Library includes the Read Media Details switch.

### Commit-081 — Versioned title bar

The title bar displays Seru and the current app version without the logo. The saved Library Name remains available for a future placement.

### Commit-080 — Top 20 by library

Independent Anime, TV Shows, Movies and Cartoons rankings can be edited from Personal Favorites. The overall Top 20 remains separate; library lists use stable title keys and retain unavailable entries.

### Commit-079 — Find Honorable Mentions

Search starred, unranked Honorable Mentions and order them by title, release year or recently added. The existing library filter applies as before.

### Commit-078 — Export Personal Favorites

The overall Top 20 can be exported locally as Markdown or JSON, including titles, ranks and notes. Exports do not include aliases or file paths.

### Commit-077 — Search cached metadata

Global search matches titles, genre aliases, studios and resolved release years using local cached data. Matching cards alone are decorated for display.

### Commit-076 — Anime library file coverage

The title menu shows indexed and missing canon episode ranges for curated anime runs. The view counts files across both library sides and labels uncertain numbering; it does not represent viewing progress.

### Commit-075 — Correct release years

A title’s More menu can set or clear a release-year correction. Corrections are stored in durable user data and take precedence on cards and the Years page.

### Commit-074 — Typed media models

Typed values represent title identities, series, seasons, episodes, movies and indexed files. Canon coverage uses the episode model to expand ranges.

### Commit-073 — Customize Home sections

Home's Customize Home control lets you show or hide its seven sections, change their order, and restore the defaults. The preferences are saved locally and persist across restarts. Sections without content remain hidden until they have content, and background updates continue to respect your choices.

### Commit-072 — Recommendations from ranked Favorites

Home can show up to 12 Unwatched titles whose cached genres or studios overlap a ranked Favorite, with the matching Favorite named on each card. Ranked titles and titles with recorded or active playback are excluded; no metadata fetch is needed.

### Commit-071 — Offline Wishlist

Wishlist keeps typed titles and their chosen library in durable user data, marks entries when they appear in the index, and offers Undo for removal. Missing ranked Favorites can be added from their tiles.

### Commit-070 — Extract navigation

Sidebar construction and destination routing now live in the navigation module without changing the sidebar or navigation behavior.

### Commit-069 — Notes on ranked Favorites

Ranked titles can have short notes, shown in tile tooltips and editable with Undo. Removed titles retain their notes when added back from Dropped off.

### Commit-068 — Filter Personal Favorites by library

Personal Favorites can be filtered by library while retaining global rank numbers. Taste, Share and Honorable Mentions follow the selected library; ranking edits are available under All.

### Commit-067 — Restore past rankings

History can preview and restore a past ranking after confirmation, with warnings for older entries whose details cannot be recovered and immediate Undo. New sessions retain full entry data.

### Commit-066 — Read-only ranking history

Personal Favorites can show past ranking sessions, their changes and a selected title’s rank across sessions. Opening History does not change the history file.

### Commit-065 — Ambiguous ranked titles

When one ranking entry matches multiple indexed titles, Personal Favorites marks each tile and identifies its library.

### Commit-064 — Favorites onboarding and background loading

Personal Favorites distinguishes empty, starred-only and missing-ranked-title states. Its data and Add Title picker load in the background with retry and stale-result protection.

### Commit-063 — Favorites-based Home picks

Use my Favorites selects using locally cached genres from ranked and starred titles, explains the match or random fallback, and avoids recent picks until the eligible pool is exhausted. Library and state filters still apply. No network access is needed.

Playback decisions and launch history now verify the selected title and file, including movie and episode IDs, and focused playback controls update in place. Cartoons Migration and Mark as Watched journals follow the configured database directory.

### Commit-062 — Home status links

Home shows nonzero Unwatched title and Review file counts as links. The Unwatched count names the current library, matching the page it opens.

### Commit-061 — Up Next from Watching

Home loads an independent Up Next row for available Watching titles ready to play, excluding those in Continue. The row disappears when empty.

### Commit-060 — Shared Favorites badges

Home and Personal Favorites use the same badge rule for titles with Unwatched files. Home loads file summaries for its first eight ranked titles in one batch.

### Commit-059 — Pick playback and Watching actions

The Home pick offers the shared playback action and a Watching toggle. Unavailable files have no playback action.

### Commit-058 — Stable Home and focused playback refresh

Refocusing Seru preserves Home, Watching and Collections instead of rebuilding them. Home keeps its pick through page rebuilds while the title remains available, and playback completion refreshes Continue independently.

### Commit-057 — Collections poster collages

Collection cards now use a cover-size collage of their member posters when at least three distinct images are available, with a single-poster fallback otherwise. The collection name, movie count, size, and watched count sit over the artwork; the full name and facts remain available in the tooltip. Cards use the shared poster grid sizing and keep Rename/Hide options in a separate hover menu.

## Install the Fedora RPM

Build the package from the committed files, then install it:

```bash
scripts/build-rpm.sh
sudo dnf install --nogpgcheck dist/rpmbuild/RPMS/noarch/seru-*.fc44.noarch.rpm
```

`scripts/build-rpm.sh` needs `rpm-build`, `desktop-file-utils` and `appstream`, packages `HEAD` through `packaging/seru.spec`, and takes the version from `seru/__init__.py`. Commit first: only tracked files go into the package, so personal files kept locally (see `.gitignore`) are never included. `--nogpgcheck` is needed because the package is unsigned.

### Performance checks before packaging

Run the build on a GTK display with the runtime dependencies below. Close
unrelated workloads and leave the benchmark windows alone. To run the same
comparison without building, use `python3 -B scripts/benchmark_pages.py`.
The script alternates five fresh processes per revision in one session, using
temporary profiles with 32 synthetic titles and 40 files. Startup restores
Movies → Watched. The route covers every sidebar destination and both sides
of each library. Launch starts before the Seru imports. Visits start at
navigation and end after a mapped, loaded frame. For unattended GTK Broadway
checks the harness disables the page transition and measures a mapped, loaded
idle callback because no browser acknowledges frames. SQLite tracing includes
worker connections and a further 100 ms for late queries.

The reference is the previous successful local RPM recorded in
`dist/last-rpm`, falling back to the release pinned in
[scripts/performance/baseline.json](scripts/performance/baseline.json).
Each run measures both revisions again. Review `dist/performance.json` for
raw samples, load averages, medians, ranges and warnings. A median more than
20% slower triggers a warning. An incomplete run stops the build. The fixed
library detects regressions under controlled conditions. It does not predict
launch time with live media, scans or artwork.

## Run locally

Requirements: Python 3, SQLite 3.35+, PyGObject, GTK 4.12+, libadwaita 1, Pango 1.56+ for bundled fonts, FFmpeg tools including `ffprobe`, and Celluloid. `requirements.txt` lists the Python binding; the other runtime components are system dependencies.

The app and command-line scanner both open `user.db`. To test without upgrading your usual profile, use separate XDG data, configuration and cache directories and a private D-Bus session so the checkout cannot activate an installed copy of Seru.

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

A3 local headless verification: **307 tests total; 225 passed and 82 skipped** (79 display-dependent interface tests and 3 image-loader checks unavailable in the sandbox). Coverage includes safe benchmark snapshots, Favorites guidance/control labels, and ranked/editing state selection. Live GTK interaction was not performed.

Tests use temporary databases and media fixtures. The Genres test disconnects its theme handler during teardown so later theme changes cannot reopen its database.

```bash
python -m unittest discover -s tests -v
```

The suite covers parser regressions, migrations, index rebuilds and selected multi-library workflows. Display-dependent cases are skipped without a display, including in headless GitHub Actions runs. To use an in-memory desktop settings backend, run the following command.

```bash
GSETTINGS_BACKEND=memory python -m unittest discover -s tests -v
```

`verify_library.py` is a read-only inventory helper; pass configured roots when its defaults do not match your layout.

Measure Home and Favorites data loading on disposable copies of your real databases (GTK Python dependencies are required, but no display is needed):

```bash
python3 scripts/benchmark_dashboard.py --repeats 10
```

The script reads the default Seru data directory under `$XDG_DATA_HOME` (or `~/.local/share`), snapshots both databases using read-only source connections, and copies the ranking JSON. Use `--index`, `--user`, and `--favorites` to supply other existing inputs. It prints aggregate JSON results and deletes its temporary copies on exit. Close Seru first if you need the two database snapshots to represent a quiet matching state; each snapshot is individually consistent. Continue still checks real media availability without modifying media. Timings include repository open/close but exclude rendering and artwork. The [A3 results and measurement limits](SERU_PRODUCT_PLAN.md#a3--real-library-data-timings-commit-054--v54) record the actual 268-title library: Home favorites median 67.31 ms, complete Favorites data load 181.88 ms, picker scan 79.03 ms. The current ranking is empty; A4's targeted query stays below its 100 ms gate.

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
- Durable user data: `~/.local/share/seru/user.db` (schema 13 includes episode history, year corrections, Wishlist, Watching membership, playback progress, file corrections, storage history, and collections, with identity/file associations).
- Organization manifests: `~/.local/share/seru/operations/`.
- Artwork: `~/.local/share/seru/artwork/`.
- Episode thumbnails and titles: `~/.cache/seru/`.

Personal Favorites shows the Start Ranking empty state whenever there are no ranked entries, even if starred titles exist. Start Ranking opens editing mode, where Honorable Mentions and their Add to ranking controls are available.

Personal Favorites and its history use JSON files in the Seru user-data directory. On first use, valid package-side files are copied there without replacing an existing user copy; legacy backups are retained, and the package-side originals are preserved. Invalid legacy data is left untouched, and edits fail safely rather than replacing it.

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

This mapping is a project invariant: the current app version must always match the highest numbered `Commit-NNN`. See [PROJECT_RULES.md](PROJECT_RULES.md) for commit, data-safety, runtime, and delivery rules.

Obsolete patches, snapshots, duplicate assets, and one-off scripts are archived outside the project at `/home/iroddyan/Projects/Trash/Seru`. Its `_cleanup-manifest.json` records original paths and verification hashes. Earlier build milestones remain available in Git history.

## License

Seru is licensed under the GNU General Public License, version 3 or later (see [LICENSE](LICENSE)). The bundled fonts keep their own licenses, included beside each family in `assets/fonts/`.

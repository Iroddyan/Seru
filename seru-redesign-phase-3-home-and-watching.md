# Seru Redesign, Phase 3: Home, Watching and Statistics

Design track **D3**. Written December 16, 2026. **Requires Phase 1 (D1) and Phase 2 (D2).** It reuses the color tokens, the shared card progress overlay, the page header and the side switch.

**Status:** implemented for **Commit-029 / v2.9**. The user's December 17 request to implement, commit and push D3 supersedes the earlier hold and explicitly includes the Cartoons code/documentation changes. Tasks 3.1–3.5 and the focused Cartoons prerequisite are delivered together; M6/M7 remain separate. Final D3 verification is recorded below, separately from the earlier Cartoons maintenance check.

## Goal

Make Home answer "what do I watch next?" instead of "how big is my library?". Move library administration (counts, storage, quality, largest titles) to Statistics, where it belongs, and make the progress data that now exists visible on Home and Watching.

## Read this first

- Seru is the app name; the header shows the user's library name (D1 task 1.9), falling back to "Seru".
- The reviewer saw only the files in the handoff bundle. **Not seen, and must be read before editing:** the Statistics page (no Statistics file is in the bundle), `ui/playback_progress.py` (`progress_description` is imported from it), `library/summary.py`, `presentation/wording.py`, and the repository query layer. `database/progress.py` and `schema.py` were seen, but only partly relevant here.
- Same ground rules as the earlier phases: native GTK4/libadwaita, no blur, four bundled fonts only, check 150% text, `Commit-NNN` style, update README and product plan, no live data in tests. The Home/Watching/Statistics tasks 3.1–3.5 do not change scanning, schema or file moves. The user's separately authorized Cartoons prerequisite below is the explicit exception for mixed-content parsing, root configuration and reviewed renaming; it is not permission for unrelated migration. Target hardware is i5-4590, 8 GB RAM, Intel HD 4600.

## Added prerequisite: Cartoons roots and file naming

Added **December 16, 2026**, after the user created these folders and requested implementation and file renaming:

| Side | Configured root |
| --- | --- |
| Watched | `/mnt/Warehouse/Theatre/Cartoons` |
| Unwatched | `/mnt/Warehouse/Theatre/Telegram Downloads/Organized Titles/Cartoons` |

The user confirmed **keep animated films and cartoon compilations together under Cartoons**. Cartoons therefore supports non-Anime films, series and compilations; this supersedes the earlier series-only Cartoons / Animated Movies split. Anime series and films stay in Anime. Existing Animated Movies folders elsewhere are not automatically moved or reclassified.

**Current status:** prerequisite completed and verified **December 17, 2026**. Its code, tests and documentation are included with D3 in Commit-029 / v2.9, as subsequently requested. The live configuration and renaming were completed before the dashboard implementation.

**Outcome:** both roots configured; 7 Watched and 5 Unwatched titles indexed with zero scan issues. Six watched filenames were cleaned; GOAT and the five Unwatched filenames were already consistent. Filename tags use probed video/audio facts and release years already present in cached matches; the two compilations retain an unknown year. Mixed Cartoons scanning and organization preserve full sequel titles and recognize explicit episode/season context, including season-zero specials.

**Verification:** all 204 tests passed with display access, including six mixed-Cartoons regressions. A copied-database rehearsal passed before the authorized live operation. All 12 original file identities and added dates, all 12 poster matches (including two manual posters), and two launch events were preserved. These titles had no Favorites, ranked Favorites, Watching or progress associations to transfer. The erroneous Toy Story Treats and Zootopia+ auto-matches were removed. SQLite integrity/foreign-key checks passed. Both populated library pages were rendered from copied databases and visually checked. Local backups are in `~/.local/share/seru/operations/cartoons-setup-20261217T000735Z/`, with the rename journal linked from `rename-manifest.txt`. Broader M6 migration remains pending.

Scope and acceptance:

- Configure and reconcile the supplied roots as their existing Watched and Unwatched sides; do not infer completion or change Watching membership.
- Parse and organize mixed films, episodes and compilations in Cartoons. Keep complete titles, including numeric sequels; do not interpret a sequel number as an episode without evidence. Leave uncertain items for review.
- Rename only reviewed files within the authorized roots, using the existing no-overwrite, identity-checking and recoverable-operation safeguards. Preserve technical media facts and associated files; do not silently overwrite a destination.
- Preserve cached artwork, manual provider matches and overrides, original history and dates, favorites, Personal Favorites links, Watching membership and playback progress across renaming/reindexing. Validate associations before and after the live operation, and report any unresolved case instead of inventing a match.
- Verify film/series parsing and rename safety on temporary fixtures. Report live configuration, rename and preservation outcomes separately from automated tests.
- Keep Anime and unrelated libraries untouched. This focused prerequisite does not complete M6, authorize a global library migration, or add Mark as Watched.

## What the progress feature does and does not know (design constraints)

From `README.md` and `database/progress.py`:

- Seru stores **one progress record per title**: the last observed item (episode or movie), `position_ms`, `duration_ms`, and a completed flag.
- It captures progress **only for playback launched from Seru and only while Seru is open**. Anything watched elsewhere is invisible.
- Completion **does not advance** to the next episode, does not change Watching membership and does not move files.
- Therefore the interface may say **Continue** and **Resume**. It must **not** say "Up next", "Next episode" or "Watched" for anything derived from this data. Computing a next episode would reverse a stated product rule and is out of scope (see Parked work).

## Implementation decisions (delegated by the user)

1. **Continue is driven by saved progress, not Watching membership.** The plan keeps Watching membership separate from progress and from Recently Opened. Continue lists titles that have an incomplete saved item, most recently updated first, whether or not the title is in Watching. Selection-only records and zero positions do not offer Resume. The existing update timestamp orders eligible records; the schema is unchanged.
2. The Home order below.
3. Personal Favorites on Home is shortened, with the full list one click away.

## Home target

```
Header: welcome line + one-line summary (single, labeled scope)
Continue            hero (most recent incomplete item) + row of up to 6 more
Recently Added      existing carousel, unchanged behavior
Pick for me         one button
Personal Favorites  top 8 + "See All"
Top Rated           existing row
```

Moved off Home to Statistics: the six stat tiles, the Titles added / Storage / Quality charts, and Largest Titles.

## Tasks

### 3.1 Repository: continue items

Add a repository query (for example `continue_titles(limit)`) returning cards for titles whose saved item is incomplete.

- Output per entry: the shared `TitleCardData` fields, plus the item label (season/episode or "Movie"), `position_ms`, `duration_ms`, and the cached `backdrop_path`.
- Skip anything whose file is not available. Never guess a replacement for a missing, replaced or ambiguous file (README rule).
- Run it off the GTK thread like the other Home loaders, and ignore stale results the way the Watching page does.
- Check that the progress table stores a last-updated time. If it does, order by it. If it does not, report that to the user before inventing a column (schema changes are out of scope).

**Acceptance:** tests on temporary databases cover: no progress, incomplete episode, incomplete movie, completed-only title (excluded), unavailable file (excluded), title with progress but not in Watching (included), ordering.

### 3.2 Continue hero and row (`home.py`)

- **Hero:** a wide card using the title's cached backdrop at its display size (do not decode the full-size image). Content: title; the item line ("Season 2 · Episode 5" or "Movie"); `progress_description(progress)` for the time ("14:20 of 23:40"); a **Resume** button (the same resume code path as the detail page); a thin progress bar along the bottom edge in `@accent_bg_color`.
- **Fallback when there is no backdrop:** the poster beside a plain panel background (`@card_bg_color`). No blur and no gradient wash.
- Text over art needs a scrim; reuse the existing `.hero-left-scrim` values from `library_style.py` and check legibility on bright backdrops.
- **Row:** up to 6 further incomplete items as backdrop cards (the Personal Favorites compact backdrop card is a good base) with the progress bar overlay from D1.
- **No data:** when there is no incomplete progress at all, **do not render an empty Continue section.** Home simply starts with Recently Added. Put the explanation ("Progress is recorded for playback started from Seru.") in the Watching empty state and as a tooltip on the Continue heading, not as permanent Home text.
- Section heading is **Continue**. Do not write "Continue where you left off", which implies completeness the data cannot provide.

**Acceptance:** display-backed tests render Home with fixtures for each progress state in 3.1, plus a missing backdrop; Resume launches the correct item; first-viewport screenshot at 1920×1080 shows Continue (when data exists) and the top of Recently Added.

### 3.3 Reorder and simplify Home

- Reorder as in "Home target".
- **Pick for me:** "Pick for me" and "Pick Another" currently both exist and do the same thing. Keep **one** shuffle button (label **Pick Another**, with the heading "Pick for me" kept). Its filters use shared vocabulary: Library (All Libraries, Anime, TV Shows, Movies, Cartoons) and State (**Any**, Watched, Unwatched).
- **Recently Added** filter says "Anything" today; change it to the same State vocabulary (**Any**, Watched, Unwatched).
- **Personal Favorites row:** show the top 8 and a **See All** link to the Personal Favorites page.
- **Summary line:** `_summary_line` currently prints counts across both sides (for example "113 anime · 21 shows · 125 movies · 1.4 TiB"). Keep it as the **only** count on Home and make its scope explicit ("All titles: …"). The tile that said "Library 184 titles" is a Watched-side-only number and moves to Statistics with an explicit label.
- Home must load without blocking: sections load in parallel off the main thread and appear as they arrive, with a dedicated local-query pool. Inspection found the prior Home queries were synchronous; D3 replaces that behavior.

**Acceptance:** Home is at most about two viewport heights at 1080p (screenshot check, not a unit test); no number on Home uses a scope different from the summary line; no duplicate controls.

### 3.4 Statistics page

First **diagnose**: the Statistics page currently shows "No statistics yet. Rescan the library to build the local index." while Home displays live statistics from the same library. Read the Statistics implementation, find the data source it requires, and fix the cause. Do not hide the contradiction behind a different message. Report what was wrong in the commit message.

Then move the modules from Home into Statistics, in two sections:

- **Library:** the six tiles, Titles added, Storage, Quality, Largest Titles.
- **Watching:** progress-based figures only if they can be computed honestly from saved progress (for example titles in progress). Do not present summed file durations as viewing time.

Wording and scope fixes:

| Today | Becomes | Why |
| --- | --- | --- |
| "Screen time" | **Library Runtime** | It is the summed duration of files, not time watched |
| "Downloads" tile | **Unwatched** | "Downloads" is not in the agreed vocabulary |
| "Library 184 titles" | **Watched** (with its counts) | Scope was unlabeled |
| Any figure | Label with its scope (All, Watched, Unwatched) | Titles on both sides count once in All and once per side |

**Chart palette:** charts must not borrow the accent (interaction) or gold (merit). Use a categorical set from the libadwaita palette names (`@blue_3`, `@green_3`, `@orange_3`, `@purple_3`, `@light_5` and similar, not hex), and keep one fixed color per category (Anime, TV Shows, Movies, Unwatched, Other) on every chart. Replace `.home-seg-4` (`#e5a50a`) and the accent-colored `.home-chart-bar` (bars may stay accent-tinted only if the chart is a single series; otherwise use the palette). Keep an accessible text equivalent for every chart.

**Acceptance:** Statistics renders on a library with data; the empty state appears only when the index truly has no data; tests cover the figures' scopes.

### 3.5 Watching page

- Use the D1 card (progress on the poster) and add the progress caption ("S2 E5 · 14:20 of 23:40") as the card's meta row.
- Add a filter chip **In Progress** and a sort option **Recently Watched** (order by progress update time; entries without progress sort last). If the progress table does not store a timestamp, skip the sort and tell the user.
- Keep Library and Availability filters and the search. The empty-state copy gains one sentence: "Progress is recorded for playback started from Seru."

**Acceptance:** display-backed tests for the new filter and sort, including entries without progress and unavailable entries.

## Parked work (not in D3; do not start without a decision)

These are data or product changes, not styling. Keep them out of the design commits.

1. **Genre normalization.** Duplicates come from mixing TMDB movie and TV vocabularies with AniList: Action / Action & Adventure; Sci-Fi / Sci-Fi & Fantasy / Science Fiction; War / War & Politics. Needs an alias map and a decision on how it affects the index and filtering.
2. **Synopsis.** Provider cache payloads may contain overview text, but no synopsis interface is delivered here. Review cache completeness and sync needs before adding a detail-page presentation.
3. **"Up next" / next episode.** Needs a product decision, because it reverses the rule that completion does not advance.
4. **Per-episode watched state.** The database holds one progress record per title.
5. **Years page** (M7) and the **Mark as Watched…** workflow (M6).

M5 is complete. Genre normalization and synopsis presentation still need their own product decisions and are not part of D3; neither is implicitly included in M6 or M7.

## Verification results

- **217 tests passed** on December 17, 2026 with GTK display access and temporary data; this includes nine D3 display tests and six Cartoons tests.
- D3 display coverage includes independent async sections, stale results/errors, retry, Continue with zero/one/seven eligible items, missing backdrop, Resume identity/file checks, all-font 150% card geometry, Watching filters/sorting and all-library Statistics.
- Temporary fixture screenshots covered Home with no progress, one item and seven items, missing backdrop, both Statistics sections, and Watching with and without progress. Dark and light themes and all four bundled fonts were inspected. Home, Statistics and Watching stayed usable at 1120×520 and 150% text.
- On the Core i5-4590 test machine, a synthetic 200-title fixture at 1920×946 measured Home first paint at 17–27 ms and Continue availability at 80–180 ms. These local fixture timings do not represent real-library startup or online metadata work.
- The focused Cartoons prerequisite retains its separate 204-test and live-operation record above. README and product plan record the delivered D3 scope and verification.

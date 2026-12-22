# Seru Product Plan

Updated **December 22, 2026**. Current version: **v11.7 (Commit-117)**. Original reviewed baseline: **Commit-017** (`62b529b`). M1–M4 were subsequently implemented through Commit-022.

This document separates current behavior, requested changes, confirmed decisions, recommended details, and acceptance criteria. [README.md](README.md) provides the project overview and running instructions. Update both as implementation proceeds; record implementation and verification separately.

## P5 grid reload follow-up (Commit-117)

Library switches used to rebuild filter checkboxes for the previous library
and again for the next one, even with Filter closed. Seru now stores the
available names and builds the checkboxes when the popover opens. Open
filters still update when the library changes. Inactive filters skip
per-title normalization during matching.

The episode layout and Unwatched summaries reuse folder classifications.
Each of three caches holds at most 256 entries keyed by parent directory
and, where applicable, season. File counts and episode coverage still use
the current rows. The caches contain no widgets or provider records.

### GTK reload verification

Twelve alternating pairs compared Commit-116 with the isolated candidate
on fresh copies of the same 257-title, 5,770-file library. Each process
reloaded all eight Watched and Unwatched grids, rotating the starting view.
All 268 card appearances matched in order, data and tooltip text. The
candidate finished sooner in nine pairs. Times are medians of per-run sums.

| Eight grid reloads | v11.6 | v11.7 |
| --- | ---: | ---: |
| Elapsed | 880.9 ms | 556.9 ms |
| Main-thread CPU | 786.4 ms | 509.3 ms |
| Episode coverage CPU within retrieval | 246.6 ms | 125.2 ms |
| Filter option updates CPU | 74.8 ms | 5.0 ms |

These offscreen GTK Broadway measurements include database setup, file
summaries, filters and widget construction with poster placeholders.
They exclude artwork decoding, opening Filter, navigation and screen paint.
The earlier five-pair v11.6 median of 1,468 ms varied considerably on
retest. The comparison above uses a fresh v11.6 baseline. It identifies
costs shared with v11.5 and does not establish that P5 introduced them.

A separate comparison of retrieval, filtering and download summaries across
v11.5, v11.6 and the candidate matched 48 ordered result sets. In a fresh
candidate process, 12,330 story folder lookups required 284 parses.

In a separate test with the pending coverage pause on both sides, the
eight-view data-only median rose from 124.3 to 134.0 ms. In 40 alternating
pairs with identical rows in one process, the changed filtering and
Unwatched summary functions used 28.3 ms of CPU before and 13.5 ms after.

The headless sandbox run passed 573 tests and skipped 190 display and
image-loader checks. The final GTK run is pending.

## P5 library card retrieval (Commit-116)

Watched and Unwatched grids, compact title cards and recent arrivals now
read user data for up to 500 requested titles at a time. Each batch keeps
the input order and matches on both library and title key. Manual provider
choices suppress automatic matches even when the chosen record is missing.
Titles without provider data retain their year corrections, Watching and
Favorites flags. Card fields share a single decoded provider record.
Filename fallback checks both sides in one pass. Database schemas, scan
behavior and widget construction are unchanged.

### P5 verification

Seven alternating pairs compared Commit-115 with the isolated P5 candidate
on fresh copies of the same 257-title, 5,770-file snapshot. Each process
traced SQL during warmup and timed retrieval on an open repository with
tracing off. All 88 ordered result sets matched field for field, including
both sides, every sort in both directions, searches, Favorites and rankings.

| Data retrieval | v11.5 median | v11.6 median | SQL before | SQL after |
| --- | ---: | ---: | ---: | ---: |
| Anime · Watched | 172.2 ms | 127.4 ms | 429 | 4 |
| Anime · Unwatched | 170.0 ms | 143.0 ms | 291 | 4 |
| TV · Watched | 24.0 ms | 24.4 ms | 33 | 4 |
| TV · Unwatched | 70.3 ms | 58.2 ms | 105 | 4 |
| Movies · Watched | 39.3 ms | 14.2 ms | 505 | 2 |
| Movies · Unwatched | 10.6 ms | 7.7 ms | 151 | 2 |
| Cartoons · Watched | 16.2 ms | 11.6 ms | 75 | 5 |
| Cartoons · Unwatched | 4.7 ms | 2.5 ms | 37 | 2 |
| Eight views combined | 521.3 ms | 416.2 ms | 1,626 | 27 |
| All preferred compact cards | 245.5 ms | 119.2 ms | 1,573 | 5 |
| 15 recent arrivals | 36.5 ms | 25.0 ms | 97 | 6 |

The combined median uses the sum of eight reads in each run. Timings varied
with system load. The five-title Watched TV view was effectively unchanged.

Five pairs on isolated GTK Broadway showed a slower combined grid reload
median, from 930 to 1,468 ms. The ranges overlapped (768–1,745 ms before
and 764–1,711 ms after). These tests included filters, file summaries and
widget construction with poster placeholders. The grids were off screen.
Navigation, image decoding and painting were excluded.

These measurements do not establish a speedup on the live desktop.

With 32, 500, 501 and 5,000 synthetic films all requiring filename years,
both library and compact reads took 3, 3, 4 and 12 statements respectively.
Regression tests also cover constrained SQLite parameter limits, repeated
identities, metadata precedence, artwork and flags. SQL ceilings were
lowered for the affected pages while keeping the release baseline pinned.
The headless suite ran 759 tests with 185 display-dependent skips.
All 759 passed on the isolated GTK display.

## P4 directory queries (Commit-115)

Genres, Studios and Years now read indexed titles and stream cached metadata
in two queries. Watched and Unwatched files share a single title within each
library. Manual metadata choices still take precedence. Studios uses the
same library and display order to choose names and logos. Years reads
corrections separately and checks filenames across both sides in one
additional query when needed. Opening a directory entry still uses the
existing title results page. Database schemas are unchanged.

### P4 verification

Seven paired runs compared Commit-114 with the isolated P4 candidate, alternating
which ran first. Each process used fresh copies of the same library snapshot
with 257 titles and 5,770 files. The medians below cover data retrieval after
one warmup. SQL tracing ran separately. Years includes opening its repository
(13 statements). Genres and Studios use an open repository in this measurement.

| Directory | v11.4 median | v11.5 median | SQL before | SQL after |
| --- | ---: | ---: | ---: | ---: |
| Genres | 469.7 ms | 18.7 ms | 2,321 | 2 |
| Studios | 432.5 ms | 20.4 ms | 2,321 | 2 |
| Years | 365.2 ms | 27.2 ms | 1,565 | 17 |

All 26 genre counts, 374 ordered studio records including logo choices and
34 year groups matched. Separate tests at 32, 500, 501 and 5,000 titles
verified that retrieval takes two statements for Genres and Studios and
four for Years with filename fallback on an open repository. The tests
also lower the SQL limits for first and repeat visits without changing
the pinned release measurements.

Five additional pairs measured GTK grid construction on an isolated
Broadway display using the same snapshot and a copy of the logo cache.
Each run measured the time to populate the grid on the first two reloads,
including the Years worker. These timings exclude on-screen painting,
navigation transitions and waiting for asynchronous logos. Studio downloads
were disabled. The default filter showed 85 multi-title studios.

| Directory | First reload, v11.4 → v11.5 | Repeat reload, v11.4 → v11.5 |
| --- | ---: | ---: |
| Genres | 898.3 → 800.5 ms | 1130.2 → 389.8 ms |
| Studios | 586.8 → 161.7 ms | 599.8 → 170.7 ms |
| Years | 457.8 → 75.4 ms | 484.2 → 66.6 ms |

The first Genres reload varied from 428 to 885 ms on the candidate. In a
separate five-reload profile the 26 SVG icon calls took a median 66% of
grid construction time. P4 leaves icon rendering unchanged.

The headless suite ran 756 tests with 185 display-dependent skips.
All 756 passed on the isolated GTK display.

## P3 scanner optimization (Commit-114)

Seru finishes index cleanup and title review checks once per root or watcher
batch. It still parses the files and applies corrections on every scan. It
skips redundant content writes and only looks for a relocation when a path
is new. The scanner adds a nonunique location, device and inode index to
the rebuildable database on its first scan. Ambiguous identities do not
trigger an inferred rename. Index schema 2 and user schema 13 are unchanged.

Unchanged startup and manual scans keep the current library cards in place.
Review counts, activity reporting and metadata sync continue. Scans following
file operations, library reconfiguration or drive recovery still refresh the
view because those operations can change the index before scanning begins.

### P3 verification

The comparison used the Commit-113 source and the isolated P3 candidate.
Every run used a fresh database copy and read the same eight media roots.
The library contained 257 titles and 5,770 files. The timings cover the
scanner including commits, discovery and first creation of the lookup index.
They exclude copying, repository initialization, GTK and metadata sync.
Filesystem caches stayed warm. Media probing was disabled in both versions.

| Operation | v11.3 median (range) | v11.4 median (range) |
| --- | ---: | ---: |
| Unchanged rescan, five alternating pairs | 21.436 s (21.162–22.103) | 1.924 s (1.908–1.999) |
| Empty index, three alternating pairs | 15.409 s (14.954–32.440) | 3.243 s (2.321–3.321) |

Each unchanged run reused all 5,770 probe records, with zero errors and zero
stale removals. Cleanup calls dropped from 5,778 to eight and SQLite index
row changes from 127,092 to eight root timestamps. All pairs passed integrity
and foreign-key checks. Index contents matched excluding scan timestamps
and, for rebuilds, new discovery timestamps. Durable table contents matched.

All 752 tests passed on a private GTK Broadway display. The headless suite
passed 567 and skipped 185 display-dependent tests. New cases cover cleanup
frequency, rollback, partial walks, renames, hardlinks, file corrections,
watcher updates, unchanged grids and removal of the last visible file.
GNOME paint latency, cold storage and fresh FFmpeg probes were not measured.

## Performance guardrails (Commit-113)

[AGENTS.md](AGENTS.md) requires lazy page loading, batched list retrieval and
signal handlers that release replaced widgets. The fixed library covers all
eight library grids, Home, Watching, Personal Favorites, Wishlist, Studios,
Genres, People, Years, Collections, Top Rated, Statistics, Review and Settings.
Headless tests trace core retrieval. Display-backed tests check full visits,
including startup and return navigation. Current SQL ceilings preserve the
v11.2 costs of legacy retrieval paths. Batching those paths remains separate work.

The RPM script compares five alternating runs per revision before packaging.
A warning flags each median more than 20% slower than the previous release in
the same session. See [performance checks](README.md#performance-checks-before-packaging)
for the measurement boundaries. Page caching remains out of scope.

The initial baseline used ten isolated runs of Commit-112 on Fedora 44 with
GTK Broadway. All 42 SQL counts were identical across runs. Comparing the
same revision in two groups of five flagged ten short visits above 20%.
Use the reported ranges to investigate noise and repeat flagged comparisons
on the target desktop. Broadway measures readiness at idle and cannot verify
GNOME paint latency. All 743 tests passed on the private GTK display, including
the eight startup combinations, SQL budgets and discarded-card checks.

## Home widget lifetime (Commit-112)

Home looks up each section’s parent when its visibility changes. Continue actions resolve the current card through a weak reference when clicked. Replacing a banner or shelf can now release its old controls. Page loading, caching, navigation and database schema 13 are unchanged.

Both weak-reference tests failed on v11.1 and passed with the fix. All 735 tests passed on a private GTK Broadway display, including section visibility, feature rotation, playback buttons and menu actions. In a copied profile, Home’s settled private memory started at 78.45 MiB and stayed within 96.20–97.47 MiB from reload 12 through 20. It measured 97.09 MiB after four seconds idle. No tracked old section containers, slots, Continue cards, headers or Recently Added rows survived any of the 20 reloads.

## Card lifetime (Commit-111)

Watching menu callbacks use native GTK weak references to the card and popover. Removing a card can now release it even after opening the menu. Page refresh behavior, artwork caching and schema 13 are unchanged.

Both new GTK tests failed against Commit-110 and passed with the fix. They cover poster, Unwatched and ranked Personal Favorites buttons, secondary click, Shift+F10, the Menu key, action identity and removal with an open menu. On a private GTK Broadway display with a copied library, 20 Top Rated rebuilds released all 255 buttons each time. Settled private memory after removal was 89.7 MiB on the first cycle and 90.9 MiB on the last. These measurements exclude desktop rendering costs.

## Top Rated batch retrieval (Commit-110)

**P2 only.** Top Rated reads the effective metadata and user flags together, retrieves preferred-side cards in groups of up to 500 title IDs and restores the original ranking order. Filename years and curated episode coverage also use grouped reads. Home's limit counts only titles with available cards. Schema 13, page refresh behavior and poster construction are unchanged.

**Verification.** The copied library returned the same 255 cards in the same order as v10.9. All fields matched across the full list, each of the four library filters and Home's first 12 results. A separate SQLite trace of the full ranking counted 5 statements across both databases, down from 1,819. The number varies with batch count, missing years and curated series. The regression tests cover ties, overrides, artwork, side selection, coverage, missing files and statement counts through 501 titles.

Five alternating source pairs ran in one GNOME Wayland session with startup scans active. Each process opened Top Rated, Genres, Top Rated and Genres in sequence. Measurements run from sidebar selection to the first idle callback after a populated frame. One P2 first visit lacked keyboard focus.

| Top Rated | v10.9 median (range) | v11.0 median (range) |
| --- | ---: | ---: |
| First visit | 2,510 ms (1,775–4,106) | 1,373 ms (887–2,673) |
| Return visit | 1,615 ms (1,409–2,069) | 846 ms (656–1,239) |

All 730 tests passed on GTK Broadway. The headless suite passed 555 and skipped 175 display-dependent cases. Genres was profiled separately. It still lists all four libraries and reads metadata again to count genres. Its implementation was outside P2.

## Startup page loading (Commit-109)

**P1 only.** Seru constructs the navigation controls and empty page containers at startup. Navigation populates the restored library side. Top Rated and Genres wait for their first visit, as does the Years counting job. A theme change, filter notification or new playback session cannot start these queries or load Watching before its first visit. Watching retains the current playback snapshot. First-run Setup previews folders only when needed and hands its toolbar to library navigation on completion.

Startup scanning, file monitoring, the Review badge, query implementations and subsequent visit behavior are unchanged. The database remains at schema 13.

### Source comparison

Five alternating v10.8 and v10.9 pairs per destination ran in one GNOME Wayland session using isolated copies of the same profile with startup scans enabled. Times run from process creation to the first GTK idle callback after the restored page painted. The windows were mapped without keyboard focus. One incomplete v10.8 attempt timed out and the pair was repeated. The session retained OS caches between launches.

| Restored destination | v10.8 median (range) | v10.9 median (range) |
| --- | ---: | ---: |
| Movies · Watched | 6,811 ms (4,943–8,619) | 3,325 ms (3,065–4,065) |
| TV Shows · Unwatched | 4,878 ms (4,545–6,009) | 2,060 ms (1,815–2,543) |

All ten P1 launches populated only the restored page. The Movies runs also checked that Top Rated, Genres and Years produced matching counts on first opening. Those visits still perform their full queries. No work on return visits or GTK presentation is included.

**Verification.** All 726 tests passed with GTK Broadway. Headless testing passed 551 and skipped 175 display-dependent tests. Regression tests cover startup on both library sides, Setup completion, first visits after metadata changes, theme and filter notifications, playback before opening Watching and returning to Top Rated from global search. A separate narrow-window Settings test intermittently failed on GNOME Wayland on the baseline and P1. Its switcher bar visibility check remains open.

## Watching and series progress (Commit-108)

**Implemented in v10.8.** Seru reads schema 13 without a migration. It uses cached data and existing playback history. No scan, media move or metadata refresh is required.

Watching has a separate row of five wrapping tabs with filtered counts. Grid and list cards show the current playback time and a separate series meter. Progress sorting uses the series fraction for episodes and the file fraction for movies. When an episode is finished with no next action, **Episodes** opens the title for selection. Movie replay and active playback controls remain available. Statistics links to the same groups.

| Evidence | Viewing state |
| --- | --- |
| Playing, paused or resumable, including a rewatch | In Progress, retaining previous episode completions |
| Required episodes missing or unfinished, uncertain numbering, unknown run status or local counts only | In Progress for tracked titles |
| All required releases watched and the run is ongoing | Caught Up, eligible for a spare Home Continue slot |
| All required episodes watched and the run is final, or a movie is complete | Finished |
| Manually saved | Up Next independently of viewing state, including unavailable entries |

All shows each title once. The existing minimum resume time still applies. A short checkpoint cannot hide earlier confirmed completions. Watching uses the same story units, custom ranges, canon rules and broadcast limits as Episode coverage. Within each unit the numerator counts distinct required numbers covered by uniquely matched, completed files across both sides. Specials, duplicate copies, ambiguous fingerprints and replaced files cannot add credit. Folder placement alone contributes none. A verified total includes missing released episodes. Percentages round down so an incomplete run cannot display 100%. With unverified totals, cards label the local count and omit the percentage.

### Verification of Commit-108

All **721 tests passed** under GTK Broadway with fatal criticals enabled. A separate headless run passed **551** and skipped **170** display-dependent tests. Both runs used disposable source copies, profiles and private D-Bus sessions. The nine additional tests cover overlapping episode ranges, season restarts, canon, status uncertainty, missing and replaced files, short checkpoints, replay, release changes, sorting and queue overlap. Updated GTK fixtures check the series meter in both layouts and navigation from Caught Up. The Credits dialog test still emitted a nonfatal GtkBox width warning. The isolated sessions also reported desktop portal or bus diagnostics.

Live GNOME interaction and real Celluloid playback remain unverified for v10.8. The test runs used schema 13.

### Review checks for Commit-108

In a disposable profile, finish only the last episode of a two-episode run. Expect 1/2 in In Progress. Finish the other episode and check Caught Up for an ongoing range or Finished for a final range. Extend the required range to three and expect 2/3 in In Progress. Save the title for Up Next, switch layouts and compare the Statistics links with the corresponding tabs. Confirm that replaying an episode preserves its completion while the time bar follows playback.

## Per-episode playback history (Commit-107)

Seru records observed playback and explicit finishes in the same database transaction as Continue. Each record uses the durable title progress ID and the file’s device, inode, size and modification time. A double episode shares one timeline. The first recorded completion survives a rewatch, while the latest position can change. Completion follows the existing explicit finish or 95% rule. Clearing a title’s progress clears its episode records.

Schema 13 imports a title’s last checkpoint only if it identifies an episode file by its full fingerprint and contains a positive position or a completion flag. Launches, selections, folder placement and gaps in episode numbers provide no evidence of completion. A missing or replaced file keeps its history. Its replacement starts independently. Within the resolved title, the history reader checks the file fingerprint before attaching an index ID and leaves duplicate matches unresolved. Use it off the GTK thread.

Seru v10.7 added the history records and reader used by Commit-108.

### Verification of Commit-107

**Migration.** After the review fixes, an upgrade of a disposable schema 12 database copy preserved all 28 application tables and their 151,017 rows. Schema 13 imported nine eligible episode checkpoints, three completed. Reopening left the same nine records and one verified pre-upgrade backup. SQLite integrity and foreign-key checks passed.

**Automated tests after the fixes.** All 712 tests passed on GTK Broadway in 170.441 seconds with critical diagnostics treated as fatal. No tests were skipped. The headless run passed 543 tests and skipped 169 display-dependent cases. The SQLite connection trace recorded no database opens in the working directory. Checksums of the live databases, settings and existing working-directory databases were unchanged.

The Credits dialog test passed with the same nonfatal GTK warning about measuring a `GtkBox` at zero width seen before the fixes. The isolated desktop session also logged portal and D-Bus warnings.

**Live playback before the review fixes.** Two disposable profiles on GNOME 50 Wayland used Celluloid 0.30 with mpv 0.41.0 and two synthetic H.264 episodes. The checks activated visible GTK controls programmatically and used the player’s private socket to pause and inspect playback. They did not exercise physical mouse or keyboard input.

| Check | Observed result |
| --- | --- |
| Open a title and finish episode 1 | Opening created no record. Natural playback to the end recorded completion and offered episode 2. |
| Recover after an interruption | The first run stopped unexpectedly during episode 2. The cause is unknown. Home resumed episode 2 at the saved 31.067 seconds. |
| Pause and restart both apps cleanly | Both records persisted with only episode 1 complete. Home showed episode 2 at 0:35 of 1:30. The saved position was 35.067 seconds and the first resumed sample was 35.133 seconds. |
| Replay episode 1 | Its position changed to 2.267 seconds. Its first completion timestamp and episode 2’s position of 37.133 seconds stayed intact. |
| Check the 95% rule before end of file | In the second profile, episode 1 was incomplete at 11.000 of 13 seconds and complete at 12.467 seconds. |
| Confirm **Mark finished** for episode 2 | Seru recorded completion without a playback position, another launch or a file move. |

Both profiles retained two records with matching file fingerprints. Watching membership stayed empty. The live databases and settings matched their original checksums, and the live user database remained on schema 12. Only synthetic media was used.

### Review fixes for Commit-107

Ten new tests cover the four review findings. The playback checks below use disposable files and repository calls, including the same Continue action that Home uses. In ten additional trials, two concurrent saves under the reused name shared one new progress ID. Clearing the renamed title left the new title’s checkpoint intact in every trial.

| Finding | Implemented behavior and regression check |
| --- | --- |
| Reused title name | An old name remains a lookup alias while it has no indexed files. If another title reuses it, a unique fingerprint match keeps the moved title’s history separate. The tests cover both lookup orders after a rebuild, independent saves and clears, rollback after a failed save and a move back to the original name. |
| Manual finish | Home’s **Mark finished** action for the next episode retains that file’s last known position and duration. Episode 2 kept its 42-second position and 100-second duration in both Continue and history. An unplayed episode still has no position. |
| Missing duration | A later sample for the same file uses its prior duration. With a known duration of 100 seconds, 94.999 seconds remained incomplete and 96 seconds recorded completion. A position beyond the old estimate invalidates that estimate. A replacement file inherits no timing. |
| GTK test isolation | The Genres fixture uses a temporary database path and disconnects its theme handler before releasing the repository mock. A simulated dark-mode notification after teardown no longer reloads the page. |

## Episode gap detection (Commit-106)

Implemented in v10.6. The current index supplies ownership across both sides. Coverage deduplicates overlapping episode ranges and keeps seasonal, cour and named story units separate unless an explicit numbering map connects them. An ambiguous mapping suppresses alerts. For TV and cartoon series the last aired episode limits ongoing season counts. Without a verified total, only internal numbering holes in the same unit can be reported. Unclassified anime stay unverified. No file changes or automatic playback skips occur.

Series details, both library filters, card tooltips and Statistics use the same coverage report. Manual required lists support absolute or season-relative numbering. A schema 12 table in `user.db` stores title policies by library and title key. Continued playback uses the active policy. Commit-107 tracks per-episode viewing history separately from coverage. The release calendar remains separate work.

The existing Naruto runs are preserved. [Bleach](https://www.tv-tokyo.co.jp/broad_tvtokyo/program/detail/201203/10155_201203271800.html) includes regular episodes through 366. [One Piece](https://one-piece.com/anime/82905/index.html) includes regular episodes through 1,180 and can advance from cached AniList next-airing data. Anime Filler List supplies classifications for [Death Note](https://www.animefillerlist.com/shows/death-note), [Black Clover through 176](https://www.animefillerlist.com/shows/black-clover) and optional canon-only overrides for [Bleach](https://www.animefillerlist.com/shows/bleach) and [One Piece through 1,168](https://www.animefillerlist.com/shows/one-piece). Ongoing catalogue entries represent verified boundaries. Subsequent releases need new classifications or manual ranges.

Verification used temporary fixtures and copies of both databases. Existing user tables matched the pre-upgrade backup and SQLite integrity and foreign-key checks passed. The headless suite passed 523 tests with 171 skipped. Display-backed interaction and live playback remain unverified.

## Home discovery (Commit-105)

New Episodes follows Up Next and precedes Recently Added. An existing custom layout gains New Episodes immediately before Recently Added and retains its other choices. Hidden sections skip their queries. Each row loads independently and shows at most 15 cards.

New Episodes groups numbered local arrivals from the past 14 days by series, preserving gaps, ranges and named story units. The initial batch for each title is excluded, including imports across multiple roots during one full scan. State defaults to Unwatched. The shelf also filters by library, Watching membership and Personal Favorites ranking. Cards use local episode thumbnails over backdrop and poster fallbacks. Opening focuses the earliest qualifying episode. Play checks title identity, location and file fingerprint before launching. Secondary click provides Watching actions.

Recently Added ranks each title once by its original discovery timestamp across both sides. Its existing filters choose which files the card represents. See All uses the same order and filters, 48 titles per page. New badges use the same 14-day window. Playback and provider air dates do not affect either shelf.

Discovery tables extend user schema 11 additively. The baseline records first-known dates for titles and episode numbers from the existing index. File replacements, duplicate encodings and rescans preserve the recorded dates. A flat or unnumbered season uses season key zero. Unnumbered episodes do not generate arrivals. Removed items retain their history but only currently indexed files can appear. The 14-day window is evaluated when the row loads.

Offline tests cover imports, upgrades, side changes, transfers, rebuilds, ranges, filters, paging, playback checks and incremental scans. A migration on a library copy recorded 257 titles and 5,611 episode identities with no initial episode alerts. Live GTK layout and Celluloid playback remain unverified.

## People (Commit-104, refined in Commit-105)

People sits between Genres and Years. It uses saved staff identities and current local titles from Anime, TV Shows, Movies and Cartoons. The initial view shows creative leads with two or more qualifying titles. Filters can include single-title leads, show all staff or restrict results to one library or role. Name searches include linked names and all staff within the chosen library and role.

The directory sorts by most titles, name or highest average rating. Each qualifying local title counts once per person, even when they held several jobs. Unrated titles count toward totals and are excluded from averages. People without ratings sort last by rating. Portraits load for visible cards in groups of up to three concurrent requests. Each page holds up to 48 cards. Long names and roles wrap within the card. Opening a card carries the selected library into the filmography. Library and role filters work together on the profile. Back restores the original directory filters.

Filmography cards reserve two title lines, emphasize up to two roles, and keep 10 px below the credit details. The tooltip includes the full title and all roles. Local episode counts include distinct episodes across Watched and Unwatched. Provider episode references and aggregate credit counts stay separate. Titles with only a Special Thanks credit sort last.

Offline checks cover identity links, combined filters, counts, credit formatting, averages, paging, rematches, navigation and portrait scheduling. A library copy confirmed three Cartoons titles and ten across All Libraries for Gary Rizzo. Live desktop verification of both grids remains pending.

## Title details (Commit-104)

Studios and Genres have labeled links. Single groups need no dropdown. A later season, cour, arc or part keeps its name as a plain heading. All four title-page heroes omit the synopsis, including movies. Home retains its separate banner text.

For the separately indexed Cyberpunk sequel, title details and the Home feature use TMDB season 2 names for local season 1 and a still from the sequel’s first indexed episode. The original keeps its existing art and episode names. Neither the library numbering nor playback history changes.

## Creative credits (Commit-104)

Title details show up to four prioritized credit rows with ⦁ between visible names. The [detail page rules](docs/DETAIL_PAGES.md) list the roles per library. Select a name for a local filmography, filter it by role, or use Linked Profiles to join or separate two provider identities. Filmographies load portraits on demand from saved staff profiles and fall back to initials. The searchable Full Credits dialog includes episode staff and the original provider roles.

Opening a title and Update Details share a durable credit cache. The additive tables extend user schema 11 so the installed v10.3 build can still open the database. The rebuildable file index holds no person links.

Offline checks cover provider responses, re-matching, profile links, title transfers, index rebuilds and backfill. The migration preserved all existing rows on a copy of the library and the installed build reopened it. The owner reviewed title heroes for all four libraries on the desktop. Live provider error handling and portrait downloads still need verification.

## Home Continue actions and title details (Commit-103)

Home puts playable titles first and fills spare Continue slots with caught-up series, excluding finished movies and series known to have ended. Scans refresh Continue on an open Home page. Episode gaps require confirmation. Start over reloads the exact file at zero even when paused. Mark finished confirms the displayed item, checks its fingerprint and saved progress, and changes the current checkpoint without launching or moving media. Hiding only affects Home’s Continue section. Playback history and saved Up Next membership stay intact.

Title details use the same optional TMDB logo, dark-logo treatment and two-line text fallback as the Home feature. The watch line uses the actual next action. A completed checkpoint at the end of an uninterrupted local season followed by the next season’s first episode can show “In progress | S1 complete (12/12) · Next: S2E1”. Cached season totals, when available, must agree. An entirely Watched previous season can also establish that transition. This is a display summary based on local files and a single checkpoint. It creates no per-episode history. Gaps and named units retain their own labels. The final available episode has no synthetic next action.

Headless fixtures cover state changes, confirmation races, hidden titles, folder selection, season boundaries, logo requests and paused restarts with fake Celluloid IPC. Desktop checks remain for logo sizing, keyboard focus after Choose episode, menu placement, file-manager selection and live playback. No database migration is needed.

## Home featured banner (Commit-102)

The banner keeps manual rotation and stable selection. Artwork and More info open details. The primary button follows the current playback action, including episode-gap confirmation. The overflow menu shares Up Next membership with Pick for me. Smaller Continue cards and the Watching layout retain their existing designs.

A matched title can use a transparent TMDB logo. The banner starts with text, keeps it when no suitable logo is available, and uses a portrait poster if the backdrop is missing. The selected banner alone requests optional artwork and episode names in background threads. The existing TMDB credential enables downloads. Cached logos and episode names work offline. Facts and the synopsis come from local metadata. Single-episode names follow the actual playback destination. Ranges keep their existing labels, and unknown durations omit the remaining-time estimate.

Headless fixture tests covered provider matches, year corrections, offline caches, logo transparency, episode transitions, live time and queue updates during rotation. GTK parsed the stylesheet without errors. Desktop review, live TMDB responses and real playback remain unverified.

## Home loading, navigation and playback safeguards (Commit-101)

Home keeps its existing rows on return from details, updates playback cards in place when the titles and artwork match, and remembers a manually selected feature by library and title key. Full refreshes restore page and shelf scroll positions after layout. Background scans flag Home for a reload on its next visit. Continue and Pick for me reserve space while loading.

Home skips hidden workers. Up Next uses the displayed Continue identities, so a saved title ready for its next episode can appear in Up Next when Continue is hidden. Pick for me checks candidates in preference order and skips missing or changed files on the selected side. Because You Ranked checks the ranked shortlist. These checks run in background workers.

Home and Watching show the next episode on completed cards. Next and Jump to next episode ask for confirmation before skipping a gap in episode numbers or a numbered season or cour. The check respects episode ranges and named story units. Cancel is the default. No database schema or media changes are required.

Headless tests covered the queue exclusions, hidden and stale jobs, scroll and feature restoration, file replacements, episode gaps and confirmation responses using fixtures and simulated controls. Desktop layout, scrolling and live playback still need manual review.

## Archive title counts (Commit-100)

The existing background storage walk collects title counts for each direct Archive subfolder. It groups videos by title folder or infers names for loose videos, saves only the counts per category and skips hidden entries and symbolic links for title counting. Storage sizes and file totals retain their original meaning. A connected drive with an older Archive snapshot gets a fresh measurement when Statistics opens. The Overview shortcut and Storage show the same counts.

Headless checks cover season grouping, loose files, multiple categories, empty folders, symbolic links, changes after an archive move and refreshing older cached snapshots. A read-only check against a populated archive matched its independent folder and file counts. No desktop display tests were run.

## Final Statistics adjustments and file actions (Commit-099)

The header keeps its list icon during library activity and reserves space for the spinner. Storage uses the header refresh button as its single rescan action. History shows the difference between the first and last readings for the selected scope, with padded axes. Dates use day, abbreviated month and year. TV Shows and Cartoons have explicit cutouts in their symbolic icons.

Re-analyze runs ffprobe in a worker even when the file is cached. It tries stream durations when the container duration is unavailable and updates only a matching unmeasured index entry. Show in Folder sends the verified file to the desktop file manager. No media files are modified. A fixture MP4 recovered its two-second duration. Tests covered stale files, competing index updates, missing metadata, native launcher arguments, chart ranges, timestamps and storage action routing. Desktop review and testing against the user's actual media remain open. The next product focus is Home and Watching.

## Library sidebar icons (Commit-098)

The four library rows use bundled 16-pixel symbolic SVGs. Headless checks cover the library mapping, SVG paths and GTK icon files. An independent SVG decode verified distinct, nonempty silhouettes. Desktop review at different scale factors and with light and dark themes remains open.

## Automatic Archive snapshots and refresh controls (Commit-097)

Archive monitors group nearby changes into one scan. Changes during a scan queue one more pass. Disk snapshots and the library index show their own timestamps. The app keeps the last snapshot if the drive is unavailable. Headless checks covered disconnected drives, offline moves, queued scans and refresh routing. Two real moves in a temporary Theatre tree triggered one snapshot with both files. Desktop review remains open.

## Statistics charts, folder changes and file inspection (Commit-096)

Storage uses the observed date range and adjusts the precision of the axis labels. The table compares every visible folder across the actual calendar interval within the chosen window. Video quality shows counts and percentages together and omits duplicate summaries. The duration list checks each selected file against the index before using the detail player. Tests cover chart geometry, folder deltas, title counts and exact file selection without launching a player. Desktop review remains open.

## Statistics overview labels (Commit-095)

Overview keeps the four metric headings intact as the grid reflows. A shared header height aligns the numeric values with the info button present. The tooltip and popover explain the overlap between Watched and Unwatched folders using the current title counts. Headless checks cover the heading configuration, overlap calculation and storage scale for flat and 90-day histories. Desktop review of the new layout remains open.

## Library scan preferences (Commit-094)

Settings now has General, Library, About and App Info. Library → Scanning contains Read Media Details, its reset control and Apply Scan Preferences. Saving this group does not start a scan, restart watchers or apply draft locations. The previous on/off value is preserved, with probing enabled by default for new profiles. The removed Advanced page no longer reads or creates a PIN. The next regular settings save omits its obsolete hash.

The headless suite passed 391 tests and skipped 163. Coverage includes the legacy preference, persistence, rollback and the Statistics changes in Commit-093. Manual review remains open for the Statistics tabs, storage chart controls, Watching shortcuts and compact Settings navigation.

## Statistics and Storage redesign (Commit-093)

Overview separates indexed sizes by library and folder side, shows 3, 6 or 12 calendar months of additions and uses cached backdrops for the largest titles. Watching totals load separately and use the same grouping as their destination tabs. Video quality compares resolution, codec and measured duration. Storage keeps the snapshot tree separate from the index, with a drive meter, folder changes and dated Theatre and Archive history. Nested Archive and Trash(Bin) folders count once within their respective totals. Missing Archive readings are omitted. Existing snapshot storage and scan policies are unchanged.

Headless checks cover mixed folder sides, next-episode grouping, calendar gaps, chart spacing, archive scope and tree expansion. Desktop layout and interaction still need manual review.

## Home and Watching redesign (Commit-092)

Home features one of the seven Continue results and shows the others once in a horizontal row. The user controls rotation with dots and previous/next buttons. More info and artwork open details. Playback buttons use the existing primary action and file checks. Pick for me uses the current filters and section preferences. The global search, sidebar destinations, status links, and independent background loaders remain available.

Watching uses a responsive landscape grid and a compact list. In Progress includes titles ready for a next episode. Up Next is the independent manual queue. Commit-108 supersedes the original final-item rule for series. All preserves a combined, deduplicated view. The original incomplete-position filter and availability controls are under More filters. Missing entries keep their last known facts, removal and relinking. No database schema, media, or player changes.

**Verification** — The headless suite passed 382 tests and skipped 163 of 545. Separately, 54 targeted GTK tests passed on a temporary Wayland test display, using a local SVG decoder for the bright-art fixture because the sandboxed image service could not connect to D-Bus. Native renders were inspected with fixture textures in dark and light modes, including 150% text. A focus-out warning occurred during the picker test. Live desktop interaction, normal desktop artwork loading and Celluloid playback still need a manual check.

**Continue and Watching update (Commit-091, historical)**

Home Continue uses one scrolling row. Both views show compact story units, live timestamps during playback or pause, and a thicker progress bar for incomplete items. Artwork opens details. The action opens details and starts the primary playback action. Watching originally grouped completed movies and series under Finished. Commit-108 separates ongoing series from final runs. Home Up Next retains its previous card layout.

Headless checks cover automatic membership, saved entries, completed items, live positions and action labels. Desktop layout and live Celluloid playback still need verification.

**Recent interface updates (Commits 087–090):** Card highlights match their content, and the detail menu has rounded edges. Scanning and metadata updates no longer navigate away from the current page. Home's Continue and Up Next use landscape tiles styled like Personal Favorites, while keeping playback actions and progress. Personal Favorites' Taste summary and Share of library panels are capped at their compact width, with a narrower layout when necessary. Watching extends Home's automatic Continue results without the seven-title limit. Existing manual entries remain a separate optional Up Next queue and are not created or removed by playback. Display testing and visual review are deferred at the owner's request.

**A1 — headless test CI (Commit-052 / v5.2):** GitHub Actions runs the discovered unittest suite on pushes and pull requests with GTK dependencies installed and no display; existing display-dependent cases remain visible as skips. Local headless verification: 300 tests, 218 passed and 82 skipped (79 display-dependent interface tests and 3 unavailable image-loader checks). The [hosted run](https://github.com/Iroddyan/Seru/actions/runs/50615160778) passed: 300 tests, 221 passed and 79 display-dependent skips.

**A2 — housekeeping (Commit-053 / v5.3):** Favorites now directs users to Start Ranking and names the Add Title… control exactly. Removed the two unused Home queries for recently opened and smallest titles; retained the To Watch and attention queries pending Q1. README now describes user schema 9 and distinguishes interface skips from unavailable image-loader checks. Project Rules explicitly covers each lettered roadmap item and requires a push after every commit, overriding conflicting roadmap instructions.

A2 local headless verification: **301 tests total; 219 passed and 82 skipped** (79 display-dependent interface tests and 3 image-loader checks unavailable in the sandbox). The new string check compares the Favorites guidance with the labels passed to its controls. Live GTK interaction was not performed. No runtime, test, or script references to the removed queries remain. No schema migration or live data change was needed.

## A3 — Real-library data timings (Commit-054 / v5.4)

Implemented `scripts/benchmark_dashboard.py`. It opens source SQLite databases with `mode=ro` and uses SQLite backup to include committed WAL data in temporary copies. Only those copies reach the repository constructor, so any initialization or migration stays isolated. Queries run with `query_only=ON`. The ranking JSON is copied and its loader is redirected to that copy, bypassing live migration/fallback writes. Sources must exist; a missing source fails without creating a live database. Results contain aggregate counts and timings, not title names or media paths.

**Live-data validation — December 20, 2026, 11:09 UTC (Africa/Accra):** copied the real Seru `index.db`, `user.db`, and ranking JSON. Dataset: **268 titles, 6,076 media files, 347 cached metadata rows, 10 progress records, 0 ranked entries, and 40 starred titles**. Copied schemas: index 2, user 9. Source bytes and modification times (databases, ranking, and any WAL files) were unchanged before/after. Hardware: Intel Core i5-4590; Fedora 44, Python 3.14.3.

Each operation ran once, then 10 more times. The table reports the first sample plus the median and range of those 10 repeats, in milliseconds. Every sample includes a fresh repository open/query/close. The ranking cache is cleared before the first sample for each operation and reused thereafter. Snapshot creation, imports, widget construction/rendering, artwork loading, and worker dispatch are excluded. OS caches were not flushed, so the first sample is **not a cold-disk measurement**. Operations ran sequentially, not as concurrent Home workers. Continue had no active player session and retained its normal read-only media availability checks; it returned 7 items.

| Data path | First ms | Repeat median ms | Repeat range ms | Returned counts |
| --- | ---: | ---: | ---: | --- |
| `home_overview` | 4.81 | 4.19 | 3.48–4.91 | 268 titles |
| `continue_titles` (limit 7) | 93.14 | 93.79 | 87.21–107.51 | 7 items |
| `home_recent_titles` (all libraries/sides, limit 15) | 13.70 | 14.89 | 13.28–23.51 | 15 items |
| `home_personal_favorites` (all ranks) | 66.64 | 67.31 | 64.73–74.97 | 0 items |
| `home_top_rated` (limit 12) | 41.83 | 42.33 | 39.29–47.19 | 12 items |
| Favorites page data load (`_load`) | 180.32 | 181.88 | 173.77–193.23 | 0 cards, 40 starred, 268 available |
| Add Title picker scan (`_unranked_titles`) | 81.59 | 79.03 | 75.61–84.02 | 268 items |

The Favorites page and picker measurements call the actual `_load` and `_unranked_titles` methods without constructing GTK widgets; the page load already includes its own all-library scan. The Home favorites measurement returns the full ranked list before Home takes its top eight. This supersedes the earlier 17–27 ms synthetic Home figure for decisions about this real library; neither figure is a visible page-load duration.

**A4 gate:** the targeted `home_personal_favorites` query is below 100 ms in every sample (first 66.64 ms; median 67.31 ms; maximum repeat 74.97 ms), so skip A4 under its current condition. The complete Favorites data load exceeds 100 ms but is a different workload; it supports the already-planned C1 background loading work. These results describe the current zero-ranked snapshot, not a populated Top 20. Re-measure if ranking or library size changes. No A4 optimization was implemented.

**Included owner-requested follow-up:** Personal Favorites shows Start Ranking whenever there are no ranked entries, regardless of starred titles. Editing mode still opens the results view with Honorable Mentions and Add Title…; leaving editing with no ranked entries returns to Start Ranking. This was held from A2 and is included here as explicitly requested.

**Automated verification:** 307 tests total; 225 passed and 82 skipped locally (79 display-dependent interface tests and 3 unavailable image-loader checks). Five new benchmark tests cover committed-WAL snapshots, read-only source connections, missing-source refusal, copy-only repository paths, source preservation, nonempty ranking/progress results, query write rejection, and invalid repeat counts. A separate headless check covers the four ranked/editing states using mocked widgets. Live GTK rendering remains unverified; real media was only checked for availability, not played or modified.

## A5 — Theatre root control in Settings (Commit-055 / v5.5)

Added a **Storage Statistics** group under **Settings → Basic** with a Theatre Root folder chooser, a clear-to-automatic state, and an Apply Storage action. Explicit roots are expanded, normalized, and must be existing readable directories. Saving an invalid path or a failed write leaves prior settings intact and reports the error. Clearing the row stores the empty override, so `Settings.theatre_root()` falls back to the inferred path two levels above Unwatched Folder. Statistics reads the new setting whenever it opens; when no root can be inferred, its message points users to the new control.

Automated coverage was added for validation, normalization, persistence, clear/fallback, failed-save rollback, and keeping unrelated settings untouched. The suite was not run locally during this change. Live GTK interaction remains unverified. Manual check: choose an existing folder and apply; Statistics should report/scan that folder on its next open. Clear Theatre Root and apply; the row should show Automatic and Statistics should use the inferred root. A file or missing path should be rejected without replacing the saved setting.

## A6 — Genre alias map (Commit-056 / v5.6)

Genre aliases are canonicalized only when read: **Action & Adventure → Action**, **Science Fiction / Sci-Fi & Fantasy → Sci-Fi**, and **War & Politics → War**. The Genres directory aggregates each title once per canonical category and searches across both the display label and its known aliases. The same labels feed title-detail genre chips, library filters and tag results, and the Personal Favorites Taste panel. Unknown provider genre labels pass through unchanged. Provider payloads in `metadata_cache` and rows in the index are not rewritten.

The existing directory regression checks were updated to expect merged counts and alias-based search. The suite was not run locally for this change. Live GTK interaction remains unverified. Manual check: search Genres for “Science Fiction”; one Sci-Fi tile should appear with titles carrying any of its aliases. Open it and verify results include titles tagged with each variant. Check the Taste panel and a library Genre filter for one merged label.

## Commit-081 — Versioned title bar

The title bar displays Seru and the running app version without the logo. The saved Library Name remains intact; its future placement is under review in Batch F. This supersedes the earlier profile-name header behavior.

## F5 — Batch F verification (Commit-086 / v8.6)

Display-backed checks exercise each Settings destination, including compact navigation with 150% text and focus/activation. Follow-up fixes ensure pending edits replace stale status messages, invalid folder paths roll back, and RPM facts render as plain text. The final full display-backed suite passed 506 tests with isolated data; it logged a GTK focus warning and a handled missing-TMDB-credential error. Five focused App Info and compact-navigation tests also passed with GTK warnings fatal. Normal-desktop visual and screen-reader review remains open.

## F4 — Library and Advanced polish (Commit-085 / v8.5)

Library path rows expose Edit, show pending changes and check folder availability in the background without changing saved paths. Clearing library paths is a pending edit until Apply Libraries; existing preview and maintenance safeguards remain. Profile, Behavior, Advanced and initial PIN save failures restore in-memory settings and show feedback. Forty-two display-backed Settings and storage checks passed with isolated data.

## F3 — App Info (Commit-084 / v8.4)

Settings → App Info reads RPM information locally and asynchronously, with unavailable states and a distinction between the running app and an installed package. Copied reports omit install date and build host by default. Ten data, display-backed page and navigation checks passed with isolated data; an installed RPM was also queried read-only from the source checkout.

## F2 — About (Commit-083 / v8.3)

Settings → About shows the creator and supplied AI assistance credits, actionable email and GitHub links, and local viewers for the application and bundled font licenses. Four display-backed page and navigation checks passed with isolated data.

## F1 / E9 — Settings structure (Commit-082 / v8.2)

Settings uses adaptive section navigation. Library locations and Storage Statistics are grouped with library maintenance; General retains personal preferences. Commit-094 supersedes the original Advanced section. The saved Library Name is retained and marked for future use. The source E9 screenshots were unavailable; Batch F implements the subsequently approved redesign plan instead. Display-backed settings tests passed with isolated data; normal-desktop visual and physical-keyboard review remain open.

## E8 — Top 20 by library (Commit-080 / v8.0)

Personal Favorites offers independent ordered lists for each library while retaining the global ranking. Lists use stable library/title keys, remain when titles are unavailable, and are saved in the existing durable Favorites document with backups. Global Undo preserves later library-list edits; stale list edits and invalid stored lists are rejected. The save path follows the existing Favorites editor’s single-process model; independent concurrent processes or external edits are not locked and may race. Tests cover preservation, invalid lists, stale edits and global Undo; desktop dialog checks use temporary data.

## E7 — Find Honorable Mentions (Commit-079 / v7.9)

Honorable Mentions have a title search and Title, Release year and Recently added sorting, combined with the existing library filter. These presentation controls do not alter saved stars or ranks. Focused filtering and ordering checks passed.

## E4 — Export Personal Favorites (Commit-078 / v7.8)

Personal Favorites can export the complete overall Top 20 as local Markdown or JSON with ranks, titles and notes, without aliases or file paths. The export uses a temporary file and atomic replacement, rejects Seru’s primary data files, and reports errors. Focused tests cover Unicode, formatting, limits, failures and protected files. Desktop interaction remains to be reviewed.

## E3 — Search cached metadata (Commit-077 / v7.7)

Global search matches title names and keys, canonical genres and aliases, studios and resolved years, including local year corrections, without provider calls. It decorates only matching cards, retains the existing worker and stale-result guard, and keeps missing or malformed metadata searchable by title. Focused isolated tests cover aliases, overrides, missing data and card-decoration counts.

## E2 — Anime library file coverage (Commit-076 / v7.6)

The title action reports curated canon episode ranges across both folder sides, with indexed and not-identified ranges; uncertain or season-relative file numbering is excluded and flagged. This is library file coverage, not viewing progress. It applies to the two curated Naruto runs and makes no network requests. Focused unit and display-backed action tests passed with isolated data, including ranges and uncertain numbering.

## E6 — Release-year corrections (Commit-075 / v7.5)

A title’s More menu sets or clears a release-year correction. The durable schema-11 entry takes precedence over provider, index and filename years on cards and the Years directory, survives index rebuilds, and follows reviewed whole-title transfers. A backup of the real schema-9 user database migrated to schema 11 with all 19 existing table counts preserved and SQLite integrity intact. Focused tests cover precedence, clearing, validation, rebuild, transfer and the title action; desktop verification used temporary data.

## E1 — Typed media models (Commit-074 / v7.4)

Immutable values represent title identities, series, seasons, episodes, movies, fingerprints and indexed files. Canon coverage now uses typed episode ranges. Eight focused model and canon-run tests passed.

## E5 — Home section controls (Commit-073 / v7.3)

Home's Customize Home control lets users show or hide Continue, Up Next, New Episodes, Recently Added, Pick for me, Personal Favorites, Because You Ranked and Top Rated, reorder them, and restore the defaults. Preferences are saved in the existing local settings file. Section availability still follows its own data; hidden sections remain hidden through background and playback updates. As of Commit-101, Up Next excludes only titles displayed in Continue and hidden sections skip their queries. New sections normally append to older saved layouts. New Episodes is inserted before Recently Added when present.

**Verification:** 426 tests passed with a desktop display and isolated settings and data. The new checks cover actual dialog controls and section order, persistence and malformed preferences, save failure, asynchronous results and errors, playback updates, empty sections, and Continue/Up Next deduplication. The focused GTK checks also passed with GTK criticals treated as failures. The full run logged a GTK focus warning and a handled missing-TMDB-credential error. Human review on the normal desktop remains open.

## D3 — Recommendations from ranked Favorites (Commit-072 / v7.2)

An independent Home worker compares cached genres and studios of Unwatched titles with ranked Favorites and shows up to 12 matches, each labelled with the strongest matching Favorite. Equal scores favor the higher rank, then title order. The row hides when no cached overlap exists; ranked titles and titles with observed playback or a completed item are excluded. Unstarted Watching entries remain eligible. Saved aliases and exact indexed fingerprints also exclude moved titles without writing to the user database. Starting playback removes the title from the current Home recommendations without rebuilding Home. Matching reads local cached metadata, honors overrides, and performs no provider fetch. Favorites and Home now share their metadata extractors.

Focused checks cover scoring, aliases and shared progress, renamed files, completed episodes, both library sides, stale ranking caches, malformed metadata, the 12-title cap, explanatory labels and Home remaining responsive while this worker is slow. On SQLite backups of the real databases and a copy of the ranking file, one ranked entry produced 12 recommendations in 501.9 ms in a single run with network access blocked; this is not a cold-disk measurement. The full-suite run also exposed a Wishlist sidebar-order regression, which was corrected while preserving the existing navigation order. SQLite 3.35+ is declared for Wishlist’s atomic deletion. The final display-backed suite passed 418 tests with isolated settings and data; the run logged handled missing-TMDB-credential and GTK focus warnings. Normal desktop review remains open.

## D2 — Offline Wishlist (Commit-071 / v7.1)

Wishlist stores typed title and library entries in `user.db` schema 10, separate from Watching. Matching the scanner’s title key and library against the current index marks titles In library; scanning updates the open page. Users can open indexed titles, dismiss or remove entries with Undo, and start an add from a missing Personal Favorites tile. No provider lookup is required.

A temporary SQLite backup of the real schema-9 user database migrated to schema 10 with all rows in its 19 existing tables preserved; a test entry was written only to that copy. The real Seru app was running and its live database changed during the read-only check; no migration was run on it. Isolated scanner, rebuild, persistence, Undo, UI and navigation checks passed. Human review on the normal desktop remains open.

## D1 — Extract navigation (Commit-070 / v7.0)

Sidebar construction, the destination map, selection and navigation methods moved into `seru/ui/navigation.py`; the model stubs now point to their actual implementations. `window.py` changed from 2,060 to 1,535 lines, and `navigation.py` from 1 to 574 lines. Existing display-backed navigation and M2 tests passed unchanged (9 and 25 tests). Automated sidebar captures at 100% and 150% text were pixel-identical before and after; a disposable window also exercised all 15 sidebar destinations and programmatic focus at both sizes. Physical keyboard input and a human review on the normal desktop remain open.

## C7 — Per-entry Favorites notes (Commit-069 / v6.9)

Ranked entries can carry a short note, shown on matched and missing tile tooltips and edited through the ranking controls. Note edits preserve unrelated JSON, create the existing backup and offer Undo. The editor rejects stale saves and preserves long existing notes without truncation. Removed entries retain their full data in Dropped; ambiguous alias matches are preserved and rejected instead of guessing, and removal rolls back if history cannot be saved. The full display-backed suite passed 394 tests with isolated settings and fixture data. It exposed a narrow-width header allocation warning and a restore-dialog forced-close warning; both were fixed afterward. Fourteen affected display-backed tests then passed with GTK criticals treated as failures, including 360-pixel width at 150% text. Normal desktop review remains open.

## C6 — Library filter on Favorites (Commit-068 / v6.8)

All, Anime, TV, Movies and Cartoons filters preserve global ranks and update Taste, Share and Honorable Mentions. Share uses the selected watched-library totals. Unmatched name-only entries appear under All; edits are disabled outside All. Ambiguous matches remain identified, and overlapping aliases do not double-count titles in summaries. Each background load and picker uses its own ranking snapshot. Four filter tests, snapshot tests and two display-backed filter/snapshot checks passed; the affected History, Restore, loading and benchmark checks also passed. Manual desktop review remains pending.

## C5 — Restore past rankings (Commit-067 / v6.7)

History previews the selected ranking and requires confirmation. Future sessions keep full entry snapshots; older title-only sessions recover known entries from the current ranking and dropped list, name missing or ambiguous entries, and retain them as title-only placeholders. A stale session or changed file is rejected. Restore records a new recoverable session, rolls back the ranking if saving history fails, and offers byte-preserving Undo for both files. Twelve isolated backend tests and three desktop-backed restore tests passed; two History tests also passed after integration. Cross-process races and power loss between replacing the two files are not covered by a cross-file transaction.

## C4 — Read-only ranking history (Commit-066 / v6.6)

History lists sessions newest first with entered, moved and dropped titles, and shows a selected title’s rank across sessions. An incomplete old session is identified without inventing its outcome. Missing or malformed history is handled without breaking Favorites; opening the dialog does not migrate or modify files. Six headless history tests and two desktop-backed dialog tests passed, including byte and modification-time checks. C3 was skipped under Q2’s stated default, so C4 uses Commit-066.

## C2 — Ambiguous ranked titles (Commit-065 / v6.5)

Ranks matching more than one indexed title now show a Multiple matches badge and each matching tile’s library. The tooltip names all matching titles and libraries; unambiguous tiles are unchanged. Two repository tests and ten desktop-backed card tests passed with isolated fixtures, including same-name Movies/Anime and alias cases. The ranking file format remains unchanged.

## C1 — Favorites onboarding and background loading (Commit-064 / v6.4)

Personal Favorites explains the distinction between starring and ranking in empty, starred-only and all-missing states. Database loading and the Add Title picker scan run on workers with loading, error, retry and stale-result protection; outstanding callbacks are invalidated on shutdown. Four desktop-backed interface tests passed, including slow-query responsiveness, stale results, retry, 360-pixel width and 150% text; two headless copy checks also passed. Real-library visual review remains open.

## B6 — Favorites-based Home picks (Commit-063 / v6.3)

Use my Favorites builds a profile from genres cached for ranked and starred titles across libraries. Picks respect the chosen library and side, explain matching or random fallback, and skip session history until the eligible pool is exhausted. No network fetch occurs. When a previously shown title becomes unavailable, an available alternative is preferred.

Display-backed verification of the earlier Home items also exposed playback defects. The follow-up here carries the actual episode or movie identifier through the shared action, verifies the selected file fingerprint before launch, uses live resume positions only for the matching paused title and file, and records launch history against the actual file and identity. Existing Home cards update playback controls in place on focus or state changes. Recently Watched puts selected-only and zero-position entries after observed playback. The same verification exposed pre-existing operation journals being written to the default data directory for custom databases; Cartoons Migration and Mark as Watched now store journals next to the configured database, where Settings reads them.

Final automated verification: **341 tests passed** with a desktop display, temporary settings and data directories. The focused GTK tests exercised the Home controls, simulated focus notifications and checked the status destinations and Favorites badge. The run logged a handled metadata fetch failure because the isolated test environment had no TMDB credential. Manual compositor focus changes and real media playback remain separate verification steps. The first display run upgraded an empty ignored project-local database; it was restored from its automatic pre-run backup, and its two temporary operation journals were moved into the isolated verification folder.

## B5 — Home status links (Commit-062 / v6.2)

Home loads nonzero status buttons in the background. Unwatched counts the current library, explicitly named on the button, because the destination is library-specific; opening clears its search and filters so the displayed count matches. Review counts files using the same source as the sidebar badge and opens the review queue. Two headless tests compare destination queries and wording; live GTK navigation remains unverified.

## B4 — Up Next from Watching (Commit-061 / v6.1)

Home independently loads available Watching titles whose shared next action is unplayed or finished-next, excluding the displayed Continue identities. It hides the row when empty and reconciles the independent results whenever Continue changes. Watching and benchmark suites passed (16 and 5 tests); the GTK row test requires a display.

Timing on disposable snapshots of the real databases, with one synthetic unstarted Watching entry added only to the copied user database: 268 titles, 6,100 files, 10 progress records. Up Next first sample 5,967.91 ms; 10-repeat median 299.87 ms (290.75–320.60 ms). The 11 per-candidate watch-state samples had median 5.40 ms (4.11–7.40 ms); 77 Continue-exclusion checks had median 5.79 ms (2.95–12.05 ms). First sample includes availability checks and is not a controlled cold-disk test. Snapshot sources stayed unchanged; media was only checked for availability. This cost is why the row uses its own worker.

## B3 — Shared Favorites badges (Commit-060 / v6.0)

Home and Personal Favorites now use the same Unwatched-file badge rule, and Home retrieves files for its first eight ranked cards in one batch. Four headless tests cover badge text and batched retrieval. A GTK test for matching badges and card width was skipped without a display; visual review remains pending.

## B2 — Pick playback and Watching actions (Commit-059 / v5.9)

The Home pick uses the same locally resolved next action as detail and can add or remove Watching without a Home rebuild. Playback re-resolves the identity and file through detail before launch. Automated tests cover shared playback choice, progress, membership and unavailable files; a GTK action test awaits display-backed execution.

## B1 — Stable Home and focused playback refresh (Commit-058 / v5.8)

Refocus updates playback snapshots without rebuilding Home, Watching or Collections. On playback end, Home reloads Continue independently; Home rebuilds retain the current pick if its identity and selected side remain available. Pick Another and filter changes still select again. A GTK test covers pick persistence and independent refresh; display-backed interaction and scroll checks remain pending.

## Collections presentation follow-up (Commit-057 / v5.7)

Collection cards now draw a tilted collage from up to 12 distinct member posters when at least three are available, falling back to the collection poster for smaller sets. The cover shows the collection name, movie count, total size when known, and watched count. A shared poster size keeps the grid consistent, and Rename/Hide actions remain in a separate hover menu. This is a presentation-only change; collection membership, storage, and detail behavior are unchanged.

Syntax compilation and whitespace checks passed. Automated tests and live GTK rendering were not run locally. Manual check: open Collections with groups containing zero, one, two, and at least three distinct poster images; expect the fallback for the first three and a collage for the last, with readable title/facts and working menu actions.

## Product direction and baseline

Seru is a lightweight native desktop app for local Anime, TV Shows, Movies, and Cartoons. Cartoons groups non-Anime animated films, cartoon series and compilations under the user's December 16 decision. Existing Animated Movies folders remain supported as additional Movies roots; this does not authorize an automatic global migration. Anime remains its own library, including Anime films. Celluloid remains the external player. Online metadata and artwork are optional to core browsing and indexing.

| Area | Current behavior |
| --- | --- |
| Libraries | Four types, configurable roots, additional Animated Movies roots, watched/unwatched locations |
| Setup | Local display name, location selection, optional starter folders, saved settings |
| Browsing | Home, automatic Watching with an optional saved Up Next queue, shared library/title cards, search, sorting, details, genres, studios, collections, rankings, statistics |
| Favorites | Starred favorites and a separate ranked Personal Favorites list with comparison/edit history |
| Playback | One monitored Celluloid session, launch history, current-item progress, IPC episode switching, and resume for an available incomplete item |
| Data | Shared titles/seasons/episodes/movies, review queue, migrations, separate index and user databases |
| Maintenance | Reconciliation, debounced monitoring while open, optional metadata/artwork sync and detail backfill |
| Organization | Preview, confirmation, manifests, partial-error reporting, undo; further hardening needed |
| Settings | In-window page with General, Library (including scanning, maintenance, organization and history), About and App Info with independent preference groups |
| Incomplete | A year-correction interface remains a separate proposal |

Baseline verification passed 18 tests, integrity checks, and 30 UI-module imports. Reconciliation using temporary databases matched all 5,838 files without new probes, errors, or stale removals. The later M7 checks add automated coverage for watcher recovery. Some automated GTK checks and organization failure cases remain unverified as noted below; the owner has closed M7's visual review with no issues encountered so far.

## Current decision and milestone status

| Status | Scope |
| --- | --- |
| Applied | M1 design foundations; M2 wording, fonts, navigation, and Settings maintenance; M3 shared title-card rules; M4 explicit Watching membership; M5 organization safeguards and file corrections; M7 Years, Personal Favorites migration, and watcher recovery; D1 visual foundations, D2 navigation/structure, and D3 Home/Watching/Statistics with the focused Cartoons prerequisite; Commit-037 canon episode coverage for Naruto and Naruto: Shippuden; Commit-041 single-session Celluloid playback; Handoff 03's shared watch-state model in Commit-042 / v4.2, refined in Commit-048 / v4.8 to select the first unwatched file and expose Watched/Unwatched sides; Handoff 04's detail-page restyle in Commit-043 / v4.3 with hero refinements in Commit-047 / v4.7 and Commit-048 / v4.8; Handoff 05 library sorting and filters in Commit-046 / v4.6; Handoff 06 storage statistics/history in Commit-049 / v4.9; and Handoff 07 cached and manual movie collections in Commit-050 / v5.0. The TMDB 404 and terminal-shutdown follow-up was also implemented. |
| Superseded | The historical folder-driven Watching proposal was replaced by explicit user-managed membership. The former exclusion of true resume tracking was superseded by the December 16 progress request. The series-only Cartoons / Animated Movies split was superseded by the later December 16 decision to keep non-Anime animated films and cartoon compilations together in Cartoons. |
| Pending | A year-correction interface remains proposed and outside completed M7 scope. |
| Suggested, not yet approved | Other additions identified below remain proposals unless separately agreed. File-level classification corrections are included in M5. |

The implemented redesign follows the D1–D3 scopes: system accent colors, the four existing bundled fonts, shared card rules and consolidated navigation. Home now has a saved-item Continue hero; the original hardcoded purple palette and alternative font proposals were not adopted. Historical validation counts below describe the checks run at the time, not a fresh test result.

### Follow-on handoff roadmap

The earlier M1–M7 and D1–D3 cycles are complete. The current handoff pack continues from Commit-041, with one handoff per commit. Handoffs 01 and 02 are complete; Handoff 03 is complete in Commit-042, Handoff 04 in Commit-043, Handoff 05 in Commit-046, Handoff 06 in Commit-049, and Handoff 07 in Commit-050. The handoff pack is complete; follow-up proposals remain separate:

| Handoff | Focus | Dependency / gate | Status |
| --- | --- | --- | --- |
| 04 | Detail-page restyle and wording | Handoff 03 shared next action | Complete — Commit-043 / v4.3; hero refinement in Commit-047 / v4.7 |
| 05 | Library sort options and filter popover | Handoff 03 effective watched state | Complete — Commit-046 / v4.6 |
| 06 | Filesystem storage tree and daily history | Cold walk measured 25.9 seconds before implementation; completed walker measured 24.0 seconds and matched `du --apparent-size` on Main and Sub | Complete — Commit-049 / v4.9 |
| 07 | Automatic and manual movie collections | Handoff 03 watch state and next action; verify expected cached TMDB groups without network calls | Complete — Commit-050 / v5.0 |

The `theatre_root` setting is configurable under Settings → Basic → Storage Statistics and otherwise inferred as the parent of the parent of `unwatched_folder`. Commit-055 added a folder chooser, validation, persistent apply action, and clearing behavior that restores the inferred root. Each numbered commit updates the app version using the established `Commit-NNN` mapping.

### Handoff 06 — Storage statistics and daily history — Complete in Commit-049 / v4.9

Statistics retains its existing indexed-media sections and adds a separate read-only, depth-limited tree for the full Theatre root. Hidden files and every extension count toward apparent bytes; symlinked directories are skipped; deeper descendants aggregate at the third visible level. Rows expand, show share of parent, size, file count, and a 7/30/90-day change for each direct Theatre child. Trash(Bin) is labeled Reclaimable. A worker reports scan progress and supports cancellation. Opening Statistics reuses cached history unless the last complete snapshot is more than 24 hours old; app startup does not launch a storage scan.

Schema version 8 adds `storage_snapshots` to durable `user.db`, with one row per local calendar day and same-day replacement. Each payload records tree nodes, filesystem capacity/free bytes, and indexed title/episode counts by library. The Statistics view includes one Theatre-total sparkline and displays “Not enough history yet” until it has two samples.

**Verification:** 294 tests total; 212 passed and 82 display-dependent GTK tests were skipped without a display. The schema-7 migration was applied only to a temporary copy of the real `user.db`; all existing rows remained intact, and the live database stayed at schema 7. The full Theatre walk took 24.0 seconds for 849 directories and 7,759 files; `Main` and `Sub` byte totals exactly matched `du --apparent-size`. A display-backed check of row interaction, scan responsiveness, and Cancel remains outstanding.

### Handoff 07 — Cached and manual movie collections — Complete in Commit-050 / v5.0

Movies and Cartoons films are grouped from locally cached TMDB `belongs_to_collection` payloads. Automatic groups are available only while at least one member is indexed, appear on the page at two available films unless manually referenced, and sort films by release date. The Collections page provides poster fallbacks, effective watched counts, hidden-group controls, automatic-group rename overrides, and durable user-created collections. Manual collections can include stable title identities, including unmatched local films, or automatic/manual child groups, with nesting limited to one level. The movie detail overflow menu adds titles to manual collections; collection pages support multi-select membership, show child groups as sections and loose titles after them, and Continue through shared `next_action` behavior. No network calls or filesystem operations are performed.

Schema version 9 adds `collections`, `collection_members`, and `collection_overrides` to durable `user.db`; the manual collection table also has a hidden flag so the card's Hide/Show action works for both manual and automatic groups. Manual membership and overrides survive index rebuilds. The current cached library yields the expected 12 automatic groups, all in Movies: Black Panther (2), John Wick (4), One Shot (2), Pacific Rim (2), Pirates of the Caribbean (5), Spider-Man (MCU) (2), The Avengers (4), The Bourne (3), The Fast and the Furious (5), The Godfather (2), The Raid (2), and The Roundup (3).

**Verification:** 300 tests total; 218 passed and 82 GTK display tests were skipped because the isolated GTK process has no default display. A backup copy of the real schema-8 `user.db` upgraded to schema 9 with existing favorite, progress, history, metadata-cache, and storage-history rows preserved. The live database remained at schema 8. The 12-group result and all counts matched the handoff. Live GTK rendering remains to be checked in a normal desktop session.

### Canon episode coverage — Implemented in Commit-037 / v3.7

The Anime library recognizes the user's absolute-number canon sets for Naruto (**130 episodes**) and Naruto: Shippuden (**297 episodes**). Cards, Home, Personal Favorites and title details report the canon count and show **Complete canon run** only when every expected canon episode is indexed. Extra filler episodes remain indexed and playable but do not inflate the canon total; missing canon episodes are shown as a partial count. No media files or library folders are changed by this feature.

Verification: the full suite passed **237 tests**, with **78 display-dependent GTK tests skipped** in the headless environment. Focused catalog and card checks cover both shows, filler exclusion, missing-episode reporting, and title-detail output.

## Decisions for this cycle

The user requested all eight changes below. They explicitly confirmed **a user-managed Watching list**. Their original series-only Cartoons / Animated Movies split was revised on **December 16, 2026**: **keep non-Anime animated films, cartoon series and compilations together in Cartoons, preserving Watched/Unwatched placement**. Anime remains separate. M1 establishes the shared wording, fallback, artwork, and font-asset contracts in [DESIGN_FOUNDATIONS.md](docs/DESIGN_FOUNDATIONS.md). M2 delivered naming, typography, navigation, and Settings work; M3 delivered shared card rendering; M4 delivers Watching. Other additions and workflows remain recommendations unless marked confirmed.

### Watching

**Confirmed:** A dedicated Watching page contains titles the user explicitly adds. This supersedes the historical folder-driven Watching proposal. Launches and folder names do not change membership.

Implemented first version in M4:

- Put Watching directly after Home.
- Add consistent `Add to Watching` and `Remove from Watching` actions to details and card menus.
- Keep it separate from starred favorites, Personal Favorites rankings, and Recently Opened.
- Store membership in durable user data using stable identity, preserving it across scans, rebuilds, path changes, and library reclassification.
- Provide shared cards, search, library filters, and an empty state. Initially sort by date added to Watching.
- Retain unavailable titles with a clear availability message and a way to remove them.
- Use recorded launches only for explicitly labeled recently opened items or playback shortcuts. Do not fabricate progress or resume positions.

**Progress, requested December 16:** Seru observes actual playback from the Celluloid session it opens, saves the current episode or movie and its position, and shows that record in Watching and title details. A known duration enables a progress bar. Handoff 03 sets the resume threshold to 30 seconds and effective completion threshold to 95%; see the implementation below. Verified end-of-file still records durable completion but does not automatically advance, alter Watching membership, or move media. Launch history alone is not progress. Progress is captured only while Seru is open, and other player sessions are not observed. Failure to connect or save is reported. Missing and ambiguous files are not guessed.

When nothing can be resumed, Play starts the first file that is not effectively watched and names that target when it is not the title's first file. If all files are watched, Play falls back to the first file. A detail page offers a linked Watched / Unwatched switch with file counts only when both sides contain files; switching preserves the title and opens its files on the selected side. A lone displayed season is named when it is a later season or when Season 1 is shown on the Downloads side.

**Single-session implementation, Commit-041 / v4.1:** The application owns one long-lived Celluloid session and private mpv IPC connection. Later Play requests flush the current position before `loadfile ... replace`, then track the new media path and title/episode references. Resume on the paused current file raises the running player and unpauses it through IPC. Only `end-file` reason `eof` records completion; `stop` and `quit` do not. The snapshot exposes path, references, position, duration, and the `none`, `playing`, `paused`, or `ended` state, and state notifications are dispatched on GTK's main thread. On process exit or socket close, Seru flushes the last known position and ends the session; the next Play starts a fresh one. Closing Seru flushes and detaches monitoring while leaving Celluloid running. Playback launched elsewhere or after Seru closes remains untracked.

**Commit-041 verification:** 243 tests total; 164 passed and 79 display-dependent GTK tests were skipped headlessly. Four fake-IPC session tests cover replacement and progress re-keying, resume of a paused current item without reload, stop versus EOF completion, process-exit flush, fresh-session restart, IPC-failure fallback, and GTK-thread state dispatch. The earlier live test used Celluloid 0.30 with synthetic media; this phase did not repeat live playback or test older Celluloid versions. Real-library playback and the resume timing acceptance remain for manual verification.

**Handoff 03 implementation, Commit-042 / v4.2:** Added a pure effective per-file watch-state function and a single `next_action` function. Home's Continue data, Watching cards and title details use the shared result for status and primary actions. Watched-folder placement is authoritative for effective watch state; saved progress is joined to one file by fingerprint, so a Watched file still resumes when rewatched. A 30-second minimum suppresses tiny saved positions, and positions at or above 95% count as finished at read time without a schema migration. The title state names watched seasons, cours or arcs when only part is watched. A paused session offers Resume only while Seru is the active window; resuming it unpauses the existing Celluloid session, including at position zero. Watching reads use a dedicated worker and show a Retry action after ten seconds; unavailable captions say “Files moved or archived.”

**Commit-042 verification:** 256 tests total; 176 passed and 80 display-dependent GTK tests were skipped because no usable display was available. Table-driven rules cover the 30-second and 95% thresholds, Watched-folder rewatch positions, mixed sides and units, next-action states, movies, numbering gaps, arc ordering, repeated arcs across seasons, and misleading filenames. Fake IPC checks that a paused item at position zero resumes without reloading. The display-backed Watching timeout and retry interaction was added but skipped with the other GTK checks. No live library, user database or media file was modified.

**Handoff 04 implementation, Commit-043 / v4.3:** The detail header now shares one left edge for its title, original title, metadata facts, clickable genre/studio names, watch state, status, and controls. A single diagonal dark scrim supports light and dark backdrop art. The poster is a fixed 216×324 2:3 image; its 360px hero row aligns its top and bottom with the title and button column while retaining the 24px text gap and body margin. Playback status and buttons consume the shared `next_action` object: no action is shown while playing, Resume is offered only for a paused session while Seru is active, and secondary actions are placed in the attached dropdown. The header's top-right controls, episode tiles, and season dropdown were left intact.

**Commit-043 verification:** 259 tests total; 177 passed and 82 display-dependent GTK tests were skipped because this session had no usable GTK display. New helper coverage confirms the existing episode-grid rule still yields 6 columns for 12 episodes and 8 for 24; display-backed tests cover plain clickable tag links and Playing/Paused/closed-progress actions, but those interface tests were skipped in this environment. Manual contrast and alignment review on Ace of the Diamond, Re:ZERO, Katanagatari, and the movie title remains outstanding. Katanagatari gets 6 columns and Re:ZERO 8 at the same width because the grid aims for about two rows, capped at 8; FlowBox reduces the count for narrower windows. No live library, user database, media files, episode-grid behavior, or season-selector behavior was changed.

**Handoff 05 implementation, Commit-046 / v4.6:** Anime, TV Shows, Movies and Cartoons now sort by title, recently added, episode count, size, resolved year, Top Rated score, summed known file runtime, or latest saved progress, with ascending/descending direction. The same direction control is on Watching. A shared library filter popover supports multi-select Genre, Studio and current-side Resolution facets plus an inclusive resolved-year range. Choices are ORed within one facet and ANDed between facets; unknown years are excluded while a year range is active. Studio search runs over the already loaded names. Only sort key and direction persist per library; filters reset on restart and library switch. Runtime and resolutions use files on the current Watched/Downloads side, and unknown year/rating/runtime/progress values remain last in either direction. No schema migration or media-file change was required.

**Handoff 05 verification:** 271 tests total; 189 passed and 82 display-dependent GTK tests were skipped because this environment has no usable display. New tests cover bidirectional unknown-last sorting, OR/AND facet behavior, per-library settings persistence, file-side runtime/resolution aggregation, and progress aliases. Display-dependent interaction and visual review remain for the owner; all exercised data used temporary fixtures and did not change the live library or databases.

**Mark as Watched contract:** Current watched status is folder placement. The recommended action previews any necessary move to the configured watched root, confirms it, and removes membership only after success. Cancellation/failure leaves membership intact. Titles already on the watched side need no move. Mixed-location series require file-level selection; launching an episode never completes an entire series. `Remove from Watching` always works without file changes.

Watching membership can ship before this completion action; file-moving completion depends on organization hardening.

### Naming

**Requested:** Use Apple's naming style for all user-facing names going forward and audit existing wording.

- Use short, familiar nouns for destinations and explicit verbs for commands.
- Use title-style capitalization for navigation, page titles, buttons, and menu commands; sentence-style capitalization for explanations, status, and errors.
- Use one term for each concept and match action names to their dialogs.
- Preserve proper media titles and provider names. Wording changes do not silently rename folders, database keys, library IDs, or code interfaces.
- Use an ellipsis for actions requiring further input; omit it for immediate actions.
- Keep accessible labels aligned with visible wording.

M1 vocabulary, applied to navigation, commands, and Settings during M2:

| Existing wording | Proposed wording |
| --- | --- |
| Watched Library | Watched |
| Downloads & Unwatched | Unwatched |
| Production Studio | Studios |
| Release Years | Years |
| Rankings | Top Rated |
| Needs Review | Review |
| Scan for changes | Scan Library |
| Metadata | Match Titles |
| Details | Update Details |
| Preview Organize… | Organize Files… |
| Undo organization | Undo Organization… |
| Mark as Watched | Mark as Watched… |
| This or that? | Compare Titles… |

Retain Home, Watching, Settings, Anime, TV Shows, Movies, and Cartoons. M1 retains Personal Favorites for the ordered ranking, distinct from ordinary starred Favorites. Canonical mappings live in `seru/presentation/wording.py`; internal keys and filesystem names remain stable.

Sources: Apple's [Writing](https://developer.apple.com/design/human-interface-guidelines/writing), [Buttons](https://developer.apple.com/design/human-interface-guidelines/buttons), and [Menus](https://developer.apple.com/design/human-interface-guidelines/menus) guidance. Apply the language principles while retaining native GTK/libadwaita behavior.

### Movie labels

**Requested:** A one-film title card says `Movie`, rather than `1 Movie`.

- Apply to films in every library, including Anime films.
- Retain `2 Movies` for genuinely distinct films grouped under a title, and meaningful episode/movie counts for mixed titles.
- Count films rather than duplicate encodings or multiple files for one film.
- Use one formatter across every title-card surface. The existing shared count helper already supports part of this behavior; audit all producers and renderers.

### Release years

**Requested:** Display a release year on every title card, including compact cards, random picks, comparisons, and future surfaces.

- Resolve years in one shared presentation/data layer.
- Prefer a user correction, then reliable matched-provider data, then a validated indexed/filename year. Keep source information where practical.
- Use the individual film's year and a series' first release year. Put season dates in season/episode UI.
- M1 missing-data label: `Year Unknown`. A correction route remains proposed. Never use discovery date, file modification time, or an invented year.
- Keep year placement consistent, readable at compact sizes, and free of duplicate display.
- Render from cached data; ordinary browsing must not require network access.

**Recommended addition:** Complete the Years page using the same normalized values and an Unknown group, after shared year handling is in place.

### Artwork

**Requested:** Posters/backdrops are edge to edge, or have equal padding on all four sides.

- M1 default: edge-to-edge artwork within the card's rounded clipping boundary.
- Any inset variant uses a single shared inset on all four sides of the image well. Text lives in its own content area.
- Define consistent portrait and wide-backdrop variants: aspect ratio, crop, clipping, placeholder, and spacing.
- Preserve geometry while loading or missing artwork. Long titles must not widen columns.
- Apply across Home, libraries, Watching, favorites, rankings, comparisons, and search/tag results.
- Avoid incidental changes to episode thumbnails or full detail-page heroes. Reconcile intentional detail changes with `docs/DETAIL_PAGES.md`.

### Cartoon and animated-film migration

**Current confirmed structure, revised December 16, 2026:**

| Content | Watched destination | Unwatched destination | App library |
| --- | --- | --- | --- |
| Non-Anime cartoon series, animated films and compilations | Configured watched Cartoons root | Configured unwatched Cartoons root | Cartoons |
| Anime series and films | Existing Anime placement | Existing Anime placement | Anime |

This supersedes the earlier policy of placing non-Anime films in Animated Movies. Existing Animated Movies roots remain readable as Movies until any separately reviewed migration; scans must not silently reclassify them. Paths remain configurable, and existing watched categories do not all use the same intermediate `Library` directory.

**Focused request now authorized:** configure watched `/mnt/Warehouse/Theatre/Cartoons` and unwatched `/mnt/Warehouse/Theatre/Telegram Downloads/Organized Titles/Cartoons`, support their mixed film/series/compilation contents and rename their files. Track this prerequisite under [D3's scope](seru-redesign-phase-3-home-and-watching.md). The later D3 implementation/publishing request supersedes the original hold and includes these source/documentation changes in Commit-029 / v2.9. Completed locally on December 17: 7 Watched and 5 Unwatched titles indexed, six filenames cleaned and six already consistent. The mixed Cartoons parser preserves sequel numbers and explicit episode/season identity; metadata matching uses the actual film/series kind. All 12 poster matches, two manual poster overrides, two launch events, original added dates and file identities were preserved. These titles had no Favorites, ranked Favorites, Watching or progress associations to transfer. Two incorrect auto TV matches were removed. The full 204-test suite passed with display access, followed by live SQLite integrity/foreign-key checks and visual inspection of both library pages rendered from copied databases. Database/settings backups and the reversible no-overwrite rename journal are retained in Seru's local operations directory. Anime media and unrelated library configuration were not changed. This focused request does not authorize scanning other libraries for a global migration or mark M6 complete.

Migration workflow:

1. Inventory candidates, including cartoon series currently under TV Shows and non-Anime animated films under Movies, using Cartoons as their current agreed destination. Do not expand the focused request into this broader migration.
2. Show classification evidence, current path, destination, and conflicts. Animation alone does not distinguish Anime from other animation; protect Anime exceptions and allow manual corrections.
3. Confirm exact roots and any new folders. Preserve watched/unwatched placement, seasons, subtitles, artwork sidecars, and associated files.
4. Remap identities before execution so favorites, ranked-list links, launch history, Watching, matches/overrides, and original added dates survive library changes.
5. Apply reviewed selections with execution-time no-overwrite protection, durable records, interruption recovery, and undo. Handle cross-filesystem transfers deliberately if needed.
6. Reconcile source and destination roots, reset affected watchers, and verify file/user-data preservation.

Ambiguous items stay in place. Scanning never performs this migration implicitly.

### Typography

**Requested:** Cantarell by default, with Dosis, Ubuntu, and Comic Relief available in Settings.

M1 extracted 16 selected static faces from the supplied archive, with original OFL/UFL license bytes preserved. The catalog records family names, face weights/styles, and integrity hashes; Fontconfig inspection verified every face's embedded family. The ZIP remains locally available and Git-ignored. M2 registers them in Pango for app-local use and provides the Appearance selector, preview, Apply, persistence, and reset. See [the font guide](assets/fonts/README.md).

- Extract the required assets and preserve licenses; avoid redundant static/variable Dosis copies without a reason.
- Register fonts for Seru's process, without requiring system-wide installation. Verify real family names.
- Add Font under Appearance, with sample preview, Apply, Reset to Cantarell, persistence, and immediate application where supported.
- Replace hardcoded Adwaita Sans with one app-wide font source covering existing/new windows and dialogs.
- Preserve readable sizing, weight hierarchy, system text scaling, and Japanese/symbol fallback glyphs.
- Check all four families with long titles, card grids, sidebar rows, dialogs, bold text, and increased text scaling.

### Navigation and maintenance controls

**Requested:** Sidebar rows align to the top and left with consistent spacing. Move maintenance actions into Settings.

Interpret relocation as both top-bar sync controls plus the three sidebar maintenance actions: Match Titles, Update Details, Scan Library, Organize Files, and Undo Organization.

- Use one top-aligned navigation flow with consistent leading insets, icon slots, row heights, and spacing; use a consistent larger gap between groups.
- Keep labels left aligned. Do not distribute rows vertically to fill the window. Scroll the sidebar on short windows.
- Keep Home, Watching, library sections, browsing destinations, and Settings easy to find.
- Put scan/sync actions in Settings with progress, last result, and cancellation where supported.
- Put organization preview, operation history, and undo in an Organization group.
- Retain a small global status/progress indicator so ongoing work and failures remain visible after Settings closes; opening it leads to details in Settings.
- Keep search in browsing. Font/theme/wording changes must not trigger unrelated scans or network sync.

Recommended Settings groups: Profile, Libraries, Appearance, Scanning, Library Maintenance and Organization. Preferences retain independent Apply/reset; maintenance commands run only when explicitly invoked.

## Suggested additions

These are recommendations for review, rather than additional confirmed feature requests:

1. **Corrections:** Resolve uncertain files, wrong metadata matches, and missing years in the app; preserve corrections across rebuilds.
2. **Availability/recovery:** Further improve reporting for disconnected roots and watcher failures, and recover when roots return.
3. **Responsiveness/accessibility:** Move remaining directory walks and expensive queries off the UI thread; verify keyboard focus, labels, narrow windows, and text scaling.
4. **Organization safety:** Review any remaining interruption, partial-failure, and undo cases before broad migration or Mark as Watched.

The user requested playback progress on December 16, 2026, replacing the earlier exclusion of true resume tracking. Embedded playback, streaming, torrents, accounts, cloud sync, and a background service running while Seru is closed remain outside this cycle.

## Milestones

M1–M7 implementations and D1–D3 were delivered through Commit-033; the live M6 review and selected move outcomes were completed in Commit-032. The owner closed M7's visual review on December 18, 2026, reporting no issues encountered so far. Single-session Celluloid playback was implemented in Commit-041 / v4.1, and shared watch-state behavior followed in Commit-042 / v4.2. Live playback and resume-timing checks remain outstanding. Other suggested additions remain recommendations until agreed; assigning them a milestone does not mark them approved or implemented.

### M1 — Design Foundations

**Status: Implemented and verified, December 11, 2026.**

- Settled the vocabulary and capitalization rules in `seru/presentation/wording.py` and the design reference, including a distinction between Favorites and Personal Favorites.
- Added immutable `TitleCardData` and `ReleaseYear` contracts with stable identities, cached provider/override/index/filename precedence, unknown-year labels, distinct item counts, and optional rating/favorite data.
- Defined portrait and wide artwork variants with edge-to-edge defaults, cover cropping, and equal optional insets. Inventoried existing and planned title-card surfaces and identified independent renderers/data paths for M3.
- Prepared 16 original static font faces and full licenses, plus a manifest and a catalog API. Kept the source archive locally without versioning a redundant ZIP or Dosis variable font.
- Routed the legacy count/size formatter through shared helpers with compatible output. No screen-wide wording, year, artwork, or font changes are claimed yet.

**Validation:** All 34 tests passed (18 existing parser/migration checks and 16 presentation/asset checks). All 30 UI modules imported, and presentation modules imported without GTK. A read-only compatibility check accepted 259 existing cached title records: 257 provider years and two explicit unknowns. All 16 font faces passed embedded-family inspection, and font/license hashes matched the supplied bytes. Documentation links and whitespace checks passed. No live settings, databases, or media were modified; no visual rollout is claimed.

**Complete when:** The vocabulary, card rules, year fallback, artwork rules, and font assets are ready to apply consistently. Dependencies: none.

### M2 — Appearance and Navigation

**Status: Implemented and verified, December 11, 2026.**

- Cantarell is the default. All four bundled families load into Pango without a system-wide installation; one app-wide provider replaces the Adwaita Sans override and leaves size/scaling intact.
- Appearance includes preview, pending-change feedback, independent Apply, reset to Cantarell/system theme, saved font selection, and immediate application to existing/new windows. Failed saves preserve the current preferences and report the problem.
- Sidebar rows have uniform leading alignment, icon slots, minimum heights, and spacing, with distinct group gaps and short-window scrolling. Hidden pages no longer force the current page's minimum window size. Initial keyboard focus preserves the restored library selection.
- Maintenance actions moved from the header/sidebar into Settings → Library. Scan covers the selected library's watched/unwatched roots; organization continues to use its primary watched root. Matching/details cover all libraries.
- Settings shows session results and recent recorded operations. A compact global activity indicator opens that page and retains visible errors while Settings is closed. Organization failures remain visible after follow-up scans.
- Cancellation is available for matching/artwork and detail workers after the current title. Cancelling matching suppresses automatic follow-up jobs. Scan/file-operation cancellation is not offered by the current backends.
- Saving profile, appearance or scanning preferences does not launch unrelated scans or network work. Behavior applies monitoring changes without an immediate scan; applying library locations reconciles the configuration.
- M1 names are applied to navigation, Settings, setup, common commands, rankings, and comparison controls. Watching's page was delivered in M4; Mark as Watched was delivered in M6.

**Validation:** All 47 tests passed, including 13 UI integration cases with display access and temporary app data. Coverage includes font persistence/reset and failed saves; regular/bold loading and Japanese fallback for all four families; text scaling; independent settings groups; a real temporary-library scan from Settings; cancellation/follow-up suppression; history and persistent error visibility; restored selection; keyboard traversal; and a 1120×520 scrollable sidebar. Rendered previews were inspected for all four fonts, a 650×680 Settings window, maintenance, and increased text scaling. No live settings/databases/media were modified by validation. The UI tests skip in headless environments.

**Complete when:** All four fonts work across windows, text scaling and sidebar layouts remain usable, and maintenance actions and their status are accessible in Settings. Dependencies: M1. **Met.**

### M3 — Consistent Title Cards

**Status: Implemented and verified, December 11, 2026.**

- Repository card producers now share cached metadata resolution, honoring manual provider overrides before automatic matches. Every card receives a validated release year with its source, falling back to the index, an unambiguous filename year, then `Year Unknown`. Conflicting filename years remain unknown. Year-filter results use the same values, including index-only and unknown titles.
- Card kind reflects the complete indexed title, so standalone Anime films use film release dates; a mixed title remains a series even when viewing only its film files. No stored library classification or media placement changes.
- All current card surfaces adopt shared year/count data: Home rows and random picks, Watched/Unwatched, starred Favorites and Personal Favorites, ranked tiles, comparisons, Top Rated, and tag/search results. Missing ranked entries and dropped titles have explicit unavailable/unknown fallbacks. Detail pages contain heroes/episode thumbnails rather than additional title cards; their layouts remain intact.
- Single films read `Movie`; distinct multi-film/mixed titles retain counts. Distinct indexed episode/movie IDs prevent duplicate encodings or copies on both sides from inflating counts. Unwatched preserves technical and episode-range summaries alongside the shared facts.
- Watched and other portrait surfaces share a renderer. Artwork uses stable portrait/wide slots and same-size placeholders, with edge-to-edge defaults or a shared equal inset on all four sides of the image well. Text spacing is independent.
- Year lines stay visible independently of longer count/size details. Long names remain capped within fixed columns; metadata wraps, card fonts scale with system text, and ranked tiles reserve additional height when needed.

**Validation:** All 60 tests passed, including 19 display-backed interface cases using temporary fixtures. New checks cover provider override/cache/index/filename precedence across data producers, malformed cache and invalid ratings, Anime films, distinct multi-film counts and duplicate encodings, unknown/year-only results, all card builders, comparisons, Unwatched quality/availability, and increased text size. Rendered populated fixtures were inspected at normal and 150% text size, including long/Japanese names, missing artwork, mixed content, and inset variants. A read-only compatibility audit accepted all 259 existing titles (257 provider years, two unknowns), plus Home/favorites/rankings records. No live settings, databases, or media were changed by validation.

**Complete when:** Every audited surface uses the same metadata and spacing rules, with stable layouts for long titles, missing artwork, and larger text. Dependencies: M1 and M2. **Met.** A year-correction route remains a proposed follow-up outside this milestone.

### M4 — Watching

**Status: Implemented and verified, December 11, 2026.**

- Added a dedicated Watching destination immediately after Home, with shared title cards, global search, library/availability filters, Recently Added/Title sorting, and loading/error/empty/unavailable states. The all-library title picker is searchable and caps rendered matches at 200 while searching the full indexed set.
- Add/remove actions are available on title details and shared indexed-title card menus (secondary click, Menu, Shift+F10). The Watching page has Add Titles, per-entry Remove, Refresh, and Relink Title for unavailable entries. Failed writes retain the current state and restore controls.
- User database schema 5 stores Watching separately from the rebuildable index, Favorites, ranked favorites, launch history, and file placement. Existing user databases receive the standard pre-migration backup. Membership has a stable UUID, original added date, last-known card facts, identity aliases, and file associations; no index ID is used as durable identity.
- Rescans, index rebuilds, root/side changes, and unavailable files preserve membership. Available cards open the side with accessible files. Unavailable titles retain snapshots without fabricated index IDs and can still be removed.
- Unavailable entries reconnect automatically only when unchanged device/inode/size/nanosecond-modification identity identifies one indexed title and there is no conflicting membership. Available originals are not reassigned from copies/hardlinks. Ambiguous cases and copies across filesystems use explicit Relink Title; this retains membership ID/date and aliases and rejects conflicting memberships. Names alone never establish associations.
- Watching page/picker queries, filesystem checks, and membership writes run off the GTK thread. Search/filter/sort reuse loaded records, load generations reject stale results, pending mutations are guarded, and stable identity checks prevent stale index IDs from changing an unrelated title. Closing the window invalidates pending page updates.
- Watching starts empty and changes only through explicit membership actions; launches and scans do not infer progress or completion. No media files were moved in M4. Mark as Watched was deferred then; M6 now provides the reviewed file-placement action without claiming per-episode completion.

**Validation:** All 95 tests passed, including 27 display-backed interface cases under OpenGL. Fourteen new repository/lifecycle cases and eight interface cases cover migration/backups, idempotence, non-inference from favorites/launches, a real scanner run, changed index IDs, missing roots, side selection, rename/reclassification, ambiguous/copy identities, explicit relinking/conflicts, stale-ID protection, navigation, detail/picker/card actions, search/filter/sort, error recovery, off-thread checks, stale results, and 150% text scaling in a short window. Rendered populated/filtered/unavailable/picker/detail layouts were inspected. A temporary-copy compatibility check migrated all 259 existing titles, produced the expected backup, and exercised two available Watching memberships. Live database modification times remained unchanged; no live settings, caches, media, or membership were changed by validation.

**Complete when:** Users can manage Watching reliably and membership survives data lifecycle checks without implicit media moves. Dependencies: M3. **Met.**

### M5 — Safe Organization

- Organization uses library-specific parsing and explicit file corrections, binds file identities during preview, and uses atomic no-replace rename at execution. Cross-filesystem moves and files with changed identities are refused.
- Durable per-action journals record planned changes, move intent and outcomes. Settings history exposes interrupted records for reviewed undo. Undo checks identity and collisions, reports partial results and can be retried; legacy records without adequate identity need manual review. The library is rescanned after partial changes.
- Scan Review can save and edit explicit per-file title, episode and movie corrections in durable user data. User schema 7 uses the established pre-upgrade backup. Correction does not move media or change library membership.
- Fixture-tested whole-title transfer captures proof before a move and preserves database-backed favorites, Watching, current and legacy progress, launch history, and metadata after a matching same-filesystem rescan. Conflicts, changed files, hardlinks and splits are refused. M6 wires this into reviewed Cartoons migration and also carries file corrections and exact added dates.

**M6 safety notes:** Ranked Personal Favorites and its history remain separate name/alias-based JSON. Migration retains the title name/key and does not rewrite those files, so their current references remain stable. Existing index added-date matching uses size and modification time and is not collision-proof; M6 captures and restores exact dates only for verified file identities. Fingerprints are not content hashes, concurrent path manipulation during execution is not protected, and older manifests without file identities cannot be automatically undone. No real media was moved during M5 validation.

**Validation:** 162 tests passed with display-backed GTK checks and temporary data, including conflicts, interruption, partial undo, replacement, cross-device refusal, parser routing, correction/edit/rebuild, schema-7 backup and upgrade, and association transfer/reversal. One prior run had an intermittent short-window Watching test failure; later full runs passed. The new interfaces have automated interaction coverage but no manual review against the user's live library.

### M6 — Library Organization

**Status: Complete, December 18, 2026 (Commit-032).**

- **Implemented:** Settings → Library → Review Cartoons Migration… builds a read-only inventory from indexed title metadata. A title is eligible only when a usable cached genre explicitly indicates Animation; Anime is excluded. The plan lists the exact source/destination for every associated media file and keeps Watched and Unwatched sides separate. Unknown genres and other ineligible cases remain in a review-only group.
- **Implemented:** The user explicitly selects whole titles in a confirmation dialog. Before moving, Seru revalidates source identities, indexed file sets, added dates, destination collisions and filesystem boundaries. Atomic no-replace moves are limited to the same filesystem; unavailable roots, changed sources, hardlinks, conflicts and cross-filesystem moves are refused. A durable per-file journal records outcomes and supports reviewed undo, including partial operations.
- **Implemented:** After destination rescan, title transfer preserves database-backed Favorites, Watching, progress, launch history, metadata and file corrections, and restores exact added dates for verified files. The title name/key stays the same, so ranked Personal Favorites and its history JSON remain untouched. Undo reverses file placement and transferred associations when identities and locations still match.
- **Implemented:** Title details opened from Downloads & Unwatched offer **Mark as Watched…**. A preview and explicit confirmation move only Unwatched files to the title's watched root. Mixed titles keep existing Watched files in place; this action changes placement only and does not mark individual episodes completed. It uses the same journal, recovery and undo history.
- **Live review completed:** The user approved three reviewed titles. **Avatar Aang - The Last Airbender (2026)** and **Predator - Killer of Killers (2025)** moved from Movies/Watched to Cartoons/Watched; **Coyote vs Acme (2026)** moved from Movies/Unwatched to Cartoons/Unwatched. No other files were moved as part of this review. All three destination entries were verified against their original device, inode, size, modification time and added date; the old source paths are absent. Their metadata match and backdrop entries remain associated with the Cartoons titles. No remaining classified Animation candidates or unclassified Movies/TV titles appeared in the final review.
- **Index correction:** Live verification exposed that M6 did not commit source-path removal after the last title transfer. Commit-032 adds that commit before a title is marked complete; the remaining stale source row was cleared and all three Cartoons entries rechecked. The journal is retained in Seru's local operations directory for undo review.

**Complete when:** Reviewed migration outcomes are verified, uncertain items remain untouched, user data is preserved, and any completion action handles cancellation and partial failure correctly. Dependencies: M4 and M5. **Met:** the live outcomes and SQLite integrity/foreign-key checks were verified in Commit-032.

**Commit-030 workflow verification:** 225 tests total; 148 passed and 77 GTK display-dependent tests were skipped because no usable display was available. Focused M6 migration, association-transfer, undo and correction tests passed. The live media roots were unavailable then; live review and outcome verification were completed separately in Commit-032.

### M7 — Browsing and Stabilization

**Implementation delivered: December 18, 2026 (Commit-033, v3.3).**

- **Years:** A searchable year directory counts unique title identities per library using the shared resolved release-year labels. `Year Unknown` is a distinct final group; activating a group opens the existing filtered result surface.
- **Personal Favorites storage:** On first access, valid package-side favorites and edit-history JSON are copied to the XDG user data directory. Existing user copies are authoritative, `.legacy.bak` snapshots are preserved, and the original files are never deleted. Malformed legacy data is retained and edits fail safely rather than replacing it.
- **Drive recovery:** Availability checks consult `/proc/self/mountinfo` for conventional removable mount roots before statting configured paths. An absent mount cannot trigger stale-index pruning. Watcher walks and failures are reported; mount probes, startup/manual target resolution, scan work, and location pruning run in workers. A 20-second probe detects reconnects and monitor retries are rate-limited to once per minute. Optional companion and unconfigured Unwatched roots do not produce misleading drive warnings.
- **Validation:** The full suite contains 232 tests; 154 passed and 78 were skipped in this session. Focused migration, year grouping, mount detection and watcher traversal tests passed. GTK could not provide a usable display, so the new narrow-window interaction test and existing display-dependent checks were skipped. The owner closed the visual review on December 18, 2026, reporting no issues encountered so far; any later issue report can reopen follow-up.

**Complete when:** Relevant checks pass, changed flows have been visually exercised, and both documents accurately describe remaining limits. **Complete:** implementation and automated checks are delivered; the owner closed visual review on December 18, 2026, with no issues reported so far. Dependencies: M1–M6.

Keep README and this plan current whenever a change affects behavior, scope, decisions, status, or verification. Revise the affected sections and periodically consolidate them; a complete rewrite is not needed for every tweak. Record what changed, relevant validation, and remaining limits. Continue repository naming from the latest commit: `Commit-NNN: <description>`; this is the user's standard across projects. Match the app version to the commit number, using its final digit as the minor version: Commit-023 is v2.3, Commit-024 is v2.4, and Commit-134 is v13.4. Update `seru.__version__` and the README version in each numbered commit.

## Design track

**D1 — Foundations: Implemented.** Shared theme tokens follow the system accent; merit colors use contrast-aware gold, and D3 has replaced the former Home chart palette with named categorical colors in Statistics. Watching uses progress on artwork and keyboard-accessible actions, while unavailable entries retain explicit relink/remove controls. The repository cannot currently restore the exact removed Watching identity and date, so removal remains direct without a misleading Undo. Browse cards omit storage except on storage-focused surfaces. Detail controls, individual metadata chips, duplicate-title handling, wording, header activity and sidebar icons are updated. A profile library name replaces the hardcoded header label; empty names fall back to Seru.

**D1 verification:** 131 automated tests passed with GTK display access and temporary data. Fixture screenshots cover the requested page/activity states in both themes, four fonts and 100%/150% text. Accent token behavior was tested with isolated color overrides; a real GNOME accent switch and the user's live library remain to be checked. At D1 delivery, historical Git commits and local scope documents were not rewritten.

**Settings page update:** Settings is an in-window, selectable destination, delivered separately ahead of D2. The activity indicator opens Library directly. Commit-094 lists the current sections. This supersedes D2's earlier proposal for a non-selectable footer button opening a dialog; the revised [D2 scope](seru-redesign-phase-2-structure.md) records the decision.

**Settings verification:** 165 tests passed with display-backed GTK checks and temporary data. Checks cover selection and keyboard activation, section deep links, applying library locations, background refresh, and Basic/Library scrolling in a short window at 150% text size. No live settings, databases or media were changed during validation.

**D2 — Structure: Implemented.** One sidebar row per library, remembered Watched/Unwatched switches, migrated selections, consistent shared page headers, pressed Favorites controls and cross-library deep links are active. Search is visible throughout the app, using scoped filters on list pages and all-library title results elsewhere, with Ctrl+F and `/` shortcuts, an independent query worker and stale-result protection. Detail pages have Play/Resume, single-file movie facts and activatable episode tiles with common specs consolidated. Studios and Genres sort by count by default, retain Name sorting, show counts and use legible artwork; Studios starts with single-title studios hidden, with a visible toggle. This default is the implementation decision for the requested phase. Library-path settings use Choose and Edit/Reset overflow controls. The [D2 scope](seru-redesign-phase-2-structure.md) and detail-page contract are current.

**D2 limits at delivery:** Home required 1457–1590 px at 150% text, depending on font; D3 replaces that layout. Years remains a placeholder with a shared header. No real media was moved and no live settings or databases were modified for validation. No per-episode watched state or next-episode inference was introduced.

**D2 verification:** 198 tests passed with display access and temporary data. Existing M2 selection, keyboard and short-sidebar tests were updated for the single library list; new checks cover side persistence/migration, cross-library deep links, scoped/global search and stale responses, search independence from artwork workers, Favorites parity, common/outlier specs, hero/file activation, studio/genre counts and logo/icon handling. Fixture screenshots cover both themes and all four fonts, with changed destination layouts at 1120×520 and 150% text, plus detail/directory content at 100%. Home's remaining wide layout is recorded separately above. The user's live library was not exercised.

**D3 — Home, Watching and Statistics: Implemented in Commit-029 / v2.9.** The user's December 17 request supersedes the hold in the [D3 scope](seru-redesign-phase-3-home-and-watching.md) and includes the Cartoons source, tests and documentation. Home now has independently loaded sections in the requested order: Continue, Recently Added, one Pick Another control, eight ranked Favorites with See All, and Top Rated. The all-title summary is the only aggregate on Home. Continue uses an incomplete, positive saved position independently of manual Watching membership; it excludes unavailable, replaced and ambiguous files. The hero and six further cards use bounded artwork decoding with poster/plain fallback. Resume resolves the current durable title identity and rereads the saved item through the detail-page safety checks. No schema change or next-episode inference was needed: `title_progress.updated_at` already exists.

**Statistics diagnosis and decisions:** the old page queried `library_statistics(current_location, "watched")`, whereas Home read all libraries and both sides. Selecting an empty Watched side therefore produced an empty Statistics page despite a populated library. Statistics now consistently spans all libraries/both sides and deduplicates All titles; a title can count once on each side. The six tiles, Titles added/Storage/Quality charts and Largest Titles moved here. Library Runtime is known file duration with coverage, never viewing time. Titles added uses the first indexed month instead of file mtime. Storage covers indexed files only; free space identifies the drive containing the first accessible root, avoiding an invalid all-drives subtraction. The hardcoded trash-folder total and file-mtime-based growth/runway estimates were removed rather than represented as reliable all-library statistics. Watching counts manual membership, incomplete saved playback and completed last items, explicitly including unavailable records. Fixed named libadwaita category colors replace the gold/accent chart palette. Compact Watching captions, In Progress and Recently Watched preserve Library, Availability and search; no-progress entries sort last.

**D3 verification:** 217 tests passed on December 17, 2026, with GTK display access and temporary data. The nine D3 display tests cover independent asynchronous loading, error retry, Continue with zero/one/seven eligible items, missing artwork, exact-item Resume, all-font 150% card geometry, Watching filters/sorting, and all-library Statistics. Temporary fixture screenshots covered Home with no progress, one item and seven items, missing backdrop, both Statistics sections, and Watching with and without progress; dark and light themes and all four bundled fonts were inspected. The 1120×520 window remained usable at 150% text across Home, Statistics and Watching. On the Core i5-4590 test machine, with a synthetic 200-title fixture at 1920×946, Home first paint measured 17–27 ms and Continue appeared in 80–180 ms. These timings measure local fixtures, not real-library startup or online metadata work. The earlier 204-test result above is the separate focused Cartoons maintenance record.

**Remaining:** M7 includes Years and further stabilization. Synopsis UI, next-episode behavior and per-episode watched history remain parked. Cached provider payloads may already contain overview text; synopsis presentation is not implemented by D3. The focused Cartoons setup was a prerequisite; M6's broader migration was completed separately.


## Acceptance criteria

- Watching contains only explicitly added titles and survives rescans, rebuilds, moves, and unavailable roots.
- Mark as Watched previews necessary file changes and handles cancellation, mixed-location series, and partial failure accurately.
- Navigation, actions, dialogs, and Settings use the agreed names and capitalization.
- Every title card shows a shared release year or explicit unknown-year fallback.
- A one-film title says `Movie`; duplicate encodings do not inflate counts.
- Artwork is edge to edge or equally inset, with stable geometry and no title-driven column expansion.
- Non-Anime series/films reach the confirmed categories, preserving Watched/Unwatched placement; Anime stays in Anime. Each proposed move is reviewable.
- Reclassification preserves favorites, rankings associations, history, Watching, overrides, and metadata links.
- Cantarell is default; all font choices work offline, persist, respect text scaling, and cover fallback glyphs.
- Navigation stays consistently aligned/spaced at short and tall window sizes. Maintenance is accessible in Settings with visible global progress/errors.
- Existing scanning, search, playback launch, setup, favorites, and optional metadata remain functional. Verify changed flows with relevant tests and live visual checks.
- Both planning documents accurately distinguish proposed, implemented, and verified behavior.

## Runtime follow-up after M3

**Implemented and verified, December 11, 2026.** A reported optional TMDB episode-name lookup failed with HTTP 404, and terminal interruption displayed a Python traceback.

- Preserve HTTP status codes in TMDB transport errors, distinguishing missing resources from authentication failures and outages.
- Handle episode-name requests per season. Keep successful/cached names when another season fails; use the existing local labels when names are unavailable. Remember 404 responses for one day, retry other failures on a later lookup, and keep each successful season fresh for 90 days independently.
- Read legacy caches automatically, retain stale names on refresh failures, ignore malformed cache entries, and keep fetched names usable if cache writes fail. Expected metadata failures no longer produce background tracebacks; temporary failures retain concise diagnostics.
- Catch terminal interruption at the application entry point and return status 130 without a traceback.
- Document an optional, per-launch OpenGL renderer override for Haswell Vulkan warnings. No system or persistent renderer configuration changes.

**Validation:** All 73 tests passed, including 19 display-backed interface cases, under `GSK_RENDERER=gl` with temporary app data and mocked metadata services. Thirteen new regression cases cover partial lookup success, cached missing resources and retry, independent season expiry, stale/malformed cache handling, HTTP/transport errors, cache write failures, and normal/interrupted exit status. No live settings, databases, media, or metadata caches were modified by validation. Milestone scope and ordering remain unchanged.

## Standing requirements

### Data and ownership

Media on disk defines file existence, paths, and current watched/unwatched placement. The index is rebuildable. Favorites, Watching, activity, preferences, corrections, overrides, and operation history are durable user data. Preserve stable identities, including across library reclassification. Retain the shared series/season/episode/movie model, absolute numbering, and multi-episode files.

### Setup and preferences

Keep display names local. Allow any subset of libraries, clear empty/unconfigured states, remembered selection, and resumable setup. Inspect existing layouts. Preview and obtain consent before creating starter folders. Location changes preserve user-owned data. Keep grouped Apply/reset and individual resets. Read Media Details belongs with library scanning preferences.

### Scanning and responsiveness

Core scanning stays offline and separate from organization. Handle errors per file, review uncertain classifications, and reuse probes for unchanged files. Monitor configured roots only while open, debounce changes, and reconcile at startup/manual request. An unavailable root or incomplete walk must not delete indexed contents. Provide watcher-failure status and fallback. Keep slow I/O, walks, probes, expensive queries, and network/file operations off the GTK main thread; bound concurrency and load large artwork/lists lazily.

### Parsing and layouts

Support existing flat-title and collection/title layouts as well as recommended series/season and movie-title/year structures. Preserve absolute-numbering shows, optional season tokens, Anime forced-movie exceptions, arc/cour grouping, and manual-review exclusions. Renamer-only skips do not exclude scanner titles. Inspect external scripts such as LibraryKit.py and anime_smart_list.sh when available; they are references, not universal classification authorities.

### File operations and platform

Scanning never changes files. Organization needs preview, confirmation, execution-time conflict protection, durable records, truthful partial-error reporting, reconciliation, and undo where possible. Uncertain files stay in place. Use subprocess argument arrays and treat paths as untrusted input.

Retain `com.iroddyan.Seru`, native GTK/libadwaita controls, keyboard accessibility, system theme support, configurable roots, and modest resource use on the i5-4590 / 8 GB / Intel HD 4600 target. Celluloid is external. Launches do not prove completion or real resume position; use observed player reports, and do not infer progress from launches.

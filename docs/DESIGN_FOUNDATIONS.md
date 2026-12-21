# M1 — Design Foundations

Implemented December 11, 2026. This is the contract for M2's interface work and
M3's card rollout. It establishes shared values and prepared assets; it does not
claim that every existing screen had adopted them at M1. M2 and M3 adoption is
now complete for the current interface and title-card surfaces. M4 reuses them
for Watching and its saved unavailable-title state.

## Vocabulary

`seru/presentation/wording.py` is the canonical word list. Stable mapping keys
retain existing internal concepts, including `downloads`, `studio`, and
`rankings`. Only their displayed labels change during M2.

| Concept | Display name |
| --- | --- |
| Overview | Home |
| Managed active list | Watching |
| Watched roots | Watched |
| Downloads/unwatched roots | Unwatched |
| Library types | Anime, TV Shows, Movies, Cartoons |
| Animated-film folder within Movies | Animated Movies |
| Starred titles | Favorites |
| User's ordered ranking | Personal Favorites |
| Provider-rating order | Top Rated |
| Production studios | Studios |
| Genre/year browsing | Genres, Years |
| Items needing correction | Review |
| Aggregations/preferences | Statistics, Settings |

Commands are Scan Library, Match Titles, Update Details, Organize Files…,
Undo Organization…, Add to Watching, Remove from Watching, Mark as Watched…,
Add to Favorites, Remove from Favorites, Compare Titles…, and Edit Ranking….
An ellipsis indicates that more input or confirmation follows. For example,
Mark as Watched… must open the reviewed workflow specified in M6.

Settings has four sections. General contains Profile, Behavior and Appearance.
Library contains locations, storage, scanning, maintenance, organization and
history. Read Media Details sits alongside scan preferences. About and App Info
keep credits and package information separate.

Use title-style capitalization for destinations, named headings, menu items,
and button labels. Use sentence-style capitalization for prose, errors, status,
and factual count fragments. Proper media titles are not recased. `Movie` is a
media label, whereas `12 episodes · 1 movie` is a factual mixed-content fragment.
Do not abbreviate counts independently in each renderer without a shared rule.

These conventions follow Apple's [Writing](https://developer.apple.com/design/human-interface-guidelines/writing),
[Buttons](https://developer.apple.com/design/human-interface-guidelines/buttons), and
[Menus](https://developer.apple.com/design/human-interface-guidelines/menus) guidance.
They do not change filesystem names, identity keys, platform controls, or titles.

## Shared card data

`seru/presentation/cards.py` has no GTK, database, filesystem-I/O, or network
dependency. `TitleCardData.from_record()` adapts current repository dictionaries.
It does not fetch provider data, write corrections, or infer classifications.

| Field | Contract |
| --- | --- |
| `title_id` | Positive index ID; accepts the existing `anime_id` alias on input |
| `library_type`, `title_key` | Stable identity tuple; display names are not identity |
| `title`, `kind` | Nonempty display title; explicit `series` or `movie` |
| `release_year` | Valid integer or None, source, and consistent display label |
| `episode_count`, `movie_count` | Nonnegative distinct indexed items, never `file_count` |
| `total_size` | Nonnegative bytes for the view's selected files |
| `artwork_path`, `backdrop_path` | Optional cached paths; the contract never loads files |
| `rating` | Optional finite 0–10 score, already normalized by the data loader |
| `favorite`, `personal_rank` | Star flag and optional positive ordered-list rank |
| `collection` | Optional existing `watched` / `downloads` side; not Watching membership |

Use `facts` for `2014 · Movie`, or `Year Unknown · 12 episodes`; use `details`
when storage is also relevant. An unclassified record with no counts has a year
label without inventing episodes or movies. `content_label()` is also reused by
the existing `ui/library_format.py` adapter, preserving its current count/size
output. M3 applies this contract to the current card renderers. Repository card
records carry the resolved `ReleaseYear`; adapting them preserves its source.

### Year resolution

Precedence is explicit correction → cached provider → indexed year → explicit
parenthesized filename year → unknown. `ReleaseYear` records the winning source
as `override`, `provider`, `index`, `filename`, or `unknown`.

- TMDB films use `release_date`; series use `first_air_date`. Never substitute
  one for the other. AniList uses `startDate.year` when available, then
  `seasonYear`. The existing normalized Kitsu cache uses `seasonYear`.
- Accept a decoded cache record or cached JSON. Malformed JSON, invalid dates,
  booleans, floating-point years, and invalid values fall through safely.
- Accept integer years from 1800 through 2199, including upcoming releases.
  This is a plausibility check, not proof that a match is correct.
- Filename fallback uses only one distinct parenthesized four-digit year in the
  basename. It never mines arbitrary title digits, episode tokens, resolution
  tags, parent directories, discovery timestamps, or file dates.
- No reliable year means `value=None`, `source=unknown`, label `Year Unknown`.
- The loader must select the correct match, honoring metadata-provider overrides,
  before passing cached data. A wrong provider match can still provide a wrong
  year; correction tooling remains future work.
- `year_override` is an input seam for a future correction store. M1 does not add
  a schema or claim that year-editing controls exist.

Year resolution never changes stable identity, display title, or the index.
Series use their first release year; a series' season-level provider match may
need correction rather than a renderer-specific adjustment.

## Artwork variants

`ARTWORK_VARIANTS` defines portrait `poster` (2:3) and wide `backdrop` (16:9).
Both default to cover crop, a 12-pixel corner radius, and zero inset.

Edge-to-edge artwork reaches the card's clipping boundary. An inset variant
uses `with_inset(n)`, with exactly the same top/right/bottom/left margins.
Text content has its own spacing outside the image well. Do not use additional
card padding to unintentionally double the image inset.

M3 keeps each image's slot fixed by the variant and available width, reserves
that slot while loading, and shows a same-size placeholder when art is missing.
Text must not expand the card width. Posters may scale with their grid slot;
wide cards can put text alongside an equally inset portrait well. The variant
describes the artwork, not a compulsory overall card layout.

Episode thumbnails, studio/genre cards, and detail-page heroes are distinct
components. Their existing rules are not changed by the title-card contract.
See [DETAIL_PAGES.md](DETAIL_PAGES.md) for Anime detail rules.

## Card-surface inventory

Every row below needs the M3 shared year/count/spacing audit. M1 leaves the
existing card layouts in place; M2 applies naming and typography, while M3
will apply metadata and artwork rules. Counts must come from distinct item identities,
including when multiple encodings are present.

| Surface | Current renderer / entry point | Current data path or special case |
| --- | --- | --- |
| Watched grid, including favorite filter | `watched_library.py: WatchedLibraryPage._watched_poster_card` → `poster_card(fill=True)` | `list_anime`; shared responsive poster builder |
| Unwatched grid, including favorite filter | `downloads_library.py: wide_card` | `list_anime` + `card_files`; `summary.show_line/movie_line` adds file-quality facts |
| Home recent additions | `home.py: PosterRow.set_cards` → `library_cards.poster_card` | `home_recent_titles` |
| Home recently opened | Same shared poster builder | `home_recently_opened` |
| Home highest rated | Same shared poster builder | `home_top_rated` |
| Home largest titles | Same shared poster builder | `home_largest_titles` |
| Home Personal Favorites row | `library_cards.personal_favorite_card` | `home_personal_favorites`; wide-backdrop variant and compact widths |
| Home random pick | `HomePage._render_pick` + `library_cards.poster_only_card` | `home_random_title`; shared year and content label drawn in the adjacent text column |
| Genre, studio, year, and rating results | `tag_results.py: TagResultsPage` → `poster_card` | `titles_with_metadata_tag`; rating mode has selection/highlight behavior |
| Top Rated | `rankings.py: RankingsPage.reload` → `poster_card` | `ranked_titles`; preserve rank and score |
| Personal Favorites ranked tiles | `personal_favorites.py: _ranked_tile` | shared `TitleCardData`; additional rating/genre/quality metadata is separate |
| Personal Favorites starred/Honorable Mentions | `PersonalFavoritesPage.reload` → `poster_card` | Starred `list_anime` records with additional controls |
| Favorites placement/comparison choices | `_PlacementDialog._choice` | `(title, caption, artwork)` tuples carry shared facts, or explicit unknown/unavailable facts |
| Missing or dropped ranked entries | `_missing_tile`, `PersonalFavoritesPage._fill_dropped` | May have no indexed match; use unavailable/unknown metadata without inventing a title ID |
| Watching | `watching.py: WatchingPage` → `poster_card` / `unavailable_title_card` | `watching_entries`; available indexed cards or saved facts without invented index IDs |
| Future Years page | M7, currently a placeholder | Must share year grouping with cards |

Current title-card producers include repository `list_anime`, `_title_cards`,
`home_title_card`, `home_random_title`, `home_recently_opened`, `ranked_titles`,
and `titles_with_metadata_tag`. Repository decoration passes the selected cached payload to the shared resolver;
the index's `year` column alone is often empty for series. Card kind is selected
from the complete title's indexed episodes/films, independent of the chosen side.
Unmatched favorites placeholders cannot be adapted by fabricating an indexed
identity; use the same unknown-year label in their dedicated unavailable state.

## Prepared fonts

See [the font manifest and licenses](../assets/fonts/README.md).
`seru/presentation/fonts.py` exposes the catalog without installing fonts.

- Default key: `cantarell`.
- Choices: Cantarell, Dosis, Ubuntu, Comic Relief.
- Sixteen selected static faces, with full original license texts and per-file
  hashes; no duplicate Dosis variable font.
- Original ZIP is retained locally and ignored by Git.
- Fontconfig inspection verified each face's embedded family name.

M2 implements process-local registration, selection, preview, persistence,
reset, and one app-wide family provider in place of Adwaita Sans. Regular/bold
loading, Japanese fallback, text scaling, and all four previews were verified.
No system-wide installation is performed.

## M1 validation and boundaries

Automated checks cover year precedence and malformed caches, series/movie date
separation, conservative filename fallback, unknown labels, stable identities,
distinct film counts, existing formatter compatibility, artwork invariants,
and font/license integrity. Existing parser/migration tests remain required.

Delivery checks: 34 tests passed, all 30 UI modules imported, and presentation
imports required no GTK. A read-only compatibility check accepted 259 cached
title records, resolving 257 provider years and two explicit unknowns. All 16
font faces passed family inspection and hash checks.

No media files, live settings, or live databases are changed by M1. M2 now applies and visually verifies wording, font, navigation, and maintenance
changes. The title-card metadata/artwork rollout remains pending in M3.

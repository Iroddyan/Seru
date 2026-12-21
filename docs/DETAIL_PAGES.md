# Detail page rules

How a title's detail page is rendered. The shared hero and file presentation
apply to Anime, TV Shows, Movies and Cartoons.

## Creative credits

Title-page heroes omit plot text, including on movie pages. Home has its own banner.
Credits occupy the available space above Play. If height is limited, lower-priority
rows stay in **⋯ → Full Credits**. Empty rows disappear. Each row shows up to three
names separated by ⦁ and a **+N more** link when needed. The separator appears
only between visible names.

| Library | First | Second | Third | Fourth |
| --- | --- | --- | --- | --- |
| Anime | Directors | Original Story | Series Composition, falling back to Screenplay | Music |
| TV Shows | Creators | Writers | Directors | Music |
| Movies | Directors | Writers | Producers | Music |
| Cartoons | Directors | Creators | Writers | Music |

For TV Shows and Cartoons the writing row omits people already shown as creators.
Outside Anime, screenplay credits count as writing. Music uses the same composer
role across libraries. Full Credits retains the original job labels, including
episode work, producers and unrecognized roles. Select a name to see local titles
with that person. Only explicitly linked AniList and TMDB profiles share a page.

The filmography header shows a 64px circular portrait beside the name.
Opening the page checks both linked profiles for cached images before downloading
one from the provider. Initials remain visible if the provider has no picture,
returns a placeholder or cannot be reached. Portraits stay off the title hero.

Seru uses the current provider match, including manual overrides. AniList supplies
paged staff. TMDB supplies movie crews or series creators and aggregate crew jobs,
according to the indexed title kind. Kitsu titles can use an existing TMDB artwork
match of the same kind. Local-only titles have no automatic credit source.

Opening a title and Update Details use the same refresh rules. Complete results
are eligible again after 30 days and confirmed empty results after 90 days.
Incomplete or failed requests retain saved credits and back off from 15 minutes
to a day. A changed match has its own state. Cancelling allows an immediate retry.

## Anime

Hero (poster beside a banner backdrop):

1. Poster card, then banner backdrop behind the hero.
2. English title, then `Japanese (Romaji)` on the line below.
3. Year, rating, counts and common technical facts.
4. Labeled Studios and Genres rows with links to the corresponding titles.
   Hide a row when its metadata is missing.
5. Creative credits when available. The watch state sits beside playback controls.
6. A primary Play or Resume action. Resume uses the available, incomplete
   saved position for this title. Otherwise Play selects the first available
   indexed file in the current view, preferring the Unwatched folder side.
   Missing or inaccessible files are skipped. The button is disabled if there
   is no available file. Availability is checked again when playback starts.

On backdrop artwork, the text and metadata links use dark backings for readable
contrast. The existing left and bottom scrims and artwork focal point remain.

Below the hero:

- A drop-down selects **Seasons / Parts / Cours / Arcs**. Its entries are named
  after the folder structure, never a generic "Season" when the folders say
  "Cour", "Arc" or "Part". Mixed libraries mix entry kinds. The drop-down is
  hidden when there is only one group. Retain a plain label for a lone later
  season, special or named story unit.
- Episode cards: thumbnail, title, duration and exceptional quality chips.
  The entire card is activatable, with a play button as a separate cue. The
  most common known resolution and video/audio codecs appear in the hero;
  values which differ appear on the respective card. When values tie, no
  dominant value is chosen and the known values remain on the cards.
- A title with one movie file has no lone episode card. Its hero includes that
  file's available technical facts and duration. Multiple files keep cards.

Counts:

- Titles with episodes: `N episodes`, plus `N movies` if any.
- Movie-only titles: `Movie` or `N Movies`. Never "0 episodes" / "0 seasons".

Folder side and playback:

- Files under `/mnt/Warehouse/Theatre/Anime/Library` are already watched ->
  `Watched` tag.
- Files under `.../Telegram Downloads/Organized Titles/Anime` -> `Unwatched` tag.
- Watched and Unwatched describe folder placement, not individual episode
  completion. A single saved playback record belongs to the title; Seru does
  not infer a per-episode watched state from it.

## Optional episode names

TMDB episode names augment local labels. Missing show/season data leaves the
existing local or cached name visible and does not abort other season lookups.
Successful season caches expire after 90 days; a missing resource is retried
after one day. Other network/provider failures retain stale names and remain
retryable. Cache writes are optional for displaying fetched names. Episode group
selection and the title/generation guard for asynchronous updates remain intact.

For Cyberpunk: Edgerunners 2, AniList 195539 and TMDB TV 105248 together
identify the second TMDB season. Use its episode names for local season 1.
The hero uses the sequel title and a cached frame from its first indexed
episode, falling back to its poster if extraction fails. The original
series keeps its logo, backdrop and season 1 names.

## Watching membership

The detail header exposes Add to Watching / Remove from Watching independently
of the starred Favorites control. Membership changes do not launch playback or
move files. The operation runs off the interface thread, disables duplicate
requests, and updates the label only after success. Returning from a title
opened through Watching restores that page and its filters. Mark as Watched,
which can change media placement, remains a separate M6 workflow.

# Detail page rules

How a title's detail page is rendered. The shared hero and file presentation
apply to Anime, TV Shows, Movies and Cartoons.

## Anime

Hero (poster beside a banner backdrop):

1. Poster card, then banner backdrop behind the hero.
2. English title, then `Japanese (Romaji)` on the line below.
3. Year, genre(s) and rating.
4. Studio(s).
5. Count line (see below), the watched tag and common technical facts.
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
  hidden when there is only one group.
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

## Watching membership

The detail header exposes Add to Watching / Remove from Watching independently
of the starred Favorites control. Membership changes do not launch playback or
move files. The operation runs off the interface thread, disables duplicate
requests, and updates the label only after success. Returning from a title
opened through Watching restores that page and its filters. Mark as Watched,
which can change media placement, remains a separate M6 workflow.

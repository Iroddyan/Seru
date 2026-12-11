# Detail page rules

How a title's detail page is rendered. These rules apply to **anime**; other
library types (TV, movies) get their own section when defined.

## Anime

Hero (poster beside a banner backdrop):

1. Poster card, then banner backdrop behind the hero.
2. English title, then `Japanese (Romaji)` on the line below.
3. Year, genre(s) and rating.
4. Studio(s).
5. Count line (see below) and the watched tag.

Below the hero:

- A drop-down selects **Seasons / Parts / Cours / Arcs**. Its entries are named
  after the folder structure, never a generic "Season" when the folders say
  "Cour", "Arc" or "Part". Mixed libraries mix entry kinds. The drop-down is
  hidden when there is only one group.
- Episode cards: thumbnail, title, quality chips, plain play button.

Counts:

- Titles with episodes: `N episodes`, plus `N movies` if any.
- Movie-only titles: `Movie` or `N Movies`. Never "0 episodes" / "0 seasons".

Watched state (path based, no progress tracking):

- Files under `/mnt/Warehouse/Theatre/Anime/Library` are already watched ->
  `Watched` tag.
- Files under `.../Telegram Downloads/Organized Titles/Anime` -> `Unwatched` tag.
- No progress bars, "Started / In progress" labels or "Start Watching" buttons.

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

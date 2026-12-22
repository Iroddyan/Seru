"""Synthetic library shared by the two builds. No user data or provider calls."""
import json
import os
from pathlib import Path

LIBRARIES = ("anime", "tv", "movies", "cartoons")
PAGES = ("home", "watching", "personal-favorites", "wishlist",
         *(f"{kind}.{side}" for kind in LIBRARIES for side in ("watched", "downloads")),
         "studios", "genres", "people", "years", "collections", "rankings",
         "statistics", "review", "settings")


def seed():
    from seru.config.settings import Settings
    from seru.database.repository import LibraryRepository, unwatched_location_id
    from seru.library.scan import default_database_path
    from seru.metadata.credits import Credit, CreditBatch

    root = Path(os.environ["HOME"])
    database = default_database_path()
    if not (root / ".isolated").is_file() or not database.resolve().is_relative_to(root.resolve()):
        raise RuntimeError("Only seed an isolated profile")
    database.parent.mkdir(parents=True, exist_ok=False)
    # Prevent migration of package-side files in a developer checkout.
    for name in ("personal_favorites.json", "personal_favorites_history.json"):
        (database.parent / name).write_text("{}")
    settings = Settings()
    settings.data.update(display_name="Benchmark", last_library="movies",
                         unwatched_folder=str(root / "incoming"),
                         libraries={k: str(root / k) for k in LIBRARIES},
                         library_sides={k: "watched" for k in LIBRARIES},
                         watch_changes=False, scan_on_startup=False, probe_metadata=False)
    settings.save()
    ranked = []
    repo = LibraryRepository(database)
    try:
        for kind in LIBRARIES:
            for incoming in (False, True):
                folder = settings.unwatched_paths(kind)[0] if incoming else root / kind
                location = (unwatched_location_id(kind, folder.name) if incoming else
                            "default" if kind == "anime" else kind)
                folder.mkdir(parents=True)
                repo.begin_scan(location, folder, kind)
                for i in (range(4, 8) if incoming else range(6)):
                    title = f"Sample {kind} {i}"
                    key = title.lower()
                    path = folder / f"{title}.mkv"
                    path.write_bytes(b"fixture")
                    stat = path.stat()
                    movie = kind == "movies"
                    repo.save_file(location, path.name, title=title, title_key=key,
                                   season_number=None if movie else 1,
                                   episode_number=None if movie else 1 + int(incoming),
                                   episode_end_number=None, is_movie=movie,
                                   needs_review=False, review_reason=None,
                                   file_size=stat.st_size, modified_ns=stat.st_mtime_ns,
                                   device_id=stat.st_dev, inode=stat.st_ino, metadata=None,
                                   probe_status="pending", probe_error=None, library_type=kind)
                    if incoming and i < 6:
                        continue
                    # Non-numeric fixture IDs prevent TMDB artwork requests.
                    provider_id = f"sample-{kind}-{i}"
                    payload = dict(vote_average=7 + i / 4, genres=["Drama", "Action"],
                                   production_companies=[{"name": "Studio A"}], release_date=f"201{i}-01-01",
                                   first_air_date=f"201{i}-01-01")
                    repo.cache_metadata("tmdb", provider_id, json.dumps(payload))
                    repo.set_metadata_match(kind, key, "tmdb", provider_id)
                    if i < 2:
                        ranked.append(dict(rank=len(ranked) + 1, title=title))
                    if i in (0, 2):
                        title_id = repo.connection.execute(
                            "SELECT title_id FROM titles WHERE library_type=? AND title_key=?",
                            (kind, key)).fetchone()[0]
                        if i == 2:
                            repo.set_favorite(title_id, True)
                            repo.set_watching(title_id, True)
                        else:
                            media_id = repo.connection.execute(
                                "SELECT media_file_id FROM media_files WHERE relative_path=?",
                                (path.name,)).fetchone()[0]
                            repo.set_title_progress(title_id, media_id, position_ms=30000,
                                                    duration_ms=120000)
        repo.create_collection_with_title("Sample collection", ("movies", "sample movies 0"))
        for i in range(4):
            job = repo.credit_job("movies", f"sample movies {i}", "movie")
            credit = Credit("42", "Sample Director", "director", "Director")
            repo.save_credits(job, repo.claim_credits(job), CreditBatch((credit,)))
        repo.add_wishlist("Future release", "tv")
        repo.commit()
        for table, count in (("titles", 32), ("media_files", 40)):
            if repo.connection.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0] != count:
                raise RuntimeError(f"Unexpected fixture size for {table}")
    finally:
        repo.close()
    (database.parent / "personal_favorites.json").write_text(json.dumps({"favorites": ranked}))


def queries():
    """Count core retrieval separately, even on CI machines without a display."""
    from contextlib import closing
    from seru.database.people import PeopleQuery, directory
    from seru.database.repository import LibraryRepository
    from seru.library.scan import default_database_path
    from seru.ui.genres import _genre_counts
    from seru.ui.years import _year_counts

    with closing(LibraryRepository(default_database_path())) as repo:
        queries = {
            "home": lambda: (repo.home_overview(), repo.home_top_rated(), repo.home_recent_titles()),
            "years": lambda: _year_counts(default_database_path()),
            "watching": repo.watching_overview,
            "personal-favorites": repo.home_personal_favorites,
            "wishlist": repo.wishlist_entries,
            "studios": repo.production_studios,
            "genres": lambda: _genre_counts(repo),
            "people": lambda: directory(repo, PeopleQuery()),
            "collections": repo.collection_catalog,
            "rankings": repo.ranked_titles,
            "statistics": repo.statistics_dashboard,
            "review": repo.list_scan_issues,
        }
        for kind in LIBRARIES:
            for side in ("watched", "downloads"):
                queries[kind + "." + side] = lambda k=kind, s=side: repo.list_anime(k, "", s)
        yield from queries.items()

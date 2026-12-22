"""Current schemas for Seru's rebuildable index and durable user data."""

INDEX_SCHEMA_VERSION = 2
USER_SCHEMA_VERSION = 13

INDEX_BASE_SCHEMA_SQL = """
PRAGMA foreign_keys = ON;
CREATE TABLE IF NOT EXISTS library_locations (
    location_id TEXT PRIMARY KEY,
    root_path TEXT NOT NULL,
    library_type TEXT NOT NULL DEFAULT 'anime',
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS titles (
    title_id INTEGER PRIMARY KEY,
    library_type TEXT NOT NULL,
    title_key TEXT NOT NULL,
    title TEXT NOT NULL,
    display_title TEXT NOT NULL,
    kind TEXT NOT NULL CHECK(kind IN ('series', 'movie')),
    year INTEGER,
    needs_review INTEGER NOT NULL DEFAULT 0,
    metadata_match_status TEXT NOT NULL DEFAULT 'unmatched',
    UNIQUE(library_type, title_key)
);
CREATE TABLE IF NOT EXISTS seasons (
    season_id INTEGER PRIMARY KEY,
    title_id INTEGER NOT NULL REFERENCES titles(title_id) ON DELETE CASCADE,
    season_number INTEGER NOT NULL,
    name TEXT,
    UNIQUE(title_id, season_number)
);
CREATE TABLE IF NOT EXISTS episodes (
    episode_id INTEGER PRIMARY KEY,
    title_id INTEGER NOT NULL REFERENCES titles(title_id) ON DELETE CASCADE,
    season_id INTEGER REFERENCES seasons(season_id) ON DELETE SET NULL,
    season_number INTEGER,
    episode_number INTEGER,
    episode_end_number INTEGER,
    needs_review INTEGER NOT NULL DEFAULT 0,
    review_reason TEXT
);
CREATE TABLE IF NOT EXISTS movies (
    movie_id INTEGER PRIMARY KEY,
    title_id INTEGER NOT NULL REFERENCES titles(title_id) ON DELETE CASCADE,
    movie_key TEXT NOT NULL,
    title TEXT NOT NULL,
    year INTEGER,
    needs_review INTEGER NOT NULL DEFAULT 0,
    metadata_match_status TEXT NOT NULL DEFAULT 'unmatched',
    UNIQUE(title_id, movie_key)
);
CREATE TABLE IF NOT EXISTS media_files (
    media_file_id INTEGER PRIMARY KEY,
    location_id TEXT NOT NULL REFERENCES library_locations(location_id) ON DELETE CASCADE,
    relative_path TEXT NOT NULL,
    episode_id INTEGER REFERENCES episodes(episode_id) ON DELETE CASCADE,
    movie_id INTEGER REFERENCES movies(movie_id) ON DELETE CASCADE,
    file_size INTEGER NOT NULL,
    modified_ns INTEGER NOT NULL,
    device_id INTEGER,
    inode INTEGER,
    video_codec TEXT,
    audio_codec TEXT,
    width INTEGER,
    height INTEGER,
    duration_seconds REAL,
    probe_status TEXT NOT NULL DEFAULT 'pending',
    probe_error TEXT,
    discovered_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CHECK ((episode_id IS NOT NULL AND movie_id IS NULL) OR
           (episode_id IS NULL AND movie_id IS NOT NULL)),
    UNIQUE(location_id, relative_path)
);
CREATE INDEX IF NOT EXISTS media_files_location_path_idx ON media_files(location_id, relative_path);
CREATE INDEX IF NOT EXISTS episodes_title_season_idx ON episodes(title_id, season_number, episode_number);
CREATE INDEX IF NOT EXISTS movies_title_idx ON movies(title_id, year, title);
"""

INDEX_REVIEW_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS scan_issues (
    media_file_id INTEGER PRIMARY KEY REFERENCES media_files(media_file_id) ON DELETE CASCADE,
    library_type TEXT NOT NULL,
    issue_kind TEXT NOT NULL CHECK(issue_kind IN ('episode', 'movie', 'title')),
    candidate_title TEXT NOT NULL,
    season_number INTEGER,
    episode_number INTEGER,
    episode_end_number INTEGER,
    reason TEXT NOT NULL,
    detected_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX IF NOT EXISTS scan_issues_library_idx ON scan_issues(library_type, detected_at DESC);
"""

INDEX_SCHEMA_SQL = INDEX_BASE_SCHEMA_SQL + INDEX_REVIEW_SCHEMA_SQL

# Remembers when a file was first seen after its index row is deleted, so a file moved
# between folders keeps its "added" date. Purely additive, so it does not bump
# INDEX_SCHEMA_VERSION and an older build can still open the database.
INDEX_FILE_DATES_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS removed_files (
    file_size INTEGER NOT NULL,
    modified_ns INTEGER NOT NULL,
    discovered_at TEXT NOT NULL,
    PRIMARY KEY(file_size, modified_ns)
);
CREATE INDEX IF NOT EXISTS media_files_identity_idx ON media_files(file_size, modified_ns);
CREATE TRIGGER IF NOT EXISTS media_files_keep_date BEFORE DELETE ON media_files
BEGIN
    INSERT INTO removed_files(file_size, modified_ns, discovered_at)
    VALUES(OLD.file_size, OLD.modified_ns, OLD.discovered_at)
    ON CONFLICT(file_size, modified_ns)
    DO UPDATE SET discovered_at=MIN(discovered_at, excluded.discovered_at);
END;
"""

USER_FILE_CORRECTIONS_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS file_corrections (
    location_id TEXT NOT NULL, root_path TEXT NOT NULL, relative_path TEXT NOT NULL,
    device_id INTEGER NOT NULL, inode INTEGER NOT NULL, file_size INTEGER NOT NULL,
    modified_ns INTEGER NOT NULL, title TEXT NOT NULL, item_kind TEXT NOT NULL,
    season_number INTEGER, episode_number INTEGER, episode_end_number INTEGER,
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY(location_id, relative_path)
);
"""

USER_SCHEMA_SQL = """
PRAGMA foreign_keys = ON;
CREATE TABLE IF NOT EXISTS title_progress (
    progress_id TEXT PRIMARY KEY,
    library_type TEXT NOT NULL,
    title_key TEXT NOT NULL,
    item_kind TEXT NOT NULL CHECK(item_kind IN ('episode', 'movie')),
    season_number INTEGER,
    episode_number INTEGER,
    episode_end_number INTEGER,
    movie_key TEXT,
    movie_title TEXT,
    position_ms INTEGER CHECK(position_ms IS NULL OR position_ms >= 0),
    duration_ms INTEGER CHECK(duration_ms IS NULL OR duration_ms > 0),
    completed INTEGER NOT NULL DEFAULT 0 CHECK(completed IN (0, 1)),
    item_device_id INTEGER,
    item_inode INTEGER,
    item_file_size INTEGER,
    item_modified_ns INTEGER,
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS episode_history (
    progress_id TEXT NOT NULL REFERENCES title_progress(progress_id) ON DELETE CASCADE,
    item_device_id INTEGER NOT NULL,
    item_inode INTEGER NOT NULL,
    item_file_size INTEGER NOT NULL,
    item_modified_ns INTEGER NOT NULL,
    season_number INTEGER,
    episode_number INTEGER,
    episode_end_number INTEGER,
    position_ms INTEGER CHECK(position_ms IS NULL OR position_ms >= 0),
    duration_ms INTEGER CHECK(duration_ms IS NULL OR duration_ms > 0),
    completed_at TEXT,
    updated_at TEXT NOT NULL,
    PRIMARY KEY(progress_id,item_device_id,item_inode,item_file_size,item_modified_ns)
) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS title_progress_aliases (
    library_type TEXT NOT NULL,
    title_key TEXT NOT NULL,
    progress_id TEXT NOT NULL REFERENCES title_progress(progress_id) ON DELETE CASCADE,
    PRIMARY KEY(library_type,title_key)
);
CREATE TABLE IF NOT EXISTS title_progress_files (
    progress_id TEXT NOT NULL REFERENCES title_progress(progress_id) ON DELETE CASCADE,
    device_id INTEGER NOT NULL,
    inode INTEGER NOT NULL,
    file_size INTEGER NOT NULL,
    modified_ns INTEGER NOT NULL,
    PRIMARY KEY(progress_id,device_id,inode,file_size,modified_ns)
);
CREATE TABLE IF NOT EXISTS watching (
    watching_id TEXT PRIMARY KEY,
    library_type TEXT NOT NULL,
    title_key TEXT NOT NULL,
    snapshot_json TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS watching_aliases (
    library_type TEXT NOT NULL,
    title_key TEXT NOT NULL,
    watching_id TEXT NOT NULL REFERENCES watching(watching_id) ON DELETE CASCADE,
    PRIMARY KEY(library_type, title_key)
);
CREATE TABLE IF NOT EXISTS watching_files (
    watching_id TEXT NOT NULL REFERENCES watching(watching_id) ON DELETE CASCADE,
    device_id INTEGER NOT NULL,
    inode INTEGER NOT NULL,
    file_size INTEGER NOT NULL,
    modified_ns INTEGER NOT NULL,
    PRIMARY KEY(watching_id,device_id,inode,file_size,modified_ns)
);
CREATE TABLE IF NOT EXISTS favorites (
    library_type TEXT NOT NULL,
    title_key TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY(library_type, title_key)
);
CREATE TABLE IF NOT EXISTS launch_history (
    event_id TEXT PRIMARY KEY,
    legacy_source_key TEXT UNIQUE,
    library_type TEXT NOT NULL,
    title_key TEXT NOT NULL,
    title TEXT NOT NULL,
    item_kind TEXT NOT NULL CHECK(item_kind IN ('episode', 'movie')),
    season_number INTEGER NOT NULL DEFAULT 0,
    episode_number INTEGER NOT NULL DEFAULT 0,
    episode_end_number INTEGER NOT NULL DEFAULT 0,
    location_id TEXT NOT NULL,
    relative_path TEXT NOT NULL,
    timestamp TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX IF NOT EXISTS user_launches_recent_idx ON launch_history(library_type, timestamp DESC);
CREATE INDEX IF NOT EXISTS user_launches_title_idx ON launch_history(library_type, title_key, timestamp DESC);
CREATE TABLE IF NOT EXISTS playback_positions (
    library_type TEXT NOT NULL,
    title_key TEXT NOT NULL,
    item_kind TEXT NOT NULL CHECK(item_kind IN ('episode', 'movie')),
    season_number INTEGER NOT NULL DEFAULT 0,
    episode_number INTEGER NOT NULL DEFAULT 0,
    episode_end_number INTEGER NOT NULL DEFAULT 0,
    position_ms INTEGER NOT NULL DEFAULT 0 CHECK(position_ms >= 0),
    duration_ms INTEGER,
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY(library_type, title_key, item_kind, season_number, episode_number, episode_end_number)
);
CREATE TABLE IF NOT EXISTS metadata_overrides (
    library_type TEXT NOT NULL,
    title_key TEXT NOT NULL,
    provider TEXT NOT NULL,
    provider_id TEXT NOT NULL,
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY(library_type, title_key)
);
CREATE TABLE IF NOT EXISTS metadata_cache (
    provider TEXT NOT NULL,
    provider_id TEXT NOT NULL,
    payload_json TEXT NOT NULL,
    artwork_path TEXT,
    fetched_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY(provider, provider_id)
);
CREATE TABLE IF NOT EXISTS metadata_matches (
    library_type TEXT NOT NULL,
    title_key TEXT NOT NULL,
    provider TEXT NOT NULL,
    provider_id TEXT NOT NULL,
    artwork_path TEXT,
    matched_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY(library_type, title_key)
);
CREATE TABLE IF NOT EXISTS metadata_pending (
    library_type TEXT NOT NULL,
    title_key TEXT NOT NULL,
    reason TEXT NOT NULL,
    options_json TEXT NOT NULL,
    noted_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY(library_type, title_key)
);
CREATE TABLE IF NOT EXISTS metadata_backdrops (
    library_type TEXT NOT NULL,
    title_key TEXT NOT NULL,
    tmdb_kind TEXT CHECK(tmdb_kind IN ('tv', 'movie')),
    tmdb_id INTEGER,
    artwork_path TEXT,
    status TEXT NOT NULL CHECK(status IN ('ok', 'none', 'unmatched')),
    checked_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY(library_type, title_key)
);
""" + USER_FILE_CORRECTIONS_SCHEMA_SQL + """
CREATE TABLE IF NOT EXISTS storage_snapshots (
    id INTEGER PRIMARY KEY,
    taken_at TEXT NOT NULL,
    root TEXT NOT NULL,
    payload_json TEXT NOT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS user_storage_snapshots_day_idx
    ON storage_snapshots(substr(taken_at,1,10));
CREATE INDEX IF NOT EXISTS user_storage_snapshots_root_time_idx
    ON storage_snapshots(root,taken_at);
CREATE TABLE IF NOT EXISTS collections (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL,
    hidden INTEGER NOT NULL DEFAULT 0 CHECK(hidden IN (0,1)),
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS collection_members (
    collection_id INTEGER NOT NULL REFERENCES collections(id) ON DELETE CASCADE,
    member_type TEXT NOT NULL CHECK(member_type IN ('title','collection')),
    member_ref TEXT NOT NULL,
    position INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY(collection_id,member_type,member_ref)
);
CREATE INDEX IF NOT EXISTS user_collection_members_order_idx
    ON collection_members(collection_id,position,member_type,member_ref);
CREATE TABLE IF NOT EXISTS collection_overrides (
    tmdb_collection_id TEXT PRIMARY KEY,
    hidden INTEGER NOT NULL DEFAULT 0 CHECK(hidden IN (0,1)),
    custom_name TEXT
);
CREATE TABLE IF NOT EXISTS wishlist (
    library_type TEXT NOT NULL,
    title_key TEXT NOT NULL,
    title TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY(library_type,title_key)
);
CREATE TABLE IF NOT EXISTS year_corrections (
    library_type TEXT NOT NULL,
    title_key TEXT NOT NULL,
    year INTEGER NOT NULL CHECK(year BETWEEN 1800 AND 2199),
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY(library_type,title_key)
);
"""

# Independent additive extension. Older v10.3 installs reject user_version > 11.
CREDIT_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS people (
    person_id INTEGER PRIMARY KEY AUTOINCREMENT,
    display_name TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS person_provider_ids (
    provider TEXT NOT NULL, provider_person_id TEXT NOT NULL,
    person_id INTEGER NOT NULL REFERENCES people(person_id),
    name TEXT NOT NULL, portrait TEXT NOT NULL DEFAULT '',
    PRIMARY KEY(provider, provider_person_id), UNIQUE(person_id, provider)
);
CREATE TABLE IF NOT EXISTS media_credits (
    library_type TEXT NOT NULL, title_key TEXT NOT NULL,
    provider TEXT NOT NULL, provider_id TEXT NOT NULL, kind TEXT NOT NULL,
    provider_person_id TEXT NOT NULL, role_type TEXT NOT NULL, raw_role TEXT NOT NULL,
    department TEXT NOT NULL, is_primary INTEGER NOT NULL, display_order INTEGER NOT NULL,
    episode_count INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY(library_type,title_key,provider,provider_id,kind,provider_person_id,raw_role,department),
    FOREIGN KEY(provider,provider_person_id) REFERENCES person_provider_ids(provider,provider_person_id)
);
CREATE INDEX IF NOT EXISTS credits_by_person ON media_credits(provider,provider_person_id);
CREATE TABLE IF NOT EXISTS credit_fetch_state (
    library_type TEXT NOT NULL, title_key TEXT NOT NULL, provider TEXT NOT NULL,
    provider_id TEXT NOT NULL, kind TEXT NOT NULL,
    status TEXT NOT NULL CHECK(status IN ('pending','complete','partial','empty','failed','unsupported')),
    attempts INTEGER NOT NULL DEFAULT 0, fetched_at INTEGER, retry_at INTEGER NOT NULL DEFAULT 0,
    lease TEXT, lease_until INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY(library_type,title_key)
);
"""
USER_SCHEMA_SQL += CREDIT_SCHEMA_SQL

# Additive extension of user schema 11, like the credit cache. Older builds can
# still open it. Nothing here refers to a rebuildable index id or media path.
DISCOVERY_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS discovery_titles (
    library_type TEXT NOT NULL,
    title_key TEXT NOT NULL,
    first_seen TEXT NOT NULL,
    batch TEXT NOT NULL,
    PRIMARY KEY(library_type, title_key)
);
CREATE TABLE IF NOT EXISTS discovery_episodes (
    library_type TEXT NOT NULL,
    title_key TEXT NOT NULL,
    season INTEGER NOT NULL,
    episode INTEGER NOT NULL,
    first_seen TEXT NOT NULL,
    batch TEXT NOT NULL,
    PRIMARY KEY(library_type, title_key, season, episode)
);
CREATE INDEX IF NOT EXISTS discovery_by_date ON discovery_episodes(first_seen);
"""
USER_SCHEMA_SQL += DISCOVERY_SCHEMA_SQL

USER_SCHEMA_SQL += """
CREATE TABLE IF NOT EXISTS episode_coverage_policies (
    library_type TEXT NOT NULL,
    title_key TEXT NOT NULL,
    mode TEXT NOT NULL CHECK(mode IN ('canon','all','custom')),
    ranges TEXT NOT NULL DEFAULT '',
    ongoing INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY(library_type, title_key)
);
"""

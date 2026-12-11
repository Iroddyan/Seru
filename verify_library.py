import os, sqlite3, sys
from collections import Counter
from pathlib import Path

EXT = {".mkv", ".mp4", ".avi", ".webm", ".m4v", ".mov"}
ROOTS = sys.argv[1:] or [
    "/mnt/Warehouse/Theatre/Anime/Library",
    "/mnt/Warehouse/Theatre/Animated Movies",
    "/mnt/Warehouse/Theatre/Movies/Library",
    "/mnt/Warehouse/Theatre/TV Shows/Library",
]
db = Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local/share")) / "seru" / "index.db"
con = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
locations = con.execute("SELECT location_id, root_path, library_type FROM library_locations").fetchall()
bad = False
for root in ROOTS:
    real = os.path.realpath(root)
    loc = next((l for l in locations if os.path.realpath(l[1]) == real), None)
    print(f"\n== {root}")
    if not os.path.isdir(root):
        print("   folder not found on disk"); bad = True; continue
    if loc is None:
        print("   NOT a library location in Seru. Known locations:")
        for l in locations: print(f"     {l[2]:9} {l[1]}")
        bad = True; continue
    disk = {p.relative_to(root).as_posix() for p in Path(root).rglob("*")
            if p.is_file() and p.suffix.lower() in EXT}
    seru = {r[0] for r in con.execute("SELECT relative_path FROM media_files WHERE location_id=?", (loc[0],))}
    titles = con.execute("""SELECT COUNT(DISTINCT t.title_id) FROM media_files m
        LEFT JOIN episodes e ON e.episode_id=m.episode_id LEFT JOIN movies v ON v.movie_id=m.movie_id
        JOIN titles t ON t.title_id=COALESCE(e.title_id,v.title_id) WHERE m.location_id=?""", (loc[0],)).fetchone()[0]
    review = con.execute("""SELECT COUNT(*) FROM scan_issues s JOIN media_files m USING(media_file_id)
        WHERE m.location_id=?""", (loc[0],)).fetchone()[0]
    missing, gone = sorted(disk - seru), sorted(seru - disk)
    print(f"   video files on disk: {len(disk):,}   indexed by Seru: {len(seru):,}   titles: {titles:,}   flagged for review: {review:,}")
    if missing:
        bad = True
        folders = Counter(p.split("/")[0] for p in missing)
        print(f"   NOT in Seru: {len(missing):,} files in {len(folders)} folder(s):")
        for name, n in folders.most_common(15): print(f"     {n:4}  {name}")
    if gone:
        bad = True
        print(f"   In Seru but gone from disk: {len(gone):,} (e.g. {gone[0]})")
    if not missing and not gone: print("   OK: every file matches")
print("\nRESULT:", "differences found" if bad else "everything matches")

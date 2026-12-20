"""Durable offline Wishlist entries, identified like scanned library titles."""
from __future__ import annotations

import re


_LIBRARIES = frozenset({"anime", "tv", "movies", "cartoons"})


def _identity(title: str, library_type: str) -> tuple[str, str, str]:
    if not isinstance(title, str) or not isinstance(library_type, str):
        raise ValueError("Enter a title and choose a library.")
    title = re.sub(r"\s+", " ", title).strip()
    if not title or library_type not in _LIBRARIES:
        raise ValueError("Enter a title and choose a library.")
    # Keep this identical to the scanner's title_key normalization.
    return title, library_type, title.casefold()


class WishlistRepositoryMixin:
    def add_wishlist(self, title: str, library_type: str) -> bool:
        """Add one typed title without altering an existing entry's age or spelling."""
        title, library_type, key = _identity(title, library_type)
        with self.user_connection:
            cursor = self.user_connection.execute(
                "INSERT OR IGNORE INTO wishlist(library_type,title_key,title) VALUES(?,?,?)",
                (library_type, key, title),
            )
        return cursor.rowcount == 1

    def wishlist_entries(self) -> list[dict]:
        """Resolve current availability from the rebuildable index without writing it."""
        entries = [dict(row) for row in self.user_connection.execute(
            "SELECT library_type,title_key,title,created_at FROM wishlist ORDER BY created_at DESC,rowid DESC"
        )]
        if not entries:
            return []
        titles = {(row["library_type"], row["title_key"]): int(row["title_id"])
                  for row in self.connection.execute("SELECT title_id,library_type,title_key FROM titles")}
        for entry in entries:
            title_id = titles.get((entry["library_type"], entry["title_key"]))
            entry["title_id"] = title_id
            entry["in_library"] = title_id is not None
        return entries

    def remove_wishlist(self, library_type: str, title_key: str) -> dict | None:
        """Remove a single entry and return an exact snapshot for Undo."""
        with self.user_connection:
            row = self.user_connection.execute(
                "DELETE FROM wishlist WHERE library_type=? AND title_key=? "
                "RETURNING library_type,title_key,title,created_at",
                (library_type, title_key),
            ).fetchone()
        return dict(row) if row is not None else None

    def restore_wishlist(self, entry: dict) -> bool:
        """Undo a removal without replacing an entry added since the removal."""
        _normalized_title, library_type, key = _identity(entry["title"], entry["library_type"])
        if key != entry["title_key"] or not isinstance(entry["created_at"], str):
            raise ValueError("The removed Wishlist entry is invalid.")
        with self.user_connection:
            cursor = self.user_connection.execute(
                "INSERT OR IGNORE INTO wishlist(library_type,title_key,title,created_at) VALUES(?,?,?,?)",
                (library_type, key, entry["title"], entry["created_at"]),
            )
        return cursor.rowcount == 1

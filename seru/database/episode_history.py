"""Episode observations live alongside the single title-level Continue checkpoint."""
from __future__ import annotations

import sqlite3

from ..presentation.watch_state import COMPLETE_FRACTION


def episode_checkpoint(connection: sqlite3.Connection, progress_id: str, token: tuple[int, int, int, int],
                       position_ms: int | None, duration_ms: int | None) -> tuple[int | None, int | None]:
    """Fill gaps in an observation before Continue and history apply the same 95% rule."""
    if position_ms is not None and duration_ms is not None:
        return position_ms, duration_ms
    previous = connection.execute(
        """SELECT position_ms,duration_ms FROM episode_history
           WHERE progress_id=? AND item_device_id=? AND item_inode=?
             AND item_file_size=? AND item_modified_ns=?""", (progress_id, *token)).fetchone()
    if previous:
        if position_ms is None:
            position_ms = previous[0]
        if duration_ms is None:
            duration_ms = previous[1]
        # A later sample can disprove an earlier duration estimate.
        if position_ms is not None and duration_ms is not None and position_ms > duration_ms:
            duration_ms = None
    return position_ms, duration_ms


def record_episode_history(connection: sqlite3.Connection, progress_id: str | None = None) -> None:
    """Snapshot a checkpoint within its transaction, or seed all titles on upgrade.

    A multi-episode file has one timeline. Never extrapolate separate positions,
    earlier completions, or viewing activity from folder placement or launches.
    """
    scope = "AND progress_id = :progress_id" if progress_id is not None else ""
    connection.execute(f"""
        INSERT INTO episode_history (
            progress_id,item_device_id,item_inode,item_file_size,item_modified_ns,
            season_number,episode_number,episode_end_number,position_ms,duration_ms,
            completed_at,updated_at)
        SELECT progress_id,item_device_id,item_inode,item_file_size,item_modified_ns,
               season_number,episode_number,episode_end_number,position_ms,duration_ms,
               CASE WHEN completed=1 OR position_ms >= duration_ms * :fraction
                    THEN updated_at END, updated_at
        FROM title_progress
        WHERE item_kind='episode' AND (completed=1 OR position_ms>0)
          AND item_device_id IS NOT NULL AND item_inode IS NOT NULL
          AND item_file_size IS NOT NULL AND item_modified_ns IS NOT NULL
          {scope}
        ON CONFLICT(progress_id,item_device_id,item_inode,item_file_size,item_modified_ns)
        DO UPDATE SET
            season_number=excluded.season_number, episode_number=excluded.episode_number,
            episode_end_number=excluded.episode_end_number,
            position_ms=excluded.position_ms,
            duration_ms=excluded.duration_ms,
            completed_at=COALESCE(episode_history.completed_at,excluded.completed_at),
            updated_at=excluded.updated_at
    """, {"fraction": COMPLETE_FRACTION, "progress_id": progress_id})

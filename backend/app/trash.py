"""Deleting photos, in two steps like the Windows Recycle Bin.

Delete moves a photo to "Recently Deleted": hidden from the album, but every
file and detail is kept and it can be put back. Only "Delete Forever" from
there removes the photo's files from the archive. Backups never delete
anything, so a photo deleted forever can still be found in the last backup.
"""

from __future__ import annotations

import logging
import os
import sqlite3
import stat
from pathlib import Path

from . import versions, xmp
from .archive import Archive

log = logging.getLogger(__name__)

NOW = "strftime('%Y-%m-%dT%H:%M:%SZ', 'now')"


def _marks(ids: list[int]) -> str:
    return ",".join("?" * len(ids))


def move_to_trash(conn: sqlite3.Connection, ids: list[int]) -> int:
    if not ids:
        return 0
    cur = conn.execute(
        f"UPDATE photos SET trashed_at = {NOW} WHERE trashed_at IS NULL AND id IN ({_marks(ids)})", ids
    )
    return cur.rowcount


def put_back(conn: sqlite3.Connection, ids: list[int]) -> int:
    if not ids:
        return 0
    cur = conn.execute(
        f"UPDATE photos SET trashed_at = NULL WHERE trashed_at IS NOT NULL AND id IN ({_marks(ids)})", ids
    )
    return cur.rowcount


def trashed_count(conn: sqlite3.Connection) -> int:
    return conn.execute("SELECT COUNT(*) FROM photos WHERE trashed_at IS NOT NULL").fetchone()[0]


def _unlink(path: Path) -> None:
    try:
        os.chmod(path, stat.S_IWRITE)  # originals are kept read-only
        path.unlink()
    except FileNotFoundError:
        pass


def _remove_dir_if_empty(path: Path) -> None:
    try:
        path.rmdir()
    except OSError:
        pass


def delete_forever(archive: Archive, ids: list[int]) -> int:
    """Remove photos that are already in Recently Deleted, files and all."""
    if not ids:
        return 0
    with archive.db() as conn:
        photos = conn.execute(
            f"SELECT * FROM photos WHERE trashed_at IS NOT NULL AND id IN ({_marks(ids)})", ids
        ).fetchall()
        if not photos:
            return 0
        pids = [p["id"] for p in photos]
        derivs = conn.execute(
            f"SELECT id, file_path FROM derivatives WHERE photo_id IN ({_marks(pids)})", pids
        ).fetchall()

    # Cached pictures go first: they are named by id, and an id can be used
    # again later, so a leftover one could show up on a different photo.
    for p in photos:
        _unlink(archive.preview_path(p["sha256"]))
        _unlink(archive.thumb_path(p["sha256"]))
    for d in derivs:
        _unlink(versions.deriv_preview_path(archive, d["id"]))
        _unlink(versions.deriv_thumb_path(archive, d["id"]))

    with archive.db() as conn:
        conn.execute(f"DELETE FROM photos_fts WHERE rowid IN ({_marks(pids)})", pids)
        conn.execute(f"UPDATE photos SET back_photo_id = NULL WHERE back_photo_id IN ({_marks(pids)})", pids)
        conn.execute(f"DELETE FROM photos WHERE id IN ({_marks(pids)})", pids)  # versions, tags, people cascade

    # The records are gone; a file that can't be removed now is only wasted space.
    for path in [archive.path(d["file_path"]) for d in derivs] + [
        f for p in photos for f in (archive.path(p["original_path"]), xmp.sidecar_path(archive, p["original_path"]))
    ]:
        try:
            _unlink(path)
            _remove_dir_if_empty(path.parent)
        except OSError:
            log.warning("Could not remove %s", path, exc_info=True)
    return len(pids)

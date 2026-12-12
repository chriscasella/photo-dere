"""Small key/value settings stored inside the archive itself (they travel with
it, and with its backups): archive identity, backup location and history."""

from __future__ import annotations

import json
import sqlite3
import uuid
from typing import Any

from .archive import Archive


def get(conn: sqlite3.Connection, key: str, default: Any = None) -> Any:
    row = conn.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
    if row is None or row[0] is None:
        return default
    try:
        return json.loads(row[0])
    except ValueError:
        return row[0]


def put(conn: sqlite3.Connection, key: str, value: Any) -> None:
    conn.execute(
        "INSERT INTO settings (key, value) VALUES (?, ?) "
        "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
        (key, json.dumps(value)),
    )


def archive_id(archive: Archive) -> str:
    """A permanent id for this archive, so a backup can't be mixed up with
    another family's (or another copy's) backup."""
    with archive.db() as conn:
        value = get(conn, "archive_id")
        if not value:
            value = uuid.uuid4().hex
            put(conn, "archive_id", value)
        return value

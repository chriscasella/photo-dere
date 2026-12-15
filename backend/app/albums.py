"""Albums: hand-picked sets of photos, and who may see each one online.

A photo can be in any number of albums. Taking a photo out of an album, or
deleting an album, never touches the photo itself. Photos in Recently
Deleted stay in their albums (so putting them back restores them there) but
are hidden from album counts, covers and the family website."""

from __future__ import annotations

import re
import sqlite3
from typing import Any, Iterable

NOW = "strftime('%Y-%m-%dT%H:%M:%SZ', 'now')"
LIVE = "p.trashed_at IS NULL AND p.is_back_scan = 0"
MAX_NAME = 120
_EMAIL = re.compile(r"^[^@\s<>\"',;]+@[^@\s<>\"',;]+\.[^@\s<>\"',;]+$")


class AlbumError(ValueError):
    """Something the person asked for can't be done; the message says why."""


class AlbumNotFound(LookupError):
    pass


def _marks(ids: list[Any]) -> str:
    return ",".join("?" * len(ids))


def clean_name(name: str) -> str:
    name = " ".join((name or "").split())
    if not name:
        raise AlbumError("Please give the album a name.")
    if len(name) > MAX_NAME:
        raise AlbumError(f"Please use a shorter name (up to {MAX_NAME} letters).")
    return name


def clean_email(email: str) -> str:
    email = (email or "").strip().lower()
    if email.startswith("mailto:"):
        email = email[7:]
    if not _EMAIL.match(email) or len(email) > 254:
        raise AlbumError(f"“{email or '(blank)'}” doesn't look like an email address.")
    return email


def version_tag(sha256: str, primary_derivative_id: int | None) -> str:
    # Same as the grid's: changes whenever the shown version changes.
    return f"{sha256[:12]}.{primary_derivative_id or 0}"


def _require(conn: sqlite3.Connection, album_id: int) -> sqlite3.Row:
    row = conn.execute("SELECT * FROM albums WHERE id = ?", (album_id,)).fetchone()
    if row is None:
        raise AlbumNotFound(album_id)
    return row


def _touch(conn: sqlite3.Connection, album_id: int) -> None:
    conn.execute(f"UPDATE albums SET updated_at = {NOW} WHERE id = ?", (album_id,))


def _summaries(conn: sqlite3.Connection, where: str = "1", args: Iterable[Any] = ()) -> list[dict[str, Any]]:
    rows = conn.execute(
        "SELECT a.*, "
        f" (SELECT COUNT(*) FROM album_photos ap JOIN photos p ON p.id = ap.photo_id AND {LIVE} "
        "   WHERE ap.album_id = a.id) AS n, "
        # The chosen cover if it's still in the album and not deleted, else the earliest photo.
        f" COALESCE((SELECT p.id FROM album_photos ap JOIN photos p ON p.id = ap.photo_id AND {LIVE} "
        "            WHERE ap.album_id = a.id AND p.id = a.cover_photo_id), "
        f"          (SELECT p.id FROM album_photos ap JOIN photos p ON p.id = ap.photo_id AND {LIVE} "
        "            WHERE ap.album_id = a.id "
        "            ORDER BY p.sort_date_start IS NULL, p.sort_date_start, p.id LIMIT 1)) AS cover_id, "
        " (SELECT COUNT(*) FROM album_people pe WHERE pe.album_id = a.id) AS people, "
        " (SELECT COUNT(*) FROM album_people pe WHERE pe.album_id = a.id AND pe.role = 'editor') AS editors "
        f"FROM albums a WHERE {where} ORDER BY a.name COLLATE NOCASE, a.id",
        list(args),
    ).fetchall()
    covers = {}
    ids = [r["cover_id"] for r in rows if r["cover_id"]]
    if ids:
        covers = {
            r["id"]: {"id": r["id"], "v": version_tag(r["sha256"], r["primary_derivative_id"])}
            for r in conn.execute(
                f"SELECT id, sha256, primary_derivative_id FROM photos WHERE id IN ({_marks(ids)})", ids
            )
        }
    return [
        {
            "id": r["id"],
            "name": r["name"],
            "description": r["description"],
            "count": r["n"],
            "cover": covers.get(r["cover_id"]),
            "people": r["people"],
            "editors": r["editors"],
            "created_at": r["created_at"],
            "updated_at": r["updated_at"],
        }
        for r in rows
    ]


def list_albums(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    return _summaries(conn)


def get_album(conn: sqlite3.Connection, album_id: int) -> dict[str, Any]:
    found = _summaries(conn, "a.id = ?", [album_id])
    if not found:
        raise AlbumNotFound(album_id)
    album = found[0]
    album["shared_with"] = people(conn, album_id)
    return album


def create(conn: sqlite3.Connection, name: str, description: str = "", photo_ids: list[int] | None = None) -> int:
    name = clean_name(name)
    cur = conn.execute("INSERT INTO albums (name, description) VALUES (?, ?)", (name, (description or "").strip()))
    album_id = int(cur.lastrowid)
    if photo_ids:
        add_photos(conn, album_id, photo_ids)
    return album_id


def update(conn: sqlite3.Connection, album_id: int, *, name: str | None = None,
           description: str | None = None, cover_photo_id: int | None = None) -> None:
    _require(conn, album_id)
    if name is not None:
        conn.execute("UPDATE albums SET name = ? WHERE id = ?", (clean_name(name), album_id))
    if description is not None:
        conn.execute("UPDATE albums SET description = ? WHERE id = ?", (description.strip(), album_id))
    if cover_photo_id is not None:
        inside = conn.execute(
            "SELECT 1 FROM album_photos WHERE album_id = ? AND photo_id = ?", (album_id, cover_photo_id)
        ).fetchone()
        if not inside:
            raise AlbumError("The cover has to be one of the album's photos.")
        conn.execute("UPDATE albums SET cover_photo_id = ? WHERE id = ?", (cover_photo_id, album_id))
    _touch(conn, album_id)


def delete(conn: sqlite3.Connection, album_id: int) -> None:
    """Delete the album (its photos stay in the archive)."""
    _require(conn, album_id)
    conn.execute("DELETE FROM albums WHERE id = ?", (album_id,))


def add_photos(conn: sqlite3.Connection, album_id: int, photo_ids: list[int]) -> int:
    _require(conn, album_id)
    ids = sorted({int(i) for i in photo_ids})
    if not ids:
        return 0
    real = [r[0] for r in conn.execute(f"SELECT id FROM photos WHERE id IN ({_marks(ids)})", ids)]
    before = conn.total_changes
    conn.executemany(
        "INSERT OR IGNORE INTO album_photos (album_id, photo_id) VALUES (?, ?)", [(album_id, pid) for pid in real]
    )
    added = conn.total_changes - before
    if added:
        _touch(conn, album_id)
    return added


def remove_photos(conn: sqlite3.Connection, album_id: int, photo_ids: list[int]) -> int:
    _require(conn, album_id)
    ids = sorted({int(i) for i in photo_ids})
    if not ids:
        return 0
    cur = conn.execute(
        f"DELETE FROM album_photos WHERE album_id = ? AND photo_id IN ({_marks(ids)})", [album_id, *ids]
    )
    if cur.rowcount:
        _touch(conn, album_id)
    return cur.rowcount


def photo_ids(conn: sqlite3.Connection, album_id: int) -> list[int]:
    """The album's photos that can be shown, oldest first."""
    return [
        r[0]
        for r in conn.execute(
            f"SELECT p.id FROM album_photos ap JOIN photos p ON p.id = ap.photo_id AND {LIVE} "
            "WHERE ap.album_id = ? ORDER BY p.sort_date_start IS NULL, p.sort_date_start, p.sort_date_end, p.id",
            (album_id,),
        )
    ]


def albums_of(conn: sqlite3.Connection, photo_id: int) -> list[dict[str, Any]]:
    return [
        {"id": r["id"], "name": r["name"]}
        for r in conn.execute(
            "SELECT a.id, a.name FROM albums a JOIN album_photos ap ON ap.album_id = a.id "
            "WHERE ap.photo_id = ? ORDER BY a.name COLLATE NOCASE",
            (photo_id,),
        )
    ]


ROLES = ("viewer", "editor")


def people(conn: sqlite3.Connection, album_id: int) -> list[dict[str, str]]:
    return [
        {"email": r["email"], "name": r["name"], "role": r["role"]}
        for r in conn.execute(
            "SELECT email, name, role FROM album_people WHERE album_id = ? ORDER BY name COLLATE NOCASE, email",
            (album_id,),
        )
    ]


def editors(conn: sqlite3.Connection, album_id: int) -> list[str]:
    return [r[0] for r in conn.execute(
        "SELECT email FROM album_people WHERE album_id = ? AND role = 'editor' ORDER BY email", (album_id,)
    )]


def set_people(conn: sqlite3.Connection, album_id: int, entries: list[dict[str, str]]) -> list[dict[str, str]]:
    """Replace who may see the album online. Each entry is {email, name, role};
    role is "viewer" (the default) or "editor" (may also change it on the website)."""
    _require(conn, album_id)
    cleaned: dict[str, tuple[str, str]] = {}
    for e in entries:
        email = clean_email(e.get("email", ""))
        role = e.get("role") or "viewer"
        if role not in ROLES:
            raise AlbumError("Each person can either view the album or edit it.")
        name = " ".join((e.get("name") or "").split())[:MAX_NAME] or cleaned.get(email, ("", ""))[0]
        cleaned[email] = (name, role)
    conn.execute("DELETE FROM album_people WHERE album_id = ?", (album_id,))
    conn.executemany(
        "INSERT INTO album_people (album_id, email, name, role) VALUES (?, ?, ?, ?)",
        [(album_id, email, name, role) for email, (name, role) in cleaned.items()],
    )
    _touch(conn, album_id)
    return people(conn, album_id)


def known_people(conn: sqlite3.Connection) -> list[dict[str, str]]:
    """Everyone any album has been shared with, for suggestions while typing."""
    return [
        {"email": r["email"], "name": r["name"]}
        for r in conn.execute(
            "SELECT email, MAX(name) AS name FROM album_people GROUP BY email ORDER BY MAX(name) COLLATE NOCASE, email"
        )
    ]

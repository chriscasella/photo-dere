"""Editing photo details, with an undo history.

Every change is recorded in metadata_history under a batch id (one per
save or bulk edit) so it can be undone as a unit. Values are stored as
text: lists (people, tags) as JSON, dates as their normalized display
string (which fully determines the stored date range)."""

from __future__ import annotations

import json
import sqlite3
import uuid
from typing import Any, Iterable

from .fuzzydate import parse as parse_date
from .places import clean_place

TEXT_FIELDS = ("title", "description", "location", "date_source")
LIST_FIELDS = ("people", "tags")
EDITABLE = TEXT_FIELDS + ("date_text", "needs_info", "place") + LIST_FIELDS

FIELD_LABELS = {  # also the order fields are listed in undo summaries
    "title": "title",
    "date_text": "date",
    "date_source": "date source",
    "location": "place",
    "place": "map position",
    "people": "people",
    "tags": "tags",
    "description": "story",
    "needs_info": "“needs info” mark",
}

_LIST_TABLES = {
    # field: (entity table, link table, link column)
    "people": ("persons", "photo_persons", "person_id"),
    "tags": ("tags", "photo_tags", "tag_id"),
}


def new_batch_id() -> str:
    return uuid.uuid4().hex


def _clean_names(names: Iterable[str]) -> list[str]:
    seen: set[str] = set()
    out = []
    for n in names:
        n = " ".join(str(n).split())
        if n and n.lower() not in seen:
            seen.add(n.lower())
            out.append(n)
    return out


def _get_list(conn: sqlite3.Connection, photo_id: int, field: str) -> list[str]:
    entity, link, col = _LIST_TABLES[field]
    rows = conn.execute(
        f"SELECT e.name FROM {link} l JOIN {entity} e ON e.id = l.{col} "
        f"WHERE l.photo_id = ? ORDER BY l.rowid",
        (photo_id,),
    ).fetchall()
    return [r[0] for r in rows]


def photo_lists(conn: sqlite3.Connection, photo_id: int) -> tuple[list[str], list[str]]:
    return _get_list(conn, photo_id, "people"), _get_list(conn, photo_id, "tags")


def _set_list(conn: sqlite3.Connection, photo_id: int, field: str, names: list[str]) -> None:
    entity, link, col = _LIST_TABLES[field]
    conn.execute(f"DELETE FROM {link} WHERE photo_id = ?", (photo_id,))
    for name in names:
        row = conn.execute(f"SELECT id FROM {entity} WHERE name = ? COLLATE NOCASE", (name,)).fetchone()
        entity_id = row[0] if row else conn.execute(
            f"INSERT INTO {entity} (name) VALUES (?)", (name,)
        ).lastrowid
        conn.execute(f"INSERT OR IGNORE INTO {link} (photo_id, {col}) VALUES (?, ?)", (photo_id, entity_id))
    if field == "people":
        # Someone taken off a photo (or an undo) un-names their face in it too.
        conn.execute(
            "UPDATE face_tags SET person_id = NULL, confirmed = 0 WHERE photo_id = ? AND person_id IS NOT NULL "
            "AND person_id NOT IN (SELECT person_id FROM photo_persons WHERE photo_id = ?)",
            (photo_id, photo_id),
        )
    # Drop names no longer used anywhere so they stop cluttering suggestions.
    if field == "tags":
        conn.execute("DELETE FROM tags WHERE id NOT IN (SELECT tag_id FROM photo_tags)")
    else:
        conn.execute(
            "DELETE FROM persons WHERE id NOT IN (SELECT person_id FROM photo_persons) "
            "AND id NOT IN (SELECT person_id FROM face_tags WHERE person_id IS NOT NULL) "
            "AND relationship_note = ''"
        )


def _current(conn: sqlite3.Connection, row: sqlite3.Row, field: str) -> str:
    if field in LIST_FIELDS:
        return json.dumps(_get_list(conn, row["id"], field))
    if field == "date_text":
        return row["fuzzy_date_display"]
    if field == "needs_info":
        return "1" if row["needs_info"] else "0"
    if field == "place":
        return _place_text(row)
    return row[field]


def _place_text(row: sqlite3.Row) -> str:
    """History-text form of a photo's spot on the map ("" when it has none)."""
    if row["place_lat"] is None:
        return ""
    return json.dumps({"lat": row["place_lat"], "lon": row["place_lon"], "precision": row["place_precision"]})


def place_of(row: sqlite3.Row) -> dict[str, Any] | None:
    text = _place_text(row)
    return json.loads(text) if text else None


def _write(conn: sqlite3.Connection, photo_id: int, field: str, value: str) -> None:
    """Store a field from its history-text form."""
    if field in LIST_FIELDS:
        _set_list(conn, photo_id, field, json.loads(value))
    elif field == "date_text":
        fd = parse_date(value)
        conn.execute(
            "UPDATE photos SET fuzzy_date_display = ?, sort_date_start = ?, sort_date_end = ?, "
            "date_precision = ? WHERE id = ?",
            (
                fd.display,
                fd.start.isoformat() if fd.start else None,
                fd.end.isoformat() if fd.end else None,
                fd.precision,
                photo_id,
            ),
        )
    elif field == "needs_info":
        conn.execute("UPDATE photos SET needs_info = ? WHERE id = ?", (1 if value == "1" else 0, photo_id))
    elif field == "place":
        p = json.loads(value) if value else None
        conn.execute(
            "UPDATE photos SET place_lat = ?, place_lon = ?, place_precision = ? WHERE id = ?",
            (p and p["lat"], p and p["lon"], p and p["precision"], photo_id),
        )
    elif field in TEXT_FIELDS:
        conn.execute(f"UPDATE photos SET {field} = ? WHERE id = ?", (value, photo_id))
    else:
        raise ValueError(f"Not an editable field: {field}")


def refresh_fts(conn: sqlite3.Connection, photo_ids: Iterable[int]) -> None:
    for pid in photo_ids:
        conn.execute("DELETE FROM photos_fts WHERE rowid = ?", (pid,))
        conn.execute(
            "INSERT INTO photos_fts (rowid, title, description, location, people, tags, filename, date_text) "
            "SELECT p.id, p.title, p.description, p.location, "
            "COALESCE((SELECT group_concat(pe.name, ' ') FROM photo_persons pp "
            "  JOIN persons pe ON pe.id = pp.person_id WHERE pp.photo_id = p.id), ''), "
            "COALESCE((SELECT group_concat(t.name, ' ') FROM photo_tags pt "
            "  JOIN tags t ON t.id = pt.tag_id WHERE pt.photo_id = p.id), ''), "
            "p.original_filename, p.fuzzy_date_display FROM photos p WHERE p.id = ?",
            (pid,),
        )


def normalize_changes(changes: dict[str, Any]) -> dict[str, str]:
    """Validate and convert incoming values to history-text form.
    Raises DateParseError for an unreadable date before anything is written."""
    out: dict[str, str] = {}
    for field, value in changes.items():
        if field not in EDITABLE:
            raise ValueError(f"Not an editable field: {field}")
        if field in LIST_FIELDS:
            out[field] = json.dumps(_clean_names(value or []))
        elif field == "date_text":
            out[field] = parse_date(value or "").display
        elif field == "needs_info":
            out[field] = "1" if value else "0"
        elif field == "place":
            p = clean_place(value)
            out[field] = json.dumps(p) if p else ""
        else:
            out[field] = str(value or "").strip()
    return out


def apply_edit(
    conn: sqlite3.Connection,
    photo_ids: list[int],
    changes: dict[str, Any] | None = None,
    add: dict[str, list[str]] | None = None,
    remove: dict[str, list[str]] | None = None,
    batch_id: str | None = None,
) -> list[int]:
    """Apply changes to photos, recording history. Returns ids that changed."""
    normalized = normalize_changes(changes or {})
    add = {k: _clean_names(v) for k, v in (add or {}).items() if k in LIST_FIELDS}
    remove = {k: {n.lower() for n in _clean_names(v)} for k, v in (remove or {}).items() if k in LIST_FIELDS}
    batch_id = batch_id or new_batch_id()
    changed: list[int] = []

    for pid in photo_ids:
        row = conn.execute("SELECT * FROM photos WHERE id = ?", (pid,)).fetchone()
        if row is None:
            continue
        targets = dict(normalized)
        for field in LIST_FIELDS:
            if field in add or field in remove:
                names = json.loads(targets.get(field) or _current(conn, row, field))
                names = [n for n in names if n.lower() not in remove.get(field, set())]
                names = _clean_names(names + add.get(field, []))
                targets[field] = json.dumps(names)

        photo_changed = False
        for field, new in targets.items():
            old = _current(conn, row, field)
            if old == new:
                continue
            _write(conn, pid, field, new)
            conn.execute(
                "INSERT INTO metadata_history (photo_id, field, old_value, new_value, batch_id) "
                "VALUES (?, ?, ?, ?, ?)",
                (pid, field, old, new, batch_id),
            )
            photo_changed = True
        if photo_changed:
            conn.execute(
                "UPDATE photos SET updated_at = strftime('%Y-%m-%dT%H:%M:%SZ', 'now') WHERE id = ?", (pid,)
            )
            changed.append(pid)

    refresh_fts(conn, changed)
    return changed


def _summarize(rows: list[sqlite3.Row], conn: sqlite3.Connection) -> str:
    text = _summarize_fields(rows, conn)
    author = conn.execute("SELECT name, email FROM history_authors WHERE batch_id = ?", (rows[0]["batch_id"],)).fetchone()
    if author:  # made by an editor on the family website
        text += f" (changed on the website by {author['name'] or author['email']})"
    return text


def _summarize_fields(rows: list[sqlite3.Row], conn: sqlite3.Connection) -> str:
    present = {r["field"] for r in rows}
    fields = [label for field, label in FIELD_LABELS.items() if field in present]
    photo_ids = {r["photo_id"] for r in rows}
    what = fields[0] if len(fields) == 1 else ", ".join(fields[:-1]) + " and " + fields[-1]
    if len(photo_ids) == 1:
        (pid,) = photo_ids
        row = conn.execute("SELECT title, original_filename FROM photos WHERE id = ?", (pid,)).fetchone()
        name = (row["title"] or row["original_filename"]) if row else "a photo"
        return f"{what} of “{name}”"
    return f"{what} on {len(photo_ids):,} photos"


def last_change(conn: sqlite3.Connection) -> dict[str, Any] | None:
    latest = conn.execute(
        "SELECT batch_id FROM metadata_history WHERE undone = 0 ORDER BY id DESC LIMIT 1"
    ).fetchone()
    if latest is None:
        return None
    rows = conn.execute(
        "SELECT * FROM metadata_history WHERE batch_id = ? AND undone = 0", (latest[0],)
    ).fetchall()
    author = conn.execute("SELECT name, email FROM history_authors WHERE batch_id = ?", (latest[0],)).fetchone()
    return {"batch_id": latest[0], "summary": _summarize(rows, conn),
            "by": (author["name"] or author["email"]) if author else None}


def undo_last(conn: sqlite3.Connection) -> tuple[str, list[int]] | None:
    """Revert the most recent batch of changes. Returns (summary, photo ids)."""
    info = last_change(conn)
    if info is None:
        return None
    rows = conn.execute(
        "SELECT * FROM metadata_history WHERE batch_id = ? AND undone = 0 ORDER BY id DESC",
        (info["batch_id"],),
    ).fetchall()
    for r in rows:
        _write(conn, r["photo_id"], r["field"], r["old_value"])
    conn.execute("UPDATE metadata_history SET undone = 1 WHERE batch_id = ?", (info["batch_id"],))
    photo_ids = sorted({r["photo_id"] for r in rows})
    refresh_fts(conn, photo_ids)
    return info["summary"], photo_ids


def photo_detail(conn: sqlite3.Connection, photo_id: int) -> dict[str, Any] | None:
    row = conn.execute("SELECT * FROM photos WHERE id = ?", (photo_id,)).fetchone()
    if row is None:
        return None
    people, tags = photo_lists(conn, photo_id)
    fd = parse_date(row["fuzzy_date_display"])
    return {
        "id": row["id"],
        "v": row["sha256"][:16],
        "title": row["title"],
        "description": row["description"],
        "location": row["location"],
        "place": place_of(row),
        "date_text": row["fuzzy_date_display"],
        "date_description": fd.describe() if not fd.is_unknown else "",
        "date_source": row["date_source"],
        "needs_info": bool(row["needs_info"]),
        "people": people,
        "tags": tags,
        "original_filename": row["original_filename"],
        "source_folder": row["source_folder"],
        "width": row["width"],
        "height": row["height"],
        "imported_at": row["imported_at"],
    }

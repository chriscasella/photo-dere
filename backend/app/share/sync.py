"""Bringing editors' changes on the family website into the archive.

Editors' changes wait in the website's D1 database (and their uploads in
R2) while the website shows them laid over each album. Syncing:

1. reads the waiting changes, oldest first;
2. applies each one through the normal edit path, so it lands in the undo
   history (credited to the editor) and in the XMP sidecars. A change to a
   field that was also changed in the archive since the editor looked is
   not applied: it waits in the conflicts inbox, and the archive's value
   stays until someone chooses;
3. puts the albums back online, now including the changes;
4. only then deletes the changes from D1, so the website never shows an
   album without them, even for a moment.

A sync cut short can run again: changes already applied are remembered in
web_edits_applied and never applied twice."""

from __future__ import annotations

import json
import logging
import secrets
import sqlite3
from typing import Any

from .. import albums, metadata, xmp
from ..archive import Archive
from ..fuzzydate import DateParseError, parse as parse_date
from ..jobs import JobContext, handler
from ..places import PlaceError
from . import service
from .cloudflare import Cloudflare
from .site import SPOT_DECIMALS

log = logging.getLogger(__name__)

BATCH = 2000  # changes read at a time
TEXT = {"title": "title", "description": "description"}


def batch_id(email: str, sync_id: str) -> str:
    return f"web:{email}:{sync_id}"


def _spot(lat: Any, lon: Any) -> tuple[float, float] | None:
    """A spot the way the website shows it: rounded to about a kilometre."""
    if lat is None or lon is None:
        return None
    return round(float(lat), SPOT_DECIMALS), round(float(lon), SPOT_DECIMALS)


def _cut(value: Any, n: int = 2000) -> str:
    return str(value if value is not None else "").replace("\x00", "").strip()[:n]


class Sync:
    """One run of applying changes, inside one archive transaction."""

    def __init__(self, conn: sqlite3.Connection, sync_id: str):
        self.conn = conn
        self.sync_id = sync_id
        self.slugs = {r["slug"]: r["album_id"] for r in conn.execute("SELECT slug, album_id FROM album_publish")}
        self.changed_photos: set[int] = set()
        self.changed_albums: set[int] = set()
        self.done: list[int] = []  # D1 ids that can be deleted once the website has them
        self.applied = 0
        self.conflicts = 0
        self._names: dict[str, str] = {}

    def name_of(self, email: str) -> str:
        if email not in self._names:
            row = self.conn.execute(
                "SELECT name FROM album_people WHERE email = ? AND name != '' LIMIT 1", (email,)
            ).fetchone()
            self._names[email] = row[0] if row else ""
        return self._names[email]

    def photo_for(self, ref: str) -> tuple[int | None, bool]:
        """(photo id, known): known is False for an upload not imported yet."""
        ref = ref.lower()
        if ref.startswith("u"):
            row = self.conn.execute("SELECT photo_id FROM web_uploads WHERE remote_id = ?", (ref,)).fetchone()
            return (row[0], True) if row else (None, False)
        row = self.conn.execute("SELECT id FROM photos WHERE uuid = ?", (ref,)).fetchone()
        return (row[0] if row else None), True

    def edit(self, photo_id: int, email: str, changes=None, add=None, remove=None) -> None:
        bid = batch_id(email, self.sync_id)
        changed = metadata.apply_edit(self.conn, [photo_id], changes, add, remove, batch_id=bid)
        if changed:
            self.conn.execute("INSERT OR IGNORE INTO history_authors (batch_id, email, name) VALUES (?, ?, ?)",
                              (bid, email, self.name_of(email)))
            self.changed_photos.update(changed)

    def conflict(self, r: dict[str, Any], photo_id: int, album_id: int | None, web: str, base: str, desktop: str,
                 reason: str = "changed") -> None:
        self.conn.execute(
            "INSERT OR IGNORE INTO web_conflicts (remote_id, photo_id, album_id, field, web_value, base_value, "
            "desktop_value, reason, email, name, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (f"e{r['id']}", photo_id, album_id, r["field"], web, base, desktop, reason, r["email"],
             self.name_of(r["email"]), _cut(r.get("created_at")) or service.now_iso()),
        )
        self.conflicts += 1

    def apply(self, r: dict[str, Any]) -> None:
        """Apply one change from the website (or set it aside as a conflict)."""
        remote_id = f"e{r['id']}"
        if self.conn.execute("SELECT 1 FROM web_edits_applied WHERE remote_id = ?", (remote_id,)).fetchone():
            self.done.append(r["id"])  # applied by a sync that didn't get to clear it
            return
        photo_id, known = self.photo_for(_cut(r.get("photo"), 64))
        if not known:
            return  # a change to an upload that isn't in the archive yet: it waits for the upload
        album_id = self.slugs.get(r.get("album"))
        email = _cut(r.get("email"), 254).lower()
        r = {**r, "email": email}
        if photo_id is not None and album_id is not None:
            try:
                self._apply(r, photo_id, album_id)
            except (ValueError, PlaceError) as e:  # nonsense that got past the website: drop it
                log.warning("Skipped a change from the website (%s): %s", remote_id, e)
        self.conn.execute("INSERT INTO web_edits_applied (remote_id, history_batch) VALUES (?, ?)",
                          (remote_id, batch_id(email, self.sync_id)))
        self.done.append(r["id"])
        self.applied += 1

    def _apply(self, r: dict[str, Any], photo_id: int, album_id: int) -> None:
        field, email = r["field"], r["email"]
        value, base = _cut(r.get("value")), _cut(r.get("base"))
        row = self.conn.execute("SELECT * FROM photos WHERE id = ?", (photo_id,)).fetchone()

        if field in TEXT:
            current = row[TEXT[field]] or ""
            if value == current:
                return
            if base != current:
                return self.conflict(r, photo_id, album_id, value, base, current)
            self.edit(photo_id, email, {field: value})

        elif field == "date_text":
            current = row["fuzzy_date_display"] or ""
            try:
                display = parse_date(value).display
            except DateParseError:
                return self.conflict(r, photo_id, album_id, value, base, current, reason="unreadable")
            if display == current:
                return
            if base != current:
                return self.conflict(r, photo_id, album_id, value, base, current)
            self.edit(photo_id, email, {"date_text": value})

        elif field == "place":
            web = json.loads(value)
            seen = json.loads(base) if base else {}
            changes: dict[str, Any] = {}
            stale = False
            if "name" in web:
                name = _cut(web["name"], 200)
                if name != (row["location"] or ""):
                    changes["location"] = name
                    stale |= _cut(seen.get("name"), 200) != (row["location"] or "")
            if web.get("lat") is not None:
                spot = {"lat": web["lat"], "lon": web["lon"], "precision": web.get("precision") or "town"}
                if _spot(spot["lat"], spot["lon"]) != _spot(row["place_lat"], row["place_lon"]) or \
                        spot["precision"] != row["place_precision"]:
                    changes["place"] = spot
                    stale |= _spot(seen.get("lat"), seen.get("lon")) != _spot(row["place_lat"], row["place_lon"])
            if not changes:
                return
            if stale:
                desktop = json.dumps({"name": row["location"] or "", "lat": row["place_lat"], "lon": row["place_lon"]})
                return self.conflict(r, photo_id, album_id, value, base, desktop)
            self.edit(photo_id, email, changes)

        elif field == "people_add":
            self.edit(photo_id, email, add={"people": [value]})

        elif field == "people_remove":
            self.edit(photo_id, email, remove={"people": [value]})

        elif field == "remove_from_album":
            if albums.remove_photos(self.conn, album_id, [photo_id]):
                self.changed_albums.add(album_id)

        else:
            raise ValueError(f"unknown field {field!r}")


def pull(cf: Cloudflare, cfg: dict[str, Any]) -> list[dict[str, Any]]:
    return cf.query(cfg["account_id"], cfg["d1_id"], f"SELECT * FROM edits ORDER BY id LIMIT {BATCH}")


def clear(cf: Cloudflare, cfg: dict[str, Any], ids: list[int]) -> None:
    for i in range(0, len(ids), 50):
        chunk = ids[i:i + 50]
        cf.query(cfg["account_id"], cfg["d1_id"], f"DELETE FROM edits WHERE id IN ({','.join('?' * len(chunk))})", chunk)


def sync(ctx: JobContext, cfg: dict[str, Any], cf: Cloudflare) -> dict[str, Any]:
    archive: Archive = ctx.archive
    ctx.progress(0.02, "Checking the family website for changes…", force=True)
    rows = pull(cf, cfg)
    if not rows:
        service.save_config(archive, {**cfg, "synced_at": service.now_iso()})
        return {"applied": 0, "conflicts": 0, "published": False}

    ctx.progress(0.1, f"Adding {len(rows):,} {'change' if len(rows) == 1 else 'changes'} from the family website…", force=True)
    sync_id = secrets.token_hex(4)
    with archive.db() as conn:
        s = Sync(conn, sync_id)
        for r in rows:
            s.apply(r)
    if s.changed_photos:
        xmp.write_sidecars(archive, sorted(s.changed_photos))

    published = False
    if s.done:
        # The website must show the archive as it is now (changes applied,
        # conflicts left as the archive has them) before the changes it lays
        # over the albums are cleared. Otherwise they'd vanish for a moment.
        service.publish(ctx, cfg, cf, start=0.2)
        published = True
        clear(cf, cfg, s.done)
    service.save_config(archive, {**(service.config(archive) or cfg), "synced_at": service.now_iso()})
    return {"applied": s.applied, "conflicts": s.conflicts, "published": published,
            "more": len(rows) >= BATCH and bool(s.done)}


@handler("share_sync")
def run_sync(ctx: JobContext) -> dict:
    cfg = service.config(ctx.archive)
    if not cfg or not cfg.get("app_id") or not cfg.get("d1_id"):
        raise service.NotConnected("Sharing online isn't set up yet. Open Settings → Sharing online.")
    cf = service.client()
    if service.ensure_d1_schema(cf, cfg):
        service.save_config(ctx.archive, cfg)
    total = {"applied": 0, "conflicts": 0, "published": False}
    while True:
        result = sync(ctx, service.config(ctx.archive) or cfg, cf)
        total["applied"] += result["applied"]
        total["conflicts"] += result["conflicts"]
        total["published"] |= result["published"]
        if not result.get("more"):
            return total


# --- The conflicts inbox --------------------------------------------------------------------------


def _show(field: str, text: str) -> str:
    """A conflict's value in plain words."""
    if field != "place" or not text:
        return text
    try:
        p = json.loads(text)
    except ValueError:
        return text
    parts = [p.get("name") or ""]
    if p.get("lat") is not None:
        parts.append(f"(on the map near {float(p['lat']):.2f}, {float(p['lon']):.2f})")
    return " ".join(x for x in parts if x).strip()


def list_conflicts(conn: sqlite3.Connection, include_done: bool = False) -> list[dict[str, Any]]:
    where = "" if include_done else "WHERE c.status = 'new'"
    rows = conn.execute(
        "SELECT c.*, a.name AS album_name, p.sha256, p.primary_derivative_id, p.title AS photo_title, "
        "p.original_filename FROM web_conflicts c LEFT JOIN albums a ON a.id = c.album_id "
        f"LEFT JOIN photos p ON p.id = c.photo_id {where} ORDER BY c.created_at DESC, c.id DESC LIMIT 500"
    ).fetchall()
    return [
        {
            "id": r["id"],
            "status": r["status"],
            "reason": r["reason"],
            "field": r["field"],
            "label": metadata.FIELD_LABELS.get("location" if r["field"] == "place" else r["field"], r["field"]),
            "web": _show(r["field"], r["web_value"]),
            "archive": _show(r["field"], r["desktop_value"]),
            "from": r["name"] or r["email"],
            "email": r["email"],
            "album": {"id": r["album_id"], "name": r["album_name"]} if r["album_id"] else None,
            "photo": {"id": r["photo_id"], "v": albums.version_tag(r["sha256"], r["primary_derivative_id"]),
                      "title": r["photo_title"] or r["original_filename"]} if r["photo_id"] else None,
            "created_at": r["created_at"],
        }
        for r in rows
    ]


class ConflictError(ValueError):
    pass


def resolve_conflict(conn: sqlite3.Connection, conflict_id: int, use_web: bool) -> list[int]:
    """Use the website's value (it goes into the archive, credited to the
    editor) or keep the archive's. Returns the photos that changed."""
    r = conn.execute("SELECT * FROM web_conflicts WHERE id = ?", (conflict_id,)).fetchone()
    if r is None:
        raise ConflictError("That change isn't waiting any more.")
    if r["status"] != "new":
        raise ConflictError("That change has already been decided.")
    changed: list[int] = []
    if use_web and r["photo_id"] is not None:
        s = Sync(conn, secrets.token_hex(4))
        field, value = r["field"], r["web_value"]
        if field in TEXT:
            s.edit(r["photo_id"], r["email"], {field: value})
        elif field == "date_text":
            try:
                s.edit(r["photo_id"], r["email"], {"date_text": value})
            except DateParseError as e:
                raise ConflictError(f"The app can't read “{value}” as a date. Type it in yourself instead.") from e
        elif field == "place":
            web = json.loads(value)
            changes: dict[str, Any] = {}
            if "name" in web:
                changes["location"] = _cut(web["name"], 200)
            if web.get("lat") is not None:
                changes["place"] = {"lat": web["lat"], "lon": web["lon"], "precision": web.get("precision") or "town"}
            s.edit(r["photo_id"], r["email"], changes)
        changed = sorted(s.changed_photos)
    conn.execute("UPDATE web_conflicts SET status = ? WHERE id = ?", ("used_web" if use_web else "kept_archive", conflict_id))
    return changed

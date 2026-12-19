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
import re
import secrets
import sqlite3
import tempfile
from pathlib import Path
from typing import Any

from .. import albums, facematch, imaging, importer, metadata, versions, xmp
from ..archive import Archive
from ..fuzzydate import DateParseError, parse as parse_date
from ..jobs import JobContext, handler
from ..places import PlaceError
from . import service
from .cloudflare import Cloudflare
from .site import SPOT_DECIMALS

log = logging.getLogger(__name__)

BATCH = 2000  # changes read at a time
UPLOAD_BATCH = 100  # uploads collected at a time
TEXT = {"title": "title", "description": "description"}
EXTENSIONS = {"image/jpeg": ".jpg", "image/png": ".png", "image/tiff": ".tif", "image/webp": ".webp", "image/bmp": ".bmp"}
UPLOAD_KEYS = ("original", "p.jpg", "t.jpg")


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
        self._credit(email, metadata.apply_edit(self.conn, [photo_id], changes, add, remove, batch_id=bid))

    def name_face(self, face_id: int, name: str, email: str) -> None:
        """Say who a face is, the way naming it in the app does (the person goes
        on the photo too), credited to the editor."""
        self._credit(email, facematch.name_faces_in(self.conn, [face_id], name, batch_id=batch_id(email, self.sync_id)))

    def _credit(self, email: str, changed: list[int]) -> None:
        if changed:
            self.conn.execute("INSERT OR IGNORE INTO history_authors (batch_id, email, name) VALUES (?, ?, ?)",
                              (batch_id(email, self.sync_id), email, self.name_of(email)))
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
        ref = _cut(r.get("photo"), 64).lower()
        photo_id, known = self.photo_for(ref)
        if not known:
            return  # a change to an upload that isn't in the archive yet: it waits for the upload
        album_id = self.slugs.get(r.get("album"))
        email = _cut(r.get("email"), 254).lower()
        # Details an editor gives their own new photo win over anything the
        # file brought with it (like a date from the camera).
        r = {**r, "email": email, "_upload": ref.startswith("u")}
        conflicts = self.conflicts
        if photo_id is not None and album_id is not None:
            try:
                self._apply(r, photo_id, album_id)
            except (ValueError, PlaceError) as e:  # nonsense that got past the website: drop it
                log.warning("Skipped a change from the website (%s): %s", remote_id, e)
        self.conn.execute("INSERT INTO web_edits_applied (remote_id, history_batch) VALUES (?, ?)",
                          (remote_id, batch_id(email, self.sync_id)))
        self.done.append(r["id"])
        self.applied += self.conflicts == conflicts  # went in, rather than waiting for a choice

    def _apply(self, r: dict[str, Any], photo_id: int, album_id: int) -> None:
        field, email = r["field"], r["email"]
        value, base = _cut(r.get("value")), _cut(r.get("base"))
        row = self.conn.execute("SELECT * FROM photos WHERE id = ?", (photo_id,)).fetchone()

        if field in TEXT:
            current = row[TEXT[field]] or ""
            if value == current:
                return
            if base != current and not r.get("_upload"):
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
            if base != current and not r.get("_upload"):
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
            if stale and not r.get("_upload"):
                desktop = json.dumps({"name": row["location"] or "", "lat": row["place_lat"], "lon": row["place_lon"]})
                return self.conflict(r, photo_id, album_id, value, base, desktop)
            self.edit(photo_id, email, changes)

        elif field == "people_add":
            self.edit(photo_id, email, add={"people": [value]})

        elif field == "people_remove":
            self.edit(photo_id, email, remove={"people": [value]})

        elif field == "face_name":
            web = json.loads(value)
            name = " ".join(_cut(web.get("name"), 120).split())
            face = self.conn.execute(
                "SELECT f.id, f.person_id, pe.name FROM face_tags f LEFT JOIN persons pe ON pe.id = f.person_id "
                "WHERE f.id = ? AND f.photo_id = ?", (int(web.get("face")), photo_id)).fetchone()
            if face is None or not name:
                raise ValueError("that face isn't in the photo any more")
            if face["person_id"] is None:
                self.name_face(face["id"], name, email)
            elif face["name"].casefold() != name.casefold():
                # Someone said who it is in the meantime: ask which is right.
                return self.conflict(r, photo_id, album_id, value, "", face["name"])

        elif field == "remove_from_album":
            if albums.remove_photos(self.conn, album_id, [photo_id]):
                self.changed_albums.add(album_id)

        else:
            raise ValueError(f"unknown field {field!r}")


def pull(cf: Cloudflare, cfg: dict[str, Any]) -> list[dict[str, Any]]:
    return cf.query(cfg["account_id"], cfg["d1_id"], f"SELECT * FROM edits ORDER BY id LIMIT {BATCH}")


def _file_name(name: Any, mime: Any) -> str:
    """A safe file name for an upload, ending the way the archive expects for its type."""
    ext = EXTENSIONS.get(str(mime or ""), ".jpg")
    stem = re.sub(r'[\\/:*?"<>|\x00-\x1f]', "_", str(name or "")).strip(" .")
    stem = stem[: -len(Path(stem).suffix)] if Path(stem).suffix else stem
    return (stem[:120] or "photo") + ext


def add_version(archive: Archive, uid: str, path: Path, photo_uuid: str, kind: str, model: str, who: str) -> int | None:
    """Keep an uploaded picture as a new version of a photo, and show it (the
    original scan stays, and can be shown again). Returns the photo's id, or
    None when the photo is gone. Raises UnreadableImageError."""
    with archive.db() as conn:
        photo = conn.execute("SELECT * FROM photos WHERE uuid = ?", (photo_uuid,)).fetchone()
        if photo is None:
            return None
        if conn.execute("SELECT 1 FROM derivatives WHERE photo_id = ? AND json_extract(parameters_json, '$.web_upload') = ?",
                        (photo["id"], uid)).fetchone():
            return int(photo["id"])  # saved by a sync that was cut short
    if kind not in versions.OPERATION_LABELS:
        kind = "edit"
    img, _ = imaging.load_rgb(path)
    versions.save_derivative(
        archive, photo, versions.ORIGINAL, img, kind, {"web_upload": uid, "from": who},
        # Restoring and coloring are a computer's guess, whichever program did it.
        model_name=model or ("Another program" if kind != "edit" else None),
        label=f"{versions.OPERATION_LABELS[kind]} by {who}",
    )
    return int(photo["id"])


def collect_uploads(ctx: JobContext, cfg: dict[str, Any], cf: Cloudflare, edits: list[dict[str, Any]]
                    ) -> tuple[list[str], int, int, int]:
    """Download photos editors uploaded and import them into their albums, or
    keep them as new versions of photos already there. Returns (upload ids to
    clear from the website, photos added, versions added, problems)."""
    bucket = service.uploads_bucket(cfg) or cfg.get("r2_bucket")
    if not bucket:
        return [], 0, 0, 0
    archive: Archive = ctx.archive
    account, db = cfg["account_id"], cfg["d1_id"]
    rows = cf.query(account, db,
                    "SELECT u.*, v.photo AS version_of, v.kind AS version_kind, v.model AS version_model FROM uploads u "
                    f"LEFT JOIN upload_versions v ON v.id = u.id ORDER BY u.created_at, u.id LIMIT {UPLOAD_BATCH}")
    taken_out = {str(e.get("photo")) for e in edits if e.get("field") == "remove_from_album"}
    with archive.db() as conn:
        slugs = {r["slug"]: r["album_id"] for r in conn.execute("SELECT slug, album_id FROM album_publish")}
    done: list[str] = []
    added = new_versions = problems = 0

    def remember(uid: str, photo_id: int | None, album_id: int | None, email: str) -> None:
        with archive.db() as conn:
            conn.execute("INSERT OR IGNORE INTO web_uploads (remote_id, photo_id, album_id, email) VALUES (?, ?, ?, ?)",
                         (uid, photo_id, album_id, email))
        done.append(uid)

    with tempfile.TemporaryDirectory(prefix="family-website-") as tmp:
        for i, u in enumerate(rows):
            uid, email = str(u["id"]), _cut(u.get("email"), 254).lower()
            ctx.progress(0.05 + 0.1 * i / max(1, len(rows)), f"Downloading photos added on the family website… {i + 1} of {len(rows)}")
            with archive.db() as conn:
                if conn.execute("SELECT 1 FROM web_uploads WHERE remote_id = ?", (uid,)).fetchone():
                    done.append(uid)  # collected by a sync that didn't get to clear it
                    continue
            album_id = slugs.get(u.get("album"))
            if uid in taken_out or album_id is None:
                remember(uid, None, album_id, email)  # taken back out before it was collected
                continue
            data = cf.r2_get(account, bucket, f"u/{uid}/original")
            if data is None:  # gone from storage (kept 30 days at most)
                remember(uid, None, album_id, email)
                problems += 1
                continue
            path = Path(tmp) / uid / _file_name(u.get("filename"), u.get("type"))
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
            photo_id = None
            is_version = bool(u.get("version_of"))
            try:
                if is_version:
                    with archive.db() as conn:
                        named = conn.execute("SELECT name FROM album_people WHERE email = ? AND name != '' LIMIT 1",
                                             (email,)).fetchone()
                    photo_id = add_version(archive, uid, path, _cut(u["version_of"], 64).lower(), _cut(u.get("version_kind"), 20),
                                           _cut(u.get("version_model"), 100), named[0] if named else email)
                    if photo_id is None:  # the photo has gone from the archive since
                        remember(uid, None, album_id, email)
                        continue
                else:
                    importer.import_file(archive, path)
                    sha = imaging.sha256_file(path)
                    with archive.db() as conn:
                        row = conn.execute("SELECT id FROM photos WHERE sha256 = ?", (sha,)).fetchone()
                    photo_id = row[0] if row else None
            except (importer.ImportFileError, imaging.UnreadableImageError) as e:
                log.warning("Couldn't import a photo uploaded on the website (%s): %s", uid, e)
            with archive.db() as conn:
                if photo_id is None:
                    problems += 1
                    name = conn.execute("SELECT name FROM album_people WHERE email = ? AND name != '' LIMIT 1",
                                        (email,)).fetchone()
                    conn.execute(
                        "INSERT OR IGNORE INTO web_conflicts (remote_id, photo_id, album_id, field, web_value, reason, "
                        "email, name, created_at) VALUES (?, NULL, ?, 'upload', ?, 'unreadable', ?, ?, ?)",
                        (uid, album_id, _cut(u.get("filename"), 200), email, name[0] if name else "",
                         _cut(u.get("created_at")) or service.now_iso()),
                    )
                elif is_version:
                    new_versions += 1
                else:
                    who = conn.execute("SELECT name FROM album_people WHERE email = ? AND name != '' LIMIT 1",
                                       (email,)).fetchone()
                    # Where it came from, instead of the temporary folder it was downloaded to.
                    conn.execute("UPDATE photos SET source_folder = ? WHERE id = ? AND source_folder = ?",
                                 (f"Family website (added by {who[0] if who else email})", photo_id, str(path.parent)))
                    albums.add_photos(conn, album_id, [photo_id])
                    added += 1
            if photo_id is not None and not is_version:
                xmp.write_sidecars(archive, [photo_id])
            remember(uid, photo_id, album_id, email)
    return done, added, new_versions, problems


def clear_uploads(cf: Cloudflare, cfg: dict[str, Any], ids: list[str]) -> None:
    bucket = cfg.get("r2_bucket")
    account, db = cfg["account_id"], cfg["d1_id"]
    for uid in ids:
        if bucket:
            for key in UPLOAD_KEYS:
                cf.r2_delete(account, bucket, f"u/{uid}/{key}")
    for i in range(0, len(ids), 50):
        chunk = ids[i:i + 50]
        # The upload first: if this is cut short, a version must never be left looking like a new photo.
        for table in ("uploads", "upload_versions"):
            cf.query(account, db, f"DELETE FROM {table} WHERE id IN ({','.join('?' * len(chunk))})", chunk)


def clear(cf: Cloudflare, cfg: dict[str, Any], ids: list[int]) -> None:
    for i in range(0, len(ids), 50):
        chunk = ids[i:i + 50]
        cf.query(cfg["account_id"], cfg["d1_id"], f"DELETE FROM edits WHERE id IN ({','.join('?' * len(chunk))})", chunk)


def sync(ctx: JobContext, cfg: dict[str, Any], cf: Cloudflare) -> dict[str, Any]:
    archive: Archive = ctx.archive
    ctx.progress(0.02, "Checking the family website for changes…", force=True)
    rows = pull(cf, cfg)
    uploads, added, new_versions, problems = collect_uploads(ctx, cfg, cf, rows)
    if not rows and not uploads:
        service.save_config(archive, {**cfg, "synced_at": service.now_iso()})
        return {"applied": 0, "conflicts": 0, "added": 0, "versions": 0, "published": False}

    ctx.progress(0.1, f"Adding {len(rows):,} {'change' if len(rows) == 1 else 'changes'} from the family website…", force=True)
    sync_id = secrets.token_hex(4)
    with archive.db() as conn:
        s = Sync(conn, sync_id)
        for r in rows:
            s.apply(r)
    if s.changed_photos:
        xmp.write_sidecars(archive, sorted(s.changed_photos))

    published = False
    if s.done or uploads:
        # The website must show the archive as it is now (changes applied,
        # conflicts left as the archive has them) before the changes it lays
        # over the albums are cleared. Otherwise they'd vanish for a moment.
        service.publish(ctx, cfg, cf, start=0.2)
        published = True
        clear(cf, cfg, s.done)
        clear_uploads(cf, cfg, uploads)
    service.save_config(archive, {**(service.config(archive) or cfg), "synced_at": service.now_iso()})
    return {"applied": s.applied, "conflicts": s.conflicts + problems, "added": added, "versions": new_versions, "published": published,
            "more": (len(rows) >= BATCH and bool(s.done)) or len(uploads) >= UPLOAD_BATCH}


@handler("share_sync")
def run_sync(ctx: JobContext) -> dict:
    cfg = service.config(ctx.archive)
    if not cfg or not cfg.get("app_id") or not cfg.get("d1_id"):
        raise service.NotConnected("Sharing online isn't set up yet. Open Settings → Sharing online.")
    cf = service.client()
    if service.ensure_d1_schema(cf, cfg):
        service.save_config(ctx.archive, cfg)
    total = {"applied": 0, "conflicts": 0, "added": 0, "versions": 0, "published": False}
    while True:
        result = sync(ctx, service.config(ctx.archive) or cfg, cf)
        total["applied"] += result["applied"]
        total["conflicts"] += result["conflicts"]
        total["added"] += result["added"]
        total["versions"] += result["versions"]
        total["published"] |= result["published"]
        if not result.get("more"):
            return total


# --- The conflicts inbox --------------------------------------------------------------------------


def _show(field: str, text: str) -> str:
    """A conflict's value in plain words."""
    if field not in ("place", "face_name") or not text:
        return text
    try:
        p = json.loads(text)
    except ValueError:
        return text
    if field == "face_name":
        return str(p.get("name") or "")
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
            "label": "name of a face" if r["field"] == "face_name"
            else metadata.FIELD_LABELS.get("location" if r["field"] == "place" else r["field"], r["field"]),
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
        elif field == "face_name":
            web = json.loads(value)
            face = conn.execute("SELECT id, person_id FROM face_tags WHERE id = ? AND photo_id = ?",
                                (int(web.get("face")), r["photo_id"])).fetchone()
            if face is None:
                raise ConflictError("That face isn't in the photo any more.")
            if face["person_id"] is not None:
                # Un-name it first, so the old name comes off the photo unless another face is them.
                old = conn.execute("SELECT name FROM persons WHERE id = ?", (face["person_id"],)).fetchone()
                conn.execute("UPDATE face_tags SET person_id = NULL, confirmed = 0 WHERE id = ?", (face["id"],))
                if old and not conn.execute("SELECT 1 FROM face_tags WHERE photo_id = ? AND person_id = ?",
                                            (r["photo_id"], face["person_id"])).fetchone():
                    s.edit(r["photo_id"], r["email"], remove={"people": [old[0]]})
            s.name_face(face["id"], _cut(web.get("name"), 120), r["email"])
        changed = sorted(s.changed_photos)
    conn.execute("UPDATE web_conflicts SET status = ? WHERE id = ?", ("used_web" if use_web else "kept_archive", conflict_id))
    return changed

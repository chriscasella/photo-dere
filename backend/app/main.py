"""HTTP API and static UI, served on 127.0.0.1 only."""

from __future__ import annotations

import logging
import os
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

import json

from fastapi.responses import Response

from . import __version__, editing, imaging, importer, jobs, metadata, versions, xmp  # noqa: F401  (importer/versions register job handlers)
from .ai import colorize, runtime as ai_runtime  # noqa: F401  (registers the colorize job)
from .ai import generative, gpu as ai_gpu, packs as ai_packs  # noqa: F401  (registers the ai_edit job)
from . import backup, export  # noqa: F401  (register backup/verify/export jobs)
from . import albums, config, facematch, placematch, places, trash
from .share import cloudflare as share_cf, joined as share_joined, secret_store, service as share, sync as share_sync  # noqa: F401  (registers share jobs)
from .share.site import SiteError, estimate as share_estimate
from .archive import Archive, ArchiveError, is_archive, open_or_create
from .fuzzydate import DateParseError, describe_text
from .paths import default_archive_root, frontend_dist
from .state import state

log = logging.getLogger(__name__)

# Only accept requests addressed to the loopback server itself (blocks DNS
# rebinding), and require a custom header on anything that changes state, so
# web pages in a browser can't trigger actions via simple cross-site requests.
_ALLOWED_HOSTNAMES = {"127.0.0.1", "localhost", "testserver"}
_CSRF_HEADER = "x-photo-archive"
_IMMUTABLE = {"Cache-Control": "public, max-age=31536000, immutable"}


@asynccontextmanager
async def lifespan(app: FastAPI):
    state.load_from_config()
    state.runner.start()
    _look_for_faces()
    _look_at_places()
    try:
        yield
    finally:
        state.runner.stop()


app = FastAPI(title="Family Photo Archive", version=__version__, lifespan=lifespan)


def _look_for_faces(*_: object) -> None:
    """Start looking for faces in photos that haven't been looked at, if the Faces pack is installed."""
    try:
        if facematch.ensure_scan(state.archive):
            state.runner.wake()
    except Exception:  # noqa: BLE001  (never stop the app over this)
        log.exception("Couldn't start looking for faces")


def _look_at_places(*_: object) -> None:
    """Start looking at photos for place hints (copies always; looks with the Places pack)."""
    try:
        if placematch.ensure_scan(state.archive):
            state.runner.wake()
    except Exception:  # noqa: BLE001  (never stop the app over this)
        log.exception("Couldn't start looking at places")


ai_packs.on_installed.append(lambda key: key == ai_packs.FACES.key and _look_for_faces())
ai_packs.on_installed.append(lambda key: key == ai_packs.PLACES.key and _look_at_places())


@app.middleware("http")
async def guard(request: Request, call_next):
    hostname = (request.headers.get("host") or "").rsplit(":", 1)[0].strip("[]")
    if hostname not in _ALLOWED_HOSTNAMES:
        return JSONResponse({"detail": "Forbidden host"}, status_code=400)
    if request.method not in ("GET", "HEAD", "OPTIONS") and request.headers.get(_CSRF_HEADER) != "1":
        return JSONResponse({"detail": "Missing request header"}, status_code=403)
    return await call_next(request)


@app.exception_handler(Exception)
async def unexpected_error(request: Request, exc: Exception):
    log.exception("Unhandled error on %s %s", request.method, request.url.path)
    return JSONResponse(
        {"detail": "Something went wrong. Please try again, and if it keeps happening, restart the app."},
        status_code=500,
    )


def require_archive() -> Archive:
    if state.archive is None:
        raise HTTPException(409, "No photo archive is open yet.")
    return state.archive


# --- App state & archive setup -------------------------------------------


@app.get("/api/health")
def health():
    return {"ok": True, "version": __version__}


@app.get("/api/state")
def get_state():
    archive_info = None
    if state.archive:
        with state.archive.db() as conn:
            count = conn.execute(
                "SELECT COUNT(*) FROM photos WHERE trashed_at IS NULL AND is_back_scan = 0"
            ).fetchone()[0]
        archive_info = {"root": str(state.archive.root), "photo_count": count}
    return {
        "version": __version__,
        "native": state.native,
        "archive": archive_info,
        "archive_error": state.archive_error,
        "default_archive_root": str(default_archive_root()),
    }


class ArchiveRequest(BaseModel):
    path: str


@app.post("/api/archive")
def choose_archive(req: ArchiveRequest):
    raw = req.path.strip().strip('"')
    path = Path(raw)
    if not raw or not path.is_absolute():
        raise HTTPException(400, "Please choose a full folder location, like C:\\Users\\You\\Pictures\\Family Archive.")
    try:
        archive = open_or_create(path)
    except ArchiveError as e:
        raise HTTPException(400, str(e))
    except PermissionError:
        raise HTTPException(400, "Windows didn't allow the app to use that folder. Please choose a different location.")
    except OSError as e:
        raise HTTPException(400, f"That folder couldn't be used ({e.strerror or e}). Please choose a different location.")
    state.set_archive(archive)
    _look_for_faces()
    _look_at_places()
    return get_state()


@app.post("/api/archive/retry")
def retry_archive():
    state.load_from_config()
    state.runner.wake()
    return get_state()


# --- Imports & jobs --------------------------------------------------------


class ImportRequest(BaseModel):
    paths: list[str]


@app.post("/api/imports")
def start_import(req: ImportRequest):
    archive = require_archive()
    paths = [p.strip().strip('"') for p in req.paths if p and p.strip()]
    if not paths:
        raise HTTPException(400, "Please choose some photos or a folder to add.")
    missing = [p for p in paths if not Path(p).exists()]
    if missing:
        raise HTTPException(400, f"Couldn't find: {missing[0]}")
    job_id = jobs.enqueue(archive, "import", {"paths": paths})
    state.runner.wake()
    return {"job_id": job_id}


@app.get("/api/jobs")
def list_jobs():
    archive = require_archive()
    with archive.db() as conn:
        rows = conn.execute(
            "SELECT * FROM jobs WHERE status IN ('queued','running') OR dismissed = 0 "
            "ORDER BY id DESC LIMIT 100"
        ).fetchall()
        ids = sorted({r["photo_id"] for r in rows if r["photo_id"]})
        photos = {
            p["id"]: p
            for p in conn.execute(
                f"SELECT id, title, original_filename, fuzzy_date_display, trashed_at FROM photos "
                f"WHERE id IN ({','.join('?' * len(ids))})",
                ids,
            )
        } if ids else {}
    out = []
    for r in rows:
        job = jobs.job_to_dict(r)
        # Say which photo a notification is about, so it can link back to it.
        p = photos.get(r["photo_id"])
        job["photo"] = {
            "title": p["title"] or "",
            "filename": p["original_filename"],
            "date": p["fuzzy_date_display"] or "",
            "trashed": p["trashed_at"] is not None,
        } if p else None
        if r["type"] == "ai_edit":
            params = json.loads(r["params_json"] or "{}")
            if params.get("task") == generative.CUSTOM:
                job["task_title"] = f"“{generative.prompt_label(params.get('prompt', ''), 60)}”"
            else:
                task = generative.TASKS.get(params.get("task", ""))
                job["task_title"] = task.title if task else ""
        out.append(job)
    return {"jobs": out}


@app.post("/api/jobs/{job_id}/cancel")
def cancel_job(job_id: int):
    jobs.request_cancel(require_archive(), job_id)
    return {"ok": True}


@app.post("/api/jobs/{job_id}/dismiss")
def dismiss_job(job_id: int):
    with require_archive().db() as conn:
        conn.execute(
            "UPDATE jobs SET dismissed = 1 WHERE id = ? AND status NOT IN ('queued','running')",
            (job_id,),
        )
    return {"ok": True}


# --- Photos ----------------------------------------------------------------

_SORTS = {
    "imported": "p.id",
    "imported_desc": "p.id DESC",
    "date": "p.sort_date_start IS NULL, p.sort_date_start, p.sort_date_end, p.id",
}


def _fts_query(text: str) -> str | None:
    words = [w.replace('"', "") for w in text.split()]
    words = [w for w in words if w]
    return " ".join(f'"{w}"*' for w in words) or None


def _photo_filters(q: str, person: int | None, tag: int | None, decade: int | None, missing: str,
                   trashed: bool, album: int | None = None) -> tuple[list[str], list]:
    where = ["p.trashed_at IS NOT NULL" if trashed else "p.trashed_at IS NULL", "p.is_back_scan = 0"]
    args: list = []
    if album is not None:
        where.append("p.id IN (SELECT photo_id FROM album_photos WHERE album_id = ?)")
        args.append(album)
    if match := _fts_query(q):
        where.append("p.id IN (SELECT rowid FROM photos_fts WHERE photos_fts MATCH ?)")
        args.append(match)
    if person is not None:
        where.append("p.id IN (SELECT photo_id FROM photo_persons WHERE person_id = ?)")
        args.append(person)
    if tag is not None:
        where.append("p.id IN (SELECT photo_id FROM photo_tags WHERE tag_id = ?)")
        args.append(tag)
    if decade is not None:
        where.append("p.sort_date_start <= ? AND p.sort_date_end >= ?")
        args += [f"{decade + 9}-12-31", f"{decade}-01-01"]
    if missing == "date":
        where.append("p.sort_date_start IS NULL")
    elif missing == "story":
        where.append("p.description = ''")
    elif missing == "people":
        where.append("p.id NOT IN (SELECT photo_id FROM photo_persons)")
    elif missing == "flagged":
        where.append("p.needs_info = 1")
    elif missing == "place":
        where.append("p.place_lat IS NULL")
    return where, args


def _version_tag(r) -> str:
    # Changes whenever the shown version changes, so cached thumbnails refresh.
    return f"{r['sha256'][:12]}.{r['primary_derivative_id'] or 0}"


@app.get("/api/photos")
def list_photos(
    sort: str = "imported",
    q: str = "",
    person: int | None = None,
    tag: int | None = None,
    decade: int | None = None,
    missing: str = "",
    trashed: bool = False,
    album: int | None = None,
):
    order = _SORTS.get(sort, _SORTS["imported"])
    if trashed:
        order = f"p.trashed_at DESC, {order}"
    where, args = _photo_filters(q, person, tag, decade, missing, trashed, album)
    with require_archive().db() as conn:
        rows = conn.execute(
            "SELECT p.id, p.sha256, p.title, p.fuzzy_date_display, p.width, p.height, "
            "p.primary_derivative_id, p.sort_date_start, p.imported_at, p.location, "
            f"p.original_filename FROM photos p WHERE {' AND '.join(where)} ORDER BY {order}",
            args,
        ).fetchall()
    return {
        "photos": [
            {
                "id": r["id"],
                "v": _version_tag(r),
                "title": r["title"],
                "date": r["fuzzy_date_display"],
                "year": int(r["sort_date_start"][:4]) if r["sort_date_start"] else None,
                "added": r["imported_at"][:10],
                "place": r["location"],
                "w": r["width"],
                "h": r["height"],
                "filename": r["original_filename"],
            }
            for r in rows
        ]
    }


@app.get("/api/map/photos")
def map_photos(q: str = "", person: int | None = None, tag: int | None = None, decade: int | None = None):
    """Photos that have a spot on the map, for the Map page."""
    where, args = _photo_filters(q, person, tag, decade, "", False)
    with require_archive().db() as conn:
        rows = conn.execute(
            "SELECT p.id, p.sha256, p.primary_derivative_id, p.title, p.original_filename, p.fuzzy_date_display, "
            "p.sort_date_start, p.location, p.place_lat, p.place_lon, p.place_precision FROM photos p "
            f"WHERE {' AND '.join(where)} AND p.place_lat IS NOT NULL "
            "ORDER BY p.sort_date_start IS NULL, p.sort_date_start, p.id",
            args,
        ).fetchall()
        unplaced = conn.execute(
            f"SELECT COUNT(*) FROM photos p WHERE {' AND '.join(where)} AND p.place_lat IS NULL", args
        ).fetchone()[0]
    return {
        "photos": [
            {
                "id": r["id"],
                "v": _version_tag(r),
                "title": r["title"] or r["original_filename"],
                "date": r["fuzzy_date_display"],
                "year": int(r["sort_date_start"][:4]) if r["sort_date_start"] else None,
                "place": r["location"],
                "lat": r["place_lat"],
                "lon": r["place_lon"],
                "precision": r["place_precision"],
            }
            for r in rows
        ],
        "unplaced": unplaced,
        "credit": places.CREDIT,
    }


@app.get("/api/places/search")
def search_places(q: str = ""):
    return {"places": places.search(q[:120])}


@app.get("/api/map/labels")
def map_labels(west: float, south: float, east: float, north: float, zoom: int):
    return {"labels": places.labels(west, south, east, north, zoom)}


@app.get("/api/map/layers/{name}")
def map_layer(name: str):
    path = places.layer_path(name)
    if path is None:
        raise HTTPException(404, "That map layer isn't part of the app.")
    return FileResponse(path, media_type="application/json", headers={"Content-Encoding": "gzip"})


def _photo_row(archive: Archive, photo_id: int):
    with archive.db() as conn:
        row = conn.execute("SELECT * FROM photos WHERE id = ?", (photo_id,)).fetchone()
    if row is None:
        raise HTTPException(404, "That photo isn't in the archive.")
    return row


@app.get("/api/photos/{photo_id}")
def get_photo(photo_id: int):
    with require_archive().db() as conn:
        detail = metadata.photo_detail(conn, photo_id)
        if detail is not None:
            detail["albums"] = albums.albums_of(conn, photo_id)
    if detail is None:
        raise HTTPException(404, "That photo isn't in the archive.")
    return detail


class PhotoUpdate(BaseModel):
    title: str | None = None
    description: str | None = None
    location: str | None = None
    date_text: str | None = None
    date_source: str | None = None
    needs_info: bool | None = None
    people: list[str] | None = None
    tags: list[str] | None = None
    place: dict | None = None  # {lat, lon, precision}; {} removes it from the map


def _run_edit(photo_ids: list[int], changes: dict, add=None, remove=None) -> list[int]:
    archive = require_archive()
    try:
        with archive.db() as conn:
            changed = metadata.apply_edit(conn, photo_ids, changes, add, remove)
    except (DateParseError, places.PlaceError) as e:
        raise HTTPException(400, str(e))
    xmp.write_sidecars(archive, changed)
    return changed


@app.patch("/api/photos/{photo_id}")
def update_photo(photo_id: int, req: PhotoUpdate):
    _photo_row(require_archive(), photo_id)
    _run_edit([photo_id], req.model_dump(exclude_none=True))
    return get_photo(photo_id)


class BulkEdit(BaseModel):
    ids: list[int]
    set: PhotoUpdate = PhotoUpdate()
    add_people: list[str] = []
    remove_people: list[str] = []
    add_tags: list[str] = []
    remove_tags: list[str] = []


@app.post("/api/photos/bulk")
def bulk_edit(req: BulkEdit):
    if not req.ids:
        raise HTTPException(400, "No photos were selected.")
    changes = req.set.model_dump(exclude_none=True)
    changes.pop("people", None)  # bulk edits add/remove people rather than replacing them
    changes.pop("tags", None)
    changed = _run_edit(
        req.ids,
        changes,
        add={"people": req.add_people, "tags": req.add_tags},
        remove={"people": req.remove_people, "tags": req.remove_tags},
    )
    return {"changed": len(changed)}


class PhotoIds(BaseModel):
    ids: list[int]


@app.post("/api/photos/delete")
def delete_photos(req: PhotoIds):
    """Move photos to Recently Deleted. Nothing is removed from disk."""
    with require_archive().db() as conn:
        return {"count": trash.move_to_trash(conn, req.ids)}


@app.post("/api/photos/put-back")
def put_back_photos(req: PhotoIds):
    with require_archive().db() as conn:
        return {"count": trash.put_back(conn, req.ids)}


@app.post("/api/photos/delete-forever")
def delete_photos_forever(req: PhotoIds):
    """Remove photos from Recently Deleted for good, files included."""
    return {"count": trash.delete_forever(require_archive(), req.ids)}


@app.get("/api/dates/parse")
def parse_date_text(text: str = ""):
    return describe_text(text)


@app.get("/api/history/last")
def history_last():
    with require_archive().db() as conn:
        return {"last": metadata.last_change(conn)}


@app.post("/api/history/undo")
def history_undo():
    archive = require_archive()
    with archive.db() as conn:
        result = metadata.undo_last(conn)
    if result is None:
        raise HTTPException(400, "There's nothing to undo.")
    summary, photo_ids = result
    xmp.write_sidecars(archive, photo_ids)
    with archive.db() as conn:
        last = metadata.last_change(conn)
    return {"undone": summary, "photo_ids": photo_ids, "last": last}


@app.get("/api/facets")
def facets():
    with require_archive().db() as conn:
        live = "p.trashed_at IS NULL AND p.is_back_scan = 0"
        people = conn.execute(
            "SELECT pe.id, pe.name, COUNT(p.id) AS n, MIN(p.id) AS cover, "
            "(SELECT f.id FROM face_tags f JOIN photos fp ON fp.id = f.photo_id AND fp.trashed_at IS NULL "
            " WHERE f.person_id = pe.id AND f.confirmed = 1 "
            " ORDER BY f.id IN (SELECT cover_face_id FROM persons WHERE id = f.person_id) DESC, f.score DESC LIMIT 1) AS face "
            "FROM persons pe "
            f"JOIN photo_persons pp ON pp.person_id = pe.id JOIN photos p ON p.id = pp.photo_id AND {live} "
            "GROUP BY pe.id ORDER BY pe.name COLLATE NOCASE"
        ).fetchall()
        tags = conn.execute(
            "SELECT t.id, t.name, COUNT(p.id) AS n FROM tags t "
            f"JOIN photo_tags pt ON pt.tag_id = t.id JOIN photos p ON p.id = pt.photo_id AND {live} "
            "GROUP BY t.id ORDER BY t.name COLLATE NOCASE"
        ).fetchall()
        places = conn.execute(
            f"SELECT location, COUNT(*) AS n FROM photos p WHERE {live} AND location != '' "
            "GROUP BY location COLLATE NOCASE ORDER BY location COLLATE NOCASE"
        ).fetchall()
        spans = conn.execute(
            f"SELECT substr(sort_date_start, 1, 4), substr(sort_date_end, 1, 4), p.id FROM photos p "
            f"WHERE {live} AND sort_date_start IS NOT NULL"
        ).fetchall()
        missing = conn.execute(
            "SELECT COUNT(*), "
            "SUM(sort_date_start IS NULL), SUM(description = ''), SUM(needs_info = 1), "
            "SUM(id NOT IN (SELECT photo_id FROM photo_persons)), SUM(place_lat IS NULL) "
            f"FROM photos p WHERE {live}"
        ).fetchone()
        trashed = trash.trashed_count(conn)
        decades: dict[int, int] = {}
        decade_cover: dict[int, int] = {}
        for start, end, pid in spans:
            for d in range(int(start) // 10 * 10, int(end) // 10 * 10 + 1, 10):
                decades[d] = decades.get(d, 0) + 1
                decade_cover.setdefault(d, pid)
        cover_ids = {r["cover"] for r in people} | set(decade_cover.values())
        tags_of = {
            r["id"]: _version_tag(r)
            for r in conn.execute(
                f"SELECT id, sha256, primary_derivative_id FROM photos WHERE id IN ({','.join('?' * len(cover_ids))})",
                list(cover_ids),
            )
        } if cover_ids else {}

    def cover(pid: int | None) -> dict | None:
        return {"id": pid, "v": tags_of[pid]} if pid in tags_of else None

    return {
        "people": [{"id": r["id"], "name": r["name"], "count": r["n"], "cover": cover(r["cover"]), "face": r["face"]}
                   for r in people],
        "tags": [{"id": r["id"], "name": r["name"], "count": r["n"]} for r in tags],
        "places": [{"name": r["location"], "count": r["n"]} for r in places],
        "decades": [{"decade": d, "count": n, "cover": cover(decade_cover.get(d))} for d, n in sorted(decades.items())],
        "total": missing[0],
        "trashed": trashed,
        "missing": {
            "date": missing[1] or 0,
            "story": missing[2] or 0,
            "flagged": missing[3] or 0,
            "people": missing[4] or 0,
            "place": missing[5] or 0,
        },
    }


def _display_file(photo_id: int, kind: str, version_id: int | None = None) -> FileResponse:
    archive = require_archive()
    row = _photo_row(archive, photo_id)
    vid = versions.primary_version(row) if version_id is None else version_id
    try:
        with archive.db() as conn:
            path = versions.display_file(archive, conn, row, vid, kind)
    except versions.VersionNotFound:
        raise HTTPException(404, "That version of the photo doesn't exist.")
    return FileResponse(path, media_type="image/webp", headers=_IMMUTABLE)


@app.get("/api/photos/{photo_id}/thumb")
def photo_thumb(photo_id: int):
    return _display_file(photo_id, "thumb")


@app.get("/api/photos/{photo_id}/preview")
def photo_preview(photo_id: int):
    return _display_file(photo_id, "preview")


# --- Albums -----------------------------------------------------------------------


def _album_call(fn, *args, **kwargs):
    try:
        with require_archive().db() as conn:
            return fn(conn, *args, **kwargs)
    except albums.AlbumNotFound:
        raise HTTPException(404, "That album doesn't exist any more.")
    except albums.AlbumError as e:
        raise HTTPException(400, str(e))


@app.get("/api/albums")
def list_albums():
    return {"albums": _album_call(albums.list_albums)}


class AlbumCreate(BaseModel):
    name: str
    description: str = ""
    photo_ids: list[int] = []


@app.post("/api/albums")
def create_album(req: AlbumCreate):
    album_id = _album_call(albums.create, req.name, req.description, req.photo_ids)
    return _album_call(albums.get_album, album_id)


@app.get("/api/albums/{album_id}")
def get_album(album_id: int):
    return _album_call(albums.get_album, album_id)


class AlbumUpdate(BaseModel):
    name: str | None = None
    description: str | None = None
    cover_photo_id: int | None = None


@app.patch("/api/albums/{album_id}")
def update_album(album_id: int, req: AlbumUpdate):
    _album_call(albums.update, album_id, **req.model_dump(exclude_none=True))
    return _album_call(albums.get_album, album_id)


@app.delete("/api/albums/{album_id}")
def delete_album(album_id: int):
    archive = require_archive()
    was_online = share.take_down(archive, album_id)
    _album_call(albums.delete, album_id)
    job_id = _share_publish(archive) if was_online else None
    return {"ok": True, "job_id": job_id}


class AlbumPhotos(BaseModel):
    add: list[int] = []
    remove: list[int] = []


@app.post("/api/albums/{album_id}/photos")
def change_album_photos(album_id: int, req: AlbumPhotos):
    added = _album_call(albums.add_photos, album_id, req.add)
    removed = _album_call(albums.remove_photos, album_id, req.remove)
    return {"added": added, "removed": removed, "album": _album_call(albums.get_album, album_id)}


class AlbumPerson(BaseModel):
    email: str
    name: str = ""
    role: str = "viewer"  # or "editor": may also change the album on the website


class AlbumPeople(BaseModel):
    people: list[AlbumPerson]


@app.put("/api/albums/{album_id}/people")
def set_album_people(album_id: int, req: AlbumPeople):
    _album_call(albums.set_people, album_id, [p.model_dump() for p in req.people])
    return _album_call(albums.get_album, album_id)


@app.get("/api/albums-people")
def album_people_known():
    return {"people": _album_call(albums.known_people)}


# --- Sharing albums online -------------------------------------------------------------
# Nothing here contacts Cloudflare unless the person connected sharing and
# pressed a button (publish, take down, fetch answers, disconnect).

SHARE_JOBS = ("share_setup", "share_publish", "share_remove", "share_sync")


def _share_job(archive: Archive) -> dict | None:
    with archive.db() as conn:
        row = conn.execute(
            f"SELECT id, type FROM jobs WHERE type IN ({','.join('?' * len(SHARE_JOBS))}) "
            "AND status IN ('queued', 'running') ORDER BY id DESC LIMIT 1", SHARE_JOBS,
        ).fetchone()
    return {"id": row["id"], "type": row["type"]} if row else None


def _share_publish(archive: Archive) -> int:
    """Start putting the website up to date. A queued one already covers it;
    a running one may have missed the latest change, so another follows it."""
    with archive.db() as conn:
        queued = conn.execute(
            "SELECT id FROM jobs WHERE type IN ('share_publish', 'share_setup') AND status = 'queued' LIMIT 1"
        ).fetchone()
    if queued:
        return int(queued["id"])
    job_id = jobs.enqueue(archive, "share_publish", {})
    state.runner.wake()
    return job_id


def _share_call(fn, *args, **kwargs):
    try:
        return fn(*args, **kwargs)
    except share.NotConnected as e:
        raise HTTPException(409, str(e))
    except share_cf.CloudflareError as e:
        raise HTTPException(502, str(e))
    except (albums.AlbumError, SiteError) as e:
        raise HTTPException(400, str(e))
    except albums.AlbumNotFound:
        raise HTTPException(404, "That album doesn't exist any more.")


@app.get("/api/share")
def share_status():
    archive = require_archive()
    return {**share.status(archive), "job": _share_job(archive), "token_url": share_cf.TOKEN_URL}


class ShareSetup(BaseModel):
    token: str | None = None
    title: str = "Family Photos"
    owners: list[str] = []


@app.post("/api/share/setup")
def share_setup(req: ShareSetup):
    """Connect to Cloudflare and make (or repair) the family website. The
    token is kept on this computer only, never in the archive or a job."""
    archive = require_archive()
    owners = _share_call(share.clean_owners, req.owners)
    title = " ".join(req.title.split())[:80] or "Family Photos"
    if req.token and req.token.strip():
        token = req.token.strip()
        if len(token) < 20 or any(c.isspace() for c in token):
            raise HTTPException(400, "That doesn't look like a Cloudflare token. Copy it again from Cloudflare.")
        secret_store.save(token)
    elif not secret_store.load():
        raise HTTPException(400, "Paste the token from Cloudflare first.")
    if _share_job(archive) is not None:
        raise HTTPException(409, "The family website is busy. Please wait for it to finish.")
    job_id = jobs.enqueue(archive, "share_setup", {"title": title, "owners": owners})
    state.runner.wake()
    return {"job_id": job_id}


class ShareSettings(BaseModel):
    title: str | None = None
    owners: list[str] | None = None
    check_on_open: bool | None = None


@app.patch("/api/share")
def share_settings(req: ShareSettings):
    archive = require_archive()
    cfg = share.config(archive)
    if not cfg:
        raise HTTPException(409, "Sharing online isn't set up yet.")
    changed = False
    if req.title is not None:
        title = " ".join(req.title.split())[:80] or "Family Photos"
        changed |= title != cfg.get("title")
        cfg["title"] = title
    if req.owners is not None:
        owners = _share_call(share.clean_owners, req.owners)
        changed |= owners != cfg.get("owners")
        cfg["owners"] = owners
    if req.check_on_open is not None:
        cfg["check_on_open"] = req.check_on_open
    share.save_config(archive, cfg)
    job_id = _share_publish(archive) if changed and cfg.get("app_id") else None
    return {**share.status(archive), "job_id": job_id}


@app.delete("/api/share")
def share_disconnect(delete_site: bool = True, forget_token: bool = True):
    """Take the family website down (and forget the token), or just forget
    the token on this computer and leave the website as it is."""
    archive = require_archive()
    if delete_site:
        if share.config(archive) is None:
            if forget_token:
                secret_store.forget()
            return {"job_id": None}
        if not secret_store.load():
            raise HTTPException(409, "Paste the token again first, so the app can take the website down.")
        if _share_job(archive) is not None:
            raise HTTPException(409, "The family website is busy. Please wait for it to finish.")
        job_id = jobs.enqueue(archive, "share_remove", {"forget_token": forget_token})
        state.runner.wake()
        return {"job_id": job_id}
    secret_store.forget()
    return {"job_id": None}


@app.post("/api/share/publish")
def share_publish_all():
    archive = require_archive()
    cfg = share.config(archive)
    if not cfg or not cfg.get("app_id"):
        raise HTTPException(409, "Sharing online isn't set up yet. Open Settings → Sharing online.")
    return {"job_id": _share_publish(archive)}


@app.get("/api/albums/{album_id}/share-estimate")
def album_share_estimate(album_id: int, include_originals: bool = True):
    archive = require_archive()
    _album_call(albums.get_album, album_id)
    return _share_call(share_estimate, archive, album_id, include_originals)


class AlbumPublish(BaseModel):
    include_originals: bool = True


@app.post("/api/albums/{album_id}/publish")
def album_publish(album_id: int, req: AlbumPublish):
    archive = require_archive()
    cfg = share.config(archive)
    if not cfg or not cfg.get("app_id"):
        raise HTTPException(409, "Sharing online isn't set up yet. Open Settings → Sharing online.")
    with archive.db() as conn:
        album = _share_call(albums.get_album, conn, album_id)
    if not album["shared_with"]:
        raise HTTPException(400, "Add at least one person to share this album with.")
    if not album["count"]:
        raise HTTPException(400, "This album has no photos yet.")
    _share_call(share.want_online, archive, album_id, req.include_originals)
    return {"job_id": _share_publish(archive)}


@app.post("/api/albums/{album_id}/unpublish")
def album_unpublish(album_id: int):
    archive = require_archive()
    was_online = share.take_down(archive, album_id)
    return {"job_id": _share_publish(archive) if was_online else None}


@app.post("/api/share/answers/fetch")
def share_fetch_answers():
    archive = require_archive()
    new = _share_call(share.fetch_answers, archive)
    with archive.db() as conn:
        waiting = conn.execute("SELECT COUNT(*) FROM family_answers WHERE status = 'new'").fetchone()[0]
    return {"new": new, "waiting": waiting}


@app.get("/api/share/answers")
def share_answers(include_done: bool = False):
    with require_archive().db() as conn:
        return {"answers": share.list_answers(conn, include_done)}


# --- Editors' changes from the family website ---------------------------------------------


@app.post("/api/share/sync")
def share_sync_now():
    """Bring editors' changes on the website into the archive (a job)."""
    archive = require_archive()
    cfg = share.config(archive)
    if not cfg or not cfg.get("app_id"):
        raise HTTPException(409, "Sharing online isn't set up yet. Open Settings → Sharing online.")
    if not secret_store.load():
        raise HTTPException(409, "Paste the Cloudflare token again first, in Settings → Sharing online.")
    with archive.db() as conn:
        row = conn.execute(
            "SELECT id FROM jobs WHERE type = 'share_sync' AND status IN ('queued', 'running') LIMIT 1"
        ).fetchone()
    if row:
        return {"job_id": int(row["id"])}
    job_id = jobs.enqueue(archive, "share_sync", {})
    state.runner.wake()
    return {"job_id": job_id}


@app.post("/api/share/uploads/check")
def share_check_uploads():
    """Check again whether editors can upload photos (R2 turned on, token allowed)."""
    archive = require_archive()
    state_now, ready = _share_call(share.check_uploads, archive)
    cfg = share.config(archive)
    job_id = _share_publish(archive) if ready and cfg and cfg.get("app_id") else None
    return {"uploads": state_now, "job_id": job_id}


@app.get("/api/share/conflicts")
def share_conflicts(include_done: bool = False):
    with require_archive().db() as conn:
        return {"conflicts": share_sync.list_conflicts(conn, include_done)}


class ConflictChoice(BaseModel):
    use: str  # "web" or "archive"


@app.post("/api/share/conflicts/{conflict_id}")
def share_resolve_conflict(conflict_id: int, req: ConflictChoice):
    if req.use not in ("web", "archive"):
        raise HTTPException(400, "Choose the website's version or the archive's.")
    archive = require_archive()
    try:
        with archive.db() as conn:
            changed = share_sync.resolve_conflict(conn, conflict_id, req.use == "web")
    except (share_sync.ConflictError, places.PlaceError) as e:
        raise HTTPException(400, str(e))
    if changed:
        xmp.write_sidecars(archive, changed)
    cfg = share.config(archive)
    job_id = _share_publish(archive) if changed and cfg and cfg.get("app_id") and secret_store.load() else None
    return {"ok": True, "job_id": job_id}


# --- Albums on someone else's family website ---------------------------------------------


def _family_call(fn, *args):
    try:
        return fn(*args)
    except share_joined.NeedsSignIn as e:
        raise HTTPException(401, str(e))
    except share_joined.FamilySiteError as e:
        raise HTTPException(502, str(e))


@app.get("/api/family")
def family_sites():
    return {"sites": share_joined.sites()}


@app.delete("/api/family/{host}")
def family_forget(host: str):
    share_joined.forget(host)
    return {"sites": share_joined.sites()}


@app.get("/api/family/{host}/albums")
def family_albums(host: str):
    return {"albums": _family_call(share_joined.list_albums, host)}


@app.get("/api/family/{host}/albums/{slug}")
def family_album(host: str, slug: str):
    return _family_call(share_joined.show_album, require_archive(), host, slug)


@app.get("/api/family/{host}/picture")
def family_picture(host: str, path: str):
    mime, data = _family_call(share_joined.picture, host, path)
    return Response(data, media_type=mime, headers={"Cache-Control": "private, max-age=3600"})


class FamilyCopy(BaseModel):
    photos: list[str]


@app.post("/api/family/{host}/albums/{slug}/copy")
def family_copy(host: str, slug: str, req: FamilyCopy):
    """Copy photos from a shared album into this archive (a job)."""
    if not req.photos:
        raise HTTPException(400, "Choose some photos first.")
    job_id = jobs.enqueue(require_archive(), "joined_copy", {"host": host, "slug": slug, "photos": req.photos[:5000]})
    state.runner.wake()
    return {"job_id": job_id}


@app.get("/api/photos/{photo_id}/family")
def photo_family_link(photo_id: int):
    """Which photo on a family website this one was copied from, if any."""
    archive = require_archive()
    _photo_row(archive, photo_id)
    with archive.db() as conn:
        return {"link": share_joined.link_of(conn, photo_id)}


class FamilySend(BaseModel):
    host: str
    slug: str
    version_id: int = 0
    as_version: bool = False  # a new version of the photo it was copied from, instead of a new photo


@app.post("/api/photos/{photo_id}/family")
def photo_send_to_family(photo_id: int, req: FamilySend):
    archive = require_archive()
    _photo_row(archive, photo_id)
    if not share_joined.SLUG.fullmatch(req.slug):
        raise HTTPException(400, "Choose an album first.")
    version_of = None
    with archive.db() as conn:
        if req.version_id:
            try:
                versions.get_derivative(conn, photo_id, req.version_id)
            except versions.VersionNotFound:
                raise HTTPException(404, "That version of the photo doesn't exist.")
        if req.as_version:
            link = share_joined.link_of(conn, photo_id)
            if not link or link["host"] != req.host:
                raise HTTPException(400, "This photo wasn't copied from that family website, so it can only be sent as a new photo.")
            version_of, req.slug = link["photo"], link["slug"]
    job_id = jobs.enqueue(archive, "joined_send", {
        "photo_id": photo_id, "version_id": req.version_id, "host": req.host, "slug": req.slug, "version_of": version_of,
    }, photo_id=photo_id)
    state.runner.wake()
    return {"job_id": job_id}


class AnswerStatus(BaseModel):
    status: str


@app.post("/api/share/answers/{answer_id}")
def share_mark_answer(answer_id: int, req: AnswerStatus):
    if req.status not in ("new", "used", "dismissed"):
        raise HTTPException(400, "Unknown answer status.")
    with require_archive().db() as conn:
        share.mark_answer(conn, answer_id, req.status)
    return {"ok": True}


# --- Faces ------------------------------------------------------------------------


@app.get("/api/faces")
def faces_overview():
    return facematch.overview(require_archive())


@app.post("/api/faces/scan")
def faces_scan():
    """Look for faces in photos not looked at yet (say, after stopping it)."""
    job_id = facematch.ensure_scan(require_archive())
    state.runner.wake()
    return {"job_id": job_id}


@app.get("/api/faces/groups")
def faces_groups():
    return {"groups": facematch.groups(require_archive())}


@app.get("/api/people/{person_id}/suggestions")
def person_suggestions(person_id: int):
    try:
        return facematch.suggestions(require_archive(), person_id)
    except LookupError as e:
        raise HTTPException(404, str(e))


@app.get("/api/photos/{photo_id}/faces")
def photo_faces(photo_id: int):
    archive = require_archive()
    _photo_row(archive, photo_id)
    return {"faces": facematch.photo_faces(archive, photo_id)}


@app.get("/api/faces/{face_id}/image")
def face_image(face_id: int):
    path = facematch.crop_file(require_archive(), face_id)
    if path is None:
        raise HTTPException(404, "That face isn't in the archive.")
    return FileResponse(path, media_type="image/webp", headers={"Cache-Control": "private, max-age=3600"})


class NameFaces(BaseModel):
    face_ids: list[int]
    name: str
    rejected_ids: list[int] = []


@app.post("/api/faces/name")
def name_faces(req: NameFaces):
    archive = require_archive()
    if not req.face_ids and not req.rejected_ids:
        raise HTTPException(400, "No faces were chosen.")
    try:
        changed = facematch.name_faces(archive, req.face_ids, req.name, req.rejected_ids)
    except ValueError as e:
        raise HTTPException(400, str(e))
    xmp.write_sidecars(archive, changed)
    return {"changed": len(changed), "photo_ids": changed}


class RejectFace(BaseModel):
    person_id: int


@app.post("/api/faces/{face_id}/reject")
def reject_face(face_id: int, req: RejectFace):
    facematch.reject(require_archive(), face_id, req.person_id)
    return {"ok": True}


@app.post("/api/faces/{face_id}/unname")
def unname_face(face_id: int):
    archive = require_archive()
    changed = facematch.unname_face(archive, face_id)
    xmp.write_sidecars(archive, changed)
    return {"changed": len(changed), "photo_ids": changed}


class IgnoreFace(BaseModel):
    ignored: bool = True


@app.post("/api/faces/{face_id}/ignore")
def ignore_face(face_id: int, req: IgnoreFace):
    facematch.ignore_face(require_archive(), face_id, req.ignored)
    return {"ok": True}


# --- Suggesting places ------------------------------------------------------------


@app.get("/api/places/known")
def places_overview():
    return placematch.overview(require_archive())


@app.get("/api/places/used")
def places_used():
    return {"places": placematch.used_names(require_archive())}


@app.post("/api/places/scan")
def places_scan():
    job_id = placematch.ensure_scan(require_archive())
    if job_id:
        state.runner.wake()
    return {"job_id": job_id}


@app.get("/api/places/groups")
def places_groups():
    return {"groups": placematch.groups(require_archive())}


@app.get("/api/places/suggestions")
def place_suggestions(key: str):
    try:
        return placematch.suggestions(require_archive(), key)
    except LookupError as e:
        raise HTTPException(404, str(e))


@app.get("/api/photos/{photo_id}/place-suggestion")
def photo_place_suggestion(photo_id: int):
    archive = require_archive()
    _photo_row(archive, photo_id)
    return {"suggestion": placematch.photo_suggestion(archive, photo_id)}


class ApplyPlace(BaseModel):
    photo_ids: list[int]
    name: str
    place: dict | None = None        # {lat, lon, precision}; left out: the place's spot, if it has one
    rejected_ids: list[int] = []     # unticked: not taken there
    rejected_key: str | None = None  # the suggested place they're not at (the name's own place if left out)


@app.post("/api/places/apply")
def apply_place(req: ApplyPlace):
    archive = require_archive()
    if not req.photo_ids and not req.rejected_ids:
        raise HTTPException(400, "No photos were chosen.")
    try:
        changed = placematch.apply_place(archive, req.photo_ids, req.name, req.place, req.rejected_ids,
                                         req.rejected_key)
    except (ValueError, places.PlaceError) as e:
        raise HTTPException(400, str(e))
    xmp.write_sidecars(archive, changed)
    return {"changed": len(changed), "photo_ids": changed}


class RejectPlace(BaseModel):
    key: str


@app.post("/api/photos/{photo_id}/reject-place")
def reject_place(photo_id: int, req: RejectPlace):
    archive = require_archive()
    _photo_row(archive, photo_id)
    placematch.reject(archive, photo_id, req.key)
    return {"ok": True}


# --- Versions & editing ------------------------------------------------------


@app.get("/api/photos/{photo_id}/versions")
def photo_versions(photo_id: int):
    try:
        with require_archive().db() as conn:
            return {"versions": versions.list_versions(conn, photo_id)}
    except versions.VersionNotFound:
        raise HTTPException(404, "That photo isn't in the archive.")


@app.get("/api/photos/{photo_id}/versions/{version_id}/thumb")
def version_thumb(photo_id: int, version_id: int):
    try:
        return _display_file(photo_id, "thumb", version_id)
    except HTTPException as e:
        # A notification can still show a version that was discarded since: show the photo instead.
        if e.status_code != 404 or version_id == 0:
            raise
        _photo_row(require_archive(), photo_id)  # a photo that's gone entirely is still a 404
        return RedirectResponse(f"/api/photos/{photo_id}/thumb", status_code=307, headers={"Cache-Control": "no-store"})


@app.get("/api/photos/{photo_id}/versions/{version_id}/preview")
def version_preview(photo_id: int, version_id: int):
    return _display_file(photo_id, "preview", version_id)


class ShowVersion(BaseModel):
    version_id: int


@app.post("/api/photos/{photo_id}/shown-version")
def show_version(photo_id: int, req: ShowVersion):
    try:
        with require_archive().db() as conn:
            versions.set_shown(conn, photo_id, req.version_id)
            return {"versions": versions.list_versions(conn, photo_id)}
    except versions.VersionNotFound:
        raise HTTPException(404, "That version of the photo doesn't exist.")


@app.post("/api/photos/{photo_id}/versions/{version_id}/remove")
def remove_version(photo_id: int, version_id: int):
    try:
        with require_archive().db() as conn:
            versions.remove_version(conn, photo_id, version_id)
            return {"versions": versions.list_versions(conn, photo_id)}
    except versions.VersionNotFound:
        raise HTTPException(404, "That version of the photo doesn't exist.")
    except ValueError as e:
        raise HTTPException(400, str(e))


def _edit_params(raw: str | dict) -> editing.EditParams:
    try:
        return editing.EditParams.from_dict(json.loads(raw) if isinstance(raw, str) else raw)
    except (ValueError, TypeError) as e:
        raise HTTPException(400, f"Those edit settings aren't valid: {e}")


@app.get("/api/photos/{photo_id}/render")
def render_edit_preview(photo_id: int, params: str = "{}", base: int = 0, crop: bool = True, size: int = 1400):
    """Quick preview of edits, rendered from the cached preview image."""
    archive = require_archive()
    row = _photo_row(archive, photo_id)
    p = _edit_params(params)
    try:
        with archive.db() as conn:
            img = versions.base_preview(archive, conn, row, base)
    except versions.VersionNotFound:
        raise HTTPException(404, "That version of the photo doesn't exist.")
    data = versions.render_preview(img, p, include_crop=crop, max_side=max(200, min(size, 2048)))
    return Response(data, media_type="image/webp", headers={"Cache-Control": "no-store"})


@app.get("/api/photos/{photo_id}/auto-straighten")
def auto_straighten(photo_id: int, base: int = 0):
    archive = require_archive()
    row = _photo_row(archive, photo_id)
    try:
        with archive.db() as conn:
            img = versions.base_preview(archive, conn, row, base)
    except versions.VersionNotFound:
        raise HTTPException(404, "That version of the photo doesn't exist.")
    return {"angle": editing.detect_skew(img)}


class EditRequest(BaseModel):
    base: int = 0
    params: dict


@app.post("/api/photos/{photo_id}/edits")
def save_edit(photo_id: int, req: EditRequest):
    archive = require_archive()
    _photo_row(archive, photo_id)
    p = _edit_params(req.params)
    if p.is_identity:
        raise HTTPException(400, "No changes have been made yet.")
    _require_version(archive, photo_id, req.base)
    job_id = jobs.enqueue(
        archive, "edit", {"photo_id": photo_id, "base": req.base, "edit": p.to_dict()}, photo_id=photo_id
    )
    state.runner.wake()
    return {"job_id": job_id}


def _require_version(archive: Archive, photo_id: int, version_id: int) -> None:
    if version_id != versions.ORIGINAL:
        with archive.db() as conn:
            try:
                versions.get_derivative(conn, photo_id, version_id)
            except versions.VersionNotFound:
                raise HTTPException(404, "That version of the photo doesn't exist.")


# --- AI ------------------------------------------------------------------------


def _model_dict(m: ai_runtime.ModelInfo) -> dict:
    return {"key": m.key, "title": m.title, "description": m.description, "name": m.name}


@app.get("/api/ai")
def ai_status():
    """Which offline AI features are installed on this computer."""
    profile = generative.active_profile()
    ready = generative.available()
    return {
        "colorize": [_model_dict(m) for m in ai_runtime.available("colorize")],
        "device": ai_runtime.device_label(),
        "tools": {
            "available": ready,
            "model": profile.name if profile else None,
            "tasks": [{"key": t.key, "title": t.title} for t in generative.TASKS.values()],
            "seconds": (generative.expected_seconds(profile) if profile else None)
                       or ai_gpu.estimate_seconds(ai_gpu.detect()),
            **generative.settings(),
        },
    }


class AiEditRequest(BaseModel):
    base: int = 0
    task: str
    mode: str = ""
    prompt: str = ""  # task "custom": the change, in the person's own words


@app.post("/api/photos/{photo_id}/ai-edit")
def start_ai_edit(photo_id: int, req: AiEditRequest):
    archive = require_archive()
    _photo_row(archive, photo_id)
    request = generative.clean_prompt(req.prompt)
    if req.task == generative.CUSTOM:
        if not request:
            raise HTTPException(400, "Say what you'd like the AI to change.")
    elif req.task not in generative.TASKS:
        raise HTTPException(400, "Unknown AI tool.")
    if not generative.available():
        raise HTTPException(409, "The AI photo tools aren't set up on this computer. Open Settings to add them.")
    _require_version(archive, photo_id, req.base)
    mode = req.mode if req.mode in generative.COLORIZE_MODES else generative.settings()["colorize_mode"]
    profile = generative.active_profile()
    job_id = jobs.enqueue(
        archive, "ai_edit",
        {"photo_id": photo_id, "base": req.base, "task": req.task, "mode": mode, "profile": profile.id,
         **({"prompt": request} if req.task == generative.CUSTOM else {})},
        photo_id=photo_id,
    )
    state.runner.wake()
    return {"job_id": job_id}


# --- AI settings: packs, models, prompts -------------------------------------------


def _ai_settings_dict() -> dict:
    active = generative.active_profile()
    return {
        **ai_packs.status(),
        "models": [{**p.as_dict(), "missing": p.missing(),
                    "seconds": generative.expected_seconds(p)} for p in generative.profiles()],
        "active_model": active.id if active else None,
        "engine_ready": generative.engine_ready(),
        "settings": generative.settings(),
        "default_prompts": {t.key: t.prompt for t in generative.TASKS.values()},
        "task_titles": {t.key: t.title for t in generative.TASKS.values()},
        "samplers": list(generative.SAMPLERS),
    }


@app.get("/api/ai/settings")
def ai_settings():
    return _ai_settings_dict()


class AiSettingsUpdate(BaseModel):
    active_model: str | None = None
    colorize_mode: str | None = None
    prompts: dict[str, str] | None = None


@app.put("/api/ai/settings")
def update_ai_settings(req: AiSettingsUpdate):
    changes: dict = {}
    if req.active_model is not None:
        if req.active_model not in {p.id for p in generative.profiles()}:
            raise HTTPException(400, "That AI model isn't set up.")
        changes["ai_active"] = req.active_model
    if req.colorize_mode is not None:
        if req.colorize_mode not in generative.COLORIZE_MODES:
            raise HTTPException(400, "Unknown colorize mode.")
        changes["ai_colorize_mode"] = req.colorize_mode
    if req.prompts is not None:
        changes["ai_prompts"] = {k: v.strip()[:2000] for k, v in req.prompts.items()
                                 if k in generative.TASKS and v.strip() and v.strip() != generative.TASKS[k].prompt}
    if changes:
        config.update(**changes)
    return _ai_settings_dict()


class PackRequest(BaseModel):
    variant: str
    folder: str | None = None


@app.post("/api/ai/packs/{pack_key}/install")
def install_pack(pack_key: str, req: PackRequest):
    """Download a pack (only ever after the person confirmed), or copy it from a folder."""
    folder = None
    if req.folder:
        folder = Path(req.folder.strip().strip('"'))
        if not folder.is_absolute() or not folder.is_dir():
            raise HTTPException(400, "Please choose the folder that has the AI pack files.")
    try:
        ai_packs.task.start(pack_key, req.variant, folder)
    except ai_packs.PackError as e:
        raise HTTPException(400, str(e))
    return _ai_settings_dict()


@app.post("/api/ai/packs/cancel")
def cancel_pack_install():
    ai_packs.task.cancel()
    return {"ok": True}


@app.post("/api/ai/packs/{pack_key}/remove")
def remove_pack(pack_key: str):
    try:
        ai_packs.remove(pack_key)
    except ai_packs.PackError as e:
        raise HTTPException(400, str(e))
    return _ai_settings_dict()


@app.post("/api/ai/location")
def set_ai_location(req: ArchiveRequest):
    path = Path(req.path.strip().strip('"'))
    if not req.path.strip() or not path.is_absolute():
        raise HTTPException(400, "Please choose a full folder location.")
    archive = state.archive
    if archive is not None and (path == archive.root or archive.root in path.parents):
        raise HTTPException(400, "Keep the AI files outside the photo archive, so backups stay small.")
    try:
        ai_packs.set_ai_dir(path)
    except ai_packs.PackError as e:
        raise HTTPException(400, str(e))
    except OSError as e:
        raise HTTPException(400, f"That folder couldn't be used ({e.strerror or e}).")
    return _ai_settings_dict()


@app.post("/api/ai/models")
def save_custom_model(req: dict):
    try:
        profile = generative.validate_custom(req)
    except generative.GenerativeError as e:
        raise HTTPException(400, str(e))
    generative.save_custom(profile)
    return _ai_settings_dict()


@app.post("/api/ai/models/{model_id}/remove")
def delete_custom_model(model_id: str):
    generative.delete_custom(model_id)
    return _ai_settings_dict()


@app.get("/api/photos/{photo_id}/colorize-check")
def colorize_check(photo_id: int, base: int = 0):
    """Whether the version is black and white (or sepia) and so suits colorizing."""
    archive = require_archive()
    row = _photo_row(archive, photo_id)
    try:
        with archive.db() as conn:
            img = versions.base_preview(archive, conn, row, base)
    except versions.VersionNotFound:
        raise HTTPException(404, "That version of the photo doesn't exist.")
    return {"monochrome": editing.is_toned_monochrome(img)}


class ColorizeRequest(BaseModel):
    base: int = 0
    model: str = ""  # empty: the default style
    strength: float = 1.0


@app.post("/api/photos/{photo_id}/colorize")
def start_colorize(photo_id: int, req: ColorizeRequest):
    archive = require_archive()
    _photo_row(archive, photo_id)
    req.model = req.model or ai_runtime.default_model("colorize") or ""
    if req.model not in {m.key for m in ai_runtime.available("colorize")}:
        raise HTTPException(409, "That colorization model isn't installed on this computer.")
    _require_version(archive, photo_id, req.base)
    job_id = jobs.enqueue(
        archive, "colorize",
        {"photo_id": photo_id, "base": req.base, "model": req.model,
         "strength": colorize.clamp_strength(req.strength)},
        photo_id=photo_id,
    )
    state.runner.wake()
    return {"job_id": job_id}


# --- Backup, restore, integrity check, export ---------------------------------------


def _folder(raw: str, what: str) -> Path:
    raw = (raw or "").strip().strip('"')
    path = Path(raw)
    if not raw or not path.is_absolute():
        raise HTTPException(400, f"Please choose a full folder location for the {what}.")
    return path


@app.get("/api/backup")
def backup_status():
    return backup.status(require_archive())


class BackupRequest(BaseModel):
    location: str | None = None


@app.post("/api/backup")
def start_backup(req: BackupRequest):
    archive = require_archive()
    try:
        if req.location is not None:
            backup.set_location(archive, _folder(req.location, "backup"))
        else:
            location = backup.status(archive)["location"]
            if not location:
                raise HTTPException(400, "Choose where to keep the backup first.")
            backup.backup_root_for(archive, Path(location))
    except backup.BackupError as e:
        raise HTTPException(400, str(e))
    job_id = jobs.enqueue(archive, "backup", {})
    state.runner.wake()
    return {"job_id": job_id}


@app.post("/api/verify")
def start_verify():
    archive = require_archive()
    job_id = jobs.enqueue(archive, "verify", {})
    state.runner.wake()
    return {"job_id": job_id}


restore_task = backup.RestoreTask()


@app.get("/api/restore/inspect")
def inspect_backup(path: str):
    try:
        return backup.inspect_backup(_folder(path, "backup"))
    except backup.BackupError as e:
        raise HTTPException(400, str(e))


class RestoreRequest(BaseModel):
    backup: str
    destination: str


def _restored(archive: Archive) -> None:
    state.set_archive(archive)
    jobs.enqueue(archive, "rebuild_cache", {})
    state.runner.wake()


@app.post("/api/restore")
def start_restore(req: RestoreRequest):
    src, dest = _folder(req.backup, "backup"), _folder(req.destination, "restored archive")
    if is_archive(dest):
        raise HTTPException(400, "That folder already holds a photo archive. Please choose a new, empty folder.")
    if state.archive is not None and backup._within(dest, state.archive.root):
        raise HTTPException(400, "Please restore to a folder outside your current archive.")
    try:
        restore_task.start(src, dest, _restored)
    except backup.BackupError as e:
        raise HTTPException(400, str(e))
    return restore_task.snapshot()


@app.get("/api/restore")
def restore_status():
    return restore_task.snapshot()


class ExportRequest(BaseModel):
    photo_ids: list[int]
    folder: str | None = None
    version: str = "shown"


@app.post("/api/exports")
def start_export(req: ExportRequest):
    archive = require_archive()
    if not req.photo_ids:
        raise HTTPException(400, "Please choose some photos to export.")
    if req.folder:
        folder = _folder(req.folder, "export")
        if backup._within(folder, archive.root) and not backup._within(folder, archive.path("exports")):
            raise HTTPException(400, "Please export to a folder outside the archive (or to its Exports folder).")
    else:
        from datetime import datetime

        folder = archive.path("exports") / datetime.now().strftime("Export %Y-%m-%d %H.%M")
    job_id = jobs.enqueue(
        archive, "export",
        {"photo_ids": req.photo_ids, "folder": str(folder), "version": req.version},
    )
    state.runner.wake()
    return {"job_id": job_id, "folder": str(folder)}


class OpenFolderRequest(BaseModel):
    path: str


@app.post("/api/open-folder")
def open_folder(req: OpenFolderRequest):
    """Show a folder (an export or backup) in File Explorer."""
    path = Path(req.path)
    if not path.is_absolute() or not path.is_dir():
        raise HTTPException(404, "That folder doesn't exist any more.")
    os.startfile(str(path))  # type: ignore[attr-defined]  (Windows only)
    return {"ok": True}


# --- Desktop shell -----------------------------------------------------------


@app.post("/api/focus")
def focus():
    if state.focus_window:
        state.focus_window()
    return {"ok": True}


# Built UI (last, so /api routes take precedence).
_dist = frontend_dist()
if _dist.is_dir():
    app.mount("/", StaticFiles(directory=_dist, html=True), name="ui")

"""HTTP API and static UI, served on 127.0.0.1 only."""

from __future__ import annotations

import logging
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from . import __version__, imaging, importer, jobs  # noqa: F401  (importer registers its job handler)
from .archive import Archive, ArchiveError, open_or_create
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
    try:
        yield
    finally:
        state.runner.stop()


app = FastAPI(title="Family Photo Archive", version=__version__, lifespan=lifespan)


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
            "ORDER BY id DESC LIMIT 50"
        ).fetchall()
    return {"jobs": [jobs.job_to_dict(r) for r in rows]}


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


@app.get("/api/photos")
def list_photos(sort: str = "imported"):
    order = _SORTS.get(sort, _SORTS["imported"])
    with require_archive().db() as conn:
        rows = conn.execute(
            "SELECT p.id, p.sha256, p.title, p.fuzzy_date_display, p.width, p.height, "
            "p.original_filename FROM photos p "
            f"WHERE p.trashed_at IS NULL AND p.is_back_scan = 0 ORDER BY {order}"
        ).fetchall()
    return {
        "photos": [
            {
                "id": r["id"],
                "v": r["sha256"][:16],
                "title": r["title"],
                "date": r["fuzzy_date_display"],
                "w": r["width"],
                "h": r["height"],
                "filename": r["original_filename"],
            }
            for r in rows
        ]
    }


def _photo_row(archive: Archive, photo_id: int):
    with archive.db() as conn:
        row = conn.execute("SELECT * FROM photos WHERE id = ?", (photo_id,)).fetchone()
    if row is None:
        raise HTTPException(404, "That photo isn't in the archive.")
    return row


@app.get("/api/photos/{photo_id}")
def get_photo(photo_id: int):
    row = _photo_row(require_archive(), photo_id)
    return dict(row)


def _display_file(photo_id: int, kind: str) -> FileResponse:
    archive = require_archive()
    row = _photo_row(archive, photo_id)
    sha = row["sha256"]
    path = archive.thumb_path(sha) if kind == "thumb" else archive.preview_path(sha)
    if not path.exists():  # caches are regenerable
        imaging.build_display_cache(
            archive.path(row["original_path"]), archive.preview_path(sha), archive.thumb_path(sha)
        )
    return FileResponse(path, media_type="image/webp", headers=_IMMUTABLE)


@app.get("/api/photos/{photo_id}/thumb")
def photo_thumb(photo_id: int):
    return _display_file(photo_id, "thumb")


@app.get("/api/photos/{photo_id}/preview")
def photo_preview(photo_id: int):
    return _display_file(photo_id, "preview")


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

"""Versions of a photo: the untouchable original (version 0) plus derivatives
(edits now; restorations and colorizations later). One version is shown in
the album; switching back to the original is always possible."""

from __future__ import annotations

import io
import json
import logging
import os
import sqlite3
import threading
import uuid
from collections import OrderedDict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from PIL import Image

from . import editing, imaging, xmp
from .archive import Archive
from .jobs import JobContext, handler

log = logging.getLogger(__name__)

ORIGINAL = 0

OPERATION_LABELS = {
    "edit": "Edited",
    "restore": "Restored",
    "colorize": "Colorized",
    "cleanup": "Cleaned up",
    "upscale": "Enlarged",
}


class VersionNotFound(LookupError):
    pass


# --- Paths & lookups -------------------------------------------------------


def deriv_preview_path(archive: Archive, deriv_id: int) -> Path:
    return archive.root / "cache" / "previews" / "d" / f"{deriv_id}.webp"


def deriv_thumb_path(archive: Archive, deriv_id: int) -> Path:
    return archive.root / "cache" / "thumbs" / "d" / f"{deriv_id}.webp"


def get_derivative(conn: sqlite3.Connection, photo_id: int, version_id: int) -> sqlite3.Row:
    row = conn.execute(
        "SELECT * FROM derivatives WHERE id = ? AND photo_id = ? AND trashed_at IS NULL",
        (version_id, photo_id),
    ).fetchone()
    if row is None:
        raise VersionNotFound(version_id)
    return row


def source_file(archive: Archive, conn: sqlite3.Connection, photo: sqlite3.Row, version_id: int) -> Path:
    """Full-resolution file for a version."""
    if version_id == ORIGINAL:
        return archive.path(photo["original_path"])
    return archive.path(get_derivative(conn, photo["id"], version_id)["file_path"])


def display_file(archive: Archive, conn: sqlite3.Connection, photo: sqlite3.Row,
                 version_id: int, kind: str) -> Path:
    """Preview or thumbnail for a version, regenerated if the cache was cleared."""
    if version_id == ORIGINAL:
        sha = photo["sha256"]
        preview, thumb = archive.preview_path(sha), archive.thumb_path(sha)
    else:
        get_derivative(conn, photo["id"], version_id)
        preview, thumb = deriv_preview_path(archive, version_id), deriv_thumb_path(archive, version_id)
    target = thumb if kind == "thumb" else preview
    if not target.exists():
        imaging.build_display_cache(source_file(archive, conn, photo, version_id), preview, thumb)
    return target


def primary_version(photo: sqlite3.Row) -> int:
    return photo["primary_derivative_id"] or ORIGINAL


def list_versions(conn: sqlite3.Connection, photo_id: int) -> list[dict[str, Any]]:
    photo = conn.execute("SELECT * FROM photos WHERE id = ?", (photo_id,)).fetchone()
    if photo is None:
        raise VersionNotFound(photo_id)
    primary = primary_version(photo)
    versions = [{
        "id": ORIGINAL,
        "kind": "original",
        "label": "Original scan",
        "width": photo["width"],
        "height": photo["height"],
        "is_ai": False,
        "model": None,
        "params": None,
        "base": None,
        "created_at": photo["imported_at"],
        "shown": primary == ORIGINAL,
    }]
    rows = conn.execute(
        "SELECT * FROM derivatives WHERE photo_id = ? AND trashed_at IS NULL ORDER BY id", (photo_id,)
    ).fetchall()
    for r in rows:
        versions.append({
            "id": r["id"],
            "kind": r["operation_type"],
            "label": r["label"] or OPERATION_LABELS.get(r["operation_type"], "Version"),
            "width": r["width"],
            "height": r["height"],
            "is_ai": bool(r["is_ai_generated"]),
            "model": r["model_name"],
            "params": json.loads(r["parameters_json"] or "{}"),
            "base": r["parent_derivative_id"] or ORIGINAL,
            "created_at": r["created_at"],
            "shown": primary == r["id"],
        })
    return versions


def set_shown(conn: sqlite3.Connection, photo_id: int, version_id: int) -> None:
    if version_id != ORIGINAL:
        get_derivative(conn, photo_id, version_id)
    conn.execute(
        "UPDATE photos SET primary_derivative_id = ? WHERE id = ?",
        (None if version_id == ORIGINAL else version_id, photo_id),
    )


def remove_version(conn: sqlite3.Connection, photo_id: int, version_id: int) -> None:
    """Hide a derivative (its file is kept). The original can't be removed."""
    if version_id == ORIGINAL:
        raise ValueError("The original scan can't be removed.")
    get_derivative(conn, photo_id, version_id)
    conn.execute(
        "UPDATE derivatives SET trashed_at = strftime('%Y-%m-%dT%H:%M:%SZ', 'now') WHERE id = ?",
        (version_id,),
    )
    conn.execute(
        "UPDATE photos SET primary_derivative_id = NULL WHERE id = ? AND primary_derivative_id = ?",
        (photo_id, version_id),
    )


# --- Live previews -----------------------------------------------------------

_preview_cache: "OrderedDict[str, Image.Image]" = OrderedDict()
_preview_lock = threading.Lock()


def _load_preview(path: Path) -> Image.Image:
    """Decoded previews, kept briefly so dragging a slider doesn't re-decode."""
    key = str(path)
    with _preview_lock:
        if key in _preview_cache:
            _preview_cache.move_to_end(key)
            return _preview_cache[key]
    with Image.open(path) as im:
        img = im.convert("RGB")
    with _preview_lock:
        _preview_cache[key] = img
        while len(_preview_cache) > 4:
            _preview_cache.popitem(last=False)
    return img


def base_preview(archive: Archive, conn: sqlite3.Connection, photo: sqlite3.Row, version_id: int) -> Image.Image:
    return _load_preview(display_file(archive, conn, photo, version_id, "preview"))


def render_preview(img: Image.Image, params: editing.EditParams, include_crop: bool, max_side: int) -> bytes:
    if max(img.size) > max_side:
        img = img.copy()
        img.thumbnail((max_side, max_side), Image.Resampling.BILINEAR)
    out = editing.render(img, params, include_crop=include_crop)
    buf = io.BytesIO()
    out.save(buf, format="WEBP", quality=82, method=0)
    return buf.getvalue()


# --- Saving an edit (background job) ---------------------------------------


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def save_derivative(archive: Archive, photo: sqlite3.Row, base: int, out: Image.Image,
                    operation: str, params: dict[str, Any], *, model_name: str | None = None,
                    model_version: str | None = None, show: bool = True, label: str = "") -> int:
    """Store a rendered version: written beside the vault, moved into place
    atomically, recorded, cached and tagged with the photo's details. `show`
    makes it the version shown in the album. Returns the new version id."""
    photo_id = int(photo["id"])
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    rel = f"derivatives/{photo['uuid']}/{stamp}-{operation}-{uuid.uuid4().hex[:6]}.jpg"
    dest = archive.path(rel)
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_name(dest.name + ".partial")
    out.save(tmp, format="JPEG", quality=95, subsampling=0, optimize=True)
    width, height = out.size

    try:
        os.replace(tmp, dest)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise
    try:
        with archive.db() as conn:
            cur = conn.execute(
                "INSERT INTO derivatives (photo_id, parent_derivative_id, file_path, operation_type, "
                "parameters_json, is_ai_generated, model_name, model_version, width, height, created_at, label) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (photo_id, None if base == ORIGINAL else base, rel, operation, json.dumps(params),
                 1 if model_name else 0, model_name, model_version, width, height, _now(), label),
            )
            deriv_id = int(cur.lastrowid)
            if show:
                conn.execute("UPDATE photos SET primary_derivative_id = ? WHERE id = ?", (deriv_id, photo_id))
    except BaseException:
        dest.unlink(missing_ok=True)  # never recorded, so nothing refers to it
        raise

    imaging.build_display_cache(dest, deriv_preview_path(archive, deriv_id), deriv_thumb_path(archive, deriv_id))
    xmp.write_sidecars(archive, [photo_id])  # embeds the photo's details in the new file
    return deriv_id


def load_version(archive: Archive, photo_id: int, version_id: int) -> tuple[sqlite3.Row, Image.Image]:
    """The photo row and the full-resolution pixels of one of its versions."""
    with archive.db() as conn:
        photo = conn.execute("SELECT * FROM photos WHERE id = ?", (photo_id,)).fetchone()
        if photo is None:
            raise VersionNotFound(photo_id)
        src = source_file(archive, conn, photo, version_id)
    img, _ = imaging.load_rgb(src)
    return photo, img


@handler("edit")
def run_edit(ctx: JobContext) -> dict:
    archive = ctx.archive
    photo_id = int(ctx.params["photo_id"])
    base = int(ctx.params.get("base", ORIGINAL))
    params = editing.EditParams.from_dict(ctx.params.get("edit"))

    ctx.progress(0.05, "Opening the full-size photo…", force=True)
    photo, img = load_version(archive, photo_id, base)

    ctx.raise_if_cancelled()
    ctx.progress(0.35, "Applying your changes…", force=True)
    out = editing.render(img, params)
    del img

    ctx.raise_if_cancelled()
    ctx.progress(0.7, "Saving the new version…", force=True)
    deriv_id = save_derivative(archive, photo, base, out, "edit", params.to_dict())
    ctx.progress(1.0, "Saved", force=True)
    return {"photo_id": photo_id, "version_id": deriv_id}

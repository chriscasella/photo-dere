"""Import scans into the read-only vault.

For each file: hash it, skip if already in the archive, copy into
originals/<aa>/<sha256>.<ext>, verify the copy's hash, mark it read-only,
build preview + thumbnail, then record it in the database. The source file
is only ever read. Content-addressed names make an interrupted import safe
to re-run."""

from __future__ import annotations

import logging
import os
import shutil
import sqlite3
import stat
import uuid
from pathlib import Path
from typing import Iterator

from . import imaging, xmp
from .archive import Archive
from .jobs import JobCancelled, JobContext, handler

log = logging.getLogger(__name__)

MAX_REPORTED_FAILURES = 500


class ImportFileError(Exception):
    pass


def set_readonly(path: Path) -> None:
    os.chmod(path, stat.S_IREAD | stat.S_IRGRP | stat.S_IROTH)


def _remove_unreferenced(path: Path) -> None:
    """Remove a vault file that never made it into the database."""
    try:
        os.chmod(path, stat.S_IREAD | stat.S_IWRITE)
        path.unlink()
    except FileNotFoundError:
        pass


def _is_within(path: Path, parent: Path) -> bool:
    try:
        path.resolve().relative_to(parent.resolve())
        return True
    except ValueError:
        return False


def collect_files(paths: list[str], archive: Archive, ctx: JobContext | None = None) -> Iterator[Path]:
    """Supported image files under the given files/folders, in a stable
    order, never descending into the archive itself."""
    seen: set[Path] = set()
    for raw in paths:
        start = Path(raw)
        if start.is_file():
            candidates: Iterator[Path] = iter([start])
        elif start.is_dir():
            candidates = _walk(start, archive)
        else:
            continue
        for path in candidates:
            if ctx and len(seen) % 500 == 0:
                ctx.raise_if_cancelled()
            if path.suffix.lower() not in imaging.SUPPORTED_EXTENSIONS:
                continue
            if _is_within(path, archive.root):
                continue
            key = path.resolve()
            if key in seen:
                continue
            seen.add(key)
            yield path


def _walk(root: Path, archive: Archive) -> Iterator[Path]:
    for dirpath, dirnames, filenames in os.walk(root):
        current = Path(dirpath)
        if _is_within(current, archive.root):
            dirnames[:] = []
            continue
        dirnames[:] = sorted(d for d in dirnames if not d.startswith((".", "$")))
        for name in sorted(filenames):
            if not name.startswith("."):
                yield current / name


def import_file(archive: Archive, src: Path) -> str:
    """Import one file. Returns 'imported' or 'duplicates'."""
    try:
        sha = imaging.sha256_file(src)
    except OSError as e:
        raise ImportFileError(f"Couldn't read the file ({e.strerror or e}).") from e

    with archive.db() as conn:
        existing = conn.execute("SELECT id, trashed_at FROM photos WHERE sha256 = ?", (sha,)).fetchone()
        if existing:
            if existing["trashed_at"] is None:
                return "duplicates"
            # Added again after being deleted: bring it back with its details.
            conn.execute("UPDATE photos SET trashed_at = NULL WHERE id = ?", (existing["id"],))
            return "imported"

    ext = src.suffix.lower()
    rel = f"originals/{sha[:2]}/{sha}{ext}"
    dest = archive.path(rel)
    dest.parent.mkdir(parents=True, exist_ok=True)

    created = False
    if dest.exists():
        # Left over from an interrupted import. Never overwrite a vault file.
        if imaging.sha256_file(dest) != sha:
            raise ImportFileError(
                "A damaged copy of this photo is already in the archive folder. "
                "Run 'Check archive' to investigate."
            )
    else:
        tmp = dest.with_name(dest.name + ".partial")
        _remove_unreferenced(tmp)
        try:
            shutil.copyfile(src, tmp)
            src_stat = src.stat()
            os.utime(tmp, (src_stat.st_atime, src_stat.st_mtime))
        except OSError as e:
            _remove_unreferenced(tmp)
            raise ImportFileError(f"Couldn't copy the file ({e.strerror or e}).") from e
        if imaging.sha256_file(tmp) != sha:
            _remove_unreferenced(tmp)
            raise ImportFileError(
                "The copy didn't match the original. The file may have changed during "
                "import, or the disk may be failing."
            )
        os.replace(tmp, dest)
        set_readonly(dest)
        created = True

    try:
        info = imaging.build_display_cache(dest, archive.preview_path(sha), archive.thumb_path(sha))
    except Exception as e:
        if created:
            _remove_unreferenced(dest)
        log.warning("Could not decode %s: %s", src, e)
        raise ImportFileError("This file couldn't be opened as a photo.") from e

    try:
        with archive.db() as conn:
            cur = conn.execute(
                "INSERT INTO photos (uuid, sha256, original_path, original_filename, source_folder, "
                "file_size, width, height) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    str(uuid.uuid4()),
                    sha,
                    rel,
                    src.name,
                    str(src.parent),
                    dest.stat().st_size,
                    info.width,
                    info.height,
                ),
            )
            photo_id = cur.lastrowid
            conn.execute(
                "INSERT INTO photos_fts (rowid, filename) VALUES (?, ?)", (photo_id, src.name)
            )
            row = dict(conn.execute("SELECT * FROM photos WHERE id = ?", (photo_id,)).fetchone())
    except sqlite3.IntegrityError:
        return "duplicates"

    # Provenance (original name and folder) goes on disk right away.
    try:
        xmp.write_sidecar(archive, row, [], [])
    except OSError:
        log.exception("Could not write XMP sidecar for %s", rel)
    return "imported"


@handler("import")
def run_import(ctx: JobContext) -> dict:
    paths: list[str] = ctx.params.get("paths", [])
    stats: dict = {"found": 0, "imported": 0, "duplicates": 0, "failed": 0, "failures": []}
    ctx.result = stats
    ctx.progress(0, "Looking for photos…", force=True)

    files = list(collect_files(paths, ctx.archive, ctx))
    total = len(files)
    stats["found"] = total
    if total == 0:
        ctx.progress(1, "No photos were found there.", force=True)
        return stats

    for i, path in enumerate(files):
        if i % 5 == 0 and ctx.cancelled():
            raise JobCancelled()
        ctx.progress(i / total, f"Adding photo {i + 1:,} of {total:,}")
        try:
            outcome = import_file(ctx.archive, path)
            stats[outcome] += 1
        except Exception as e:
            if not isinstance(e, ImportFileError):
                log.exception("Unexpected error importing %s", path)
            stats["failed"] += 1
            if len(stats["failures"]) < MAX_REPORTED_FAILURES:
                stats["failures"].append({"path": str(path), "error": str(e) or "Unknown error"})

    ctx.progress(1, "Finished", force=True)
    if stats["imported"]:
        from . import facematch
        try:
            facematch.ensure_scan(ctx.archive)  # the runner picks it up next
        except Exception:  # noqa: BLE001
            log.exception("Couldn't start looking for faces")
        from . import placematch
        try:
            placematch.ensure_scan(ctx.archive)
        except Exception:  # noqa: BLE001
            log.exception("Couldn't start looking at places")
    return stats

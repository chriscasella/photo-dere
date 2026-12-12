"""Backups, restores and integrity checks.

A backup is a plain folder that mirrors the archive (minus regenerable
caches), so it can be opened by hand even without this app:

    <chosen folder>/Family Photo Archive Backup/
        backup-info.json    which archive it belongs to, when it was last completed
        archive.db          a consistent snapshot (SQLite backup API)
        originals/ derivatives/ audio/

Backups are incremental and only ever add or update files; nothing is
deleted from a backup. Every original copied (in either direction) is
fingerprinted while it is copied and must match the fingerprint in its name.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import shutil
import sqlite3
import stat
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Iterator

from . import __version__, archive_settings
from .archive import Archive, ArchiveError
from .jobs import JobContext, handler

log = logging.getLogger(__name__)

BACKUP_DIR_NAME = "Family Photo Archive Backup"
INFO_NAME = "backup-info.json"
FORMAT = 1
CONTENT_DIRS = ("originals", "derivatives", "audio")
_SKIP_SUFFIXES = (".partial", ".tmp")
CHUNK = 4 * 1024 * 1024


class BackupError(Exception):
    """A problem the user can act on; shown as-is."""


def now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


# --- Locations -------------------------------------------------------------------


def _within(path: Path, parent: Path) -> bool:
    try:
        path.resolve().relative_to(parent.resolve())
        return True
    except ValueError:
        return False


def same_drive(a: Path, b: Path) -> bool:
    da, db_ = os.path.splitdrive(str(a.resolve()))[0], os.path.splitdrive(str(b.resolve()))[0]
    return bool(da) and da.lower() == db_.lower()


def read_info(root: Path) -> dict[str, Any] | None:
    try:
        return json.loads((root / INFO_NAME).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def find_backup_root(chosen: Path) -> Path:
    """The folder the user picked may be the backup itself or the folder holding it."""
    if read_info(chosen) is not None:
        return chosen
    return chosen / BACKUP_DIR_NAME


def backup_root_for(archive: Archive, chosen: Path) -> Path:
    """Where this archive's backup goes in the chosen folder; refuses unsafe places."""
    if not str(chosen).strip():
        raise BackupError("Please choose a folder or drive for the backup.")
    if _within(chosen, archive.root) or _within(archive.root, chosen / BACKUP_DIR_NAME):
        raise BackupError("The backup can't go inside your photo archive. Please choose another drive or folder.")
    if chosen.exists() and not chosen.is_dir():
        raise BackupError("That location is a file, not a folder.")
    if not chosen.exists():
        raise BackupError(
            f"Couldn't find {chosen}. If it's an external drive, plug it in and try again."
        )
    root = find_backup_root(chosen)
    info = read_info(root)
    if info is not None and info.get("archive_id") != archive_settings.archive_id(archive):
        raise BackupError(
            "That folder holds a backup of a different photo archive. "
            "Please choose another folder so the two don't get mixed up."
        )
    if info is None and root.exists() and any(root.iterdir()):
        raise BackupError(f"“{root}” already has other files in it. Please choose another folder.")
    return root


# --- Copying ---------------------------------------------------------------------


def _make_writable(path: Path) -> None:
    try:
        os.chmod(path, stat.S_IREAD | stat.S_IWRITE)
    except OSError:
        pass


def set_readonly(path: Path) -> None:
    os.chmod(path, stat.S_IREAD | stat.S_IRGRP | stat.S_IROTH)


def expected_sha(rel: str) -> str | None:
    """Originals are named by their fingerprint: originals/ab/<sha256>.<ext>."""
    parts = rel.replace("\\", "/").split("/")
    if len(parts) == 3 and parts[0] == "originals" and not parts[2].endswith(".xmp"):
        stem = parts[2].split(".")[0]
        if len(stem) == 64:
            return stem
    return None


def copy_verified(src: Path, dest: Path, sha: str | None,
                  on_bytes: Callable[[int], None] | None = None) -> None:
    """Copy via a temporary name, checking the fingerprint as it's copied;
    the destination only appears once the copy is complete and correct."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_name(dest.name + ".partial")
    h = hashlib.sha256() if sha else None
    try:
        with open(src, "rb") as fi, open(tmp, "wb") as fo:
            while chunk := fi.read(CHUNK):
                fo.write(chunk)
                if h:
                    h.update(chunk)
                if on_bytes:
                    on_bytes(len(chunk))
            fo.flush()
            os.fsync(fo.fileno())
        if h and h.hexdigest() != sha:
            raise BackupError(f"{src.name} doesn't match its fingerprint; it may be damaged.")
        shutil.copystat(src, tmp)
        if dest.exists():
            _make_writable(dest)
        os.replace(tmp, dest)
    except BaseException:
        if tmp.exists():
            _make_writable(tmp)
            tmp.unlink(missing_ok=True)
        raise
    if sha:
        set_readonly(dest)


def _content_files(root: Path) -> Iterator[tuple[str, Path]]:
    for sub in CONTENT_DIRS:
        base = root / sub
        if not base.is_dir():
            continue
        for dirpath, _dirs, files in os.walk(base):
            for name in files:
                if name.endswith(_SKIP_SUFFIXES):
                    continue
                full = Path(dirpath) / name
                yield full.relative_to(root).as_posix(), full


def _needs_copy(src: Path, dest: Path, immutable: bool) -> bool:
    try:
        d = dest.stat()
    except FileNotFoundError:
        return True
    s = src.stat()
    if s.st_size != d.st_size:
        return True
    # Originals never change; other files (versions with re-embedded details,
    # sidecars) are copied again when they're newer.
    return not immutable and int(s.st_mtime) > int(d.st_mtime)


def snapshot_db(src_db: Path, dest_db: Path) -> None:
    """Consistent copy of a live SQLite database."""
    dest_db.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest_db.with_name(dest_db.name + ".partial")
    tmp.unlink(missing_ok=True)
    src = sqlite3.connect(src_db)
    try:
        out = sqlite3.connect(tmp)
        try:
            src.backup(out)
            out.execute("PRAGMA journal_mode = DELETE")  # one self-contained file
        finally:
            out.close()
    finally:
        src.close()
    os.replace(tmp, dest_db)


class _Progress:
    def __init__(self, ctx_progress: Callable[[float, str | None], None], total: int, start: float, span: float):
        self.report, self.total, self.done = ctx_progress, max(1, total), 0
        self.start, self.span = start, span
        self.message: str | None = None

    def add(self, n: int) -> None:
        self.done += n
        self.report(self.start + self.span * min(1.0, self.done / self.total), self.message)


# --- Backup job ------------------------------------------------------------------


def status(archive: Archive) -> dict[str, Any]:
    with archive.db() as conn:
        location = archive_settings.get(conn, "backup_location")
        last = archive_settings.get(conn, "last_backup_at")
        summary = archive_settings.get(conn, "last_backup_summary")
        photos = conn.execute("SELECT COUNT(*) FROM photos").fetchone()[0]
        verify = archive_settings.get(conn, "last_verify")
    days = None
    if last:
        then = datetime.strptime(last, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
        days = (datetime.now(timezone.utc) - then).days
    available = bool(location) and Path(location).is_dir()
    return {
        "location": location,
        "available": available,
        "same_drive": bool(location) and available and same_drive(Path(location), archive.root),
        "last_backup_at": last,
        "days_since": days,
        "last_summary": summary,
        "photos": photos,
        "last_verify": verify,
    }


def set_location(archive: Archive, chosen: Path) -> Path:
    root = backup_root_for(archive, chosen)
    with archive.db() as conn:
        archive_settings.put(conn, "backup_location", str(chosen))
    return root


@handler("backup")
def run_backup(ctx: JobContext) -> dict:
    archive = ctx.archive
    with archive.db() as conn:
        location = archive_settings.get(conn, "backup_location")
    if not location:
        raise BackupError("Choose where to keep the backup first.")
    root = backup_root_for(archive, Path(location))
    arch_id = archive_settings.archive_id(archive)

    ctx.progress(0.01, "Getting ready…", force=True)
    root.mkdir(parents=True, exist_ok=True)
    info = read_info(root) or {"format": FORMAT, "archive_id": arch_id, "created_at": now_iso()}
    info.update(in_progress=True, app_version=__version__)
    _write_info(root, info)

    # The database first: files added after this moment are extra, never missing.
    ctx.progress(0.03, "Copying the catalogue of photos and details…", force=True)
    snapshot_db(archive.db_path, root / "archive.db")

    ctx.progress(0.05, "Looking for new and changed files…", force=True)
    todo: list[tuple[str, Path, int]] = []
    for rel, src in _content_files(archive.root):
        sha = expected_sha(rel)
        if _needs_copy(src, root / rel, immutable=sha is not None):
            todo.append((rel, src, src.stat().st_size))
            if len(todo) % 500 == 0:
                ctx.raise_if_cancelled()

    prog = _Progress(lambda f, m: ctx.progress(f, m), sum(t[2] for t in todo), 0.06, 0.92)
    copied, failures = 0, []
    for i, (rel, src, _size) in enumerate(todo, 1):
        ctx.raise_if_cancelled()
        prog.message = f"Copying file {i:,} of {len(todo):,}…"
        try:
            copy_verified(src, root / rel, expected_sha(rel), prog.add)
            copied += 1
        except FileNotFoundError:
            continue  # removed while we worked
        except (OSError, BackupError) as e:
            log.exception("Backup of %s failed", rel)
            failures.append({"file": rel, "error": str(e)})
            if isinstance(e, OSError) and getattr(e, "winerror", None) in (39, 112):  # disk full
                raise BackupError("The backup drive is full. Free up space or choose a bigger drive.") from e

    with archive.db() as conn:
        photos = conn.execute("SELECT COUNT(*) FROM photos").fetchone()[0]
    when = now_iso()
    info.update(in_progress=False, last_backup_at=when, photos=photos)
    _write_info(root, info)
    summary = {"copied": copied, "failed": len(failures), "photos": photos, "folder": str(root)}
    with archive.db() as conn:
        if not failures:
            archive_settings.put(conn, "last_backup_at", when)
        archive_settings.put(conn, "last_backup_summary", summary)
    ctx.progress(1.0, "Backup complete" if not failures else "Backup finished with problems", force=True)
    return {**summary, "failures": failures[:50]}


def _write_info(root: Path, info: dict[str, Any]) -> None:
    tmp = root / (INFO_NAME + ".tmp")
    tmp.write_text(json.dumps(info, indent=2), encoding="utf-8")
    os.replace(tmp, root / INFO_NAME)


# --- Restore (runs without an open archive, so not a queued job) -------------------


def inspect_backup(chosen: Path) -> dict[str, Any]:
    root = find_backup_root(chosen)
    info = read_info(root)
    if info is None or not (root / "archive.db").is_file():
        raise BackupError("That folder doesn't contain a Family Photo Archive backup.")
    if info.get("format", 1) > FORMAT:
        raise BackupError("That backup was made by a newer version of this app. Please update the app first.")
    return {
        "folder": str(root),
        "last_backup_at": info.get("last_backup_at"),
        "photos": info.get("photos"),
        "complete": not info.get("in_progress", False),
    }


class RestoreTask:
    """One restore at a time, reported through /api/restore."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self.state: dict[str, Any] = {"running": False}

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            return dict(self.state)

    def _set(self, **kw: Any) -> None:
        with self._lock:
            self.state.update(kw)

    def start(self, chosen: Path, dest: Path, on_done: Callable[[Archive], None]) -> None:
        with self._lock:
            if self.state.get("running"):
                raise BackupError("A restore is already in progress.")
        backup = inspect_backup(chosen)
        if dest.exists() and (not dest.is_dir() or any(dest.iterdir())):
            raise BackupError("Please restore into a new or empty folder, so nothing gets overwritten.")
        if _within(dest, Path(backup["folder"])):
            raise BackupError("Please restore to a folder outside the backup.")
        self.state = {"running": True, "progress": 0.0, "message": "Starting…", "error": None,
                      "done": False, "destination": str(dest)}
        threading.Thread(target=self._run, args=(Path(backup["folder"]), dest, on_done),
                         daemon=True, name="restore").start()

    def _run(self, src: Path, dest: Path, on_done: Callable[[Archive], None]) -> None:
        try:
            archive = restore(src, dest, lambda f, m: self._set(progress=f, message=m))
            on_done(archive)
            self._set(running=False, done=True, progress=1.0, message="Restored")
        except Exception as e:
            log.exception("Restore failed")
            self._set(running=False, error=str(e) if isinstance(e, (BackupError, ArchiveError)) else
                      f"The restore didn't finish: {e}")


def restore(src: Path, dest: Path, report: Callable[[float, str | None], None]) -> Archive:
    from .archive import open_existing

    dest.mkdir(parents=True, exist_ok=True)
    files = [(rel, p, p.stat().st_size) for rel, p in _content_files(src)]
    prog = _Progress(report, sum(f[2] for f in files), 0.02, 0.93)
    report(0.01, "Copying the catalogue…")
    staged_db = dest / "archive.db.restoring"
    snapshot_db(src / "archive.db", staged_db)
    for i, (rel, path, _size) in enumerate(files, 1):
        prog.message = f"Copying file {i:,} of {len(files):,}…"
        copy_verified(path, dest / rel, expected_sha(rel), prog.add)

    report(0.96, "Opening the restored archive…")
    conn = sqlite3.connect(staged_db)
    try:
        conn.execute("DELETE FROM jobs")  # the backup's own job list means nothing here
        conn.commit()
    finally:
        conn.close()
    os.replace(staged_db, dest / "archive.db")  # only now does the folder count as an archive
    archive = open_existing(dest)
    with archive.db() as c:
        archive_settings.put(c, "backup_location", str(src.parent if src.name == BACKUP_DIR_NAME else src))
        archive_settings.put(c, "restored_from", {"folder": str(src), "at": now_iso()})
        # The catalogue was copied at the start of that backup, before it
        # recorded finishing; the restored archive is exactly that backup.
        info = read_info(src) or {}
        if info.get("last_backup_at") and not info.get("in_progress"):
            archive_settings.put(c, "last_backup_at", info["last_backup_at"])
    return archive


# --- Integrity check -------------------------------------------------------------


def _hash_file(path: Path, on_bytes: Callable[[int], None]) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while chunk := f.read(CHUNK):
            h.update(chunk)
            on_bytes(len(chunk))
    return h.hexdigest()


def _repair_from_backup(archive: Archive, rel: str, sha: str) -> bool:
    with archive.db() as conn:
        location = archive_settings.get(conn, "backup_location")
    if not location:
        return False
    root = find_backup_root(Path(location))
    info = read_info(root)
    if not info or info.get("archive_id") != archive_settings.archive_id(archive):
        return False
    good = root / rel
    if not good.is_file():
        return False
    target = archive.path(rel)
    try:
        copy_verified(good, target, sha)
        return True
    except (OSError, BackupError):
        log.exception("Repair of %s from backup failed", rel)
        return False


@handler("verify")
def run_verify(ctx: JobContext) -> dict:
    archive = ctx.archive
    ctx.progress(0.01, "Checking the catalogue…", force=True)
    with archive.db() as conn:
        db_ok = conn.execute("PRAGMA quick_check").fetchone()[0] == "ok"
        photos = conn.execute("SELECT id, original_path, original_filename, sha256 FROM photos ORDER BY id").fetchall()
        versions = conn.execute(
            "SELECT d.id, d.photo_id, d.file_path, p.original_filename FROM derivatives d "
            "JOIN photos p ON p.id = d.photo_id WHERE d.trashed_at IS NULL"
        ).fetchall()
    sizes = {}
    for row in photos:
        try:
            sizes[row["id"]] = archive.path(row["original_path"]).stat().st_size
        except OSError:
            sizes[row["id"]] = 0
    prog = _Progress(lambda f, m: ctx.progress(f, m), sum(sizes.values()), 0.02, 0.95)

    problems: list[dict[str, Any]] = []
    repaired = 0
    for i, row in enumerate(photos, 1):
        ctx.raise_if_cancelled()
        prog.message = f"Checking photo {i:,} of {len(photos):,}…"
        rel, sha = row["original_path"], row["sha256"]
        path = archive.path(rel)
        if not path.is_file():
            problem = "missing"
        else:
            problem = None if _hash_file(path, prog.add) == sha else "changed"
        if problem:
            fixed = _repair_from_backup(archive, rel, sha)
            repaired += fixed
            problems.append({"photo_id": row["id"], "filename": row["original_filename"],
                             "problem": problem, "repaired": fixed})
    for v in versions:
        if not archive.path(v["file_path"]).is_file():
            problems.append({"photo_id": v["photo_id"], "filename": v["original_filename"],
                             "problem": "version missing", "repaired": False})

    unresolved = [p for p in problems if not p["repaired"]]
    result = {
        "checked": len(photos),
        "db_ok": db_ok,
        "problems": problems[:200],
        "problem_count": len(problems),
        "repaired": repaired,
        "unresolved": len(unresolved),
        "checked_at": now_iso(),
    }
    with archive.db() as conn:
        archive_settings.put(conn, "last_verify", {k: result[k] for k in
                                                   ("checked", "db_ok", "problem_count", "repaired", "unresolved", "checked_at")})
    ctx.progress(1.0, "Check complete", force=True)
    return result


@handler("rebuild_cache")
def run_rebuild_cache(ctx: JobContext) -> dict:
    """Recreate thumbnails and previews (not kept in backups) ahead of time."""
    from . import imaging, versions

    archive = ctx.archive
    with archive.db() as conn:
        rows = conn.execute("SELECT * FROM photos ORDER BY id").fetchall()
    built = 0
    for i, row in enumerate(rows, 1):
        ctx.raise_if_cancelled()
        ctx.progress(i / max(1, len(rows)), f"Preparing photo {i:,} of {len(rows):,} for viewing…")
        for vid in {versions.ORIGINAL, versions.primary_version(row)}:
            try:
                with archive.db() as conn:
                    if vid == versions.ORIGINAL:
                        thumb = archive.thumb_path(row["sha256"])
                    else:
                        thumb = versions.deriv_thumb_path(archive, vid)
                    if not thumb.exists():
                        versions.display_file(archive, conn, row, vid, "thumb")
                        built += 1
            except (OSError, imaging.UnreadableImageError, versions.VersionNotFound):
                log.exception("Couldn't prepare photo %s for viewing", row["id"])
    return {"built": built}

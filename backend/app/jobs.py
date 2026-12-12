"""Persistent background job queue.

Jobs live in the archive database so they survive restarts: anything left
'running' after a crash or shutdown is re-queued. A single worker thread
runs jobs one at a time (AI work saturates the machine anyway)."""

from __future__ import annotations

import json
import logging
import threading
import time
from datetime import datetime, timezone
from typing import Any, Callable

from .archive import Archive

log = logging.getLogger(__name__)


def utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


class JobCancelled(Exception):
    pass


class JobContext:
    """Handed to job handlers for reporting progress and checking for cancel."""

    def __init__(self, archive: Archive, job_id: int, params: dict[str, Any]):
        self.archive = archive
        self.job_id = job_id
        self.params = params
        self.result: dict[str, Any] | None = None
        self._last_write = 0.0

    def progress(self, fraction: float, message: str | None = None, force: bool = False) -> None:
        now = time.monotonic()
        if not force and now - self._last_write < 0.25:
            return
        self._last_write = now
        with self.archive.db() as conn:
            conn.execute(
                "UPDATE jobs SET progress = ?, message = COALESCE(?, message), result_json = ? "
                "WHERE id = ?",
                (max(0.0, min(1.0, fraction)), message, _dump(self.result), self.job_id),
            )

    def cancelled(self) -> bool:
        with self.archive.db() as conn:
            row = conn.execute(
                "SELECT cancel_requested FROM jobs WHERE id = ?", (self.job_id,)
            ).fetchone()
        return bool(row and row[0])

    def raise_if_cancelled(self) -> None:
        if self.cancelled():
            raise JobCancelled()


Handler = Callable[[JobContext], dict[str, Any] | None]
HANDLERS: dict[str, Handler] = {}

# Long scans that run by themselves in the background. They step aside for any
# other job someone asks for, but not for each other (or they'd take turns forever).
BACKGROUND = ("find_faces", "look_at_places")


def someone_waiting(conn: Any) -> bool:
    """Whether a job someone asked for is queued behind a background scan."""
    marks = ",".join("?" * len(BACKGROUND))
    return conn.execute(f"SELECT 1 FROM jobs WHERE status = 'queued' AND type NOT IN ({marks}) LIMIT 1",
                        BACKGROUND).fetchone() is not None


def handler(job_type: str) -> Callable[[Handler], Handler]:
    def register(fn: Handler) -> Handler:
        HANDLERS[job_type] = fn
        return fn

    return register


def _dump(value: Any) -> str | None:
    return None if value is None else json.dumps(value)


def enqueue(archive: Archive, job_type: str, params: dict[str, Any], photo_id: int | None = None) -> int:
    if job_type not in HANDLERS:
        raise ValueError(f"Unknown job type {job_type!r}")
    with archive.db() as conn:
        cur = conn.execute(
            "INSERT INTO jobs (type, photo_id, params_json) VALUES (?, ?, ?)",
            (job_type, photo_id, json.dumps(params)),
        )
        return int(cur.lastrowid)


def request_cancel(archive: Archive, job_id: int) -> None:
    with archive.db() as conn:
        conn.execute(
            "UPDATE jobs SET status = 'cancelled', finished_at = ? WHERE id = ? AND status = 'queued'",
            (utc_now(), job_id),
        )
        conn.execute(
            "UPDATE jobs SET cancel_requested = 1 WHERE id = ? AND status = 'running'", (job_id,)
        )


def job_to_dict(row) -> dict[str, Any]:
    return {
        "id": row["id"],
        "type": row["type"],
        "photo_id": row["photo_id"],
        "status": row["status"],
        "progress": row["progress"],
        "message": row["message"],
        "result": json.loads(row["result_json"]) if row["result_json"] else None,
        "error": row["error"],
        "cancel_requested": bool(row["cancel_requested"]),
        "created_at": row["created_at"],
        "finished_at": row["finished_at"],
    }


class JobRunner:
    def __init__(self, get_archive: Callable[[], Archive | None]):
        self._get_archive = get_archive
        self._wake = threading.Event()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._recovered: set[str] = set()

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, name="job-runner", daemon=True)
        self._thread.start()

    def stop(self, timeout: float = 10.0) -> None:
        self._stop.set()
        self._wake.set()
        if self._thread:
            self._thread.join(timeout)

    def wake(self) -> None:
        self._wake.set()

    def _loop(self) -> None:
        while not self._stop.is_set():
            try:
                archive = self._get_archive()
                job = self._claim(archive) if archive else None
            except Exception:
                log.exception("Job runner could not read the queue")
                archive, job = None, None
            if job is None:
                self._wake.wait(1.0)
                self._wake.clear()
                continue
            self._run(archive, job)

    def _claim(self, archive: Archive):
        with archive.db() as conn:
            key = str(archive.root)
            if key not in self._recovered:
                conn.execute(
                    "UPDATE jobs SET status = 'queued', cancel_requested = 0 WHERE status = 'running'"
                )
                self._recovered.add(key)
            row = conn.execute(
                "SELECT * FROM jobs WHERE status = 'queued' ORDER BY id LIMIT 1"
            ).fetchone()
            if row is None:
                return None
            conn.execute(
                "UPDATE jobs SET status = 'running', started_at = ?, progress = 0, error = NULL "
                "WHERE id = ?",
                (utc_now(), row["id"]),
            )
            return row

    def _run(self, archive: Archive, row) -> None:
        ctx = JobContext(archive, row["id"], json.loads(row["params_json"] or "{}"))
        fn = HANDLERS.get(row["type"])
        status, error, progress = "done", None, 1.0
        try:
            if fn is None:
                raise RuntimeError(f"This version of the app can't run '{row['type']}' jobs.")
            returned = fn(ctx)
            if returned is not None:
                ctx.result = returned
        except JobCancelled:
            status, progress = "cancelled", None
        except Exception as e:
            log.exception("Job %s (%s) failed", row["id"], row["type"])
            status, error, progress = "failed", str(e) or e.__class__.__name__, None
        with archive.db() as conn:
            conn.execute(
                "UPDATE jobs SET status = ?, error = ?, result_json = ?, finished_at = ?, "
                "progress = COALESCE(?, progress) WHERE id = ?",
                (status, error, _dump(ctx.result), utc_now(), progress, row["id"]),
            )

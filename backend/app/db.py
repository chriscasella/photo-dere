"""SQLite access: one short-lived connection per unit of work, plain SQL,
numbered migrations tracked with PRAGMA user_version."""

from __future__ import annotations

import logging
import re
import sqlite3
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

from .paths import migrations_dir

log = logging.getLogger(__name__)

_MIGRATION_RE = re.compile(r"^(\d{4})_.+\.sql$")


class NewerArchiveError(Exception):
    """The archive was written by a newer version of the app."""


def connect(db_path: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(db_path, timeout=30, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA journal_mode = WAL")
    conn.execute("PRAGMA synchronous = FULL")  # durability over speed: this is a family archive
    return conn


@contextmanager
def session(db_path: Path) -> Iterator[sqlite3.Connection]:
    """Connection that commits on success, rolls back on error, always closes."""
    conn = connect(db_path)
    try:
        yield conn
        conn.commit()
    except BaseException:
        conn.rollback()
        raise
    finally:
        conn.close()


def _migrations() -> list[tuple[int, Path]]:
    found = []
    for path in migrations_dir().iterdir():
        m = _MIGRATION_RE.match(path.name)
        if m:
            found.append((int(m.group(1)), path))
    return sorted(found)


def latest_version() -> int:
    migrations = _migrations()
    return migrations[-1][0] if migrations else 0


def migrate(db_path: Path) -> int:
    """Bring the database up to date. Backs up an existing database before
    changing its schema. Returns the resulting schema version."""
    conn = connect(db_path)
    try:
        current = conn.execute("PRAGMA user_version").fetchone()[0]
        target = latest_version()
        if current > target:
            raise NewerArchiveError(
                "This archive was created by a newer version of Family Photo Archive. "
                "Please update the app to open it."
            )
        pending = [(n, p) for n, p in _migrations() if n > current]
        if not pending:
            return current
        if current > 0:
            backup = db_path.with_name(f"{db_path.stem}.before-v{target}.bak")
            dest = sqlite3.connect(backup)
            try:
                conn.backup(dest)
            finally:
                dest.close()
            log.info("Backed up database to %s before migrating", backup)
        for number, path in pending:
            sql = path.read_text(encoding="utf-8")
            log.info("Applying migration %s", path.name)
            try:
                conn.executescript(f"BEGIN;\n{sql}\nPRAGMA user_version = {number};\nCOMMIT;")
            except Exception:
                conn.rollback()
                raise
        return target
    finally:
        conn.close()

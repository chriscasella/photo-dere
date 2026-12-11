"""An archive is a self-contained folder: database, read-only vault of
originals, derivatives, regenerable caches. Move the folder, keep everything."""

from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Iterator

from . import db

DB_NAME = "archive.db"
SUBDIRS = (
    "originals",
    "derivatives",
    "cache/thumbs",
    "cache/previews",
    "audio",
    "exports",
    "logs",
)
# Files Windows or sync tools may drop into an otherwise empty folder.
_IGNORABLE = {"desktop.ini", "thumbs.db", ".ds_store"}


class ArchiveError(Exception):
    """A problem the user can act on; the message is shown to them as-is."""


@dataclass(frozen=True)
class Archive:
    root: Path

    @property
    def db_path(self) -> Path:
        return self.root / DB_NAME

    def path(self, rel: str) -> Path:
        return self.root / rel

    def thumb_path(self, sha256: str) -> Path:
        return self.root / "cache" / "thumbs" / sha256[:2] / f"{sha256}.webp"

    def preview_path(self, sha256: str) -> Path:
        return self.root / "cache" / "previews" / sha256[:2] / f"{sha256}.webp"

    @contextmanager
    def db(self) -> Iterator[sqlite3.Connection]:
        with db.session(self.db_path) as conn:
            yield conn

    def ensure_layout(self) -> None:
        for sub in SUBDIRS:
            (self.root / sub).mkdir(parents=True, exist_ok=True)


def is_archive(path: Path) -> bool:
    return (path / DB_NAME).is_file()


def open_existing(path: Path) -> Archive:
    """Open an archive that must already exist. Never creates one, so an
    unplugged external drive can't silently turn into an empty new archive."""
    if not is_archive(path):
        raise ArchiveError(
            f"Couldn't find your photo archive at {path}. "
            "If it's on an external drive, plug the drive in and try again."
        )
    archive = Archive(path)
    archive.ensure_layout()
    try:
        db.migrate(archive.db_path)
    except db.NewerArchiveError as e:
        raise ArchiveError(str(e)) from e
    return archive


def open_or_create(path: Path) -> Archive:
    """Open the archive at `path`, or create a new one if the folder is
    missing or empty. Refuses to scatter archive files into a folder that
    already holds other things."""
    if is_archive(path):
        return open_existing(path)
    if path.exists():
        if not path.is_dir():
            raise ArchiveError("That location is a file, not a folder. Please choose a folder.")
        others = [p for p in path.iterdir() if p.name.lower() not in _IGNORABLE]
        if others:
            raise ArchiveError(
                "This folder already has other files in it. Please choose an empty folder, "
                "or a folder that already holds a Family Photo Archive."
            )
    path.mkdir(parents=True, exist_ok=True)
    archive = Archive(path)
    archive.ensure_layout()
    db.migrate(archive.db_path)
    return archive

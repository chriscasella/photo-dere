from __future__ import annotations

import sqlite3

import pytest

from app import db
from app.archive import ArchiveError, open_existing, open_or_create


def test_create_makes_layout_and_schema(tmp_path):
    archive = open_or_create(tmp_path / "New Archive")
    for sub in ("originals", "derivatives", "cache/thumbs", "cache/previews", "audio", "exports"):
        assert (archive.root / sub).is_dir()
    conn = sqlite3.connect(archive.db_path)
    assert conn.execute("PRAGMA user_version").fetchone()[0] == db.latest_version()
    conn.close()


def test_reopen_existing_archive(tmp_path):
    first = open_or_create(tmp_path / "A")
    again = open_or_create(tmp_path / "A")
    assert again.root == first.root


def test_refuses_non_empty_folder(tmp_path):
    folder = tmp_path / "busy"
    folder.mkdir()
    (folder / "taxes.pdf").write_text("x")
    with pytest.raises(ArchiveError, match="already has other files"):
        open_or_create(folder)


def test_ignores_windows_junk_files(tmp_path):
    folder = tmp_path / "almost-empty"
    folder.mkdir()
    (folder / "desktop.ini").write_text("x")
    open_or_create(folder)


def test_open_existing_never_creates(tmp_path):
    missing = tmp_path / "unplugged-drive" / "Family Archive"
    with pytest.raises(ArchiveError, match="plug the drive in"):
        open_existing(missing)
    assert not missing.exists()


def test_newer_archive_is_refused(tmp_path):
    archive = open_or_create(tmp_path / "A")
    conn = sqlite3.connect(archive.db_path)
    conn.execute(f"PRAGMA user_version = {db.latest_version() + 1}")
    conn.close()
    with pytest.raises(ArchiveError, match="newer version"):
        open_existing(archive.root)

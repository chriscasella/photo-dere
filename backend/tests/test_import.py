from __future__ import annotations

from pathlib import Path

from PIL import Image

from app import imaging
from app.importer import import_file, run_import
from app.jobs import JobContext, enqueue

from .conftest import is_readonly


def _run(archive, paths: list[Path]) -> dict:
    job_id = enqueue(archive, "import", {"paths": [str(p) for p in paths]})
    return run_import(JobContext(archive, job_id, {"paths": [str(p) for p in paths]}))


def _photos(archive):
    with archive.db() as conn:
        return conn.execute("SELECT * FROM photos ORDER BY id").fetchall()


def test_import_folder(archive, scans):
    before = {p: p.read_bytes() for p in scans.rglob("*") if p.is_file()}

    stats = _run(archive, [scans])

    assert stats["found"] == 8  # notes.txt skipped
    assert stats["imported"] == 6
    assert stats["duplicates"] == 1
    assert stats["failed"] == 1
    assert stats["failures"][0]["path"].endswith("broken.jpg")

    # Sources untouched.
    assert {p: p.read_bytes() for p in scans.rglob("*") if p.is_file()} == before

    rows = _photos(archive)
    assert len(rows) == 6
    for row in rows:
        vault_file = archive.path(row["original_path"])
        assert vault_file.name == f"{row['sha256']}{Path(row['original_filename']).suffix.lower()}"
        assert imaging.sha256_file(vault_file) == row["sha256"]
        assert is_readonly(vault_file)
        assert archive.thumb_path(row["sha256"]).exists()
        assert archive.preview_path(row["sha256"]).exists()

    by_name = {r["original_filename"]: r for r in rows}
    assert (by_name["rotated.jpg"]["width"], by_name["rotated.jpg"]["height"]) == (300, 400)
    assert (by_name["grey16.tif"]["width"], by_name["grey16.tif"]["height"]) == (300, 500)
    assert by_name["grey16.tif"]["source_folder"].endswith("Box 1")

    # Broken file left nothing behind in the vault.
    vault_files = [p for p in archive.path("originals").rglob("*") if p.is_file()]
    assert len([p for p in vault_files if p.suffix != ".xmp"]) == 6
    assert len([p for p in vault_files if p.suffix == ".xmp"]) == 6


def test_reimport_is_all_duplicates(archive, scans):
    _run(archive, [scans])
    stats = _run(archive, [scans])
    assert stats["imported"] == 0
    assert stats["duplicates"] == 7
    assert len(_photos(archive)) == 6


def test_preview_is_upright_and_bounded(archive, tmp_path):
    big = tmp_path / "big.jpg"
    Image.new("RGB", (5000, 3000), (120, 90, 60)).save(big)
    assert import_file(archive, big) == "imported"
    sha = _photos(archive)[0]["sha256"]
    with Image.open(archive.preview_path(sha)) as p:
        assert max(p.size) == imaging.PREVIEW_SIZE
    with Image.open(archive.thumb_path(sha)) as t:
        assert max(t.size) == imaging.THUMB_SIZE


def test_interrupted_import_recovers(archive, scans):
    """A vault file with no database row (crash mid-import) is adopted, not duplicated."""
    src = scans / "a.jpg"
    sha = imaging.sha256_file(src)
    leftover = archive.path(f"originals/{sha[:2]}/{sha}.jpg")
    leftover.parent.mkdir(parents=True, exist_ok=True)
    leftover.write_bytes(src.read_bytes())

    assert import_file(archive, src) == "imported"
    assert len(_photos(archive)) == 1


def test_never_imports_from_inside_archive(archive, scans):
    _run(archive, [scans])
    stats = _run(archive, [archive.root])
    assert stats["found"] == 0

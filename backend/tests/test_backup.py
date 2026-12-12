from __future__ import annotations

import io
import json
import os
import sqlite3
from contextlib import closing
import stat
import time
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from app import export, imaging, jpegmeta, xmp

H = {"X-Photo-Archive": "1"}


def _wait(client, job_id, timeout=60):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        job = next(j for j in client.get("/api/jobs").json()["jobs"] if j["id"] == job_id)
        if job["status"] not in ("queued", "running"):
            return job
        time.sleep(0.05)
    raise AssertionError("job did not finish")


@pytest.fixture
def client(tmp_path, scans):
    from app.main import app
    from app.state import state

    with TestClient(app) as c:
        assert c.post("/api/archive", json={"path": str(tmp_path / "Family Archive")}, headers=H).status_code == 200
        job = _wait(c, c.post("/api/imports", json={"paths": [str(scans)]}, headers=H).json()["job_id"])
        assert job["status"] == "done", job
        c.archive = state.archive
        c.tmp = tmp_path
        yield c


def _originals(root: Path) -> list[Path]:
    return sorted(p for p in (root / "originals").rglob("*") if p.is_file() and p.suffix != ".xmp")


def _backup(client, location=None):
    body = {"location": str(location)} if location is not None else {}
    r = client.post("/api/backup", json=body, headers=H)
    assert r.status_code == 200, r.text
    return _wait(client, r.json()["job_id"])


def _make_writable(p: Path) -> None:
    os.chmod(p, stat.S_IREAD | stat.S_IWRITE)


# --- Backup --------------------------------------------------------------------


def test_backup_copies_everything_and_is_incremental(client):
    drive = client.tmp / "USB"
    drive.mkdir()
    assert client.get("/api/backup").json()["last_backup_at"] is None

    job = _backup(client, drive)
    assert job["status"] == "done", job
    root = drive / "Family Photo Archive Backup"
    info = json.loads((root / "backup-info.json").read_text())
    assert info["in_progress"] is False and info["photos"] == job["result"]["photos"]

    src_originals = _originals(client.archive.root)
    copies = _originals(root)
    assert [p.name for p in copies] == [p.name for p in src_originals]
    for p in copies:
        assert imaging.sha256_file(p) == p.stem  # every copy matches its fingerprint
        assert not os.access(p, os.W_OK)  # and is read-only like the vault
    assert not (root / "cache").exists()
    with closing(sqlite3.connect(root / "archive.db")) as conn:
        assert conn.execute("SELECT COUNT(*) FROM photos").fetchone()[0] == info["photos"]

    st = client.get("/api/backup").json()
    assert st["days_since"] == 0 and st["available"] and st["location"] == str(drive)

    # Nothing changed: nothing copied. A details change rewrites one sidecar.
    assert _backup(client)["result"]["copied"] == 0
    time.sleep(1.1)  # file times have 1s resolution on some drives
    client.patch("/api/photos/1", json={"title": "Lake house"}, headers=H)
    job = _backup(client)
    assert job["result"]["copied"] == 1
    with closing(sqlite3.connect(root / "archive.db")) as conn:
        assert conn.execute("SELECT title FROM photos WHERE id = 1").fetchone()[0] == "Lake house"


def test_backup_refuses_unsafe_locations(client, tmp_path):
    assert client.post("/api/backup", json={"location": str(client.archive.root / "exports")}, headers=H).status_code == 400
    assert client.post("/api/backup", json={"location": str(tmp_path / "unplugged")}, headers=H).status_code == 400
    assert client.post("/api/backup", json={}, headers=H).status_code == 400  # no location yet

    other = tmp_path / "Other" / "Family Photo Archive Backup"
    other.mkdir(parents=True)
    (other / "backup-info.json").write_text(json.dumps({"archive_id": "someone-else"}))
    r = client.post("/api/backup", json={"location": str(other.parent)}, headers=H)
    assert r.status_code == 400 and "different photo archive" in r.json()["detail"]


def test_damaged_original_is_not_backed_up(client):
    victim = _originals(client.archive.root)[0]
    _make_writable(victim)
    with open(victim, "r+b") as f:
        f.seek(100)
        f.write(b"\x00\x01\x02")
    drive = client.tmp / "USB"
    drive.mkdir()
    job = _backup(client, drive)
    assert job["status"] == "done"
    assert job["result"]["failed"] == 1 and "fingerprint" in job["result"]["failures"][0]["error"]
    assert not (drive / "Family Photo Archive Backup" / victim.relative_to(client.archive.root)).exists()
    assert client.get("/api/backup").json()["last_backup_at"] is None  # not counted as a good backup


# --- Restore -----------------------------------------------------------------------


def _wait_restore(client, timeout=60):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        s = client.get("/api/restore").json()
        if not s["running"]:
            return s
        time.sleep(0.05)
    raise AssertionError("restore did not finish")


def test_restore_round_trip(client, tmp_path):
    client.patch("/api/photos/1", json={"title": "Lake house", "people": ["Joe"]}, headers=H)
    drive = tmp_path / "USB"
    drive.mkdir()
    _backup(client, drive)
    titles = {p["id"]: p["title"] for p in client.get("/api/photos").json()["photos"]}

    r = client.get("/api/restore/inspect", params={"path": str(drive)})
    assert r.status_code == 200 and r.json()["complete"] and r.json()["photos"] == len(titles)
    assert client.get("/api/restore/inspect", params={"path": str(tmp_path)}).status_code == 400

    occupied = tmp_path / "occupied"
    occupied.mkdir()
    (occupied / "notes.txt").write_text("x")
    assert client.post("/api/restore", json={"backup": str(drive), "destination": str(occupied)}, headers=H).status_code == 400

    dest = tmp_path / "Restored Archive"
    r = client.post("/api/restore", json={"backup": str(drive), "destination": str(dest)}, headers=H)
    assert r.status_code == 200, r.text
    s = _wait_restore(client)
    assert s["done"] and not s["error"], s

    assert client.get("/api/state").json()["archive"]["root"] == str(dest)
    assert {p["id"]: p["title"] for p in client.get("/api/photos").json()["photos"]} == titles
    assert client.get("/api/photos/1").json()["people"] == ["Joe"]
    for p in _originals(dest):
        assert imaging.sha256_file(p) == p.stem and not os.access(p, os.W_OK)
    # Thumbnails come back (rebuilt by a background job, or on demand).
    assert client.get("/api/photos/1/thumb").status_code == 200
    jobs = client.get("/api/jobs").json()["jobs"]
    assert [j["type"] for j in jobs] == ["rebuild_cache"]  # the backup's own job list was cleared
    _wait(client, jobs[0]["id"])
    # Future backups go back to the same drive, and it's recognised as this archive's.
    st = client.get("/api/backup").json()
    assert st["location"] == str(drive) and st["days_since"] == 0
    assert _backup(client)["status"] == "done"


# --- Integrity check ----------------------------------------------------------------


def test_verify_finds_and_repairs_damage(client, tmp_path):
    job = _wait(client, client.post("/api/verify", headers=H).json()["job_id"])
    assert job["result"]["problem_count"] == 0 and job["result"]["db_ok"]

    drive = tmp_path / "USB"
    drive.mkdir()
    _backup(client, drive)
    changed, gone = _originals(client.archive.root)[:2]
    _make_writable(changed)
    changed.write_bytes(changed.read_bytes()[:-10])
    _make_writable(gone)
    gone.unlink()

    job = _wait(client, client.post("/api/verify", headers=H).json()["job_id"])
    r = job["result"]
    assert {p["problem"] for p in r["problems"]} == {"changed", "missing"}
    assert r["repaired"] == 2 and r["unresolved"] == 0
    for p in (changed, gone):
        assert imaging.sha256_file(p) == p.stem and not os.access(p, os.W_OK)
    assert client.get("/api/backup").json()["last_verify"]["repaired"] == 2


def test_verify_without_backup_reports_unresolved(client):
    victim = _originals(client.archive.root)[0]
    _make_writable(victim)
    victim.unlink()
    r = _wait(client, client.post("/api/verify", headers=H).json()["job_id"])["result"]
    assert r["unresolved"] == 1 and r["problems"][0]["problem"] == "missing"


# --- Export --------------------------------------------------------------------------


@pytest.mark.parametrize("text,expected", [
    ("June 12, 1952", "1952-06-12"), ("June 1952", "1952-06"), ("summer 1954", "1954"),
    ("1950s", "1950s"), ("circa 1948", "c1948"), ("1950-1955", "1950-1955"), ("", ""),
])
def test_date_prefix(text, expected):
    assert export.date_prefix(text) == expected


def test_file_names_are_readable_and_safe(tmp_path):
    photo = {"title": 'Lake house: "the big one"?', "fuzzy_date_display": "June 1952", "original_filename": "x.tif"}
    assert export.file_stem(photo, ["Grandma", "Joe"], None) == "1952-06 Lake house the big one - Grandma and Joe"
    assert export.file_stem({"original_filename": "scan_001.tif"}, ["A", "B", "C", "D"], "colorize") == \
        "scan_001 - A, B and others (AI colorized)"
    assert export.file_stem({"title": "CON"}, [], None) == "CON photo"
    (tmp_path / "a.jpg").write_bytes(b"x")
    assert export.unique_path(tmp_path, "a").name == "a (2).jpg"


def _sos(data: bytes) -> bytes:
    """Everything from the image data on (unchanged by metadata edits)."""
    for marker, start, end in jpegmeta._segments(data):
        if end is None:
            return data[start:]
    raise AssertionError


def test_export_embeds_details(client, tmp_path):
    photos = {p["filename"]: p["id"] for p in client.get("/api/photos").json()["photos"]}
    jpg_id, tif_id = photos["a.jpg"], photos["grey16.tif"]
    client.patch(f"/api/photos/{jpg_id}", json={
        "title": "Lake house", "date_text": "June 12, 1952", "people": ["Grandma", "Joe"],
        "tags": ["summer"], "description": "Zoë's first swim", "location": "Lake Erie",
    }, headers=H)
    client.patch(f"/api/photos/{tif_id}", json={"date_text": "1950s"}, headers=H)

    out = tmp_path / "USB" / "For cousins"
    r = client.post("/api/exports", json={"photo_ids": [jpg_id, tif_id], "folder": str(out)}, headers=H)
    job = _wait(client, r.json()["job_id"])
    assert job["status"] == "done" and job["result"]["exported"] == 2, job
    names = sorted(p.name for p in out.iterdir())
    assert names == ["1950s grey16.jpg", "1952-06-12 Lake house - Grandma and Joe.jpg"]

    exported = out / "1952-06-12 Lake house - Grandma and Joe.jpg"
    with client.archive.db() as conn:
        original = client.archive.path(conn.execute("SELECT original_path FROM photos WHERE id = ?", (jpg_id,)).fetchone()[0])
    assert _sos(exported.read_bytes()) == _sos(original.read_bytes())  # not re-compressed

    with Image.open(exported) as im:
        ex = im.getexif()
        assert ex[export.XP_TITLE].decode("utf-16-le").rstrip("\x00") == "Lake house"
        assert ex[export.XP_COMMENT].decode("utf-16-le").rstrip("\x00") == "Zoë's first swim"
        assert ex[export.XP_KEYWORDS].decode("utf-16-le").rstrip("\x00") == "Grandma;Joe;summer"
        assert ex.get_ifd(export.EXIF_IFD)[export.DATE_TAKEN] == "1952:06:12 00:00:00"
    root = ET.fromstring(jpegmeta.read_xmp(exported))
    assert root.find(".//dc:title/rdf:Alt/rdf:li", xmp.NS).text == "Lake house"
    assert [li.text for li in root.findall(".//Iptc4xmpExt:PersonInImage/rdf:Bag/rdf:li", xmp.NS)] == ["Grandma", "Joe"]

    # The 16-bit TIFF became an ordinary JPEG; a decade isn't turned into a fake "date taken".
    with Image.open(out / "1950s grey16.jpg") as im:
        assert im.format == "JPEG" and im.mode in ("RGB", "L")
        assert export.DATE_TAKEN not in im.getexif().get_ifd(export.EXIF_IFD)

    # Exporting again never overwrites.
    job = _wait(client, client.post("/api/exports", json={"photo_ids": [jpg_id], "folder": str(out)}, headers=H).json()["job_id"])
    assert (out / "1952-06-12 Lake house - Grandma and Joe (2).jpg").exists()


def test_export_labels_ai_versions(client, tmp_path):
    from app import versions

    pid = client.get("/api/photos").json()["photos"][0]["id"]
    with client.archive.db() as conn:
        photo = conn.execute("SELECT * FROM photos WHERE id = ?", (pid,)).fetchone()
    img = Image.new("RGB", (64, 48), (200, 120, 60))
    vid = versions.save_derivative(client.archive, photo, 0, img, "colorize", {"model": "x"},
                                   model_name="DDColor (artistic)", model_version="1.0")
    out = tmp_path / "out"
    _wait(client, client.post("/api/exports", json={"photo_ids": [pid], "folder": str(out)}, headers=H).json()["job_id"])
    _wait(client, client.post("/api/exports", json={"photo_ids": [pid], "folder": str(out), "version": "original"},
                              headers=H).json()["job_id"])
    names = sorted(p.name for p in out.iterdir())
    assert len(names) == 2
    ai = next(out / n for n in names if "(AI colorized)" in n)
    plain = next(out / n for n in names if "(AI" not in n)
    with Image.open(ai) as im:
        assert im.size == (64, 48)
        comment = im.getexif()[export.XP_COMMENT].decode("utf-16-le")
        assert "colorized by a computer" in comment and "DDColor" in comment
    assert ET.fromstring(jpegmeta.read_xmp(ai)).find(".//fpa:AIGenerated", xmp.NS).text == "True"
    with Image.open(plain) as im:
        assert im.size != (64, 48)
    assert vid


def test_export_defaults_to_archive_exports_folder(client):
    r = client.post("/api/exports", json={"photo_ids": [1]}, headers=H).json()
    _wait(client, r["job_id"])
    folder = Path(r["folder"])
    assert folder.parent == client.archive.path("exports") and len(list(folder.iterdir())) == 1
    assert client.post("/api/exports", json={"photo_ids": [1], "folder": str(client.archive.path("originals"))},
                       headers=H).status_code == 400


def test_exif_splice_keeps_image(tmp_path):
    buf = io.BytesIO()
    Image.new("RGB", (32, 32), "red").save(buf, "JPEG")
    data = buf.getvalue()
    e = Image.Exif()
    e[export.XP_TITLE] = export._xp("Hi")
    out = jpegmeta.with_exif(jpegmeta.with_exif(data, e.tobytes()), e.tobytes())
    assert _sos(out) == _sos(data)
    with Image.open(io.BytesIO(out)) as im:
        assert im.getexif()[export.XP_TITLE].decode("utf-16-le").rstrip("\x00") == "Hi"

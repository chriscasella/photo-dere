from __future__ import annotations

import sqlite3
import time
from contextlib import closing

import pytest
from fastapi.testclient import TestClient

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
        c.scans = scans
        yield c


def _ids(client, **params):
    return [p["id"] for p in client.get("/api/photos", params=params).json()["photos"]]


def _row(client, pid):
    with closing(sqlite3.connect(client.archive.db_path)) as conn:
        conn.row_factory = sqlite3.Row
        return conn.execute("SELECT * FROM photos WHERE id = ?", (pid,)).fetchone()


def test_delete_hides_and_put_back_restores(client):
    before = _ids(client)
    pid = before[0]
    original = client.archive.path(_row(client, pid)["original_path"])
    client.patch(f"/api/photos/{pid}", json={"title": "Grandpa's car", "people": ["Jack"]}, headers=H)

    assert client.post("/api/photos/delete", json={"ids": [pid]}, headers=H).json() == {"count": 1}
    assert pid not in _ids(client)
    assert _ids(client, trashed=True) == [pid]
    facets = client.get("/api/facets").json()
    assert facets["trashed"] == 1 and facets["total"] == len(before) - 1
    assert facets["people"] == []  # deleted photos don't count toward filters
    assert client.get("/api/state").json()["archive"]["photo_count"] == len(before) - 1
    assert original.exists()  # nothing removed from disk yet

    assert client.post("/api/photos/put-back", json={"ids": [pid]}, headers=H).json() == {"count": 1}
    assert _ids(client) == before
    assert client.get(f"/api/photos/{pid}").json()["title"] == "Grandpa's car"
    assert client.get("/api/facets").json()["trashed"] == 0


def test_delete_needs_the_safety_header(client):
    pid = _ids(client)[0]
    assert client.post("/api/photos/delete", json={"ids": [pid]}).status_code == 403
    assert pid in _ids(client)


def test_adding_a_deleted_photo_again_brings_it_back(client):
    pid = _ids(client)[0]
    name = _row(client, pid)["original_filename"]
    client.patch(f"/api/photos/{pid}", json={"title": "Kept"}, headers=H)
    client.post("/api/photos/delete", json={"ids": [pid]}, headers=H)

    job = _wait(client, client.post("/api/imports", json={"paths": [str(client.scans / name)]}, headers=H).json()["job_id"])
    assert job["result"]["imported"] == 1
    assert pid in _ids(client)
    assert client.get(f"/api/photos/{pid}").json()["title"] == "Kept"


def test_delete_forever_only_works_from_recently_deleted(client):
    pid = _ids(client)[0]
    assert client.post("/api/photos/delete-forever", json={"ids": [pid]}, headers=H).json() == {"count": 0}
    assert _row(client, pid) is not None
    assert client.archive.path(_row(client, pid)["original_path"]).exists()


def test_delete_forever_removes_files_and_versions(client):
    keep, pid = _ids(client)[:2]
    client.patch(f"/api/photos/{pid}", json={"title": "Gone", "people": ["Aunt May"], "tags": ["beach"]}, headers=H)
    job = _wait(client, client.post(f"/api/photos/{pid}/edits", json={"base": 0, "params": {"rotate": 90}},
                                    headers=H).json()["job_id"])
    vid = job["result"]["version_id"]
    assert client.get(f"/api/photos/{pid}/versions/{vid}/preview").status_code == 200

    row = _row(client, pid)
    a = client.archive
    with closing(sqlite3.connect(a.db_path)) as conn:
        deriv_file = a.path(conn.execute("SELECT file_path FROM derivatives WHERE id = ?", (vid,)).fetchone()[0])
    from app import versions, xmp
    files = [
        a.path(row["original_path"]),
        xmp.sidecar_path(a, row["original_path"]),
        a.preview_path(row["sha256"]),
        a.thumb_path(row["sha256"]),
        deriv_file,
        versions.deriv_preview_path(a, vid),
    ]
    assert all(f.exists() for f in files), [f for f in files if not f.exists()]

    client.post("/api/photos/delete", json={"ids": [pid]}, headers=H)
    assert client.post("/api/photos/delete-forever", json={"ids": [pid]}, headers=H).json() == {"count": 1}

    assert not [f for f in files if f.exists()]
    assert _row(client, pid) is None
    with closing(sqlite3.connect(a.db_path)) as conn:
        assert conn.execute("SELECT COUNT(*) FROM derivatives WHERE photo_id = ?", (pid,)).fetchone()[0] == 0
        assert conn.execute("SELECT COUNT(*) FROM photos_fts WHERE rowid = ?", (pid,)).fetchone()[0] == 0
    assert client.get("/api/photos", params={"q": "Gone"}).json()["photos"] == []
    assert client.get(f"/api/photos/{pid}").status_code == 404
    assert _ids(client, trashed=True) == []
    # Other photos are untouched.
    assert keep in _ids(client)
    assert a.path(_row(client, keep)["original_path"]).exists()

    # It can be added again from the scan folder as a new photo.
    job = _wait(client, client.post("/api/imports", json={"paths": [str(client.scans / row["original_filename"])]},
                                    headers=H).json()["job_id"])
    assert job["result"]["imported"] == 1
    assert a.path(row["original_path"]).exists()


def test_backup_still_has_a_photo_deleted_forever(client, tmp_path):
    usb = tmp_path / "usb"
    usb.mkdir()
    job = _wait(client, client.post("/api/backup", json={"location": str(usb)}, headers=H).json()["job_id"])
    assert job["status"] == "done", job
    pid = _ids(client)[0]
    rel = _row(client, pid)["original_path"]
    client.post("/api/photos/delete", json={"ids": [pid]}, headers=H)
    client.post("/api/photos/delete-forever", json={"ids": [pid]}, headers=H)

    job = _wait(client, client.post("/api/backup", json={}, headers=H).json()["job_id"])
    assert job["status"] == "done", job
    assert (usb / "Family Photo Archive Backup" / rel).exists()
    # And the archive still checks out clean afterwards.
    job = _wait(client, client.post("/api/verify", headers=H).json()["job_id"])
    assert job["status"] == "done" and not job["result"].get("damaged"), job

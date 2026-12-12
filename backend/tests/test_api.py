from __future__ import annotations

import time

import pytest
from fastapi.testclient import TestClient

H = {"X-Photo-Archive": "1"}


@pytest.fixture
def client():
    from app.main import app

    with TestClient(app) as c:
        yield c


def _wait_for_jobs(client, timeout=30):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        jobs = client.get("/api/jobs").json()["jobs"]
        if jobs and all(j["status"] not in ("queued", "running") for j in jobs):
            # Imports start a look at the new photos for place hints; that's tested elsewhere.
            return [j for j in jobs if j["type"] != "look_at_places"]
        time.sleep(0.1)
    raise AssertionError("jobs did not finish")


def test_full_flow(client, tmp_path, scans):
    state = client.get("/api/state").json()
    assert state["archive"] is None

    root = tmp_path / "Family Archive"
    state = client.post("/api/archive", json={"path": str(root)}, headers=H).json()
    assert state["archive"]["root"] == str(root)

    r = client.post("/api/imports", json={"paths": [str(scans)]}, headers=H)
    assert r.status_code == 200, r.text
    (job,) = _wait_for_jobs(client)
    assert job["status"] == "done"
    assert job["result"]["imported"] == 6

    photos = client.get("/api/photos").json()["photos"]
    assert len(photos) == 6
    thumb = client.get(f"/api/photos/{photos[0]['id']}/thumb")
    assert thumb.status_code == 200
    assert thumb.headers["content-type"] == "image/webp"
    assert "immutable" in thumb.headers["cache-control"]

    client.post(f"/api/jobs/{job['id']}/dismiss", headers=H)
    assert [j["type"] for j in client.get("/api/jobs").json()["jobs"]] == ["look_at_places"]
    assert client.get("/api/state").json()["archive"]["photo_count"] == 6


def test_archive_remembered_across_restart(tmp_path):
    from app.main import app

    root = tmp_path / "Family Archive"
    with TestClient(app) as c:
        c.post("/api/archive", json={"path": str(root)}, headers=H)
    with TestClient(app) as c:
        assert c.get("/api/state").json()["archive"]["root"] == str(root)


def test_missing_archive_reported_not_recreated(tmp_path):
    from app import config
    from app.main import app

    gone = tmp_path / "E-drive" / "Family Archive"
    config.update(archive_root=str(gone))
    with TestClient(app) as c:
        state = c.get("/api/state").json()
    assert state["archive"] is None
    assert "plug the drive in" in state["archive_error"]
    assert not gone.exists()


def test_rejects_relative_and_busy_paths(client, tmp_path):
    r = client.post("/api/archive", json={"path": "relative/folder"}, headers=H)
    assert r.status_code == 400
    busy = tmp_path / "busy"
    busy.mkdir()
    (busy / "x.txt").write_text("x")
    r = client.post("/api/archive", json={"path": str(busy)}, headers=H)
    assert r.status_code == 400
    assert "other files" in r.json()["detail"]


def test_mutations_require_header(client, tmp_path):
    r = client.post("/api/archive", json={"path": str(tmp_path / "A")})
    assert r.status_code == 403


def test_foreign_host_rejected(client):
    r = client.get("/api/state", headers={"Host": "evil.example.com"})
    assert r.status_code == 400

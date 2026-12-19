from __future__ import annotations

import time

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
        yield c


def _ids(client, **params):
    return [p["id"] for p in client.get("/api/photos", params=params).json()["photos"]]


def test_create_add_remove_and_filter(client):
    ids = _ids(client)
    r = client.post("/api/albums", json={"name": "  Lake   house ", "photo_ids": ids[:3]}, headers=H)
    assert r.status_code == 200, r.text
    album = r.json()
    assert album["name"] == "Lake house"
    assert album["count"] == 3
    assert album["cover"]["id"] in ids[:3]
    assert album["shared_with"] == []

    assert sorted(_ids(client, album=album["id"])) == sorted(ids[:3])

    r = client.post(f"/api/albums/{album['id']}/photos", json={"add": [ids[3], ids[0]], "remove": [ids[1]]}, headers=H)
    assert r.json()["added"] == 1 and r.json()["removed"] == 1
    assert sorted(_ids(client, album=album["id"])) == sorted([ids[0], ids[2], ids[3]])

    detail = client.get(f"/api/photos/{ids[0]}").json()
    assert detail["albums"] == [{"id": album["id"], "name": "Lake house"}]


def test_cover_rename_delete_keeps_photos(client):
    ids = _ids(client)
    album = client.post("/api/albums", json={"name": "Wedding", "photo_ids": ids[:2]}, headers=H).json()

    bad = client.patch(f"/api/albums/{album['id']}", json={"cover_photo_id": ids[4]}, headers=H)
    assert bad.status_code == 400
    r = client.patch(f"/api/albums/{album['id']}", json={"cover_photo_id": ids[1], "name": "The wedding"}, headers=H)
    assert r.json()["cover"]["id"] == ids[1]
    assert r.json()["name"] == "The wedding"
    assert client.patch(f"/api/albums/{album['id']}", json={"name": "  "}, headers=H).status_code == 400

    assert client.delete(f"/api/albums/{album['id']}", headers=H).status_code == 200
    assert client.get("/api/albums").json()["albums"] == []
    assert _ids(client) == ids
    assert client.get(f"/api/albums/{album['id']}").status_code == 404


def test_deleted_photos_hidden_but_come_back(client):
    ids = _ids(client)
    album = client.post("/api/albums", json={"name": "Box 1", "photo_ids": ids[:2]}, headers=H).json()
    client.patch(f"/api/albums/{album['id']}", json={"cover_photo_id": ids[0]}, headers=H)

    client.post("/api/photos/delete", json={"ids": [ids[0]]}, headers=H)
    a = client.get(f"/api/albums/{album['id']}").json()
    assert a["count"] == 1 and a["cover"]["id"] == ids[1]
    assert _ids(client, album=album["id"]) == [ids[1]]

    client.post("/api/photos/put-back", json={"ids": [ids[0]]}, headers=H)
    a = client.get(f"/api/albums/{album['id']}").json()
    assert a["count"] == 2 and a["cover"]["id"] == ids[0]

    client.post("/api/photos/delete", json={"ids": [ids[0]]}, headers=H)
    client.post("/api/photos/delete-forever", json={"ids": [ids[0]]}, headers=H)
    assert client.get(f"/api/albums/{album['id']}").json()["count"] == 1


def test_people(client):
    album = client.post("/api/albums", json={"name": "Reunion"}, headers=H).json()
    r = client.put(f"/api/albums/{album['id']}/people", headers=H, json={"people": [
        {"email": " Ruth@Example.com ", "name": "Aunt  Ruth"},
        {"email": "joe@example.com"},
        {"email": "ruth@example.com", "name": ""},
    ]})
    assert r.status_code == 200, r.text
    assert r.json()["shared_with"] == [
        {"email": "joe@example.com", "name": "", "role": "viewer"},
        {"email": "ruth@example.com", "name": "Aunt Ruth", "role": "viewer"},
    ]
    assert r.json()["people"] == 2

    bad = client.put(f"/api/albums/{album['id']}/people", headers=H, json={"people": [{"email": "not an email"}]})
    assert bad.status_code == 400
    assert "doesn't look like an email" in bad.json()["detail"]
    assert len(client.get(f"/api/albums/{album['id']}").json()["shared_with"]) == 2  # unchanged

    known = client.get("/api/albums-people").json()["people"]
    assert {p["email"] for p in known} == {"joe@example.com", "ruth@example.com"}

"""Editors' changes on the family website, synced into the archive."""

from __future__ import annotations

import json

import pytest

from tests.test_share_publish import H, _album, _connect, _ids, _wait, client, fake  # noqa: F401  (fixtures)


@pytest.fixture
def site(client, fake):
    """A website with one album, which Aunt Amy can edit."""
    _connect(client, fake)
    ids = _ids(client)
    lake = _album(client, "Lake house", ids[:3], [{"email": "amy@example.com", "name": "Aunt Amy", "role": "editor"},
                                                   {"email": "bob@example.com"}])
    client.patch(f"/api/photos/{ids[0]}", json={"title": "Dock", "date_text": "1958", "people": ["Joe"],
                                                "location": "Lake George"}, headers=H)
    assert _wait(client, client.post(f"/api/albums/{lake}/publish", json={}, headers=H).json()["job_id"])["status"] == "done"
    (slug,) = fake.acl()
    (db,) = fake.databases.values()
    with client.archive.db() as conn:
        uuids = [conn.execute("SELECT uuid FROM photos WHERE id = ?", (i,)).fetchone()[0] for i in ids[:3]]

    # Record when the website's changes are cleared, next to when it's deployed.
    route = fake.route

    def recording(method, path, full, data, body, headers):
        if data and str(data.get("sql", "")).startswith("DELETE FROM edits"):
            fake.events.append("clear-edits")
        return route(method, path, full, data, body, headers)

    fake.route = recording

    class Site:
        pass

    s = Site()
    s.ids, s.uuids, s.slug, s.db, s.album = ids[:3], uuids, slug, db, lake
    n = iter(range(1, 10_000))

    def add(photo, field, value="", base="", email="amy@example.com", id=None):
        db.execute("INSERT INTO edits (id, album, photo, field, value, base, email, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                   (id or next(n), slug, photo, field, value if isinstance(value, str) else json.dumps(value),
                    base if isinstance(base, str) else json.dumps(base), email, "2026-12-14T10:00:00Z"))
        db.commit()

    s.add = add
    return s


def _sync(client):
    job = _wait(client, client.post("/api/share/sync", headers=H).json()["job_id"])
    assert job["status"] == "done", job
    return job["result"]


def _photo(client, pid):
    return client.get(f"/api/photos/{pid}").json()


def test_changes_go_into_the_archive_credited_to_the_editor(client, fake, site):
    a, b, c = site.uuids
    site.add(a, "title", "On the dock", "Dock")
    site.add(a, "title", "Grandpa on the dock", "On the dock")  # a second change, made on top of the first
    site.add(a, "description", "We swam every day.", "")
    site.add(a, "date_text", "summer 1957", "1958")
    site.add(a, "people_add", "Aunt Rose")
    site.add(a, "people_remove", "joe")
    site.add(b, "place", {"name": "The cabin", "lat": 43.4183, "lon": -73.7116, "precision": "exact"},
             {"name": "", "lat": None, "lon": None})
    site.add(c, "remove_from_album")
    events_before = len(fake.events)

    result = _sync(client)
    assert result["applied"] == 8 and result["conflicts"] == 0 and result["published"]

    p = _photo(client, site.ids[0])
    assert p["title"] == "Grandpa on the dock"
    assert p["description"] == "We swam every day."
    assert p["date_text"] == "Summer 1957"
    assert p["people"] == ["Aunt Rose"]
    q = _photo(client, site.ids[1])
    assert q["location"] == "The cabin"
    assert q["place"] == {"lat": 43.4183, "lon": -73.7116, "precision": "exact"}
    # Taken out of the album, but still in the archive.
    assert client.get(f"/api/albums/{site.album}").json()["count"] == 2
    assert _photo(client, site.ids[2])["id"] == site.ids[2]

    # In the undo history, credited to the editor, and undone like any change.
    last = client.get("/api/history/last").json()["last"]
    assert "changed on the website by Aunt Amy" in last["summary"] and last["by"] == "Aunt Amy"
    with client.archive.db() as conn:
        batches = {r[0] for r in conn.execute("SELECT DISTINCT batch_id FROM metadata_history WHERE batch_id LIKE 'web:%'")}
    assert len(batches) == 1 and next(iter(batches)).startswith("web:amy@example.com:")

    # In the sidecar next to the original.
    with client.archive.db() as conn:
        rel = conn.execute("SELECT original_path FROM photos WHERE id = ?", (site.ids[1],)).fetchone()[0]
    assert "The cabin" in client.archive.path(rel).with_suffix(".xmp").read_text(encoding="utf-8")

    # One editor's changes in one sync undo together.
    assert client.post("/api/history/undo", headers=H).status_code == 200
    assert _photo(client, site.ids[0])["title"] == "Dock"
    assert _photo(client, site.ids[1])["location"] == ""

    # The website got the changes first, and only then were they cleared from it.
    new = fake.events[events_before:]
    assert "deploy" in new and "clear-edits" in new
    assert new.index("deploy") < new.index("clear-edits")
    assert site.db.execute("SELECT COUNT(*) FROM edits").fetchone()[0] == 0
    assert fake.acl()[site.slug]["count"] == 2
    assert client.get("/api/share").json()["synced_at"]


def test_a_change_made_in_both_places_waits_for_a_choice(client, fake, site):
    a, b, _ = site.uuids
    # Dad renamed the photo after Amy looked at it.
    client.patch(f"/api/photos/{site.ids[0]}", json={"title": "Dad's dock"}, headers=H)
    site.add(a, "title", "Amy's dock", "Dock")
    site.add(a, "date_text", "the year the barn burned", "1958")
    site.add(b, "title", "Boat", "")  # nobody else touched this one
    result = _sync(client)
    assert result == {"applied": 3, "conflicts": 2, "published": True}
    assert _photo(client, site.ids[0])["title"] == "Dad's dock", "the archive's value stays"
    assert _photo(client, site.ids[1])["title"] == "Boat"
    assert site.db.execute("SELECT COUNT(*) FROM edits").fetchone()[0] == 0
    assert client.get("/api/share").json()["new_conflicts"] == 2

    conflicts = client.get("/api/share/conflicts").json()["conflicts"]
    title = next(c for c in conflicts if c["field"] == "title")
    assert (title["web"], title["archive"], title["from"], title["reason"]) == ("Amy's dock", "Dad's dock", "Aunt Amy", "changed")
    assert title["photo"]["id"] == site.ids[0] and title["album"]["id"] == site.album
    date = next(c for c in conflicts if c["field"] == "date_text")
    assert date["reason"] == "unreadable" and date["web"] == "the year the barn burned"

    r = client.post(f"/api/share/conflicts/{title['id']}", json={"use": "web"}, headers=H).json()
    assert _photo(client, site.ids[0])["title"] == "Amy's dock"
    assert r["job_id"] and _wait(client, r["job_id"])["status"] == "done"
    assert "changed on the website by Aunt Amy" in client.get("/api/history/last").json()["last"]["summary"]
    assert client.post(f"/api/share/conflicts/{title['id']}", json={"use": "web"}, headers=H).status_code == 400

    assert client.post(f"/api/share/conflicts/{date['id']}", json={"use": "web"}, headers=H).status_code == 400
    r = client.post(f"/api/share/conflicts/{date['id']}", json={"use": "archive"}, headers=H).json()
    assert r["job_id"] is None
    assert _photo(client, site.ids[0])["date_text"] == "1958"
    assert client.get("/api/share/conflicts").json()["conflicts"] == []
    assert client.get("/api/share").json()["new_conflicts"] == 0


def test_a_sync_cut_short_never_applies_a_change_twice(client, fake, site):
    a, _, _ = site.uuids
    site.add(a, "people_add", "Aunt Rose", id=7)
    site.add(a, "description", "First.", "", id=8)
    # Putting the website online fails: nothing may be cleared from it.
    fake.fail[("PUT", r"/workers/scripts/[^/]+$")] = (500, 1)
    job = _wait(client, client.post("/api/share/sync", headers=H).json()["job_id"])
    assert job["status"] == "failed"
    assert site.db.execute("SELECT COUNT(*) FROM edits").fetchone()[0] == 2
    assert "clear-edits" not in fake.events
    assert _photo(client, site.ids[0])["people"] == ["Joe", "Aunt Rose"]

    # Dad takes Aunt Rose off again in the meantime; the retry must not put her back.
    client.patch(f"/api/photos/{site.ids[0]}", json={"people": ["Joe"]}, headers=H)
    fake.fail.clear()
    with client.archive.db() as conn:
        before = conn.execute("SELECT COUNT(*) FROM metadata_history").fetchone()[0]
    result = _sync(client)
    assert result["applied"] == 0
    with client.archive.db() as conn:
        assert conn.execute("SELECT COUNT(*) FROM metadata_history").fetchone()[0] == before
    assert _photo(client, site.ids[0])["people"] == ["Joe"]
    assert site.db.execute("SELECT COUNT(*) FROM edits").fetchone()[0] == 0


def test_nothing_waiting_publishes_nothing(client, fake, site):
    deploys = fake.events.count("deploy")
    assert _sync(client) == {"applied": 0, "conflicts": 0, "published": False}
    assert fake.events.count("deploy") == deploys


def test_changes_to_an_upload_wait_for_the_upload(client, fake, site):
    site.add("u" + "a" * 24, "title", "Uploaded", "")
    site.add(site.uuids[0], "title", "Dock 2", "Dock")
    result = _sync(client)
    assert result["applied"] == 1
    rows = site.db.execute("SELECT photo FROM edits").fetchall()
    assert [r[0] for r in rows] == ["u" + "a" * 24]


def test_changes_for_albums_or_photos_that_are_gone_are_dropped(client, fake, site):
    site.add(site.uuids[0], "title", "x", "Dock", id=1)
    site.db.execute("UPDATE edits SET album = 'no-such-album'")
    site.db.commit()
    site.add("9" * 32, "title", "y", "", id=2)
    result = _sync(client)
    assert result["applied"] == 2 and result["conflicts"] == 0
    assert _photo(client, site.ids[0])["title"] == "Dock"
    assert site.db.execute("SELECT COUNT(*) FROM edits").fetchone()[0] == 0


def test_sync_needs_sharing(client, fake):
    assert client.post("/api/share/sync", headers=H).status_code == 409
    assert fake.calls == []

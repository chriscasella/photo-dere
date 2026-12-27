"""Editors' changes on the family website, synced into the archive."""

from __future__ import annotations

import io
import json

import numpy as np
import pytest
from PIL import Image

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
    assert result == {"applied": 1, "conflicts": 2, "added": 0, "versions": 0, "published": True}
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



def _face(client, photo_id, x=0.3):
    with client.archive.db() as conn:
        return conn.execute("INSERT INTO face_tags (photo_id, bbox_json, embedding_blob, score) VALUES (?, ?, ?, 0.9)",
                            (photo_id, json.dumps([x, 0.2, 0.2, 0.2]), bytes(2048))).lastrowid


def _face_name(client, face_id):
    with client.archive.db() as conn:
        row = conn.execute("SELECT pe.name, f.confirmed FROM face_tags f LEFT JOIN persons pe ON pe.id = f.person_id "
                           "WHERE f.id = ?", (face_id,)).fetchone()
    return row[0] if row[1] else None


def test_a_face_named_on_the_website_is_named_in_the_archive(client, fake, site):
    a, b, _ = site.uuids
    face = _face(client, site.ids[0])
    elsewhere = _face(client, site.ids[2])
    site.add(a, "face_name", {"face": face, "name": "Aunt  Rose"})
    site.add(b, "face_name", {"face": elsewhere, "name": "Nobody"})  # not a face in that photo: dropped
    result = _sync(client)
    assert result["applied"] == 2 and result["conflicts"] == 0
    assert _face_name(client, face) == "Aunt Rose"
    assert _face_name(client, elsewhere) is None
    assert _photo(client, site.ids[0])["people"] == ["Joe", "Aunt Rose"]
    assert _photo(client, site.ids[1])["people"] == []
    last = client.get("/api/history/last").json()["last"]
    assert last["by"] == "Aunt Amy"
    # Undone like any change: the person comes off the photo and the face is unnamed.
    assert client.post("/api/history/undo", headers=H).status_code == 200
    assert _photo(client, site.ids[0])["people"] == ["Joe"]
    assert _face_name(client, face) is None


def test_a_face_named_in_both_places_waits_for_a_choice(client, fake, site):
    from app import facematch

    a, _, _ = site.uuids
    face, same = _face(client, site.ids[0]), _face(client, site.ids[0], x=0.6)
    facematch.name_faces(client.archive, [face], "Grandma")  # named in the app after Amy looked
    facematch.name_faces(client.archive, [same], "Joe")
    site.add(a, "face_name", {"face": face, "name": "Aunt Rose"})
    site.add(a, "face_name", {"face": same, "name": "joe"})  # agrees: nothing to do
    result = _sync(client)
    assert result["conflicts"] == 1
    assert _face_name(client, face) == "Grandma"
    (c,) = client.get("/api/share/conflicts").json()["conflicts"]
    assert (c["field"], c["label"], c["web"], c["archive"]) == ("face_name", "name of a face", "Aunt Rose", "Grandma")

    assert client.post(f"/api/share/conflicts/{c['id']}", json={"use": "web"}, headers=H).status_code == 200
    assert _face_name(client, face) == "Aunt Rose"
    people = _photo(client, site.ids[0])["people"]
    assert "Aunt Rose" in people and "Grandma" not in people and "Joe" in people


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
    assert _sync(client) == {"applied": 0, "conflicts": 0, "added": 0, "versions": 0, "published": False}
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


# --- Photos editors upload ------------------------------------------------------------------------

def _jpeg(seed: int) -> bytes:
    out = io.BytesIO()
    Image.fromarray(np.random.default_rng(seed).integers(0, 256, (240, 320, 3), dtype=np.uint8)).save(out, "JPEG")
    return out.getvalue()


def _upload(fake, site, uid, data, filename="IMG_0042.jpg", email="amy@example.com"):
    (bucket,) = fake.buckets
    for key, value in (("original", data), ("p.jpg", b"p"), ("t.jpg", b"t")):
        fake.buckets[bucket]["objects"][f"u/{uid}/{key}"] = value
    site.db.execute("INSERT INTO uploads (id, album, email, filename, type, size, has_preview, created_at) "
                    "VALUES (?, ?, ?, ?, 'image/jpeg', ?, 3, '2026-12-14T09:00:00Z')", (uid, site.slug, email, filename, len(data)))
    site.db.commit()


def test_setup_makes_storage_for_uploads(client, fake, site):
    (name,) = fake.buckets
    assert name.startswith("family-photos-uploads-")
    rule = fake.buckets[name]["lifecycle"]["rules"][0]
    assert rule["deleteObjectsTransition"]["condition"] == {"type": "Age", "maxAge": 30 * 86400}
    bindings = fake.site()["meta"]["bindings"]
    assert {"type": "r2_bucket", "name": "BUCKET", "bucket_name": name} in bindings
    assert client.get("/api/share").json()["uploads"] == "ok"


def test_uploads_are_imported_into_their_album_then_removed_from_the_website(client, fake, site):
    u1, u2, u3 = "u" + "1" * 24, "u" + "2" * 24, "u" + "3" * 24
    _upload(fake, site, u1, _jpeg(1), "Grandpa's boat.jpg")
    _upload(fake, site, u2, _jpeg(2))
    _upload(fake, site, u3, b"not really a photo", "broken.jpg")
    site.add(u1, "title", "Grandpa's boat", "")
    site.add(u1, "people_add", "Grandpa")
    site.add(u2, "remove_from_album")  # taken back out before the app collected it
    events = len(fake.events)

    result = _sync(client)
    assert result["added"] == 1 and result["conflicts"] == 1
    album = client.get(f"/api/photos?album={site.album}").json()["photos"]
    assert len(album) == 4
    with client.archive.db() as conn:
        (pid,) = [r[0] for r in conn.execute("SELECT photo_id FROM web_uploads WHERE remote_id = ?", (u1,))]
        row = conn.execute("SELECT source_folder, original_filename FROM photos WHERE id = ?", (pid,)).fetchone()
        assert conn.execute("SELECT photo_id FROM web_uploads WHERE remote_id = ?", (u2,)).fetchone()[0] is None
    assert row["source_folder"] == "Family website (added by Aunt Amy)"
    assert row["original_filename"] == "Grandpa's boat.jpg"
    p = _photo(client, pid)
    assert p["title"] == "Grandpa's boat" and p["people"] == ["Grandpa"]

    # The photo that couldn't be opened is in the inbox, so nobody wonders where it went.
    (problem,) = client.get("/api/share/conflicts").json()["conflicts"]
    assert (problem["field"], problem["reason"], problem["web"], problem["from"]) == ("upload", "unreadable", "broken.jpg", "Aunt Amy")

    # Nothing is left waiting on the website, and storage was emptied only after it was republished.
    (bucket,) = fake.buckets
    assert fake.buckets[bucket]["objects"] == {}
    assert site.db.execute("SELECT COUNT(*) FROM uploads").fetchone()[0] == 0
    assert site.db.execute("SELECT COUNT(*) FROM edits").fetchone()[0] == 0
    new = fake.events[events:]
    first_delete = next(i for i, e in enumerate(new) if e.startswith("r2-delete"))
    assert new.index("deploy") < first_delete
    assert fake.acl()[site.slug]["count"] == 4

    # A second sync finds nothing.
    assert _sync(client) == {"applied": 0, "conflicts": 0, "added": 0, "versions": 0, "published": False}


def _version(fake, site, uid, photo, data, kind="colorize", model=""):
    _upload(fake, site, uid, data)
    site.db.execute("INSERT INTO upload_versions (id, photo, kind, model) VALUES (?, ?, ?, ?)", (uid, photo, kind, model))
    site.db.commit()


def test_an_uploaded_version_joins_its_photo(client, fake, site):
    good, broken, gone = "u" + "5" * 24, "u" + "6" * 24, "u" + "7" * 24
    _version(fake, site, good, site.uuids[0], _jpeg(5))
    _version(fake, site, broken, site.uuids[1], b"not a picture", "restore")
    _version(fake, site, gone, "9" * 32, _jpeg(6))
    result = _sync(client)
    assert (result["versions"], result["added"], result["conflicts"]) == (1, 0, 1)

    # The same photo, now with a version that's shown; the original is still there.
    assert len(client.get(f"/api/photos?album={site.album}").json()["photos"]) == 3
    original, version = client.get(f"/api/photos/{site.ids[0]}/versions").json()["versions"]
    assert original["kind"] == "original" and not original["shown"]
    assert (version["kind"], version["label"], version["is_ai"], version["shown"]) == ("colorize", "Colorized by Aunt Amy", True, True)
    assert (version["width"], version["height"]) == (320, 240)
    assert len(client.get(f"/api/photos/{site.ids[1]}/versions").json()["versions"]) == 1

    (bucket,) = fake.buckets
    assert fake.buckets[bucket]["objects"] == {}
    for table in ("uploads", "upload_versions"):
        assert site.db.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0] == 0


def test_a_version_collected_by_a_sync_cut_short_is_not_added_twice(client, fake, site):
    uid = "u" + "8" * 24
    _version(fake, site, uid, site.uuids[0], _jpeg(8), "restore", "Some AI")
    fake.fail[("PUT", r"/workers/scripts/[^/]+$")] = (500, 1)
    assert _wait(client, client.post("/api/share/sync", headers=H).json()["job_id"])["status"] == "failed"
    with client.archive.db() as conn:  # cut short even earlier, before it was remembered
        conn.execute("DELETE FROM web_uploads")
    fake.fail.clear()
    _sync(client)
    versions = client.get(f"/api/photos/{site.ids[0]}/versions").json()["versions"]
    assert [(v["kind"], v["model"]) for v in versions] == [("original", None), ("restore", "Some AI")]


def test_an_upload_collected_by_a_sync_cut_short_is_not_imported_twice(client, fake, site):
    uid = "u" + "4" * 24
    _upload(fake, site, uid, _jpeg(4))
    fake.fail[("PUT", r"/workers/scripts/[^/]+$")] = (500, 1)
    assert _wait(client, client.post("/api/share/sync", headers=H).json()["job_id"])["status"] == "failed"
    (bucket,) = fake.buckets
    assert fake.buckets[bucket]["objects"], "kept until the website has the photo"
    fake.fail.clear()
    _sync(client)
    with client.archive.db() as conn:
        assert conn.execute("SELECT COUNT(*) FROM web_uploads").fetchone()[0] == 1
    assert len(client.get(f"/api/photos?album={site.album}").json()["photos"]) == 4
    assert fake.buckets[bucket]["objects"] == {}


def test_uploads_wait_until_r2_is_turned_on(client, fake):
    fake.r2 = "not_enabled"
    _connect(client, fake)
    s = client.get("/api/share").json()
    assert s["uploads"] == "not_enabled"
    assert not fake.buckets
    assert not any(b["type"] == "r2_bucket" for b in fake.site()["meta"]["bindings"])

    fake.r2 = "no_permission"
    assert client.post("/api/share/uploads/check", headers=H).json() == {"uploads": "no_permission", "job_id": None}

    fake.r2 = "ok"
    r = client.post("/api/share/uploads/check", headers=H).json()
    assert r["uploads"] == "ok" and r["job_id"]
    assert _wait(client, r["job_id"])["status"] == "done"
    assert any(b["type"] == "r2_bucket" for b in fake.site()["meta"]["bindings"])
    assert client.post("/api/share/uploads/check", headers=H).json()["job_id"] is None, "already on: nothing to republish"

from __future__ import annotations

import sqlite3
import xml.etree.ElementTree as ET

import pytest
from fastapi.testclient import TestClient

from app import db, xmp
from app.archive import open_existing
from app.importer import import_file

H = {"X-Photo-Archive": "1"}
NS = xmp.NS


@pytest.fixture
def client(tmp_path, scans):
    from app.main import app

    with TestClient(app) as c:
        c.post("/api/archive", json={"path": str(tmp_path / "Family Archive")}, headers=H)
        from app.state import state

        for name in ("a.jpg", "b.png", "rotated.jpg"):
            import_file(state.archive, scans / name)
        c.archive = state.archive
        yield c


def ids(client, **params):
    return [p["id"] for p in client.get("/api/photos", params=params).json()["photos"]]


def read_sidecar(client, photo_id):
    with client.archive.db() as conn:
        rel = conn.execute("SELECT original_path FROM photos WHERE id = ?", (photo_id,)).fetchone()[0]
    return ET.parse(xmp.sidecar_path(client.archive, rel)).getroot()


def text(root, path):
    el = root.find(path, NS)
    return None if el is None else el.text


def test_sidecar_written_at_import(client):
    root = read_sidecar(client, 1)
    assert text(root, ".//fpa:OriginalFilename") == "a.jpg"
    assert text(root, ".//fpa:SHA256")


def test_edit_updates_db_search_and_sidecar(client):
    r = client.patch(
        "/api/photos/1",
        json={
            "title": "Lake house",
            "description": "Grandpa's first car",
            "location": "Lake George",
            "date_text": "summer 1954",
            "people": ["Grandpa Joe", "Aunt Mary", "grandpa joe"],
            "tags": ["cars"],
        },
        headers=H,
    )
    assert r.status_code == 200, r.text
    photo = r.json()
    assert photo["date_text"] == "Summer 1954"
    assert photo["date_description"] == "Sometime between June 1954 and August 1954"
    assert photo["people"] == ["Grandpa Joe", "Aunt Mary"]

    assert ids(client, q="grandpa") == [1]
    assert ids(client, q="lake geo") == [1]
    assert ids(client, decade=1950) == [1]
    assert ids(client, decade=1960) == []
    assert 1 not in ids(client, missing="date")

    root = read_sidecar(client, 1)
    assert text(root, ".//dc:title/rdf:Alt/rdf:li") == "Lake house"
    assert text(root, ".//photoshop:DateCreated") == "1954"
    assert text(root, ".//fpa:DateText") == "Summer 1954"
    assert text(root, ".//fpa:DateStart") == "1954-06-01"
    assert [li.text for li in root.findall(".//Iptc4xmpExt:PersonInImage/rdf:Bag/rdf:li", NS)] == [
        "Grandpa Joe",
        "Aunt Mary",
    ]

    facets = client.get("/api/facets").json()
    assert [p["name"] for p in facets["people"]] == ["Aunt Mary", "Grandpa Joe"]
    assert [{k: d[k] for k in ("decade", "count")} for d in facets["decades"]] == [{"decade": 1950, "count": 1}]
    assert facets["decades"][0]["cover"]["id"] == 1


def test_bad_date_rejected_without_partial_save(client):
    r = client.patch("/api/photos/1", json={"title": "X", "date_text": "sometime"}, headers=H)
    assert r.status_code == 400
    assert "wasn't understood" in r.json()["detail"]
    assert client.get("/api/photos/1").json()["title"] == ""


def test_undo_reverts_last_change_only(client):
    client.patch("/api/photos/1", json={"title": "First"}, headers=H)
    client.patch("/api/photos/1", json={"title": "Second", "date_text": "1940s"}, headers=H)

    last = client.get("/api/history/last").json()["last"]
    assert last["summary"] == "title and date of “Second”"

    r = client.post("/api/history/undo", headers=H).json()
    assert r["photo_ids"] == [1]
    photo = client.get("/api/photos/1").json()
    assert (photo["title"], photo["date_text"]) == ("First", "")
    assert text(read_sidecar(client, 1), ".//dc:title/rdf:Alt/rdf:li") == "First"

    client.post("/api/history/undo", headers=H)
    assert client.get("/api/photos/1").json()["title"] == ""
    assert client.post("/api/history/undo", headers=H).status_code == 400


def test_bulk_edit_and_undo(client):
    client.patch("/api/photos/1", json={"people": ["Joe"]}, headers=H)
    r = client.post(
        "/api/photos/bulk",
        json={"ids": [1, 2, 3], "set": {"date_text": "circa 1950", "location": "Ohio"}, "add_people": ["Mary"]},
        headers=H,
    )
    assert r.json() == {"changed": 3}
    assert client.get("/api/photos/1").json()["people"] == ["Joe", "Mary"]
    assert client.get("/api/photos/2").json()["people"] == ["Mary"]
    assert set(ids(client, q="ohio")) == {1, 2, 3}
    assert client.get("/api/history/last").json()["last"]["summary"] == "date, place and people on 3 photos"

    client.post("/api/photos/bulk", json={"ids": [1, 2], "remove_people": ["mary"]}, headers=H)
    assert client.get("/api/photos/1").json()["people"] == ["Joe"]

    client.post("/api/history/undo", headers=H)  # undo the removal
    client.post("/api/history/undo", headers=H)  # undo the bulk set
    assert client.get("/api/photos/2").json()["people"] == []
    assert client.get("/api/photos/2").json()["location"] == ""
    assert client.get("/api/photos/1").json()["people"] == ["Joe"]
    names = [p["name"] for p in client.get("/api/facets").json()["people"]]
    assert names == ["Joe"]  # unused names are cleaned up


def test_people_filter_and_missing_filters(client):
    client.patch("/api/photos/2", json={"people": ["Mary"], "needs_info": True}, headers=H)
    mary = client.get("/api/facets").json()["people"][0]["id"]
    assert ids(client, person=mary) == [2]
    assert ids(client, missing="flagged") == [2]
    assert set(ids(client, missing="people")) == {1, 3}


def test_date_parse_endpoint(client):
    assert client.get("/api/dates/parse", params={"text": "xmas 1965"}).json()["display"] == "Christmas 1965"
    assert client.get("/api/dates/parse", params={"text": "blah"}).json()["ok"] is False


def test_v1_archive_is_migrated_with_backup(tmp_path, scans):
    """An archive from the previous release gains search without losing photos."""
    from app.archive import open_or_create

    archive = open_or_create(tmp_path / "Old")
    import_file(archive, scans / "a.jpg")
    # Roll the schema back to v1 to simulate an older archive.
    conn = sqlite3.connect(archive.db_path)
    conn.executescript(
        "DROP TABLE photos_fts; DROP INDEX idx_persons_name; DROP INDEX idx_metadata_history_batch;"
        "ALTER TABLE metadata_history DROP COLUMN undone;"
        "ALTER TABLE derivatives DROP COLUMN trashed_at; ALTER TABLE derivatives DROP COLUMN label;"
        "DROP INDEX idx_photos_place; ALTER TABLE photos DROP COLUMN place_lat;"
        "ALTER TABLE photos DROP COLUMN place_lon; ALTER TABLE photos DROP COLUMN place_precision;"
        "DROP TABLE face_rejections; DROP TABLE face_scans;"
        "ALTER TABLE face_tags DROP COLUMN score; ALTER TABLE face_tags DROP COLUMN ignored;"
        "DROP TABLE place_rejections; DROP TABLE photo_scenes;"
        "DROP TABLE joined_photos; DROP TABLE joined_albums;"
        "DROP TABLE history_authors; DROP TABLE web_conflicts; DROP TABLE web_uploads; DROP TABLE web_edits_applied;"
        "DROP TABLE family_answers; DROP TABLE album_publish; DROP TABLE album_people; DROP TABLE album_photos; DROP TABLE albums;"
        "PRAGMA user_version = 1;"
    )
    conn.close()

    reopened = open_existing(archive.root)
    with reopened.db() as conn:
        assert conn.execute("PRAGMA user_version").fetchone()[0] == db.latest_version()
        assert conn.execute("SELECT rowid FROM photos_fts WHERE photos_fts MATCH 'a'").fetchall()
    assert list(archive.root.glob("archive.before-v*.bak"))

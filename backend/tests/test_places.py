"""Places on the map: the offline place search and a photo's spot on the map."""

from __future__ import annotations

import gzip
import json
import time
import xml.etree.ElementTree as ET

import pytest
from fastapi.testclient import TestClient

from app import places, xmp

H = {"X-Photo-Archive": "1"}


@pytest.fixture
def client(tmp_path, scans):
    from app.main import app
    from app.state import state

    with TestClient(app) as c:
        assert c.post("/api/archive", json={"path": str(tmp_path / "Family Archive")}, headers=H).status_code == 200
        job_id = c.post("/api/imports", json={"paths": [str(scans)]}, headers=H).json()["job_id"]
        deadline = time.monotonic() + 30
        while time.monotonic() < deadline:
            job = next(j for j in c.get("/api/jobs").json()["jobs"] if j["id"] == job_id)
            if job["status"] not in ("queued", "running"):
                break
            time.sleep(0.05)
        c.archive = state.archive
        yield c


def test_search_finds_towns_states_and_countries():
    first = places.search("Cleveland")[0]
    assert first["label"] == "Cleveland, Ohio, United States" and first["precision"] == "town"
    assert abs(first["lat"] - 41.5) < 0.2 and abs(first["lon"] + 81.7) < 0.2
    ohio = places.search("ohio")[0]
    assert (ohio["name"], ohio["kind"], ohio["precision"]) == ("Ohio", "region", "region")
    assert len(ohio["bbox"]) == 4
    assert places.search("france")[0]["kind"] == "country"
    # A comma narrows the towns to a state or country.
    narrowed = places.search("Lakewood, ohio")
    assert narrowed and all("Ohio" in p["label"] for p in narrowed)
    assert places.search("Lakewood, new j")[0]["label"].startswith("Lakewood, New Jersey")
    assert places.search("zurich")[0]["name"] == "Zürich"  # accents optional
    assert places.search("c") == []


def test_labels_are_the_biggest_towns_in_view():
    names = [p["name"] for p in places.labels(-82, 41, -81, 42, 9)]
    assert "Cleveland" in names and "Columbus" not in names
    assert len(places.labels(-180, -90, 180, 90, 2)) <= 80


def test_place_validation():
    assert places.clean_place({"lat": 41.499321, "lon": -81.694361}) == {"lat": 41.49932, "lon": -81.69436,
                                                                         "precision": "town"}
    assert places.clean_place({}) is None
    for bad in ({"lat": 95, "lon": 0}, {"lat": "x", "lon": 0}, {"lat": 1, "lon": 2, "precision": "street"}, [1, 2]):
        with pytest.raises(places.PlaceError):
            places.clean_place(bad)


def test_photo_place_saves_maps_undoes_and_reaches_the_sidecar(client):
    photos = client.get("/api/photos").json()["photos"]
    pid = photos[0]["id"]
    assert client.get("/api/facets").json()["missing"]["place"] == len(photos)

    r = client.patch(f"/api/photos/{pid}", json={"location": "Cleveland, Ohio",
                                                 "place": {"lat": 41.4995, "lon": -81.6954, "precision": "town"}},
                     headers=H)
    assert r.status_code == 200, r.text
    assert r.json()["place"] == {"lat": 41.4995, "lon": -81.6954, "precision": "town"}
    assert r.json()["location"] == "Cleveland, Ohio"

    m = client.get("/api/map/photos").json()
    assert [(p["id"], p["place"], p["precision"]) for p in m["photos"]] == [(pid, "Cleveland, Ohio", "town")]
    assert m["unplaced"] == len(photos) - 1 and "GeoNames" in m["credit"]
    assert pid not in [p["id"] for p in client.get("/api/photos", params={"missing": "place"}).json()["photos"]]
    assert client.get("/api/photos").json()["photos"][0]["place"] == "Cleveland, Ohio"

    with client.archive.db() as conn:
        rel = conn.execute("SELECT original_path FROM photos WHERE id = ?", (pid,)).fetchone()[0]
    sidecar = xmp.sidecar_path(client.archive, rel)
    root = ET.fromstring(sidecar.read_bytes())
    lat = root.find(".//exif:GPSLatitude", xmp.NS)
    assert lat is not None and lat.text == "41,29.9700N"
    assert root.find(".//exif:GPSLongitude", xmp.NS).text == "81,41.7240W"

    bad = client.patch(f"/api/photos/{pid}", json={"place": {"lat": 200, "lon": 0}}, headers=H)
    assert bad.status_code == 400

    client.post("/api/history/undo", headers=H)
    assert client.get(f"/api/photos/{pid}").json()["place"] is None
    client.patch(f"/api/photos/{pid}", json={"place": {"lat": 1, "lon": 2, "precision": "region"}}, headers=H)
    assert client.patch(f"/api/photos/{pid}", json={"place": {}}, headers=H).json()["place"] is None


def test_bulk_set_place(client):
    ids = [p["id"] for p in client.get("/api/photos").json()["photos"]][:2]
    r = client.post("/api/photos/bulk", json={"ids": ids, "set": {"location": "Ohio",
                                                                  "place": {"lat": 40.4, "lon": -82.7,
                                                                            "precision": "region"}}}, headers=H)
    assert r.json()["changed"] == 2
    assert sorted(p["id"] for p in client.get("/api/map/photos").json()["photos"]) == sorted(ids)


def test_search_and_map_endpoints(client):
    assert client.get("/api/places/search", params={"q": "cleveland"}).json()["places"][0]["name"] == "Cleveland"
    labels = client.get("/api/map/labels", params={"west": -82, "south": 41, "east": -81, "north": 42, "zoom": 9})
    assert "Cleveland" in [p["name"] for p in labels.json()["labels"]]
    r = client.get("/api/map/layers/lakes")
    assert r.status_code == 200 and r.headers["content-encoding"] == "gzip"
    assert json.loads(r.content)["type"] == "FeatureCollection"  # the test client unzips it
    assert client.get("/api/map/layers/secret").status_code == 404
    with gzip.open(places.layer_path("land")) as f:
        assert json.load(f)["features"]

"""Suggesting places: copies, same day, same folder and look-alikes, with a
stand-in for the scene model (each test photo's width says where it was taken)."""

from __future__ import annotations

import time

import numpy as np
import pytest
from fastapi.testclient import TestClient
from PIL import Image

from app import placematch
from app.ai import scenes
from app.importer import import_file

H = {"X-Photo-Archive": "1"}

rng = np.random.default_rng(3)
SCENE = {k: rng.standard_normal(scenes.DIMS).astype(np.float32) for k in ("lake", "house", "attic", "park")}

# Photo n (1-based, in import order): where it was taken, and the folder it came from.
PHOTOS = {
    1: ("lake", "A"), 2: ("lake", "A"), 3: ("lake", "A"),
    4: ("house", "B"), 5: ("house", "B"),
    6: ("lake", "C"),    # another scan of photo 1
    7: ("house", "C"),
    8: ("attic", "D"), 9: ("attic", "D"),
    10: ("park", "E"),
}
WIDTH = {n: 300 + 10 * n for n in PHOTOS}


def fake_embed(img: Image.Image) -> np.ndarray:
    n = next(k for k, w in WIDTH.items() if abs(img.width - w) <= 1)
    noise = np.random.default_rng(n).standard_normal(scenes.DIMS).astype(np.float32)
    v = SCENE[PHOTOS[n][0]] / np.linalg.norm(SCENE[PHOTOS[n][0]]) + 0.015 * noise
    return v / np.linalg.norm(v)


def picture(seed: int, width: int, brighter: int = 0) -> Image.Image:
    """A smooth made-up picture, so a copy of it keeps nearly the same hash."""
    small = np.random.default_rng(seed).integers(0, 200, (5, 7, 3), dtype=np.uint8)
    img = Image.fromarray(small).resize((width, 200), Image.Resampling.BICUBIC)
    return Image.fromarray(np.clip(np.asarray(img, np.int16) + brighter, 0, 255).astype(np.uint8))


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(scenes, "installed", lambda: True)
    monkeypatch.setattr(scenes, "embed", fake_embed)
    src = tmp_path / "src"
    for n, (_, folder) in PHOTOS.items():
        (src / folder).mkdir(parents=True, exist_ok=True)
        img = picture(1, WIDTH[n], brighter=4) if n == 6 else picture(n, WIDTH[n])
        img.save(src / folder / f"{n}.png")
    from app.main import app

    with TestClient(app) as c:
        c.post("/api/archive", json={"path": str(tmp_path / "Family Archive")}, headers=H)
        from app.state import state

        for n, (_, folder) in PHOTOS.items():
            import_file(state.archive, src / folder / f"{n}.png")
        c.archive = state.archive
        assert c.post("/api/places/scan", headers=H).json()["job_id"]
        wait_for_jobs(c)
        place(c, [1, 2], "Lake Erie", {"lat": 41.5, "lon": -81.7, "precision": "town"})
        place(c, [4], "Grandma's house")
        yield c


def wait_for_jobs(c, timeout=30.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        active = [j for j in c.get("/api/jobs").json()["jobs"] if j["status"] in ("queued", "running")]
        if not active:
            return
        time.sleep(0.05)
    raise AssertionError("jobs didn't finish")


def place(c, ids, name, point=None):
    body = {"location": name, **({"place": point} if point else {})}
    r = c.post("/api/photos/bulk", json={"ids": ids, "set": body}, headers=H)
    assert r.status_code == 200, r.text


def suggested(c, key):
    s = c.get("/api/places/suggestions", params={"key": key}).json()
    return {x["id"]: x["why"]["kind"] for x in s["likely"]}, {x["id"]: x["why"]["kind"] for x in s["maybe"]}


def guess(c, photo_id):
    return c.get(f"/api/photos/{photo_id}/place-suggestion").json()["suggestion"]


def test_every_photo_is_looked_at_once(client):
    o = client.get("/api/places/known").json()
    assert (o["photos"], o["looked"], o["hashed"], o["scanning"], o["unplaced"]) == (10, 10, 10, False, 7)
    assert client.post("/api/places/scan", headers=H).json()["job_id"] is None
    names = {p["key"]: (p["name"], p["count"], p["review"]) for p in o["places"]}
    assert names == {"lake erie": ("Lake Erie", 2, 2), "grandma's house": ("Grandma's house", 1, 2)}


def test_hints_point_to_the_right_place(client):
    client.patch("/api/photos/4", json={"date_text": "July 4, 1975"}, headers=H)
    client.patch("/api/photos/7", json={"date_text": "July 4, 1975"}, headers=H)
    assert suggested(client, "lake erie") == ({6: "copy", 3: "folder"}, {})
    assert suggested(client, "grandma's house") == ({7: "day", 5: "look"}, {})
    g = guess(client, 3)
    assert (g["name"], g["likely"], g["why"]) == ("Lake Erie", True, {"kind": "folder", "count": 2, "looks": True})
    assert guess(client, 10) is None and guess(client, 1) is None  # nowhere like it; already placed


def test_confirming_writes_the_place_and_its_spot(client):
    r = client.post("/api/places/apply", json={"photo_ids": [3, 6], "name": "Lake Erie"}, headers=H).json()
    assert r["changed"] == 2
    p = client.get("/api/photos/6").json()
    assert p["location"] == "Lake Erie" and p["place"] == {"lat": 41.5, "lon": -81.7, "precision": "town"}
    sidecar = (client.archive.root / "originals").rglob("*.xmp")
    assert any("Lake Erie" in f.read_text(encoding="utf-8") for f in sidecar)
    assert suggested(client, "lake erie") == ({}, {})
    # Undo puts them back among the suggestions.
    assert client.post("/api/history/undo", headers=H).status_code == 200
    assert set(suggested(client, "lake erie")[0]) == {3, 6}


def test_unticked_photos_are_not_suggested_there_again(client):
    client.post("/api/places/apply", json={"photo_ids": [], "name": "Grandma's house", "rejected_ids": [5]}, headers=H)
    assert 5 not in suggested(client, "grandma's house")[0]
    client.post("/api/photos/7/reject-place", json={"key": "grandma's house"}, headers=H)
    assert guess(client, 7) is None
    review = {p["key"]: p["review"] for p in client.get("/api/places/known").json()["places"]}
    assert review == {"lake erie": 2, "grandma's house": 0}


def test_photos_from_one_unnamed_place_are_grouped(client):
    groups = client.get("/api/places/groups").json()["groups"]
    assert [sorted(p["id"] for p in g["photos"]) for g in groups] == [[8, 9]]
    r = client.post("/api/places/apply", json={"photo_ids": [8, 9], "name": "  The attic "}, headers=H).json()
    assert r["changed"] == 2
    assert client.get("/api/photos/9").json()["location"] == "The attic"
    assert client.get("/api/places/groups").json()["groups"] == []


def test_same_day_photos_are_grouped_without_the_pack(client):
    with client.archive.db() as conn:
        conn.execute("DELETE FROM photo_scenes")
    placematch._vectors.clear()
    for pid in (8, 10):
        client.patch(f"/api/photos/{pid}", json={"date_text": "June 1, 1980"}, headers=H)
    groups = client.get("/api/places/groups").json()["groups"]
    assert [sorted(p["id"] for p in g["photos"]) for g in groups] == [[8, 10]]
    # Copies and folders still count; looks don't.
    assert suggested(client, "lake erie") == ({6: "copy"}, {3: "folder"})
    assert suggested(client, "grandma's house") == ({}, {})


def test_trashed_photos_are_left_out(client):
    client.post("/api/photos/delete", json={"ids": [6]}, headers=H)
    assert 6 not in suggested(client, "lake erie")[0]


def test_places_used_before_are_offered_most_used_first(client):
    place(client, [3], "lake erie ")  # another spelling of the same place, without a spot
    used = client.get("/api/places/used").json()["places"]
    assert used == [
        {"name": "Lake Erie", "count": 3, "point": {"lat": 41.5, "lon": -81.7, "precision": "town"}},
        {"name": "Grandma's house", "count": 1, "point": None},
    ]


def test_empty_name_is_refused(client):
    r = client.post("/api/places/apply", json={"photo_ids": [3], "name": "  "}, headers=H)
    assert r.status_code == 400


def test_copies_have_nearly_the_same_hash():
    a = placematch.dhash(picture(1, 400))
    b = placematch.dhash(picture(1, 380, brighter=6).resize((400, 200)))
    c = placematch.dhash(picture(2, 400))
    bits = lambda x, y: bin(int(x, 16) ^ int(y, 16)).count("1")  # noqa: E731
    assert bits(a, b) <= placematch.COPY_BITS < bits(a, c)
    assert not placematch._useful_hash("0000000000000000") and placematch._useful_hash(a)


def test_background_scans_only_step_aside_for_other_jobs(client):
    from app import jobs

    with client.archive.db() as conn:
        conn.execute("INSERT INTO jobs (type, params_json) VALUES ('find_faces', '{}')")
        assert not jobs.someone_waiting(conn)
        conn.execute("INSERT INTO jobs (type, params_json) VALUES ('export', '{}')")
        assert jobs.someone_waiting(conn)
        conn.execute("DELETE FROM jobs WHERE status = 'queued'")


def test_places_pack_needs_no_engine():
    from app.ai import packs

    assert packs.PLACES.needs_engine is False
    assert [f.name for f in packs.PLACES.variants[0].files] == [scenes.MODEL_FILE]


def test_scene_numbers_have_length_one():
    hidden = np.random.default_rng(0).standard_normal((1 + scenes.REGISTERS + 256, 384)).astype(np.float32)
    v = scenes.pool(hidden)
    assert v.shape == (scenes.DIMS,) and abs(float(np.linalg.norm(v)) - 1) < 1e-5
    assert scenes.prepare(Image.new("RGB", (640, 480))).shape == (1, 3, 224, 224)


def test_a_few_placed_photos_in_a_big_folder_say_little(client, tmp_path):
    from app.state import state

    for seed in (91, 92):
        picture(seed, WIDTH[10]).save(tmp_path / f"extra{seed}.png")  # look like the park
        import_file(state.archive, tmp_path / f"extra{seed}.png")
    with client.archive.db() as conn:
        folder = conn.execute("SELECT source_folder FROM photos WHERE id = 1").fetchone()[0]
        conn.execute("UPDATE photos SET source_folder = ? WHERE id NOT IN (1, 2, 3, 4)", (folder,))
    # 2 of the folder's 11 photos are at Lake Erie: photo 3 is suggested for how it looks, not its folder.
    g = guess(client, 3)
    assert (g["name"], g["why"]) == ("Lake Erie", {"kind": "look"})

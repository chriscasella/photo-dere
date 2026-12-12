"""Faces: finding, grouping, suggesting and naming, with a stand-in for the
face models (each test photo's width says which made-up people are in it)."""

from __future__ import annotations

import json
import time

import numpy as np
import pytest
from fastapi.testclient import TestClient
from PIL import Image

from app.ai import faces as ai_faces
from app.importer import import_file

H = {"X-Photo-Archive": "1"}

rng = np.random.default_rng(7)
PEOPLE = {k: rng.standard_normal(512).astype(np.float32) for k in "ABCD"}
for k in PEOPLE:
    PEOPLE[k] /= np.linalg.norm(PEOPLE[k])

# Photo n (1-based, in import order) holds these people, left to right.
CAST = {1: "AB", 2: "A", 3: "BC", 4: "AC", 5: "C", 6: "D"}
WIDTH = {n: 300 + 10 * n for n in CAST}


def _vector(person: str, seed: int) -> np.ndarray:
    """A face of `person`: like their others (~0.6) but never identical."""
    noise = np.random.default_rng(seed).standard_normal(512).astype(np.float32)
    v = PEOPLE[person] + 0.035 * noise
    return v / np.linalg.norm(v)


def fake_find_faces(img: Image.Image) -> list[ai_faces.Face]:
    n = next(k for k, w in WIDTH.items() if abs(img.width - w) <= 1)
    out = []
    for i, person in enumerate(CAST[n]):
        x = 0.1 + 0.45 * i
        out.append(ai_faces.Face((x, 0.2, 0.3, 0.4), 0.9, np.zeros((5, 2), np.float32), _vector(person, n * 10 + i)))
    return out


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(ai_faces, "installed", lambda: True)
    monkeypatch.setattr(ai_faces, "find_faces", fake_find_faces)
    src = tmp_path / "src"
    src.mkdir()
    for n, w in WIDTH.items():
        Image.fromarray(np.random.default_rng(n).integers(0, 255, (200, w, 3), dtype=np.uint8)).save(src / f"{n}.png")
    from app.main import app

    with TestClient(app) as c:
        c.post("/api/archive", json={"path": str(tmp_path / "Family Archive")}, headers=H)
        from app.state import state

        for n in CAST:
            import_file(state.archive, src / f"{n}.png")
        c.archive = state.archive
        assert c.post("/api/faces/scan", headers=H).json()["job_id"]
        wait_for_jobs(c)
        yield c


def wait_for_jobs(c, timeout=30.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        active = [j for j in c.get("/api/jobs").json()["jobs"] if j["status"] in ("queued", "running")]
        if not active:
            return
        time.sleep(0.05)
    raise AssertionError("jobs didn't finish")


def faces_of(c, photo_id):
    return c.get(f"/api/photos/{photo_id}/faces").json()["faces"]


def people_of(c, photo_id):
    return c.get(f"/api/photos/{photo_id}").json()["people"]


def name(c, face_ids, who, rejected=()):
    r = c.post("/api/faces/name", json={"face_ids": face_ids, "name": who, "rejected_ids": list(rejected)}, headers=H)
    assert r.status_code == 200, r.text
    return r.json()


def test_scan_finds_every_face_once(client):
    o = client.get("/api/faces").json()
    assert (o["photos"], o["scanned"], o["faces"], o["scanning"]) == (6, 6, 9, False)
    assert client.post("/api/faces/scan", headers=H).json()["job_id"] is None  # nothing left to look at
    f = faces_of(client, 1)
    assert [x["person"] for x in f] == [None, None]
    assert f[0]["box"] == [0.1, 0.2, 0.3, 0.4]
    r = client.get(f"/api/faces/{f[0]['id']}/image")
    assert r.status_code == 200 and r.headers["content-type"] == "image/webp"
    assert Image.open(__import__("io").BytesIO(r.content)).size == (192, 192)


def test_new_imports_are_scanned(client, tmp_path):
    from app.state import state

    Image.fromarray(np.zeros((200, WIDTH[5], 3), np.uint8) + 9).save(tmp_path / "late.png")
    import_file(state.archive, tmp_path / "late.png")
    client.post("/api/faces/scan", headers=H)
    wait_for_jobs(client)
    assert client.get("/api/faces").json()["scanned"] == 7


def test_unnamed_lookalikes_are_grouped(client):
    groups = client.get("/api/faces/groups").json()["groups"]
    # A, B and C each turn up in more than one photo; D only once, so no group.
    assert sorted(g["count"] for g in groups) == [2, 3, 3]
    photos = sorted(sorted(f["photo_id"] for f in g["faces"]) for g in groups)
    assert photos == [[1, 2, 4], [1, 3], [3, 4, 5]]


def test_naming_a_group_tags_the_photos(client):
    group = next(g for g in client.get("/api/faces/groups").json()["groups"]
                 if sorted(f["photo_id"] for f in g["faces"]) == [1, 2, 4])
    r = name(client, [f["id"] for f in group["faces"]], "Grandma Ann")
    assert sorted(r["photo_ids"]) == [1, 2, 4]
    for pid in (1, 2, 4):
        assert people_of(client, pid) == ["Grandma Ann"]
    assert [x["person"] and x["person"]["name"] for x in faces_of(client, 1)] == ["Grandma Ann", None]
    # Named faces leave the unnamed groups, and the person page shows their face.
    assert sorted(g["count"] for g in client.get("/api/faces/groups").json()["groups"]) == [2, 3]
    ann = next(p for p in client.get("/api/facets").json()["people"] if p["name"] == "Grandma Ann")
    assert ann["face"] in {f["id"] for f in group["faces"]}


def test_one_example_brings_suggestions(client):
    b1 = faces_of(client, 1)[1]["id"]
    name(client, [b1], "Uncle Bob")
    bob = next(p for p in client.get("/api/facets").json()["people"] if p["name"] == "Uncle Bob")
    s = client.get(f"/api/people/{bob['id']}/suggestions").json()
    assert s["examples"] == 1 and s["source"] == "faces"
    assert [f["photo_id"] for f in s["likely"]] == [3]
    assert s["likely"][0]["score"] > 0.36
    assert client.get("/api/faces").json()["review"] == {str(bob["id"]): 1}
    # The photo page asks about it too.
    b3 = faces_of(client, 3)[0]
    assert b3["suggestion"]["name"] == "Uncle Bob" and b3["suggestion"]["likely"]


def test_rejected_suggestions_stay_rejected(client):
    b1 = faces_of(client, 1)[1]["id"]
    b3 = faces_of(client, 3)[0]["id"]
    name(client, [b1], "Uncle Bob", rejected=[b3])
    bob = next(p for p in client.get("/api/facets").json()["people"] if p["name"] == "Uncle Bob")
    assert client.get(f"/api/people/{bob['id']}/suggestions").json()["likely"] == []
    assert faces_of(client, 3)[0]["suggestion"] is None


def test_hand_named_people_are_matched_to_their_face(client):
    # C was named by hand in the photos C is in (3 also has B, 4 also has A).
    client.post("/api/photos/bulk", json={"ids": [3, 4, 5], "add_people": ["Cousin Cal"]}, headers=H)
    cal = next(p for p in client.get("/api/facets").json()["people"] if p["name"] == "Cousin Cal")
    s = client.get(f"/api/people/{cal['id']}/suggestions").json()
    assert s["source"] == "tagged" and s["examples"] == 0
    want = {faces_of(client, 3)[1]["id"], faces_of(client, 4)[1]["id"], faces_of(client, 5)[0]["id"]}
    assert {f["id"] for f in s["likely"]} == want
    assert client.get("/api/faces").json()["review"][str(cal["id"])] == 3


def test_taking_someone_off_a_photo_unnames_their_face(client):
    a = faces_of(client, 2)[0]["id"]
    name(client, [a], "Grandma Ann")
    client.patch("/api/photos/2", json={"people": []}, headers=H)
    assert faces_of(client, 2)[0]["person"] is None
    # Undo puts the name back on the photo; the face is suggested again rather than silently re-named.
    client.post("/api/history/undo", headers=H)
    assert people_of(client, 2) == ["Grandma Ann"]


def test_unnaming_a_face(client):
    a, b = (f["id"] for f in faces_of(client, 1))
    name(client, [a], "Grandma Ann")
    name(client, [b], "Uncle Bob")
    r = client.post(f"/api/faces/{a}/unname", headers=H).json()
    assert r["photo_ids"] == [1]
    assert people_of(client, 1) == ["Uncle Bob"]
    # Ann has no faces and no photos left, so she's gone; the face isn't offered as her again.
    assert [p["name"] for p in client.get("/api/facets").json()["people"]] == ["Uncle Bob"]


def test_one_face_per_person_per_photo(client):
    a, b = (f["id"] for f in faces_of(client, 1))
    name(client, [a], "Grandma Ann")
    name(client, [b], "Grandma Ann")
    assert [x["person"] and x["person"]["name"] for x in faces_of(client, 1)] == [None, "Grandma Ann"]


def test_ignored_faces_are_not_asked_about(client):
    d = faces_of(client, 6)[0]["id"]
    client.post(f"/api/faces/{d}/ignore", json={"ignored": True}, headers=H)
    assert faces_of(client, 6)[0]["ignored"] is True
    assert client.get("/api/faces").json()["unnamed"] == 8


def test_trashed_photos_drop_out(client):
    client.post("/api/photos/delete", json={"ids": [2]}, headers=H)
    groups = client.get("/api/faces/groups").json()["groups"]
    assert sorted(sorted(f["photo_id"] for f in g["faces"]) for g in groups) == [[1, 3], [1, 4], [3, 4, 5]]
    assert client.get("/api/faces").json()["photos"] == 5


def test_name_needs_a_name(client):
    f = faces_of(client, 1)[0]["id"]
    assert client.post("/api/faces/name", json={"face_ids": [f], "name": "  "}, headers=H).status_code == 400


def test_faces_pack_needs_no_engine(tmp_path):
    from app.ai import packs

    models = tmp_path / "ai" / "models"
    models.mkdir(parents=True)
    for f in packs.FACES.variants[0].files:
        (models / f.name).write_bytes(b"x")
    assert packs.installed_variant("faces") is None  # not verified and recorded yet
    (tmp_path / "ai" / "installed.json").write_text(json.dumps({"packs": {"faces": {
        "variant": "standard", "files": [f.name for f in packs.FACES.variants[0].files]}}}))
    assert packs.installed_variant("faces") is not None
    assert packs.engine_exe() is None
    faces_status = next(p for p in packs.status()["packs"] if p["key"] == "faces")
    assert faces_status["needs_engine"] is False
    assert faces_status["variants"][0]["download_bytes"] == 0
    # Removing it doesn't touch the restoration pack's files.
    packs.remove("faces")
    assert not (models / "det_10g.onnx").exists()


def test_alignment_recovers_a_known_transform():
    angle, scale, shift = 0.3, 1.7, np.array([12.0, -4.0])
    rot = np.array([[np.cos(angle), -np.sin(angle)], [np.sin(angle), np.cos(angle)]])
    src = np.array([[1, 2], [5, 2], [3, 4], [1.5, 6], [4.5, 6]], dtype=np.float64)
    dst = (scale * rot @ src.T).T + shift
    m = ai_faces._similarity(src, dst)
    assert np.allclose(m[:2, :2], scale * rot) and np.allclose(m[:2, 2], shift)


def test_overlapping_boxes_are_merged():
    boxes = np.array([[0, 0, 10, 10], [1, 1, 11, 11], [50, 50, 60, 60]], dtype=np.float32)
    assert sorted(ai_faces._nms(boxes, np.array([0.9, 0.8, 0.7]), 0.4)) == [0, 2]

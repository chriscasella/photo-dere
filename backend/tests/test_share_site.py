from __future__ import annotations

import gzip
import json
import re
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from PIL import Image

H = {"X-Photo-Archive": "1"}
FRONTEND_CSS = Path(__file__).resolve().parents[2] / "frontend" / "src" / "styles.css"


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
        c.ids = [p["id"] for p in c.get("/api/photos").json()["photos"]]
        yield c


def _publish(client, album_id, slug="lake", originals=True):
    from app.share.site import new_secret

    secret = new_secret()
    with client.archive.db() as conn:
        conn.execute("INSERT INTO album_publish (album_id, slug, secret, include_originals) VALUES (?, ?, ?, ?)",
                     (album_id, slug, secret, int(originals)))
    return secret


def _album(client, name, ids, people=()):
    a = client.post("/api/albums", json={"name": name, "photo_ids": ids}, headers=H).json()
    if people:
        client.put(f"/api/albums/{a['id']}/people", json={"people": [{"email": e} for e in people]}, headers=H)
    return a["id"]


def _data(site, secret) -> dict:
    page = site.files[f"/s/{secret}/index.html"].read().decode()
    m = re.search(r'<script type="application/json" id="album-data">(.*?)</script>', page, re.S)
    return json.loads(m.group(1))


def test_site_has_only_shared_albums_with_their_photos(client):
    from app.share import site as S

    lake = _album(client, "Lake house", client.ids[:3], ["ruth@example.com"])
    _album(client, "Private", client.ids[3:5])
    secret = _publish(client, lake)
    client.patch(f"/api/photos/{client.ids[0]}", json={"title": "Porch", "date_text": "summer 1958", "people": ["Grandma"],
                                                       "location": "Lake George", "description": "Grandma's porch.",
                                                       "place": {"lat": 43.41827, "lon": -73.71164, "precision": "exact"}},
                 headers=H)

    site = S.build(client.archive, "The Smith Family")
    paths = set(site.files)
    assert {"/assets/app.js", "/assets/site.css", "/assets/theme.css", "/assets/home.html", "/robots.txt"} <= paths
    assert f"/s/{secret}/index.html" in paths
    assert sum(1 for p in paths if p.startswith(f"/s/{secret}/p/")) == 3
    assert sum(1 for p in paths if p.startswith(f"/s/{secret}/t/")) == 3
    assert [a.slug for a in site.albums] == ["lake"]
    assert site.albums[0].cover and site.albums[0].cover.startswith(f"/s/{secret}/t/")

    data = _data(site, secret)
    assert data["title"] == "The Smith Family"
    assert data["album"] == {"slug": "lake", "name": "Lake house", "description": ""}
    porch = next(p for p in data["photos"] if p["title"] == "Porch")
    assert porch["date"] == "Summer 1958" and porch["year"] == 1958
    assert porch["people"] == ["Grandma"] and porch["place"] == "Lake George" and porch["story"] == "Grandma's porch."
    assert porch["original"] is None and porch["ai"] is None
    # The spot on the map goes up rounded to about a kilometre, never the exact one.
    page = site.files[f"/s/{secret}/index.html"].read().decode()
    assert (porch["lat"], porch["lon"]) == (43.42, -73.71)
    assert "43.418" not in page and "73.711" not in page
    assert next(p for p in data["photos"] if p["title"] != "Porch")["lat"] is None
    # The same details, for searching every album from the list of albums.
    assert json.loads(site.files[f"/s/{secret}/album.json"].read()) == data
    # The map: the app's shapes and town names, including small towns near the photos.
    assert {f"/assets/map/{n}.json.gz" for n in ("land", "borders", "roads")} <= set(site.files)
    assert "/assets/map.js" in site.files and "/assets/map.css" in site.files
    towns = json.loads(gzip.decompress(site.files["/assets/map/labels.json.gz"].read()))
    assert towns == sorted(towns, key=lambda t: -t[3])
    assert any(abs(t[1] - 43.42) < 0.3 and abs(t[2] + 73.71) < 0.3 and t[3] < 10_000 for t in towns)
    # Photos are identified by their random id, never the archive's own numbers or file names.
    assert re.fullmatch(r"[0-9a-f-]{36}", porch["id"])
    assert "scan_" not in page and ".jpg" not in page

    acl = site.acl(["Owner@example.com"])
    assert acl["lake"]["emails"] == ["owner@example.com", "ruth@example.com"]
    assert acl["lake"]["secret"] == secret and acl["lake"]["count"] == 3
    assert site.everyone(["owner@example.com"]) == ["owner@example.com", "ruth@example.com"]


def test_uploaded_pictures_carry_no_hidden_details(client, tmp_path):
    from app.share import site as S

    lake = _album(client, "Lake", client.ids[:6])
    secret = _publish(client, lake)
    site = S.build(client.archive, "Family")
    S.write_to(site, tmp_path / "out")
    pictures = list((tmp_path / "out" / "s" / secret).rglob("*.webp"))
    assert len(pictures) == 12
    for pic in pictures:
        with Image.open(pic) as im:
            assert im.format == "WEBP"
            assert max(im.size) <= 2048
            assert not im.getexif(), pic
            assert "xmp" not in im.info and "exif" not in im.info


def test_text_cannot_break_out_of_the_page(client):
    from app.share import site as S

    lake = _album(client, "</script><script>alert(1)</script>", client.ids[:1])
    client.patch(f"/api/photos/{client.ids[0]}", json={"title": "<img src=x onerror=alert(1)>",
                                                       "description": "a b & </script>"}, headers=H)
    secret = _publish(client, lake)
    site = S.build(client.archive, "Fam <b>ily</b>")
    page = site.files[f"/s/{secret}/index.html"].read().decode()
    assert "<script><" not in page and "</script><script>alert" not in page
    assert "<img src=x" not in page
    assert "<title>&lt;/script&gt;" in page
    data = _data(site, secret)
    assert data["album"]["name"] == "</script><script>alert(1)</script>"
    assert data["photos"][0]["story"] == "a b & </script>"
    assert "<title>Fam &lt;b&gt;ily&lt;/b&gt;</title>" in site.files["/assets/home.html"].read().decode()


def _ai_version(client, photo_id):
    """Give a photo an AI-colorized version and show it in the album."""
    with client.archive.db() as conn:
        row = conn.execute("SELECT * FROM photos WHERE id = ?", (photo_id,)).fetchone()
        src = client.archive.path(row["original_path"])
        rel = f"derivatives/test/{photo_id}-color.jpg"
        dest = client.archive.path(rel)
        dest.parent.mkdir(parents=True, exist_ok=True)
        with Image.open(src) as im:
            im.convert("RGB").save(dest, quality=90)
        cur = conn.execute(
            "INSERT INTO derivatives (photo_id, file_path, operation_type, is_ai_generated, model_name) "
            "VALUES (?, ?, 'colorize', 1, 'DDColor')", (photo_id, rel))
        conn.execute("UPDATE photos SET primary_derivative_id = ? WHERE id = ?", (cur.lastrowid, photo_id))


def test_ai_versions_are_marked_and_originals_go_along_when_asked(client):
    from app.share import site as S

    pid = client.ids[0]
    _ai_version(client, pid)
    lake = _album(client, "Lake", [pid])
    secret = _publish(client, lake, originals=True)
    p = _data(S.build(client.archive, "F"), secret)["photos"][0]
    assert "colorized by a computer" in p["ai"]
    assert p["original"].startswith(f"/s/{secret}/o/") and p["ow"] and p["oh"]
    assert p["src"] != p["original"]

    with client.archive.db() as conn:
        conn.execute("UPDATE album_publish SET include_originals = 0")
    site = S.build(client.archive, "F")
    assert _data(site, secret)["photos"][0]["original"] is None
    assert not any(path.startswith(f"/s/{secret}/o/") for path in site.files)


def test_deleted_photos_and_withdrawn_albums_stay_off(client):
    from app.share import site as S

    lake = _album(client, "Lake", client.ids[:3])
    other = _album(client, "Other", client.ids[3:4])
    secret = _publish(client, lake)
    other_secret = _publish(client, other, slug="other")
    client.post("/api/photos/delete", json={"ids": [client.ids[0]]}, headers=H)
    with client.archive.db() as conn:
        conn.execute("UPDATE album_publish SET wanted = 0 WHERE album_id = ?", (other,))
    site = S.build(client.archive, "F")
    assert len(_data(site, secret)["photos"]) == 2
    assert not any(other_secret in path for path in site.files)
    assert [a.slug for a in site.albums] == ["lake"]


def test_unchanged_photos_keep_their_names_and_changes_show(client):
    from app.share import site as S

    lake = _album(client, "Lake", client.ids[:2], ["ruth@example.com"])
    _publish(client, lake)
    first = S.build(client.archive, "F")
    second = S.build(client.archive, "F")
    assert {p: f.hash for p, f in first.files.items()} == {p: f.hash for p, f in second.files.items()}
    before = S.content_hashes(client.archive, "F")[lake]

    client.patch(f"/api/photos/{client.ids[0]}", json={"title": "New title"}, headers=H)
    assert S.content_hashes(client.archive, "F")[lake] != before
    after_title = S.content_hashes(client.archive, "F")[lake]
    client.put(f"/api/albums/{lake}/people", json={"people": [{"email": "joe@example.com"}]}, headers=H)
    assert S.content_hashes(client.archive, "F")[lake] != after_title


def test_too_many_photos_is_explained(client, monkeypatch):
    from app.share import site as S

    lake = _album(client, "Lake", client.ids)
    _publish(client, lake)
    monkeypatch.setattr(S, "MAX_FILES", 5)
    with pytest.raises(S.SiteError, match="more photos than the free website can hold"):
        S.build(client.archive, "F")


def test_slugs():
    from app.share.site import slug_for

    assert slug_for("Lake house summers!", set()) == "lake-house-summers"
    assert slug_for("Ölmühle & Café", set()) == "olmuhle-cafe"
    assert slug_for("☺☺", set()) == "album"
    again = slug_for("Lake", {"lake"})
    assert again.startswith("lake-") and again != "lake"


def _vars(css: str) -> dict[str, dict[str, str]]:
    """The custom properties in each theme block: light, dark, and the ones both share."""
    blocks: dict[str, dict[str, str]] = {}
    for body in re.findall(r"\{([^{}]*--[^{}]*)\}", css):
        kind = "dark" if "color-scheme: dark" in body else "light" if "color-scheme: light" in body else "shared"
        blocks.setdefault(kind, {}).update(dict(re.findall(r"(--[\w-]+):\s*([^;]+);", body)))
    return blocks


@pytest.mark.skipif(not FRONTEND_CSS.exists(), reason="the app's source isn't here")
def test_website_colors_match_the_app():
    from app.share.site import SITE_DIR

    app_vars = _vars(FRONTEND_CSS.read_text(encoding="utf-8"))
    site_vars = _vars((SITE_DIR / "theme.css").read_text(encoding="utf-8"))
    assert site_vars["light"] == app_vars["light"]
    assert site_vars["dark"] == app_vars["dark"]
    for k, v in site_vars["shared"].items():
        assert app_vars["shared"].get(k) == v, k


def test_site_files_are_packaged():
    spec = (Path(__file__).resolve().parents[2] / "packaging" / "FamilyPhotoArchive.spec").read_text(encoding="utf-8")
    assert '"app" / "share" / "site"' in spec and '"worker.js"' in spec


def _faces(client, photo_id, boxes, ignored=()):
    """Faces found in a photo, as the Faces pack would leave them."""
    with client.archive.db() as conn:
        return [conn.execute("INSERT INTO face_tags (photo_id, bbox_json, embedding_blob, score, ignored) VALUES (?, ?, ?, 0.9, ?)",
                             (photo_id, json.dumps(box), bytes(2048), int(i in ignored))).lastrowid
                for i, box in enumerate(boxes)]


def test_faces_go_up_named_or_waiting_for_a_name(client):
    from app import facematch
    from app.share import site as S

    lake = _album(client, "Lake", client.ids[:2])
    secret = _publish(client, lake)
    right, left, ignored = _faces(client, client.ids[0], [[0.6, 0.2, 0.2, 0.2], [0.1, 0.2, 0.2, 0.2], [0.4, 0.2, 0.1, 0.1]],
                                  ignored={2})
    facematch.name_faces(client.archive, [right], "Grandma")

    site = S.build(client.archive, "Family")
    photos = {p["id"]: p for p in _data(site, secret)["photos"]}
    with client.archive.db() as conn:
        uuid = conn.execute("SELECT uuid FROM photos WHERE id = ?", (client.ids[0],)).fetchone()[0]
    faces = photos[uuid]["faces"]
    # Left to right, the one nobody wants to be asked about left off.
    assert [(f["id"], f["name"]) for f in faces] == [(left, None), (right, "Grandma")]
    assert photos[uuid]["people"] == ["Grandma"]
    for f in faces:
        assert re.fullmatch(rf"/s/{secret}/f/[0-9a-f]{{32}}\.webp", f["src"]) and f["src"] in site.files
    assert all(p["faces"] == [] for p in photos.values() if p["id"] != uuid)

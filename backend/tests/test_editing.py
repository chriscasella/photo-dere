from __future__ import annotations

import time
import xml.etree.ElementTree as ET

import numpy as np
import pytest
from fastapi.testclient import TestClient
from PIL import Image, ImageDraw

from app import editing, imaging, jpegmeta, xmp
from app.editing import EditParams

H = {"X-Photo-Archive": "1"}


# --- Pure rendering ----------------------------------------------------------


def test_params_are_clamped_and_normalized():
    p = EditParams.from_dict({"rotate": -90, "straighten": 40, "brightness": 500, "crop": [0, 0, 1, 1]})
    assert (p.rotate, p.straighten, p.brightness, p.crop) == (270, 15.0, 100, None)
    assert EditParams.from_dict({}).is_identity
    with pytest.raises(ValueError):
        EditParams.from_dict({"rotate": 45})


def test_rotate_swaps_dimensions():
    img = Image.new("RGB", (400, 300))
    assert editing.render(img, EditParams(rotate=90)).size == (300, 400)
    assert editing.render(img, EditParams(rotate=180)).size == (400, 300)


def test_rotate_clockwise():
    img = Image.new("RGB", (40, 20), "black")
    img.putpixel((0, 0), (255, 0, 0))  # top-left
    out = editing.render(img, EditParams(rotate=90))
    assert out.getpixel((out.width - 1, 0)) == (255, 0, 0)  # now top-right


def test_straighten_keeps_aspect_and_has_no_blank_corners():
    img = Image.new("RGB", (800, 600), (200, 180, 150))
    out = editing.render(img, EditParams(straighten=5))
    assert abs(out.width / out.height - 800 / 600) < 0.01
    for corner in [(0, 0), (out.width - 1, 0), (0, out.height - 1), (out.width - 1, out.height - 1)]:
        assert out.getpixel(corner) != (0, 0, 0)


def test_crop_fractions():
    img = Image.new("RGB", (1000, 500))
    out = editing.render(img, EditParams(crop=(0.1, 0.2, 0.5, 0.6)))
    assert out.size == (500, 300)


def test_auto_levels_restores_faded_contrast():
    rng = np.random.default_rng(0)
    faded = (rng.random((200, 200, 3)) * 80 + 100).astype(np.uint8)  # values squeezed into 100..180
    out = np.asarray(editing.render(Image.fromarray(faded), EditParams(auto_levels=True)))
    assert out.min() <= 5 and out.max() >= 250


def test_auto_levels_keeps_sepia_tone():
    """A faded sepia print gets its contrast back but stays sepia: no invented colors."""
    rng = np.random.default_rng(1)
    luma = rng.random((200, 200)) * 0.35 + 0.35  # faded: squeezed into the middle
    sepia = np.stack([luma * 1.0, luma * 0.85, luma * 0.65], axis=-1)
    img = Image.fromarray((sepia * 255).astype(np.uint8))
    assert editing.is_toned_monochrome(img)
    out = np.asarray(editing.render(img, EditParams(auto_levels=True)), dtype=np.float32)
    assert out.max() - out.min() > 200  # contrast restored
    r, g, b = out[..., 0].mean(), out[..., 1].mean(), out[..., 2].mean()
    assert r > g > b  # still warm-toned, not shifted toward blue


def _scene() -> np.ndarray:
    """A simple colorful 'photo': blue sky, green grass, skin-toned figure, red car."""
    img = np.zeros((240, 320, 3), dtype=np.float32)
    img[:120] = (0.45, 0.65, 0.9)
    img[120:] = (0.3, 0.6, 0.25)
    img[60:200, 130:180] = (0.9, 0.7, 0.6)
    img[170:220, 200:300] = (0.8, 0.15, 0.15)
    return img


def test_color_photo_is_not_treated_as_monochrome():
    rng = np.random.default_rng(2)
    assert not editing.is_toned_monochrome(Image.fromarray(rng.integers(0, 255, (100, 100, 3), dtype=np.uint8)))
    assert not editing.is_toned_monochrome(Image.fromarray((_scene() * 255).astype(np.uint8)))


def test_badly_faded_color_print_still_counts_as_color():
    """1970s print whose cyan dye has faded: everything washed out and magenta-red."""
    faded = _scene() * 0.45 + np.array([0.5, 0.3, 0.38]) * 0.55
    img = Image.fromarray((np.clip(faded, 0, 1) * 255).astype(np.uint8))
    assert not editing.is_toned_monochrome(img)
    out = np.asarray(editing.render(img, EditParams(auto_levels=True)), dtype=np.float32)
    sky = out[:100, :100].mean(axis=(0, 1))
    assert sky[2] > sky[0]  # the sky is blue again


@pytest.mark.parametrize("tint", [(1.0, 0.85, 0.65), (0.7, 0.85, 1.0), (1, 1, 1)])
def test_toned_prints_with_wide_range_are_monochrome(tint):
    """Sepia, cyanotype and neutral prints with full tonal range plus paper texture."""
    rng = np.random.default_rng(3)
    y, x = np.mgrid[0:240, 0:320]
    luma = 0.5 + 0.4 * np.sin(x / 30) * np.cos(y / 40) + rng.normal(0, 0.03, (240, 320))
    img = np.clip(luma[..., None] * np.array(tint) + 0.05, 0, 1)
    assert editing.is_toned_monochrome(Image.fromarray((img * 255).astype(np.uint8)))


def test_brightness_and_exposure_direction():
    grey = Image.new("RGB", (10, 10), (100, 100, 100))
    assert editing.render(grey, EditParams(brightness=50)).getpixel((0, 0))[0] > 100
    assert editing.render(grey, EditParams(exposure=-1)).getpixel((0, 0))[0] < 100
    assert editing.render(grey, EditParams(contrast=50)).getpixel((0, 0))[0] < 100  # below mid-grey gets darker


@pytest.mark.parametrize("tilt", [-4.0, 2.5, 6.0])
def test_detect_skew_finds_tilt(tilt):
    img = Image.new("RGB", (900, 650), (235, 230, 220))
    d = ImageDraw.Draw(img)
    d.rectangle((120, 110, 780, 540), outline=(30, 30, 30), width=6)  # a print's edge
    for y in range(180, 520, 60):
        d.line((160, y, 740, y), fill=(60, 60, 60), width=3)
    tilted = img.rotate(tilt, resample=Image.Resampling.BICUBIC, fillcolor=(235, 230, 220))  # counter-clockwise
    assert editing.detect_skew(tilted) == pytest.approx(tilt, abs=0.3)  # straighten clockwise by the same amount


def test_detect_skew_leaves_level_photo_alone():
    img = Image.new("RGB", (600, 400), (235, 230, 220))
    ImageDraw.Draw(img).rectangle((80, 60, 520, 340), outline=(30, 30, 30), width=6)
    assert editing.detect_skew(img) == 0.0


# --- JPEG metadata splicing ----------------------------------------------------


def test_xmp_splice_keeps_image_data(tmp_path):
    path = tmp_path / "x.jpg"
    Image.new("RGB", (64, 48), (10, 120, 200)).save(path, quality=90)
    before = Image.open(path).tobytes()
    jpegmeta.write_xmp(path, b"<x>first</x>")
    jpegmeta.write_xmp(path, b"<x>second</x>")
    assert jpegmeta.read_xmp(path) == b"<x>second</x>"
    assert path.read_bytes().count(jpegmeta.XMP_HEADER) == 1
    with Image.open(path) as im:
        assert im.tobytes() == before


# --- Through the API ---------------------------------------------------------


@pytest.fixture
def client(tmp_path, scans):
    from app.importer import import_file
    from app.main import app
    from app.state import state

    with TestClient(app) as c:
        c.post("/api/archive", json={"path": str(tmp_path / "Family Archive")}, headers=H)
        import_file(state.archive, scans / "a.jpg")  # 400x300
        c.archive = state.archive
        yield c


def _wait(client, job_id, timeout=30):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        job = next(j for j in client.get("/api/jobs").json()["jobs"] if j["id"] == job_id)
        if job["status"] not in ("queued", "running"):
            return job
        time.sleep(0.05)
    raise AssertionError("job did not finish")


def test_live_preview(client):
    r = client.get("/api/photos/1/render", params={"params": '{"rotate": 90}', "size": 300})
    assert r.status_code == 200
    assert r.headers["content-type"] == "image/webp"
    with Image.open(__import__("io").BytesIO(r.content)) as im:
        assert im.size == (225, 300)
    assert client.get("/api/photos/1/render", params={"params": '{"rotate": 45}'}).status_code == 400


def test_save_edit_creates_shown_version_and_keeps_original(client):
    archive = client.archive
    with archive.db() as conn:
        original = archive.path(conn.execute("SELECT original_path FROM photos").fetchone()[0])
    original_hash = imaging.sha256_file(original)
    client.patch("/api/photos/1", json={"title": "Lake house", "people": ["Joe"]}, headers=H)
    v_before = client.get("/api/photos").json()["photos"][0]["v"]

    assert client.post("/api/photos/1/edits", json={"params": {}}, headers=H).status_code == 400
    r = client.post(
        "/api/photos/1/edits",
        json={"params": {"rotate": 90, "crop": [0, 0, 1, 0.5], "auto_levels": True}},
        headers=H,
    )
    job = _wait(client, r.json()["job_id"])
    assert job["status"] == "done", job
    vid = job["result"]["version_id"]

    versions = client.get("/api/photos/1/versions").json()["versions"]
    assert [v["kind"] for v in versions] == ["original", "edit"]
    assert versions[1]["shown"] and not versions[0]["shown"]
    assert (versions[1]["width"], versions[1]["height"]) == (300, 200)
    assert versions[1]["params"]["rotate"] == 90

    assert client.get("/api/photos").json()["photos"][0]["v"] != v_before
    assert client.get("/api/photos/1/thumb").status_code == 200
    assert client.get(f"/api/photos/1/versions/{vid}/preview").status_code == 200

    # The new file carries the photo's details and says where it came from.
    with archive.db() as conn:
        deriv_path = archive.path(conn.execute("SELECT file_path FROM derivatives").fetchone()[0])
    root = ET.fromstring(jpegmeta.read_xmp(deriv_path))
    assert root.find(".//dc:title/rdf:Alt/rdf:li", xmp.NS).text == "Lake house"
    assert root.find(".//fpa:Operation", xmp.NS).text == "edit"
    assert root.find(".//fpa:AIGenerated", xmp.NS).text == "False"

    # Later edits to details are re-embedded in the version.
    client.patch("/api/photos/1", json={"title": "Lake house, 1954"}, headers=H)
    root = ET.fromstring(jpegmeta.read_xmp(deriv_path))
    assert root.find(".//dc:title/rdf:Alt/rdf:li", xmp.NS).text == "Lake house, 1954"

    assert imaging.sha256_file(original) == original_hash


def test_switch_and_remove_versions(client):
    job = _wait(client, client.post("/api/photos/1/edits", json={"params": {"brightness": 30}}, headers=H).json()["job_id"])
    vid = job["result"]["version_id"]

    r = client.post("/api/photos/1/shown-version", json={"version_id": 0}, headers=H).json()
    assert [v["shown"] for v in r["versions"]] == [True, False]
    client.post("/api/photos/1/shown-version", json={"version_id": vid}, headers=H)

    r = client.post(f"/api/photos/1/versions/{vid}/remove", headers=H).json()
    assert [v["id"] for v in r["versions"]] == [0]
    assert r["versions"][0]["shown"]  # falls back to the original
    assert client.post("/api/photos/1/versions/0/remove", headers=H).status_code == 400
    assert client.post("/api/photos/1/shown-version", json={"version_id": vid}, headers=H).status_code == 404
    # A notification may still show the removed version's picture: it falls back to the photo.
    r = client.get(f"/api/photos/1/versions/{vid}/thumb", follow_redirects=False)
    assert r.status_code == 307 and r.headers["location"] == "/api/photos/1/thumb"
    assert client.get(f"/api/photos/1/versions/{vid}/thumb").status_code == 200
    assert client.get(f"/api/photos/999/versions/{vid}/thumb").status_code == 404


def test_edit_on_top_of_another_version(client):
    first = _wait(client, client.post("/api/photos/1/edits", json={"params": {"rotate": 90}}, headers=H).json()["job_id"])
    base = first["result"]["version_id"]
    second = _wait(client, client.post("/api/photos/1/edits", json={"base": base, "params": {"rotate": 90}}, headers=H).json()["job_id"])
    versions = client.get("/api/photos/1/versions").json()["versions"]
    assert versions[2]["base"] == base
    assert (versions[2]["width"], versions[2]["height"]) == (400, 300)  # two quarter turns
    assert second["status"] == "done"


def test_auto_straighten_endpoint(client):
    assert client.get("/api/photos/1/auto-straighten").json()["angle"] == pytest.approx(0, abs=10)

from __future__ import annotations

import time
import xml.etree.ElementTree as ET

import numpy as np
import pytest
from fastapi.testclient import TestClient
from PIL import Image

from app import config, imaging, jpegmeta, xmp
from app.ai import colorize, runtime

H = {"X-Photo-Archive": "1"}
WARM = (15.0, 35.0)  # a/b the fake model predicts everywhere


def _fake_model(path, ab=WARM):
    pytest.importorskip("onnx")
    from tests.fake_models import fake_colorizer

    fake_colorizer(path, ab)


@pytest.fixture(autouse=True)
def fresh_runtime(monkeypatch):
    monkeypatch.setattr(runtime, "_session", None)
    monkeypatch.setattr(runtime, "_gpu_failed", False)
    monkeypatch.setattr(runtime, "_last_seconds", {})
    yield
    runtime.release()


@pytest.fixture
def models(tmp_path, monkeypatch):
    d = tmp_path / "models"
    d.mkdir()
    monkeypatch.setenv("PHOTO_ARCHIVE_MODELS_DIR", str(d))
    _fake_model(d / runtime.MODELS["ddcolor_modelscope"].file)
    return d


def _grey(w=640, h=480) -> Image.Image:
    ramp = np.tile(np.linspace(20, 235, w, dtype=np.float32), (h, 1))
    ramp[h // 3: h // 2, w // 4: w // 2] = 128  # a block of detail
    return Image.fromarray(ramp.astype(np.uint8)).convert("RGB")


# --- Color maths -----------------------------------------------------------


def test_lab_round_trip():
    rgb = np.random.default_rng(1).random((64, 64, 3), dtype=np.float32)
    back = colorize.lab_to_rgb(colorize.rgb_to_lab(rgb))
    assert np.abs(back - rgb).max() < 1e-3
    assert np.abs(colorize.lightness(rgb) - colorize.rgb_to_lab(rgb)[..., 0]).max() < 1e-3


def test_model_input_is_grey_and_sized():
    sepia = Image.new("RGB", (900, 600), (180, 140, 90))
    x = colorize.model_input(sepia)
    assert x.shape == (1, 3, 512, 512) and x.dtype == np.float32
    assert np.allclose(x[0, 0], x[0, 1], atol=1e-4) and np.allclose(x[0, 1], x[0, 2], atol=1e-4)
    assert 0.0 <= x.min() and x.max() <= 1.0


def test_color_is_added_and_full_size_detail_kept():
    img = _grey(1000, 700)
    ab = np.empty((2, 512, 512), np.float32)
    ab[0], ab[1] = WARM
    out = colorize.apply_color(img, ab)
    assert out.size == img.size
    src = np.asarray(img, dtype=np.float32) / 255
    res = np.asarray(out, dtype=np.float32) / 255
    # lightness comes from the full-size scan, not the 512px model input
    assert np.abs(colorize.lightness(src) - colorize.lightness(res)).mean() < 1.0
    mid = res[350, 600]
    assert mid[0] > mid[1] > mid[2]  # warm


def test_strength_scales_color():
    img = _grey(300, 200)
    ab = np.full((2, 512, 512), 30.0, np.float32)
    weak = np.asarray(colorize.apply_color(img, ab, 0.5), dtype=np.int16)
    strong = np.asarray(colorize.apply_color(img, ab, 1.5), dtype=np.int16)
    spread = lambda a: (a.max(axis=2) - a.min(axis=2)).mean()  # noqa: E731
    assert spread(strong) > spread(weak) * 2
    assert colorize.clamp_strength("x") == 1.0 and colorize.clamp_strength(9) == 1.5
    assert colorize.clamp_strength(float("nan")) == 1.0


def test_large_photo_processed_in_strips(monkeypatch):
    monkeypatch.setattr(colorize, "STRIP_ROWS", 37)
    img = _grey(500, 400)
    ab = np.full((2, 512, 512), 20.0, np.float32)
    strips = np.asarray(colorize.apply_color(img, ab))
    monkeypatch.setattr(colorize, "STRIP_ROWS", 10_000)
    whole = np.asarray(colorize.apply_color(img, ab))
    assert np.array_equal(strips, whole)


# --- Runtime ------------------------------------------------------------------


def test_missing_models_are_unavailable(tmp_path, monkeypatch):
    monkeypatch.setenv("PHOTO_ARCHIVE_MODELS_DIR", str(tmp_path / "nothing"))
    assert runtime.available("colorize") == []
    with pytest.raises(runtime.ModelUnavailable):
        runtime.run("ddcolor_modelscope", np.zeros((1, 3, 512, 512), np.float32))


@pytest.mark.parametrize("device", ["cpu", "auto"])
def test_runs_fake_model(models, device):
    config.update(ai_device=device)
    assert [m.key for m in runtime.available("colorize")] == ["ddcolor_modelscope"]
    out = runtime.run("ddcolor_modelscope", colorize.model_input(_grey()))
    assert out.shape == (1, 2, 512, 512)
    assert np.allclose(out[0, 0], WARM[0]) and np.allclose(out[0, 1], WARM[1])
    assert runtime.expected_seconds("ddcolor_modelscope") is not None


def test_gpu_failure_falls_back_to_processor(models, monkeypatch):
    real = runtime._create
    calls = []

    def flaky(path, device):
        calls.append(device)
        if device == "gpu":
            raise RuntimeError("DirectML device removed")
        return real(path, device)

    monkeypatch.setattr(runtime, "_wants_gpu", lambda: not runtime._gpu_failed)
    monkeypatch.setattr(runtime, "_create", flaky)
    out = runtime.run("ddcolor_modelscope", colorize.model_input(_grey()))
    assert out.shape == (1, 2, 512, 512)
    assert calls == ["gpu", "cpu"]
    runtime.run("ddcolor_modelscope", colorize.model_input(_grey()))
    assert calls == ["gpu", "cpu"]  # the processor session is reused; the GPU isn't retried


# --- Through the API ------------------------------------------------------------


@pytest.fixture
def client(tmp_path, models):
    from app.main import app
    from app.importer import import_file
    from app.state import state

    src = tmp_path / "grey.jpg"
    _grey(800, 600).save(src, quality=92)
    with TestClient(app) as c:
        c.post("/api/archive", json={"path": str(tmp_path / "Family Archive")}, headers=H)
        import_file(state.archive, src)
        c.archive = state.archive
        yield c


def _wait(client, job_id, timeout=60):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        job = next(j for j in client.get("/api/jobs").json()["jobs"] if j["id"] == job_id)
        if job["status"] not in ("queued", "running"):
            return job
        time.sleep(0.05)
    raise AssertionError("job did not finish")


def test_ai_status_lists_installed_models(client):
    r = client.get("/api/ai").json()
    assert [m["key"] for m in r["colorize"]] == ["ddcolor_modelscope"]
    assert r["colorize"][0]["title"] == "Natural"
    assert r["device"] in ("graphics card", "processor")


def test_colorize_check(client):
    assert client.get("/api/photos/1/colorize-check").json() == {"monochrome": True}


def test_colorize_creates_labelled_ai_version(client):
    archive = client.archive
    with archive.db() as conn:
        original = archive.path(conn.execute("SELECT original_path FROM photos").fetchone()[0])
    original_hash = imaging.sha256_file(original)
    client.patch("/api/photos/1", json={"title": "Grandpa's car"}, headers=H)

    assert client.post("/api/photos/1/colorize", json={"model": "ddcolor_artistic"}, headers=H).status_code == 409
    assert client.post("/api/photos/1/colorize", json={"base": 99}, headers=H).status_code == 404
    job = _wait(client, client.post("/api/photos/1/colorize", json={"strength": 1.2}, headers=H).json()["job_id"])
    assert job["status"] == "done", job
    assert runtime._session is None  # the model is unloaded once nothing else is waiting

    vs = client.get("/api/photos/1/versions").json()["versions"]
    assert [v["kind"] for v in vs] == ["original", "colorize"]
    v = vs[1]
    assert v["is_ai"] and v["label"] == "Colorized"
    assert vs[0]["shown"] and not v["shown"]  # not put in the album until someone chooses to
    assert v["model"] == "DDColor (modelscope)"
    assert v["params"] == {"model": "ddcolor_modelscope", "strength": 1.2}
    assert (v["width"], v["height"]) == (800, 600)

    with archive.db() as conn:
        path = archive.path(conn.execute("SELECT file_path FROM derivatives").fetchone()[0])
    with Image.open(path) as im:
        px = np.asarray(im.convert("RGB"), dtype=np.int16)
    assert (px[..., 0] - px[..., 2]).mean() > 10  # warm color was added

    root = ET.fromstring(jpegmeta.read_xmp(path))
    assert root.find(".//fpa:Operation", xmp.NS).text == "colorize"
    assert root.find(".//fpa:AIGenerated", xmp.NS).text == "True"
    assert root.find(".//fpa:AIModel", xmp.NS).text == "DDColor (modelscope)"
    assert root.find(".//dc:title/rdf:Alt/rdf:li", xmp.NS).text == "Grandpa's car"

    assert imaging.sha256_file(original) == original_hash


def test_edit_a_colorized_version(client):
    job = _wait(client, client.post("/api/photos/1/colorize", json={}, headers=H).json()["job_id"])
    vid = job["result"]["version_id"]
    job = _wait(client, client.post("/api/photos/1/edits", json={"base": vid, "params": {"rotate": 90}},
                                    headers=H).json()["job_id"])
    assert job["status"] == "done", job
    vs = client.get("/api/photos/1/versions").json()["versions"]
    assert [v["kind"] for v in vs] == ["original", "colorize", "edit"]
    assert vs[2]["base"] == vid and not vs[2]["is_ai"]


# --- The real model (only when it has been exported into models/) ------------


REAL_MODEL = runtime.paths.resource_dir() / "models" / runtime.MODELS["ddcolor_artistic"].file


@pytest.mark.skipif(not REAL_MODEL.is_file(), reason="DDColor model not exported into models/")
def test_real_model_adds_plausible_color(monkeypatch):
    monkeypatch.delenv("PHOTO_ARCHIVE_MODELS_DIR", raising=False)
    config.update(ai_device="cpu")
    # A grey sky over grey grass: DDColor should make the top bluer than the bottom.
    h, w = 480, 640
    arr = np.zeros((h, w), np.float32)
    arr[: h // 2] = np.linspace(200, 170, h // 2)[:, None]
    rng = np.random.default_rng(0)
    arr[h // 2:] = 90 + rng.normal(0, 18, (h - h // 2, w))
    img = Image.fromarray(np.clip(arr, 0, 255).astype(np.uint8)).convert("RGB")
    out = np.asarray(colorize.colorize(img, lambda x: runtime.run("ddcolor_artistic", x)), dtype=np.float32)
    assert out.shape == (h, w, 3)
    assert (out.max(axis=2) - out.min(axis=2)).mean() > 4  # color was added

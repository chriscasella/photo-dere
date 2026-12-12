from __future__ import annotations

import hashlib
import http.server
import io
import json
import sys
import threading
import time
import zipfile
from functools import partial
from pathlib import Path

import numpy as np
import pytest
from fastapi.testclient import TestClient
from PIL import Image

from app import config, imaging
from app.ai import colorize as C
from app.ai import generative as G
from app.ai import packs

H = {"X-Photo-Archive": "1"}
FAKE_SD = Path(__file__).with_name("fake_sd.py")


def _wait(client, job_id, timeout=60):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        job = next(j for j in client.get("/api/jobs").json()["jobs"] if j["id"] == job_id)
        if job["status"] not in ("queued", "running"):
            return job
        time.sleep(0.05)
    raise AssertionError("job did not finish")


def _photo(seed=0, size=(400, 300)) -> Image.Image:
    rng = np.random.default_rng(seed)
    base = np.tile(np.linspace(30, 220, size[0], dtype=np.float32), (size[1], 1))
    base += rng.normal(0, 12, base.shape)
    base[size[1] // 3: size[1] // 2, size[0] // 4: size[0] // 2] = 60  # a dark block to line up on
    g = np.clip(base, 0, 255).astype(np.uint8)
    return Image.fromarray(np.stack([g, g, g], -1))


# --- Fitting results back onto the photo -----------------------------------------------


def test_work_size_keeps_shape_and_multiples_of_16():
    for w, h in [(615, 872), (6000, 4000), (400, 3000), (1000, 1000)]:
        ww, hh = G.work_size(w, h)
        assert ww % 16 == 0 and hh % 16 == 0
        assert abs(ww / hh - w / h) < 0.03 or not 0.25 < w / h < 4
        assert 0.6 * G.TARGET_PIXELS < ww * hh < 1.4 * G.TARGET_PIXELS


def test_find_shift_recovers_a_nudge():
    img = np.asarray(_photo().convert("L"), np.float32)
    moved = np.roll(img, (7, -5), axis=(0, 1))
    assert G.find_shift(img, moved) == (-7, 5)
    assert G.find_shift(img, img) == (0, 0)
    back = G.shift_image(moved, -7, 5)
    assert np.abs(back[20:-20, 20:-20] - img[20:-20, 20:-20]).max() == 0


def test_faithful_color_keeps_the_real_detail():
    base = _photo()
    small = base.resize(G.work_size(*base.size))
    tinted = np.roll(np.asarray(small, np.float32), (6, -4), axis=(0, 1)) * np.array([1.0, 0.8, 0.55])
    result = Image.fromarray(np.clip(tinted, 0, 255).astype(np.uint8))
    out = G.faithful_color(base, result)
    assert out.size == base.size  # full resolution, not the model's size
    L_base = C.lightness(np.asarray(base, np.float32) / 255)
    L_out = C.lightness(np.asarray(out, np.float32) / 255)
    assert np.abs(L_base - L_out).mean() < 1.0  # the photo's own light and detail
    lab = C.rgb_to_lab(np.asarray(out, np.float32) / 255)
    assert lab[..., 2].mean() > 5  # warm: the model's color came through


def test_redrawn_matches_the_photo_shape():
    base = _photo(size=(615, 872))
    result = base.resize(G.work_size(*base.size))
    out = G.redrawn(base, result)
    assert abs(out.width / out.height - base.width / base.height) < 0.002


# --- Your own model -----------------------------------------------------------------


def _model_files(tmp_path):
    files = {}
    for k in ("diffusion_model", "vae", "llm", "lora"):
        p = tmp_path / "mine" / f"{k}.gguf"
        p.parent.mkdir(exist_ok=True)
        p.write_bytes(b"x")
        files[k] = str(p)
    return files


def test_custom_model_validation(tmp_path):
    files = _model_files(tmp_path)
    with pytest.raises(G.GenerativeError, match="name"):
        G.validate_custom({**files, "name": " "})
    with pytest.raises(G.GenerativeError, match="Couldn't find"):
        G.validate_custom({**files, "name": "Mine", "vae": str(tmp_path / "nope.safetensors")})
    with pytest.raises(G.GenerativeError, match="key=value"):
        G.validate_custom({**files, "name": "Mine", "model_args": "x; rm -rf"})
    with pytest.raises(G.GenerativeError, match="sampling"):
        G.validate_custom({**files, "name": "Mine", "sampling_method": "magic"})
    p = G.validate_custom({**files, "name": "Mine", "steps": "12", "cfg_scale": "2.5", "flow_shift": ""})
    assert p.steps == 12 and p.cfg_scale == 2.5 and p.flow_shift is None and p.custom


def test_command_uses_the_profile(tmp_path, monkeypatch):
    monkeypatch.setenv("PHOTO_ARCHIVE_SD_CLI", json.dumps(["sd"]))
    files = _model_files(tmp_path)
    p = G.validate_custom({**files, "name": "Mine", "model_args": "a=1,b=two", "steps": 8, "cfg_scale": 1, "flow_shift": 3})
    cmd = G.build_command(p, Path("in.png"), Path("out.png"), "Fix it", (768, 1088))
    assert cmd[0] == "sd"
    assert cmd[cmd.index("--model-args") + 1] == "a=1,b=two"
    assert cmd[cmd.index("-p") + 1] == "Fix it <lora:lora:1>"
    assert cmd[cmd.index("--lora-model-dir") + 1] == str(Path(files["lora"]).parent)
    assert cmd[cmd.index("-W") + 1] == "768" and cmd[cmd.index("-H") + 1] == "1088"
    assert "--flow-shift" in cmd and "--offload-to-cpu" in cmd


# --- The tools through the API -------------------------------------------------------------


@pytest.fixture
def client(tmp_path, scans, monkeypatch):
    from app.main import app
    from app.state import state

    monkeypatch.setenv("PHOTO_ARCHIVE_SD_CLI", json.dumps([sys.executable, str(FAKE_SD)]))
    with TestClient(app) as c:
        assert c.post("/api/archive", json={"path": str(tmp_path / "Family Archive")}, headers=H).status_code == 200
        job = _wait(c, c.post("/api/imports", json={"paths": [str(scans / "a.jpg")]}, headers=H).json()["job_id"])
        assert job["status"] == "done", job
        c.archive = state.archive
        c.tmp = tmp_path
        yield c


def _add_model(client):
    files = _model_files(client.tmp)
    r = client.post("/api/ai/models", json={**files, "name": "My Model", "steps": 8, "cfg_scale": 1}, headers=H)
    assert r.status_code == 200, r.text
    return r.json()


def test_tools_unavailable_until_a_model_is_set_up(client):
    tools = client.get("/api/ai").json()["tools"]
    assert tools["available"] is False and tools["model"] is None
    assert [t["key"] for t in tools["tasks"]] == ["colorize", "restore", "restore_color", "enhance", "cleanup"]
    r = client.post("/api/photos/1/ai-edit", json={"task": "restore"}, headers=H)
    assert r.status_code == 409


def test_custom_model_runs_every_tool(client):
    s = _add_model(client)
    assert s["active_model"].startswith("custom-") and s["models"][0]["name"] == "My Model"
    assert client.get("/api/ai").json()["tools"]["available"] is True
    original = client.archive.path("originals")
    before = sorted(p.read_bytes()[:64] for p in original.rglob("*.jpg"))

    job = _wait(client, client.post("/api/photos/1/ai-edit", json={"task": "colorize"}, headers=H).json()["job_id"])
    assert job["status"] == "done", job
    job = _wait(client, client.post("/api/photos/1/ai-edit", json={"task": "restore_color"}, headers=H).json()["job_id"])
    assert job["status"] == "done", job
    # The notification names its photo and tool, so it can link back to the new version.
    assert job["task_title"] == "Restore and Add Color"
    assert job["photo"]["filename"] and job["photo"]["trashed"] is False
    assert job["result"]["photo_id"] == 1 and job["result"]["version_id"] > 0
    job = _wait(client, client.post("/api/photos/1/ai-edit", json={"task": "colorize", "mode": "repaint"},
                                    headers=H).json()["job_id"])
    assert job["status"] == "done", job

    vs = client.get("/api/photos/1/versions").json()["versions"]
    assert [v["label"] for v in vs] == ["Original scan", "Colorized", "Restored & Colorized", "Colorized (repainted)"]
    assert all(v["is_ai"] and not v["shown"] and v["model"] == "My Model" for v in vs[1:])
    assert vs[1]["params"]["mode"] == "faithful" and vs[3]["params"]["mode"] == "repaint"
    assert (vs[1]["width"], vs[1]["height"]) == (400, 300)  # faithful keeps the scan's full size
    assert abs(vs[2]["width"] / vs[2]["height"] - 400 / 300) < 0.01
    assert sorted(p.read_bytes()[:64] for p in original.rglob("*.jpg")) == before  # scan untouched
    assert G.expected_seconds(G.active_profile()) is not None  # remembered for next time


def test_default_colorize_mode_comes_from_settings(client):
    _add_model(client)
    s = client.put("/api/ai/settings", json={"colorize_mode": "repaint"}, headers=H).json()
    assert s["settings"]["colorize_mode"] == "repaint"
    job = _wait(client, client.post("/api/photos/1/ai-edit", json={"task": "colorize"}, headers=H).json()["job_id"])
    assert client.get("/api/photos/1/versions").json()["versions"][-1]["params"]["mode"] == "repaint", job
    assert client.put("/api/ai/settings", json={"colorize_mode": "wild"}, headers=H).status_code == 400


def test_custom_prompts_are_used_and_reset(client, tmp_path, monkeypatch):
    _add_model(client)
    log = tmp_path / "args.log"
    monkeypatch.setenv("FAKE_SD_ARGS_LOG", str(log))
    client.put("/api/ai/settings", json={"prompts": {"restore": "Make it look new.", "bogus": "x"}}, headers=H)
    assert G.settings()["prompts"] == {"restore": "Make it look new."}
    _wait(client, client.post("/api/photos/1/ai-edit", json={"task": "restore"}, headers=H).json()["job_id"])
    args = log.read_text(encoding="utf-8").strip().split("\x1f")
    assert args[args.index("-p") + 1].startswith("Make it look new.")
    # Setting the default text back clears the override.
    client.put("/api/ai/settings", json={"prompts": {"restore": G.TASKS["restore"].prompt}}, headers=H)
    assert G.settings()["prompts"] == {}


def test_ask_ai_uses_the_request_and_can_start_from_an_ai_version(client, tmp_path, monkeypatch):
    _add_model(client)
    log = tmp_path / "args.log"
    monkeypatch.setenv("FAKE_SD_ARGS_LOG", str(log))
    assert client.post("/api/photos/1/ai-edit", json={"task": "custom", "prompt": "   "},
                       headers=H).status_code == 400
    colorized = _wait(client, client.post("/api/photos/1/ai-edit", json={"task": "colorize"},
                                          headers=H).json()["job_id"])["result"]["version_id"]
    request = "make the girl's hair a lighter shade of   blonde"
    job = _wait(client, client.post("/api/photos/1/ai-edit",
                                    json={"task": "custom", "prompt": request, "base": colorized},
                                    headers=H).json()["job_id"])
    assert job["status"] == "done", job
    assert job["task_title"] == "“Make the girl's hair a lighter shade of blonde”"
    prompt = log.read_text(encoding="utf-8").strip().splitlines()[-1].split("\x1f")
    prompt = prompt[prompt.index("-p") + 1]
    assert prompt.startswith("make the girl's hair a lighter shade of blonde. Change only what is asked.")
    v = client.get("/api/photos/1/versions").json()["versions"][-1]
    assert v["label"] == "Make the girl's hair a lighter…"
    assert v["params"]["prompt"] == "make the girl's hair a lighter shade of blonde"
    assert v["base"] == colorized and v["is_ai"] and not v["shown"]


def test_engine_failure_is_explained(client, monkeypatch):
    _add_model(client)
    monkeypatch.setenv("FAKE_SD_MODE", "oom")
    job = _wait(client, client.post("/api/photos/1/ai-edit", json={"task": "restore"}, headers=H).json()["job_id"])
    assert job["status"] == "failed" and "ran out of memory" in job["error"]
    assert len(client.get("/api/photos/1/versions").json()["versions"]) == 1


def test_cancelling_stops_the_engine(client, monkeypatch):
    _add_model(client)
    monkeypatch.setenv("FAKE_SD_MODE", "slow")
    job_id = client.post("/api/photos/1/ai-edit", json={"task": "enhance"}, headers=H).json()["job_id"]
    deadline = time.monotonic() + 20
    while time.monotonic() < deadline:
        job = next(j for j in client.get("/api/jobs").json()["jobs"] if j["id"] == job_id)
        if job["status"] == "running" and job["progress"] >= 0.3:
            break
        time.sleep(0.1)
    assert job["progress"] >= 0.3, job  # sampling progress came through
    client.post(f"/api/jobs/{job_id}/cancel", headers=H)
    job = _wait(client, job_id, timeout=15)
    assert job["status"] == "cancelled"


def test_removing_a_custom_model(client):
    s = _add_model(client)
    s = client.post(f"/api/ai/models/{s['active_model']}/remove", headers=H).json()
    assert s["models"] == [] and s["active_model"] is None


# --- Packs: download, folder install, checks ----------------------------------------------------


def _zip(files: dict[str, bytes]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for n, data in files.items():
            z.writestr(n, data)
    return buf.getvalue()


@pytest.fixture
def mini_pack(tmp_path, monkeypatch):
    """A tiny stand-in pack served from a local web server."""
    served = tmp_path / "served"
    served.mkdir()
    contents = {
        "engine.zip": _zip({"sd-cli.exe": b"engine", "stable-diffusion.dll": b"dll"}),
        "model.gguf": b"M" * 300_000,
        "text.gguf": b"T" * 120_000,
        "vision.gguf": b"V" * 5_000,
        "vae.safetensors": b"A" * 7_000,
        "lora.safetensors": b"L" * 9_000,
    }
    for n, data in contents.items():
        (served / n).write_bytes(data)

    handler = partial(http.server.SimpleHTTPRequestHandler, directory=str(served))
    handler.log_message = lambda *a: None
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _RangeHandler.bind(served))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{server.server_port}/"

    def pf(name, unzip=None):
        data = contents[name]
        return packs.PackFile(name, base + name, hashlib.sha256(data).hexdigest(), len(data), unzip)

    variant = packs.PackVariant("standard", "Standard", "", pf("model.gguf"), pf("text.gguf"),
                                vision=pf("vision.gguf"), vae=pf("vae.safetensors"), lora=pf("lora.safetensors"))
    pack = packs.Pack("restoration", "Photo Restoration", "", "Apache-2.0", [], [variant])
    monkeypatch.setattr(packs, "RESTORATION", pack)
    monkeypatch.setattr(packs, "PACKS", {"restoration": pack})
    monkeypatch.setattr(packs, "ENGINES", {"cuda": [pf("engine.zip", "engine/cuda")]})
    monkeypatch.setattr(packs, "ALLOWED_HOSTS", (base,))
    yield {"served": served, "contents": contents, "base": base, "pack": pack}
    server.shutdown()


class _RangeHandler(http.server.BaseHTTPRequestHandler):
    root: Path
    requests: list = []

    @classmethod
    def bind(cls, root):
        return type("Bound", (cls,), {"root": root, "requests": []})

    def log_message(self, *a):
        pass

    def do_GET(self):
        path = self.root / self.path.lstrip("/")
        if not path.is_file():
            self.send_error(404)
            return
        data = path.read_bytes()
        rng = self.headers.get("Range")
        type(self).requests.append((self.path, rng))
        if rng:
            start = int(rng.split("=")[1].rstrip("-"))
            self.send_response(206)
            self.send_header("Content-Range", f"bytes {start}-{len(data) - 1}/{len(data)}")
            data = data[start:]
        else:
            self.send_response(200)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


def _wait_task(timeout=30):
    deadline = time.monotonic() + timeout
    while packs.task.running():
        assert time.monotonic() < deadline, "pack task did not finish"
        time.sleep(0.05)
    return packs.task.snapshot()


def test_pack_downloads_verifies_and_installs(mini_pack, tmp_path):
    ai = tmp_path / "ai"
    # Half of the model is already there from an interrupted download: it resumes.
    (ai / "models").mkdir(parents=True)
    (ai / "models" / "model.gguf.partial").write_bytes(mini_pack["contents"]["model.gguf"][:100_000])
    packs.task.start("restoration", "standard")
    snap = _wait_task()
    assert snap["finished"] and not snap["error"], snap
    assert snap["done_bytes"] == snap["total_bytes"]
    assert (ai / "engine" / "cuda" / "sd-cli.exe").read_bytes() == b"engine"
    assert not (ai / "downloads" / "engine.zip").exists()  # unpacked, then removed
    assert packs.installed_variant("restoration").key == "standard"
    assert packs.engine_exe() == ai / "engine" / "cuda" / "sd-cli.exe"
    p = G.pack_profile()
    assert p and p.model_args == "qwen_image_zero_cond_t=true" and not p.missing()
    # The status says nothing more needs downloading.
    st = packs.status()
    assert st["packs"][0]["installed"] == "standard" and st["packs"][0]["variants"][0]["download_bytes"] == 0

    packs.remove("restoration")
    assert packs.installed_variant("restoration") is None
    assert not (ai / "models" / "model.gguf").exists() and not (ai / "engine").exists()


def test_damaged_download_is_rejected(mini_pack, tmp_path):
    (mini_pack["served"] / "text.gguf").write_bytes(b"X" * 120_000)  # same size, wrong contents
    packs.task.start("restoration", "standard")
    snap = _wait_task()
    assert snap["error"] and "checksum" in snap["error"], snap
    assert packs.installed_variant("restoration") is None
    assert not (tmp_path / "ai" / "models" / "text.gguf").exists()


def test_pack_installs_from_a_folder(mini_pack, tmp_path):
    usb = tmp_path / "usb" / "AI pack"
    usb.mkdir(parents=True)
    for n, data in mini_pack["contents"].items():
        (usb / n).write_bytes(data)
    mini_pack["served"].joinpath("model.gguf").unlink()  # prove nothing is downloaded
    packs.task.start("restoration", "standard", folder=usb.parent)
    snap = _wait_task()
    assert snap["finished"] and snap["source"] == "folder", snap
    assert packs.installed_variant("restoration") is not None


def test_folder_missing_files_is_refused(mini_pack, tmp_path):
    (tmp_path / "usb").mkdir()
    with pytest.raises(packs.PackError, match="Missing"):
        packs.task.start("restoration", "standard", folder=tmp_path / "usb")


def test_not_enough_space_is_refused(mini_pack, monkeypatch):
    monkeypatch.setattr(packs, "_free_bytes", lambda p: 1000)
    with pytest.raises(packs.PackError, match="enough free space"):
        packs.task.start("restoration", "standard")


def test_unexpected_addresses_are_refused():
    with pytest.raises(packs.PackError, match="unexpected address"):
        packs._check_url("https://example.com/model.gguf")
    for f in packs.RESTORATION.variants[0].files + [f for fs in packs.ENGINES.values() for f in fs]:
        packs._check_url(f.url)  # every real file comes from Hugging Face or GitHub
        assert len(f.sha256) == 64 and f.size > 0


def test_settings_endpoint_and_install_api(mini_pack, client):
    s = client.get("/api/ai/settings").json()
    assert s["gpu"]["name"] == "Test Card" and s["engine"] == "cuda"
    assert s["packs"][0]["recommended"] == "standard" and s["packs"][0]["installed"] is None
    r = client.post("/api/ai/packs/restoration/install", json={"variant": "standard"}, headers=H)
    assert r.status_code == 200 and r.json()["task"]["running"] in (True, False)
    _wait_task()
    s = client.get("/api/ai/settings").json()
    assert s["packs"][0]["installed"] == "standard"
    assert s["models"][0]["id"] == "restoration" and s["active_model"] == "restoration"
    assert client.post("/api/ai/packs/restoration/install", json={"variant": "nope"}, headers=H).status_code == 400
    # Choosing a new folder isn't allowed while a pack is installed there.
    assert client.post("/api/ai/location", json={"path": str(client.tmp / "elsewhere")}, headers=H).status_code == 400
    client.post("/api/ai/packs/restoration/remove", headers=H)
    r = client.post("/api/ai/location", json={"path": str(client.archive.root / "ai")}, headers=H)
    assert r.status_code == 400 and "outside" in r.json()["detail"]


def test_engine_alone_for_your_own_model(mini_pack, tmp_path):
    packs.task.start(packs.ENGINE_ONLY, "")
    snap = _wait_task()
    assert snap["finished"] and not snap["error"], snap
    assert packs.engine_exe() == tmp_path / "ai" / "engine" / "cuda" / "sd-cli.exe"
    assert packs.installed_variant("restoration") is None  # no models were fetched
    assert not (tmp_path / "ai" / "models").exists()
    assert packs.status()["engine_bytes"] == 0

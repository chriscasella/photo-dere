"""Working on an album from someone else's family website, against the real
website script (app/share/worker.js) running under Node."""

from __future__ import annotations

import io
import json
import shutil
import socket
import subprocess
import time
import urllib.error
import urllib.request
from contextlib import contextmanager
from pathlib import Path

import numpy as np
import pytest
from PIL import Image

from app.share import joined, secret_store
from app.share import sync as share_sync
from tests.test_share_publish import H, _ids, _wait, client, fake  # noqa: F401  (fixtures)

HOST = "family-photos-dad.example.workers.dev"
PHOTO = "11111111-2222-3333-4444-555555555555"
SECRET = "ab" * 16
pytestmark = pytest.mark.skipif(shutil.which("node") is None, reason="Node.js isn't installed")


def _picture(seed: int, fmt: str = "WEBP") -> bytes:
    out = io.BytesIO()
    Image.fromarray(np.random.default_rng(seed).integers(0, 256, (240, 320, 3), dtype=np.uint8)).save(out, fmt)
    return out.getvalue()


@contextmanager
def dads_website(tmp_path):
    """Dad's website, with one album Chris can edit and Bob can only see."""
    folder = tmp_path / "site"
    names = {"p": "1" * 32, "t": "2" * 32, "o": "3" * 32}
    for i, (kind, sha) in enumerate(names.items()):
        f = folder / "s" / SECRET / kind / f"{sha}.webp"
        f.parent.mkdir(parents=True)
        f.write_bytes(_picture(i))
    at = {k: f"/s/{SECRET}/{k}/{sha}.webp" for k, sha in names.items()}
    (folder / "s" / SECRET / "album.json").write_text(json.dumps({"title": "Dad's Photos", "album": {"name": "Lake house", "slug": "lake"}, "photos": [{
        "id": PHOTO, "title": "The dock", "date": "summer 1958", "dateAbout": "", "year": 1958, "place": "Lake George", "people": ["Joe"],
        "story": "We swam.", "lat": 43.42, "lon": -73.71, "ai": None, "src": at["p"], "thumb": at["t"], "original": at["o"], "w": 320, "h": 240,
        "ow": 320, "oh": 240}]}))
    acl = tmp_path / "acl.json"
    acl.write_text(json.dumps({"lake": {"secret": SECRET, "name": "Lake house", "count": 1, "cover": at["t"],
                                        "emails": ["chris@example.com", "bob@example.com"], "editors": ["chris@example.com"],
                                        "names": {"chris@example.com": "Chris"}}}))
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    server = subprocess.Popen(["node", str(Path(__file__).with_name("worker_harness.mjs")), str(folder), str(port), str(acl)],
                              stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    class Local:
        """https://HOST, on this computer. The sign-in is just an email address."""
        calls: list[tuple[str, str]] = []

        def request(self, method, url, headers, body, timeout):
            assert url.startswith(f"https://{HOST}/"), "a sign-in is only ever sent to its own website"
            self.calls.append((method, url[len(f"https://{HOST}"):]))
            headers = dict(headers)
            who = headers.pop("cf-access-token")
            if who == "expired":
                return 302, {"location": "https://team.cloudflareaccess.com/"}, b""
            req = urllib.request.Request(f"http://127.0.0.1:{port}{url[len(f'https://{HOST}'):]}", data=body, method=method,
                                         headers={**headers, "Cookie": f"as={who}"})
            try:
                with urllib.request.urlopen(req, timeout=10) as r:
                    return r.status, {k.lower(): v for k, v in r.headers.items()}, r.read()
            except urllib.error.HTTPError as e:
                return e.code, {k.lower(): v for k, v in e.headers.items()}, e.read()

    local = Local()
    Local.calls = []
    for _ in range(100):
        try:
            socket.create_connection(("127.0.0.1", port), 0.2).close()
            break
        except OSError:
            time.sleep(0.1)
    try:
        yield local
    finally:
        server.terminate()
        server.wait(10)


@pytest.fixture
def dad(tmp_path, monkeypatch):
    with dads_website(tmp_path) as local:
        monkeypatch.setattr(joined, "transport_factory", lambda: local)
        yield local


def _site_photos(who="bob@example.com"):
    return joined.FamilySite(HOST, who).album("lake")["photos"]


def _copy(client):
    r = client.post(f"/api/family/{HOST}/albums/lake/copy", json={"photos": [PHOTO]}, headers=H)
    job = _wait(client, r.json()["job_id"])
    assert job["status"] == "done", job
    return job["result"]


def _make_version(client, pid, operation="colorize"):
    from app import versions
    photo, img = versions.load_version(client.archive, pid, 0)
    return versions.save_derivative(client.archive, photo, 0, img, operation, {}, model_name="DDColor", show=False)


@pytest.mark.parametrize("text", [HOST, f"https://{HOST}/albums/lake/", f" {HOST.upper()}/ "])
def test_addresses(text):
    assert joined.clean_host(text) == HOST


@pytest.mark.parametrize("text", ["", "localhost", "127.0.0.1", "file:///c:/x", f"https://{HOST}:8080/", "two words.com"])
def test_bad_addresses(text):
    with pytest.raises(joined.FamilySiteError):
        joined.clean_host(text)


def test_signing_in_is_kept_locked_and_can_be_forgotten(client, dad):
    assert client.get("/api/family").json() == {"sites": []}
    assert client.get(f"/api/family/{HOST}/albums").status_code == 401
    joined.sign_in(HOST, "chris@example.com")
    assert client.get("/api/family").json()["sites"] == [{"host": HOST, "title": "Family Photos", "email": "chris@example.com"}]
    assert b"chris@example.com" not in secret_store.secret_path(joined.SESSIONS).read_bytes()
    (album,) = client.get(f"/api/family/{HOST}/albums").json()["albums"]
    assert (album["slug"], album["count"]) == ("lake", 1)
    assert client.delete(f"/api/family/{HOST}", headers=H).json() == {"sites": []}

    with pytest.raises(joined.NeedsSignIn):
        joined.sign_in(HOST, "expired")


def test_copy_then_send_a_colorized_version_back(client, dad):
    joined.sign_in(HOST, "chris@example.com")
    shown = client.get(f"/api/family/{HOST}/albums/lake").json()
    assert shown["can_upload"] and shown["photos"][0]["photo_id"] is None
    assert client.get(f"/api/family/{HOST}/picture", params={"path": shown["photos"][0]["thumb"]}).headers["content-type"] == "image/webp"
    assert client.get(f"/api/family/{HOST}/picture", params={"path": "/api/albums"}).status_code == 502

    assert _copy(client)["copied"] == 1
    assert any(path.startswith(f"/s/{SECRET}/o/") for _, path in dad.calls), "the original scan, not the version shown"
    pid = client.get(f"/api/family/{HOST}/albums/lake").json()["photos"][0]["photo_id"]
    mine = client.get(f"/api/photos/{pid}").json()
    assert (mine["title"], mine["date_text"], mine["location"], mine["people"]) == ("The dock", "Summer 1958", "Lake George", ["Joe"])
    assert [a["name"] for a in mine["albums"]] == ["Lake house"]
    assert _copy(client)["copied"] == 0, "already here"

    vid = _make_version(client, pid)
    body = {"host": HOST, "slug": "lake", "version_id": vid, "as_version": True}
    job = _wait(client, client.post(f"/api/photos/{pid}/family", json=body, headers=H).json()["job_id"])
    assert job["status"] == "done" and job["result"]["version"] is True, job
    (photo,) = _site_photos()
    assert photo["version"]["kind"] == "colorize" and photo["version"]["by"] == "Chris"
    assert "colorized by a computer" in photo["ai"]
    assert photo["original"] == f"/s/{SECRET}/o/{'3' * 32}.webp"


def test_send_a_photo_of_my_own(client, dad):
    joined.sign_in(HOST, "chris@example.com")
    pid = _ids(client)[0]
    client.patch(f"/api/photos/{pid}", json={"title": "My boat", "date_text": "1971", "people": ["Ann"], "location": "Albany"}, headers=H)
    as_version = {"host": HOST, "slug": "lake", "as_version": True}
    assert client.post(f"/api/photos/{pid}/family", json=as_version, headers=H).status_code == 400, "it isn't a copy of one there"
    job = _wait(client, client.post(f"/api/photos/{pid}/family", json={"host": HOST, "slug": "lake"}, headers=H).json()["job_id"])
    assert job["status"] == "done", job
    _, new = _site_photos()
    assert (new["title"], new["date"], new["place"], new["people"], new["uploadedBy"]) == ("My boat", "1971", "Albany", ["Ann"], "Chris")
    assert new["src"] and new["thumb"]


def test_a_viewer_cant_send_and_an_old_sign_in_says_so(client, dad):
    joined.sign_in(HOST, "bob@example.com")
    pid = _ids(client)[0]
    send = {"host": HOST, "slug": "lake"}
    job = _wait(client, client.post(f"/api/photos/{pid}/family", json=send, headers=H).json()["job_id"])
    assert job["status"] == "failed" and "not add to it" in job["error"]
    secret_store.save(json.dumps({HOST: {"token": "expired", "title": "x", "email": "x"}}), joined.SESSIONS)
    r = client.get(f"/api/family/{HOST}/albums")
    assert r.status_code == 401 and "Sign in again" in r.json()["detail"]


def test_a_version_that_only_half_arrived_is_taken_back(client, dad, monkeypatch):
    joined.sign_in(HOST, "chris@example.com")
    _copy(client)
    pid = client.get(f"/api/family/{HOST}/albums/lake").json()["photos"][0]["photo_id"]
    vid = _make_version(client, pid, "restore")
    real = type(dad).request

    def flaky(self, method, url, headers, body, timeout):
        if url.endswith("/p.jpg") and method == "PUT":
            raise joined.FamilySiteError("offline")
        return real(self, method, url, headers, body, timeout)

    monkeypatch.setattr(type(dad), "request", flaky)
    body = {"host": HOST, "slug": "lake", "version_id": vid, "as_version": True}
    assert _wait(client, client.post(f"/api/photos/{pid}/family", json=body, headers=H).json()["job_id"])["status"] == "failed"
    assert any(method == "DELETE" for method, _ in dad.calls)
    assert "version" not in _site_photos()[0]


def test_kinds_match_the_website():
    worker = (Path(joined.__file__).with_name("worker.js")).read_text(encoding="utf-8")
    line = next(x for x in worker.splitlines() if x.startswith("const VERSION_KINDS"))
    assert all(f'"{k}"' in line for k in share_sync.versions.OPERATION_LABELS)

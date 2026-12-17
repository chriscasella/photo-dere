"""Sharing albums online, against a fake Cloudflare that keeps its state in memory."""

from __future__ import annotations

import json
import re
import sqlite3
import time
from typing import Any

import pytest
from fastapi.testclient import TestClient

H = {"X-Photo-Archive": "1"}
TOKEN = "t" * 40
API = "https://api.cloudflare.com/client/v4"


class FakeCloudflare:
    """Just enough of Cloudflare's API to check what the app asks of it."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, str]] = []
        self.subdomain: str | None = "chris"
        self.taken_subdomains: set[str] = set()
        self.team: str | None = "family.cloudflareaccess.com"
        self.fail: dict[tuple[str, str], tuple[int, int]] = {}  # (method, path regex) -> (status, code)
        self.idps: list[dict] = []
        self.policies: dict[str, dict] = {}
        self.apps: dict[str, dict] = {}
        self.databases: dict[str, sqlite3.Connection] = {}
        self.db_names: dict[str, str] = {}
        self.scripts: dict[str, dict] = {}
        self.enabled: dict[str, dict] = {}
        self.stored: set[str] = set()
        self.uploaded: list[str] = []
        self.types: dict[str, str] = {}  # stored file → the type Cloudflare will serve it as
        self.sessions: dict[str, dict] = {}
        self.events: list[str] = []
        self.r2 = "ok"  # or "not_enabled", "no_permission"
        self.buckets: dict[str, dict] = {}  # name → {"lifecycle": …, "objects": {key: bytes}}
        self._n = 0

    def _id(self, prefix: str) -> str:
        self._n += 1
        return f"{prefix}-{self._n}"

    def request(self, method, url, headers, body, timeout):
        if url.startswith("https://acc1.r2.cloudflarestorage.com/"):
            return self.s3(method, url, headers)
        assert url.startswith(API + "/")
        path = url[len(API):]
        self.calls.append((method, path))
        for (m, pattern), (status, code) in self.fail.items():
            if m == method and re.search(pattern, path):
                return status, json.dumps({"success": False, "errors": [{"code": code, "message": "nope"}]}).encode()
        if headers.get("Authorization") != f"Bearer {TOKEN}" and "/workers/assets/upload" not in path:
            return 403, json.dumps({"success": False, "errors": [{"code": 10000, "message": "Authentication error"}]}).encode()
        data = json.loads(body) if body and headers.get("Content-Type") == "application/json" else None
        status, result, *code = self.route(method, path.split("?")[0], path, data, body or b"", headers)
        return status, json.dumps({"success": status < 400, "errors": [] if status < 400 else [{"code": code[0] if code else 1, "message": "x"}],
                                   "result": result}).encode()

    def s3(self, method, url, headers):
        """R2's S3-compatible address: checks the request is signed with the token."""
        import hashlib
        from datetime import datetime, timezone

        from app.share.cloudflare import sigv4

        when = datetime.strptime(headers["x-amz-date"], "%Y%m%dT%H%M%SZ").replace(tzinfo=timezone.utc)
        expected = sigv4(method, url, "tok-id", hashlib.sha256(TOKEN.encode()).hexdigest(), now=when)
        self.calls.append((method, url))
        if headers.get("Authorization") != expected["Authorization"]:
            return 403, b"<Error><Code>SignatureDoesNotMatch</Code></Error>"
        bucket, key = url.split("/", 3)[3].split("/", 1)
        if bucket not in self.buckets:
            return 404, b"<Error><Code>NoSuchBucket</Code></Error>"
        objects = self.buckets[bucket]["objects"]
        if method == "GET":
            return (200, objects[key]) if key in objects else (404, b"<Error><Code>NoSuchKey</Code></Error>")
        if method == "DELETE":
            objects.pop(key, None)
            self.events.append(f"r2-delete {key}")
            return 204, b""
        return 405, b""

    def route(self, method, path, full, data, body, headers):  # noqa: C901
        a = r"/accounts/acc1"
        if (method, path) == ("GET", "/accounts"):
            return 200, [{"id": "acc1", "name": "Chris's account"}]
        if (method, path) == ("GET", "/user/tokens/verify"):
            return 200, {"id": "tok-id", "status": "active"}
        if m := re.fullmatch(rf"{a}/r2/buckets(?:/([^/]+))?(/lifecycle)?", path):
            if self.r2 == "not_enabled":
                return 403, None, 10042
            if self.r2 == "no_permission":
                return 403, None, 10000
            name = m.group(1)
            if m.group(2):
                self.buckets[name]["lifecycle"] = data
                return 200, {}
            if method == "GET":
                return 200, {"buckets": [{"name": n} for n in self.buckets]}
            if method == "POST":
                self.buckets[data["name"]] = {"lifecycle": None, "objects": {}}
                return 200, {"name": data["name"]}
            if method == "DELETE":
                self.buckets.pop(name, None)
                return 200, {}
        if path == f"{a}/workers/subdomain":
            if method == "GET":
                return (200, {"subdomain": self.subdomain}) if self.subdomain else (404, None)
            if data["subdomain"] in self.taken_subdomains:
                return 409, None
            self.subdomain = data["subdomain"]
            return 200, {"subdomain": self.subdomain}
        if path == f"{a}/access/organizations":
            return (200, {"auth_domain": self.team}) if self.team else (404, None)
        if path == f"{a}/access/identity_providers":
            if method == "GET":
                return 200, self.idps
            idp = {**data, "id": self._id("idp")}
            self.idps.append(idp)
            return 200, idp
        if m := re.fullmatch(rf"{a}/access/policies(?:/(.+))?", path):
            pid = m.group(1)
            if method == "DELETE":
                self.policies.pop(pid, None)
                return 200, {"id": pid}
            if pid and pid not in self.policies:
                return 404, None
            pid = pid or self._id("pol")
            self.policies[pid] = data
            self.events.append("policy")
            return 200, {"id": pid}
        if m := re.fullmatch(rf"{a}/access/apps(?:/(.+))?", path):
            app_id = m.group(1)
            if method == "DELETE":
                self.apps.pop(app_id, None)
                return 200, {"id": app_id}
            if app_id and app_id not in self.apps:
                return 404, None
            app_id = app_id or self._id("app")
            self.apps[app_id] = {**data, "aud": "aud-" + app_id}
            self.events.append("app")
            return 200, {"id": app_id, "aud": "aud-" + app_id}
        if path == f"{a}/d1/database":
            if method == "GET":
                return 200, [{"uuid": u, "name": n} for u, n in self.db_names.items()]
            uuid = self._id("db")
            self.db_names[uuid] = data["name"]
            self.databases[uuid] = sqlite3.connect(":memory:", check_same_thread=False)
            self.databases[uuid].row_factory = sqlite3.Row
            return 200, {"uuid": uuid, "name": data["name"]}
        if m := re.fullmatch(rf"{a}/d1/database/([^/]+)(/query)?", path):
            uuid = m.group(1)
            if method == "DELETE":
                self.databases.pop(uuid, None)
                self.db_names.pop(uuid, None)
                return 200, None
            conn = self.databases[uuid]
            rows = [dict(r) for r in conn.execute(data["sql"], data["params"]).fetchall()]
            conn.commit()
            return 200, [{"results": rows, "success": True}]
        if m := re.fullmatch(rf"{a}/workers/scripts/([^/]+)/assets-upload-session", path):
            manifest = data["manifest"]
            missing = sorted({v["hash"] for v in manifest.values()} - self.stored)
            jwt = self._id("session")
            buckets = [missing[i:i + 3] for i in range(0, len(missing), 3)]
            self.sessions[jwt] = {"manifest": manifest, "left": set(missing)}
            # With nothing to upload, the session token is already the completion token.
            return 200, {"jwt": jwt if missing else "done-" + jwt, "buckets": buckets}
        if path == f"{a}/workers/assets/upload":
            jwt = headers["Authorization"].removeprefix("Bearer ")
            session = self.sessions[jwt]
            for n, ctype in re.findall(rb'name="([0-9a-f]{32})"[^\r]*\r\nContent-Type: ([^\r]+)', body):
                self.types[n.decode()] = ctype.decode()
            names = re.findall(rb'name="([0-9a-f]{32})"', body)
            for n in names:
                self.stored.add(n.decode())
                self.uploaded.append(n.decode())
                session["left"].discard(n.decode())
            return 200, ({"jwt": "done-" + jwt} if not session["left"] else {})
        if m := re.fullmatch(rf"{a}/workers/scripts/([^/]+)", path):
            name = m.group(1)
            if method == "DELETE":
                self.scripts.pop(name, None)
                self.enabled.pop(name, None)
                return 200, None
            meta = json.loads(re.search(rb'name="metadata".*?\r\n\r\n(.*?)\r\n--', body, re.S).group(1))
            code = re.search(rb'name="worker.js".*?\r\n\r\n(.*?)\r\n--', body, re.S).group(1).decode()
            jwt = meta["assets"].get("jwt")
            prev = self.scripts.get(name, {})
            if jwt:
                assert jwt.startswith("done-"), "deployed with an unfinished upload"
                files = self.sessions[jwt.removeprefix("done-")]["manifest"]
            else:
                assert meta.get("keep_assets") and prev, "no files for the website"
                files = prev["files"]
            vars_ = {b["name"]: b["text"] for b in meta["bindings"] if b["type"] == "plain_text"}
            self.scripts[name] = {"code": code, "files": files, "vars": vars_, "meta": meta}
            self.events.append("deploy")
            return 200, {"id": name}
        if path == f"{a}/workers/scripts" and method == "GET":
            return 200, [{"id": n, "tag": "tag-" + n} for n in self.scripts]
        if m := re.fullmatch(rf"{a}/workers/scripts/([^/]+)/subdomain", path):
            self.enabled[m.group(1)] = data
            self.events.append("enable")
            return 200, data
        return 404, None

    # helpers for tests
    def site(self) -> dict:
        (only,) = self.scripts.values()
        return only

    def acl(self) -> dict:
        m = re.search(r"const DEPLOYED_ACL = (\{.*?\});", self.site()["code"])
        assert m, "the album list wasn't written into the website"
        return json.loads(m.group(1))

    def policy_emails(self) -> list[str]:
        (only,) = self.policies.values()
        return sorted(i["email"]["email"] for i in only["include"])


def _wait(client, job_id, timeout=60):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        job = next(j for j in client.get("/api/jobs").json()["jobs"] if j["id"] == job_id)
        if job["status"] not in ("queued", "running"):
            return job
        time.sleep(0.05)
    raise AssertionError("job did not finish")


@pytest.fixture
def fake(monkeypatch):
    from app.share import secret_store, service

    cf = FakeCloudflare()
    box: dict[str, str | None] = {"token": None}
    # Only the Cloudflare token is faked; anything else is kept for real, in the test's own folder.
    save, load, forget = secret_store.save, secret_store.load, secret_store.forget
    monkeypatch.setattr(secret_store, "save", lambda t, name=None: save(t, name) if name else box.__setitem__("token", t))
    monkeypatch.setattr(secret_store, "load", lambda name=None: load(name) if name else box["token"])
    monkeypatch.setattr(secret_store, "forget", lambda name=None: forget(name) if name else box.__setitem__("token", None))
    monkeypatch.setattr(service, "transport_factory", lambda: cf)
    cf.box = box
    return cf


@pytest.fixture
def client(tmp_path, scans, fake):
    from app.main import app
    from app.state import state

    with TestClient(app) as c:
        assert c.post("/api/archive", json={"path": str(tmp_path / "Family Archive")}, headers=H).status_code == 200
        job = _wait(c, c.post("/api/imports", json={"paths": [str(scans)]}, headers=H).json()["job_id"])
        assert job["status"] == "done", job
        c.archive = state.archive
        yield c


def _ids(client, **params):
    return [p["id"] for p in client.get("/api/photos", params=params).json()["photos"]]


def _album(client, name, ids, people):
    album = client.post("/api/albums", json={"name": name, "photo_ids": ids}, headers=H).json()
    client.put(f"/api/albums/{album['id']}/people", json={"people": people}, headers=H)
    return album["id"]


def _connect(client, fake):
    r = client.post("/api/share/setup", json={"token": TOKEN, "title": "Casella Family Photos",
                                              "owners": ["Dad@Example.com"]}, headers=H)
    assert r.status_code == 200, r.text
    job = _wait(client, r.json()["job_id"])
    assert job["status"] == "done", job
    return job


def test_nothing_contacts_cloudflare_until_connected(client, fake):
    s = client.get("/api/share").json()
    assert s["connected"] is False and s["has_token"] is False
    assert "permissionGroupKeys" in s["token_url"]
    album_id = _album(client, "Lake", _ids(client)[:2], [{"email": "amy@example.com", "name": "Amy"}])
    assert client.post(f"/api/albums/{album_id}/publish", json={}, headers=H).status_code == 409
    assert client.post("/api/share/answers/fetch", headers=H).status_code == 409
    client.delete(f"/api/albums/{album_id}", headers=H)
    assert fake.calls == []


def test_setup_protects_the_site_before_turning_it_on(client, fake):
    _connect(client, fake)
    s = client.get("/api/share").json()
    assert s["connected"] and s["has_token"]
    assert s["url"].startswith("https://family-photos-") and s["url"].endswith(".chris.workers.dev")
    assert s["owners"] == ["dad@example.com"]
    # The token never goes into the archive.
    with client.archive.db() as conn:
        assert TOKEN not in json.dumps([dict(r) for r in conn.execute("SELECT * FROM jobs")])
        assert TOKEN not in json.dumps([dict(r) for r in conn.execute("SELECT * FROM settings")])

    # The address is turned on only once sign-in protects the website.
    assert fake.events.index("app") < fake.events.index("enable")
    assert fake.enabled[next(iter(fake.scripts))] == {"enabled": True, "previews_enabled": False}
    (app,) = fake.apps.values()
    assert app["destinations"] == [{"type": "worker", "worker_id": "tag-" + next(iter(fake.scripts))}]
    assert app["allowed_idps"] == [fake.idps[0]["id"]] and fake.idps[0]["type"] == "onetimepin"
    site = fake.site()
    assert site["vars"]["ACCESS_AUD"] == app["aud"]
    assert site["vars"]["TEAM_DOMAIN"] == "family.cloudflareaccess.com"
    assert fake.acl() == {}
    assert fake.policy_emails() == ["dad@example.com"]
    assert not any(p.startswith("/s/") for p in site["files"])
    # The answers inbox exists.
    (db,) = fake.databases.values()
    assert db.execute("SELECT COUNT(*) FROM answers").fetchone()[0] == 0
    # …and the tables for editors' changes and uploads.
    assert db.execute("SELECT COUNT(*) FROM edits").fetchone()[0] == 0
    assert db.execute("SELECT COUNT(*) FROM uploads").fetchone()[0] == 0

    # Running setup again reuses everything.
    _connect(client, fake)
    assert len(fake.apps) == 1 and len(fake.policies) == 1 and len(fake.idps) == 1 and len(fake.databases) == 1


def test_publish_update_and_take_down(client, fake):
    _connect(client, fake)
    ids = _ids(client)
    lake = _album(client, "Lake house", ids[:3], [{"email": "Amy@Example.com", "name": "Amy"}])
    farm = _album(client, "The farm", ids[3:5], [{"email": "bob@example.com", "name": "Bob"}])

    est = client.get(f"/api/albums/{lake}/share-estimate").json()
    assert est["photos"] == 3 and est["bytes"] > 0
    nobody = client.post("/api/albums", json={"name": "Empty"}, headers=H).json()["id"]
    assert client.post(f"/api/albums/{nobody}/publish", json={}, headers=H).status_code == 400

    job = _wait(client, client.post(f"/api/albums/{lake}/publish", json={"include_originals": True}, headers=H).json()["job_id"])
    assert job["status"] == "done", job
    acl = fake.acl()
    (slug,) = acl
    assert acl[slug]["emails"] == ["amy@example.com", "dad@example.com"] and acl[slug]["count"] == 3
    secret = acl[slug]["secret"]
    files = fake.site()["files"]
    assert f"/s/{secret}/index.html" in files
    # Cloudflare serves each file with the type it was uploaded with.
    type_of = lambda path: fake.types[files[path]["hash"]]  # noqa: E731
    assert type_of(f"/s/{secret}/index.html").startswith("text/html")
    assert type_of("/assets/home.html").startswith("text/html")
    assert type_of("/assets/app.js").startswith("text/javascript")
    assert type_of("/assets/site.css").startswith("text/css")
    assert all(type_of(p) == "image/webp" for p in files if p.startswith(f"/s/{secret}/p/"))
    assert sum(p.startswith(f"/s/{secret}/p/") for p in files) == 3
    assert fake.policy_emails() == ["amy@example.com", "dad@example.com"]
    s = client.get("/api/share").json()["albums"][str(lake)]
    assert s["state"] == "online" and s["url"].endswith(f"/albums/{slug}/") and s["photo_count"] == 3

    # Publishing again with nothing changed uploads nothing.
    before = len(fake.uploaded)
    job = _wait(client, client.post("/api/share/publish", headers=H).json()["job_id"])
    assert job["status"] == "done" and len(fake.uploaded) == before

    # A change shows as "changed" until it's put online.
    client.post(f"/api/albums/{lake}/photos", json={"add": [ids[5]]}, headers=H)
    assert client.get("/api/share").json()["albums"][str(lake)]["state"] == "changed"
    job = _wait(client, client.post(f"/api/albums/{farm}/publish", json={}, headers=H).json()["job_id"])
    assert job["status"] == "done", job
    assert {a["count"] for a in fake.acl().values()} == {4, 2}
    assert client.get("/api/share").json()["albums"][str(lake)]["state"] == "online"

    # Who can sign in follows the people lists.
    client.put(f"/api/albums/{farm}/people", json={"people": [{"email": "cat@example.com"}]}, headers=H)
    _wait(client, client.post("/api/share/publish", headers=H).json()["job_id"])
    assert fake.policy_emails() == ["amy@example.com", "cat@example.com", "dad@example.com"]

    # Taking an album down removes it, its files and its people.
    job = _wait(client, client.post(f"/api/albums/{lake}/unpublish", headers=H).json()["job_id"])
    assert job["status"] == "done", job
    assert [a["name"] for a in fake.acl().values()] == ["The farm"]
    assert not any(p.startswith(f"/s/{secret}/") for p in fake.site()["files"])
    assert fake.policy_emails() == ["cat@example.com", "dad@example.com"]
    assert str(lake) not in client.get("/api/share").json()["albums"]

    # Deleting a shared album takes it off the website too.
    r = client.delete(f"/api/albums/{farm}", headers=H).json()
    assert _wait(client, r["job_id"])["status"] == "done"
    assert fake.acl() == {} and fake.policy_emails() == ["dad@example.com"]


def test_answers_are_fetched_then_deleted_from_cloudflare(client, fake):
    _connect(client, fake)
    ids = _ids(client)
    lake = _album(client, "Lake house", ids[:2], [{"email": "amy@example.com", "name": "Aunt Amy"}])
    _wait(client, client.post(f"/api/albums/{lake}/publish", json={}, headers=H).json()["job_id"])
    (slug,) = fake.acl()
    with client.archive.db() as conn:
        uuid = conn.execute("SELECT uuid FROM photos WHERE id = ?", (ids[1],)).fetchone()[0]
    (db,) = fake.databases.values()
    db.execute("INSERT INTO answers VALUES ('r1', ?, ?, 'amy@example.com', 'Grandpa Joe', 'summer 1962', "
               "'Lake George', 'We swam every day', '2026-12-01T10:00:00Z')", (slug, uuid))
    db.execute("INSERT INTO answers VALUES ('r2', 'gone-album', 'not-a-uuid', 'zed@example.com', '', '', '', "
               "'Hello', '2026-12-02T10:00:00Z')")
    db.commit()

    r = client.post("/api/share/answers/fetch", headers=H).json()
    assert r == {"new": 2, "waiting": 2}
    assert db.execute("SELECT COUNT(*) FROM answers").fetchone()[0] == 0
    answers = client.get("/api/share/answers").json()["answers"]
    joe = next(a for a in answers if a["who"])
    assert joe["from"] == "Aunt Amy" and joe["album"]["id"] == lake and joe["photo"]["id"] == ids[1]
    assert (joe["when"], joe["place"], joe["story"]) == ("summer 1962", "Lake George", "We swam every day")
    stray = next(a for a in answers if not a["who"])
    assert stray["album"] is None and stray["photo"] is None and stray["from"] == "zed@example.com"

    assert client.post("/api/share/answers/fetch", headers=H).json() == {"new": 0, "waiting": 2}
    client.post(f"/api/share/answers/{joe['id']}", json={"status": "used"}, headers=H)
    assert [a["id"] for a in client.get("/api/share/answers").json()["answers"]] == [stray["id"]]
    assert client.get("/api/share").json()["new_answers"] == 1


def test_new_address_is_named_after_the_website(client, fake):
    fake.subdomain = None
    fake.taken_subdomains = {"casella-family-photos"}
    _connect(client, fake)
    s = client.get("/api/share").json()
    assert re.fullmatch(r"https://family-photos-[0-9a-f]{6}\.casella-family-photos-[0-9a-f]{4}\.workers\.dev", s["url"]), s["url"]
    assert s["address_created_at"]

    # Renamed in Cloudflare's dashboard: the next update notices.
    fake.subdomain = "casella"
    job = _wait(client, client.post("/api/share/publish", headers=H).json()["job_id"])
    assert job["status"] == "done", job
    assert client.get("/api/share").json()["url"].endswith(".casella.workers.dev")


def test_setup_explains_what_to_fix(client, fake):
    fake.team = None
    r = client.post("/api/share/setup", json={"token": TOKEN, "owners": ["dad@example.com"]}, headers=H)
    job = _wait(client, r.json()["job_id"])
    assert job["status"] == "failed" and "Zero Trust" in job["error"]

    fake.team = "family.cloudflareaccess.com"
    fake.fail[("POST", r"/access/identity_providers$")] = (403, 10000)
    fake.idps = []
    job = _wait(client, client.post("/api/share/setup", json={"owners": ["dad@example.com"]}, headers=H).json()["job_id"])
    assert job["status"] == "failed" and "permission" in job["error"] and "Sharing online" in job["error"]
    assert not fake.enabled  # nothing was turned on

    fake.fail.clear()
    _connect(client, fake)
    assert client.get("/api/share").json()["connected"]

    assert client.post("/api/share/setup", json={"token": "short", "owners": ["a@b.co"]}, headers=H).status_code == 400
    assert client.post("/api/share/setup", json={"token": TOKEN, "owners": []}, headers=H).status_code == 400


def test_disconnect_takes_everything_down(client, fake):
    _connect(client, fake)
    lake = _album(client, "Lake", _ids(client)[:2], [{"email": "amy@example.com"}])
    _wait(client, client.post(f"/api/albums/{lake}/publish", json={}, headers=H).json()["job_id"])

    job = _wait(client, client.delete("/api/share", headers=H).json()["job_id"])
    assert job["status"] == "done", job
    assert not fake.scripts and not fake.apps and not fake.policies and not fake.databases
    assert fake.box["token"] is None
    s = client.get("/api/share").json()
    assert not s["connected"] and s["albums"] == {}


def test_forget_token_keeps_the_website(client, fake):
    _connect(client, fake)
    client.delete("/api/share", params={"delete_site": False}, headers=H)
    assert fake.box["token"] is None and fake.scripts
    s = client.get("/api/share").json()
    assert s["connected"] and not s["has_token"]
    r = client.post("/api/share/publish", headers=H)
    job = _wait(client, r.json()["job_id"])
    assert job["status"] == "failed" and "isn't connected" in job["error"]


def test_older_websites_get_new_tables_when_published(client, fake):
    from app.share import service

    _connect(client, fake)
    (db,) = fake.databases.values()
    db.execute("DROP TABLE edits")
    cfg = service.config(client.archive)
    cfg["d1_schema"] = "older"
    service.save_config(client.archive, cfg)
    assert _wait(client, client.post("/api/share/publish", headers=H).json()["job_id"])["status"] == "done"
    assert db.execute("SELECT COUNT(*) FROM edits").fetchone()[0] == 0
    queries = sum(1 for m, p in fake.calls if p.endswith("/query"))
    _wait(client, client.post("/api/share/publish", headers=H).json()["job_id"])
    assert sum(1 for m, p in fake.calls if p.endswith("/query")) == queries, "only once"

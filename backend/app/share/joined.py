"""Albums someone else shares: seen, copied and added to from this app.

The other side of sharing. Someone (Dad) runs the family website from his
archive; this person signs in to it here, with the same emailed code as in a
browser, and can then:

- copy photos from a shared album into their own archive, to work on them
  (say, with a graphics card Dad's computer doesn't have);
- send a restored or colorized version back. It waits on the website like
  any editor's change, and joins the same photo in Dad's archive when his
  app next syncs;
- send photos of their own to the album.

The website decides what's allowed, exactly as it does for a browser: only
editors can add anything. The sign-in is kept on this computer only, locked
to this Windows user, and is only ever sent to the website it came from."""

from __future__ import annotations

import io
import json
import logging
import re
import sqlite3
import tempfile
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Callable, Protocol
from urllib.parse import quote, urlsplit

from .. import albums, imaging, importer, metadata, versions, xmp
from ..archive import Archive
from ..fuzzydate import DateParseError
from ..jobs import JobContext, handler
from ..places import PlaceError
from . import secret_store

log = logging.getLogger(__name__)

SESSIONS = "family-websites"  # in secret_store
USER_AGENT = "FamilyPhotoArchive"
MAX_UPLOAD = 100 * 1024 * 1024  # like the website's own limit
MIME = {".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".png": "image/png", ".tif": "image/tiff", ".tiff": "image/tiff",
        ".webp": "image/webp", ".bmp": "image/bmp"}
HOST = re.compile(r"(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,}")
SLUG = re.compile(r"[a-z0-9-]{1,60}")
PHOTO_ID = re.compile(r"[0-9a-f-]{32,36}")
PICTURE = re.compile(r"/(?:s/[0-9a-f]+/[pto]/[0-9a-f]+\.webp|albums/[a-z0-9-]{1,60}/u/u[0-9a-f]{24}/[pt]\.jpg)")


class FamilySiteError(Exception):
    """Something to tell the person, in plain words."""


class NeedsSignIn(FamilySiteError):
    pass


# --- Talking to the website ------------------------------------------------------------


class Transport(Protocol):
    def request(self, method: str, url: str, headers: dict[str, str], body: bytes | None,
                timeout: float) -> tuple[int, dict[str, str], bytes]: ...


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):  # a redirect is the sign-in page: never follow it with the sign-in
        return None


class UrllibTransport:
    def request(self, method, url, headers, body, timeout):
        opener = urllib.request.build_opener(_NoRedirect)
        req = urllib.request.Request(url, data=body, method=method, headers={"User-Agent": USER_AGENT, **headers})
        try:
            with opener.open(req, timeout=timeout) as resp:
                return resp.status, {k.lower(): v for k, v in resp.headers.items()}, resp.read()
        except urllib.error.HTTPError as e:
            return e.code, {k.lower(): v for k, v in e.headers.items()}, e.read()
        except (urllib.error.URLError, TimeoutError, OSError) as e:
            raise FamilySiteError("Couldn't reach the family website. Check this computer is connected to the Internet and try again.") from e


# Tests swap in a website on this computer here.
transport_factory: Callable[[], Transport] = UrllibTransport


def clean_host(address: str) -> str:
    """The website's name from whatever was pasted: usually the link from an invitation."""
    text = address.strip()
    if "://" not in text:
        text = f"https://{text}"
    try:
        parts = urlsplit(text)
        host, port = (parts.hostname or "").lower(), parts.port
    except ValueError:
        host, port = "", None
    if not HOST.fullmatch(host) or port or text.split("://", 1)[0].lower() not in ("https", "http"):
        raise FamilySiteError("That doesn't look like the family website's address. Paste the link from the invitation.")
    return host


def _sessions() -> dict[str, dict[str, Any]]:
    try:
        data = json.loads(secret_store.load(SESSIONS) or "{}")
    except ValueError:
        return {}
    return data if isinstance(data, dict) else {}


class FamilySite:
    def __init__(self, host: str, token: str | None = None):
        self.host = host
        self.token = token or (_sessions().get(host) or {}).get("token")
        if not self.token:
            raise NeedsSignIn("Sign in to the family website first.")

    def call(self, method: str, path: str, body: bytes | None = None, headers: dict[str, str] | None = None,
             timeout: float = 60) -> tuple[dict[str, str], bytes]:
        status, got, data = transport_factory().request(
            method, f"https://{self.host}{path}", {"cf-access-token": self.token or "", **(headers or {})}, body, timeout)
        if 200 <= status < 300:
            return got, data
        message = None
        if "json" in got.get("content-type", ""):
            try:
                message = json.loads(data).get("error")
            except (ValueError, AttributeError):
                message = None
        if message:
            raise FamilySiteError(str(message))
        if status in (301, 302, 303, 307, 308, 401, 403):
            raise NeedsSignIn("Your sign-in to the family website has run out. Sign in again.")
        raise FamilySiteError(f"The family website had a problem (error {status}). Please try again in a little while.")

    def json(self, method: str, path: str, body: bytes | None = None, headers: dict[str, str] | None = None,
             timeout: float = 60) -> dict[str, Any]:
        _, data = self.call(method, path, body, headers, timeout)
        try:
            value = json.loads(data)
        except ValueError:
            value = None
        if not isinstance(value, dict):  # a web page: not a family website, or a sign-in page
            raise FamilySiteError("That address didn't answer like a family website. Check the link from the invitation.")
        return value

    def album(self, slug: str) -> dict[str, Any]:
        if not SLUG.fullmatch(slug):
            raise FamilySiteError("That album isn't on the family website.")
        data = self.json("GET", f"/albums/{slug}/album.json")
        data["photos"] = [p for p in data.get("photos") or [] if isinstance(p, dict) and p.get("id")]
        return data


# --- Signing in --------------------------------------------------------------------------


def sign_in(host: str, token: str) -> dict[str, Any]:
    """Keep a sign-in, once the website has accepted it."""
    me = FamilySite(host, token).json("GET", "/api/albums")
    if "albums" not in me:
        raise FamilySiteError("That address didn't answer like a family website. Check the link from the invitation.")
    all_ = _sessions()
    all_[host] = {"token": token, "title": str(me.get("title") or "Family Photos")[:80], "email": str(me.get("email") or "")[:254]}
    secret_store.save(json.dumps(all_), SESSIONS)
    return {"host": host, "title": all_[host]["title"], "email": all_[host]["email"]}


def sites() -> list[dict[str, str]]:
    return [{"host": h, "title": s.get("title", ""), "email": s.get("email", "")} for h, s in sorted(_sessions().items())]


def forget(host: str) -> None:
    all_ = _sessions()
    if all_.pop(host, None) is not None:
        if all_:
            secret_store.save(json.dumps(all_), SESSIONS)
        else:
            secret_store.forget(SESSIONS)


# --- Looking -----------------------------------------------------------------------------


def list_albums(host: str) -> list[dict[str, Any]]:
    found = FamilySite(host).json("GET", "/api/albums").get("albums") or []
    return [{"slug": a["slug"], "name": str(a.get("name") or a["slug"]), "count": int(a.get("count") or 0), "cover": a.get("cover")}
            for a in found if isinstance(a, dict) and SLUG.fullmatch(str(a.get("slug") or ""))]


def _links(conn: sqlite3.Connection, host: str) -> dict[str, int]:
    """Website photo id → this archive's copy of it."""
    return {r["remote_photo"]: r["photo_id"] for r in conn.execute(
        "SELECT j.remote_photo, j.photo_id FROM joined_photos j JOIN photos p ON p.id = j.photo_id "
        "WHERE j.host = ? AND p.trashed_at IS NULL", (host,))}


def show_album(archive: Archive, host: str, slug: str) -> dict[str, Any]:
    data = FamilySite(host).album(slug)
    with archive.db() as conn:
        have = _links(conn, host)
    return {
        "name": str((data.get("album") or {}).get("name") or slug),
        "editable": bool(data.get("editable")),
        "can_upload": bool(data.get("canUpload")),
        "photos": [{"id": p["id"], "title": p.get("title") or "", "date": p.get("date") or "", "thumb": p.get("thumb"),
                    "waiting": bool(p.get("uploaded")), "ai": bool(p.get("ai")), "photo_id": have.get(p["id"])}
                   for p in data["photos"]],
    }


def picture(host: str, path: str) -> tuple[str, bytes]:
    if not PICTURE.fullmatch(path):
        raise FamilySiteError("That picture isn't on the family website.")
    got, data = FamilySite(host).call("GET", path)
    return ("image/jpeg" if path.endswith(".jpg") else "image/webp"), data


def link_of(conn: sqlite3.Connection, photo_id: int) -> dict[str, str] | None:
    r = conn.execute("SELECT host, slug, remote_photo FROM joined_photos WHERE photo_id = ? ORDER BY added_at DESC LIMIT 1",
                     (photo_id,)).fetchone()
    return {"host": r["host"], "slug": r["slug"], "photo": r["remote_photo"]} if r else None


# --- Copying photos into this archive -------------------------------------------------------


def _details(p: dict[str, Any]) -> list[dict[str, Any]]:
    """A website photo's details as edits, one at a time so a bad one doesn't lose the rest."""
    out: list[dict[str, Any]] = [{k: v} for k, v in (
        ("title", p.get("title")), ("description", p.get("story")), ("date_text", p.get("date")),
        ("date_source", p.get("dateAbout")), ("location", p.get("place")), ("people", p.get("people")),
    ) if v]
    if p.get("lat") is not None and p.get("lon") is not None:  # the website only knows it to about a kilometre
        out.append({"place": {"lat": p["lat"], "lon": p["lon"], "precision": "town"}})
    return out


def _local_album(conn: sqlite3.Connection, host: str, slug: str, name: str) -> int:
    r = conn.execute("SELECT album_id FROM joined_albums WHERE host = ? AND slug = ?", (host, slug)).fetchone()
    if r:
        return int(r["album_id"])
    album_id = albums.create(conn, name, "Photos copied from the family website.")
    conn.execute("INSERT INTO joined_albums (host, slug, album_id) VALUES (?, ?, ?)", (host, slug, album_id))
    return album_id


@handler("joined_copy")
def run_copy(ctx: JobContext) -> dict:
    """Copy photos from a shared album into this archive, remembering which
    photo on the website each one is."""
    archive: Archive = ctx.archive
    host, slug, wanted = ctx.params["host"], ctx.params["slug"], set(ctx.params["photos"])
    site = FamilySite(host)
    data = site.album(slug)
    title = next((s["title"] for s in sites() if s["host"] == host), host)
    photos = [p for p in data["photos"] if p["id"] in wanted and PHOTO_ID.fullmatch(str(p["id"]))]
    result: dict[str, Any] = {"copied": 0, "failed": 0, "album_id": None}
    ctx.result = result
    with tempfile.TemporaryDirectory(prefix="family-website-") as tmp:
        for i, p in enumerate(photos):
            ctx.raise_if_cancelled()
            ctx.progress(i / len(photos), f"Copying photo {i + 1:,} of {len(photos):,}…", force=True)
            with archive.db() as conn:
                photo_id = _links(conn, host).get(p["id"])
            if photo_id is None:
                # The original scan when the album has it: restoring starts from that, not from someone's AI version.
                src = str(p.get("original") or p.get("src") or "")
                if not PICTURE.fullmatch(src):
                    result["failed"] += 1
                    continue
                _, body = site.call("GET", src)
                name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "", str(p.get("title") or "")).strip(" .")[:80] or f"Family photo {str(p['id'])[:8]}"
                path = Path(tmp) / str(i) / (name + Path(src).suffix)
                path.parent.mkdir()
                path.write_bytes(body)
                try:
                    outcome = importer.import_file(archive, path)
                except importer.ImportFileError as e:
                    log.warning("Couldn't copy a photo from the family website: %s", e)
                    result["failed"] += 1
                    continue
                sha = imaging.sha256_file(path)
                with archive.db() as conn:
                    photo_id = int(conn.execute("SELECT id FROM photos WHERE sha256 = ?", (sha,)).fetchone()[0])
                    conn.execute("INSERT OR REPLACE INTO joined_photos (host, remote_photo, slug, photo_id) VALUES (?, ?, ?, ?)",
                                 (host, p["id"], slug, photo_id))
                    if outcome == "imported":
                        conn.execute("UPDATE photos SET source_folder = ? WHERE id = ?", (f"{title} (family website)", photo_id))
                        batch = metadata.new_batch_id()
                        for change in _details(p):
                            try:
                                metadata.apply_edit(conn, [photo_id], change, batch_id=batch)
                            except (DateParseError, PlaceError, ValueError) as e:
                                log.info("Left out a detail from the family website: %s", e)
                xmp.write_sidecars(archive, [photo_id])
                result["copied"] += 1
            with archive.db() as conn:
                result["album_id"] = _local_album(conn, host, slug, str((data.get("album") or {}).get("name") or "Family album"))
                albums.add_photos(conn, result["album_id"], [photo_id])
    ctx.progress(1, "Finished", force=True)
    return result


# --- Sending --------------------------------------------------------------------------------


def _jpeg(img, longest: int | None = None, quality: int = 85) -> tuple[bytes, tuple[int, int]]:
    """A plain JPEG copy: no hidden details."""
    img = img.copy()
    if longest:
        img.thumbnail((longest, longest))
    out = io.BytesIO()
    img.save(out, "JPEG", quality=quality, optimize=True)
    return out.getvalue(), img.size


def _send_details(site: FamilySite, slug: str, uid: str, photo: sqlite3.Row, people: list[str]) -> None:
    """A new photo's details, as changes aimed at it (like typing them in on the website)."""
    edits: list[tuple[str, Any]] = [(f, v) for f, v in (
        ("title", photo["title"]), ("description", photo["description"]), ("date_text", photo["fuzzy_date_display"])) if v]
    place: dict[str, Any] = {"name": photo["location"]} if photo["location"] else {}
    if photo["place_lat"] is not None:
        place |= {"lat": photo["place_lat"], "lon": photo["place_lon"], "precision": photo["place_precision"] or "town"}
    if place:
        edits.append(("place", place))
    edits += [("people_add", n) for n in people]
    for field, value in edits:
        site.json("POST", f"/api/albums/{slug}/edits", json.dumps({"photo": uid, "field": field, "value": value}).encode(),
                  {"Content-Type": "application/json"})


@handler("joined_send")
def run_send(ctx: JobContext) -> dict:
    """Send one picture to a shared album: as a new version of a photo that's
    there (version_of), or as a new photo with its details."""
    archive: Archive = ctx.archive
    photo_id, version_id = int(ctx.params["photo_id"]), int(ctx.params.get("version_id") or 0)
    host, slug, version_of = ctx.params["host"], ctx.params["slug"], ctx.params.get("version_of")
    site = FamilySite(host)
    ctx.progress(0.05, "Getting the photo ready…", force=True)
    photo, img = versions.load_version(archive, photo_id, version_id)
    with archive.db() as conn:
        path = versions.source_file(archive, conn, photo, version_id)
        deriv = versions.get_derivative(conn, photo_id, version_id) if version_id else None
        people = metadata.photo_lists(conn, photo_id)[0]
    if path.suffix.lower() in MIME and path.stat().st_size <= MAX_UPLOAD:
        body, mime = path.read_bytes(), MIME[path.suffix.lower()]
    else:
        body, mime = _jpeg(img, quality=95)[0], "image/jpeg"  # too big as it is (a large TIFF)
        if len(body) > MAX_UPLOAD:
            raise FamilySiteError("This photo is too big to send (the most is 100 MB).")
    headers = {"Content-Type": mime, "X-File-Name": quote(photo["original_filename"], safe="")}
    if version_of:
        headers |= {"X-Version-Of": version_of, "X-Version-Kind": deriv["operation_type"] if deriv else "edit",
                    "X-Version-Model": quote((deriv["model_name"] or "") if deriv else "", safe="")}

    ctx.raise_if_cancelled()
    ctx.progress(0.2, "Sending it to the family website…", force=True)
    base = f"/api/albums/{slug}/uploads"
    uid = str(site.json("POST", base, body, headers, timeout=900).get("id") or "")
    if not re.fullmatch(r"u[0-9a-f]{24}", uid):
        raise FamilySiteError("The family website didn't take the photo. Please try again.")
    try:
        ctx.progress(0.8, "Sending the copies people will see…", force=True)
        for which, longest in (("t", 400), ("p", 2048)):
            copy, (w, h) = _jpeg(img, longest)
            site.json("PUT", f"{base}/{uid}/{which}.jpg", copy,
                      {"Content-Type": "image/jpeg", "X-Width": str(w), "X-Height": str(h)}, timeout=300)
        if not version_of:
            _send_details(site, slug, uid, photo, people)
    except FamilySiteError as e:
        if version_of:  # not half a version: take it back, so sending again starts clean
            try:
                site.json("DELETE", f"{base}/{uid}")
            except FamilySiteError:
                log.warning("Couldn't take back a half-sent version")
            raise
        raise FamilySiteError(f"The photo was sent, but not all of its details: {e}") from e
    ctx.progress(1, "Sent", force=True)
    return {"photo_id": photo_id, "version": bool(version_of)}

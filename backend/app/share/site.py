"""Build the family website from the archive: the files to upload, and who may
see which album.

Only what an album shows goes online: the version of each photo shown in the
album, at the ~2048px preview size already in the cache (no EXIF, so no GPS
or file details), its thumbnail, and its title, date, place name, people and
story. With "include originals", the original scan's preview goes too, for
before and after. Originals and full-size files never leave the computer.

Each album's files live under /s/<secret>/, a random name the website only
reveals to people the album is shared with. Files are named by their content,
so a photo that hasn't changed is never uploaded twice."""

from __future__ import annotations

import hashlib
import html
import json
import re
import secrets
import sqlite3
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from PIL import Image

from .. import albums, versions
from ..archive import Archive
from ..export import AI_SUFFIX
from ..metadata import photo_lists

SITE_DIR = Path(__file__).with_name("site")
# Workers static assets: 20,000 files a site on the free plan, 25 MiB each.
MAX_FILES = 19_000
MAX_FILE_BYTES = 25 * 1024 * 1024
STATIC = ["theme.css", "site.css", "app.js", "icon.svg", "fonts/figtree-latin-wght-normal.woff2",
          "fonts/figtree-latin-ext-wght-normal.woff2", "fonts/OFL.txt"]


class SiteError(Exception):
    """The site can't be built; the message says why, in plain words."""


# What each kind of file is served as. Cloudflare serves a file with the type
# it was uploaded with, so this must be right before upload.
CONTENT_TYPES = {
    "html": "text/html; charset=utf-8",
    "css": "text/css; charset=utf-8",
    "js": "text/javascript; charset=utf-8",
    "json": "application/json; charset=utf-8",
    "svg": "image/svg+xml",
    "webp": "image/webp",
    "jpg": "image/jpeg",
    "png": "image/png",
    "woff2": "font/woff2",
    "txt": "text/plain; charset=utf-8",
}


@dataclass
class SiteFile:
    path: str  # where it's served, e.g. /s/<secret>/p/<hash>.webp
    data: bytes | None = None  # contents, for small generated files…
    source: Path | None = None  # …or a file on disk
    sha256: str = ""
    size: int = 0

    def read(self) -> bytes:
        return self.data if self.data is not None else self.source.read_bytes()  # type: ignore[union-attr]

    @property
    def ext(self) -> str:
        name = self.path.rsplit("/", 1)[-1]
        return name.rsplit(".", 1)[-1].lower() if "." in name else ""

    @property
    def content_type(self) -> str:
        return CONTENT_TYPES.get(self.ext, "application/octet-stream")

    @property
    def hash(self) -> str:
        """The 32-hex-digit content name Cloudflare asks for. It covers the
        type too: Cloudflare keeps the type with the stored file."""
        return hashlib.sha256(f"{self.sha256}.{self.ext}|{self.content_type}".encode()).hexdigest()[:32]


@dataclass
class AlbumBuild:
    album_id: int
    slug: str
    secret: str
    name: str
    photo_count: int
    content_hash: str
    emails: list[str]
    cover: str | None  # thumbnail address, for the list of albums


@dataclass
class Site:
    files: dict[str, SiteFile] = field(default_factory=dict)
    albums: list[AlbumBuild] = field(default_factory=list)

    def add(self, f: SiteFile) -> None:
        if f.size > MAX_FILE_BYTES:
            raise SiteError(f"{f.path} is too big to put online.")
        self.files[f.path] = f

    @property
    def bytes(self) -> int:
        return sum(f.size for f in self.files.values())

    def acl(self, owner_emails: list[str]) -> dict[str, Any]:
        """Who may see which album: handed to the website's script. The
        owner sees every album."""
        owners = sorted({e.lower() for e in owner_emails})
        return {
            a.slug: {"secret": a.secret, "name": a.name, "count": a.photo_count, "cover": a.cover,
                     "emails": sorted(set(a.emails) | set(owners))}
            for a in self.albums
        }

    def everyone(self, owner_emails: list[str]) -> list[str]:
        """Every email address that may sign in at all."""
        return sorted({e for a in self.albums for e in a.emails} | {e.lower() for e in owner_emails})


def _bytes_file(path: str, data: bytes) -> SiteFile:
    return SiteFile(path=path, data=data, sha256=hashlib.sha256(data).hexdigest(), size=len(data))


_hash_cache: dict[tuple[str, int, int], str] = {}


def _disk_file(path_for: str, source: Path) -> SiteFile:
    st = source.stat()
    key = (str(source), st.st_size, st.st_mtime_ns)
    sha = _hash_cache.get(key)
    if sha is None:
        h = hashlib.sha256()
        with source.open("rb") as fh:
            for chunk in iter(lambda: fh.read(1 << 20), b""):
                h.update(chunk)
        sha = _hash_cache[key] = h.hexdigest()
    return SiteFile(path=path_for.format(sha=sha[:32]), source=source, sha256=sha, size=st.st_size)


def _image_size(path: Path) -> tuple[int, int]:
    with Image.open(path) as im:
        return im.size


def slug_for(name: str, taken: set[str]) -> str:
    """A readable web address for an album: "Lake house summers" → lake-house-summers."""
    text = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode().lower()
    base = re.sub(r"[^a-z0-9]+", "-", text).strip("-")[:40].strip("-") or "album"
    slug = base
    while slug in taken:
        slug = f"{base}-{secrets.token_hex(2)}"
    return slug


def new_secret() -> str:
    return secrets.token_hex(16)


def json_for_html(value: Any) -> str:
    """JSON that is safe inside <script type="application/json">."""
    return (json.dumps(value, ensure_ascii=False, separators=(",", ":"))
            .replace("<", "\\u003c").replace(">", "\\u003e").replace("&", "\\u0026")
            .replace("\u2028", "\\u2028").replace("\u2029", "\\u2029"))


def _template(name: str, **values: str) -> str:
    text = (SITE_DIR / name).read_text(encoding="utf-8")
    for key, value in values.items():
        text = text.replace("{{" + key + "}}", value)
    return text


def _ai_note(deriv: sqlite3.Row | None) -> str | None:
    if deriv is None or not deriv["is_ai_generated"]:
        return None
    what = AI_SUFFIX.get(deriv["operation_type"], "made by AI").removeprefix("AI ")
    return (f"This version was {what} by a computer. Its colors and details are the computer's guess, "
            "not the original photograph.")


def _photo_entry(archive: Archive, conn: sqlite3.Connection, site: Site, secret: str, photo: sqlite3.Row,
                 include_originals: bool) -> dict[str, Any]:
    version_id = versions.primary_version(photo)
    deriv = versions.get_derivative(conn, photo["id"], version_id) if version_id else None
    preview = versions.display_file(archive, conn, photo, version_id, "preview")
    thumb = versions.display_file(archive, conn, photo, version_id, "thumb")
    p = _disk_file(f"/s/{secret}/p/{{sha}}.webp", preview)
    t = _disk_file(f"/s/{secret}/t/{{sha}}.webp", thumb)
    site.add(p)
    site.add(t)
    w, h = _image_size(preview)
    people, _tags = photo_lists(conn, photo["id"])
    entry: dict[str, Any] = {
        "id": photo["uuid"],
        "title": photo["title"],
        "date": photo["fuzzy_date_display"],
        "dateAbout": photo["date_source"],
        "year": int(photo["sort_date_start"][:4]) if photo["sort_date_start"] else None,
        "place": photo["location"],
        "people": people,
        "story": photo["description"],
        "ai": _ai_note(deriv),
        "src": p.path,
        "thumb": t.path,
        "w": w,
        "h": h,
        "original": None,
    }
    if include_originals and version_id != versions.ORIGINAL:
        orig = versions.display_file(archive, conn, photo, versions.ORIGINAL, "preview")
        o = _disk_file(f"/s/{secret}/o/{{sha}}.webp", orig)
        site.add(o)
        entry["original"], (entry["ow"], entry["oh"]) = o.path, _image_size(orig)
    return entry


def static_version() -> str:
    h = hashlib.sha256()
    for name in STATIC + ["home.html", "album.html"]:
        h.update((SITE_DIR / name).read_bytes())
    return h.hexdigest()[:12]


def build(archive: Archive, title: str, answers: bool = True, with_albums: bool = True) -> Site:
    """Build every album that is (or is about to be) online. Without albums:
    just the website itself, for the very first, not yet protected, upload."""
    site = Site()
    v = static_version()
    for name in STATIC:
        source = SITE_DIR / name
        site.add(SiteFile(path=f"/assets/{name}", source=source, sha256=hashlib.sha256(source.read_bytes()).hexdigest(),
                          size=source.stat().st_size))
    site.add(_bytes_file("/assets/home.html", _template("home.html", TITLE=html.escape(title), V=v).encode()))
    site.add(_bytes_file("/robots.txt", b"User-agent: *\nDisallow: /\n"))

    with archive.db() as conn:
        rows = conn.execute(
            "SELECT a.id, a.name, a.description, ap.slug, ap.secret, ap.include_originals "
            "FROM album_publish ap JOIN albums a ON a.id = ap.album_id WHERE ap.wanted = 1 ORDER BY a.id"
        ).fetchall() if with_albums else []
        for row in rows:
            ids = albums.photo_ids(conn, row["id"])
            entries = []
            for pid in ids:
                photo = conn.execute("SELECT * FROM photos WHERE id = ?", (pid,)).fetchone()
                entries.append(_photo_entry(archive, conn, site, row["secret"], photo, bool(row["include_originals"])))
            summary = albums.get_album(conn, row["id"])
            cover_id = summary["cover"]["id"] if summary["cover"] else None
            cover = next((e["thumb"] for pid, e in zip(ids, entries) if pid == cover_id), None)
            data = {
                "title": title,
                "album": {"slug": row["slug"], "name": row["name"], "description": row["description"]},
                "answers": answers,
                "photos": entries,
            }
            page = _template("album.html", TITLE=html.escape(f"{row['name']} · {title}"), V=v,
                             DATA=json_for_html(data)).encode()
            site.add(_bytes_file(f"/s/{row['secret']}/index.html", page))
            emails = [p["email"] for p in albums.people(conn, row["id"])]
            site.albums.append(AlbumBuild(
                album_id=row["id"], slug=row["slug"], secret=row["secret"], name=row["name"],
                photo_count=len(entries), emails=emails, cover=cover,
                content_hash=hashlib.sha256(json.dumps([data, sorted(emails)], sort_keys=True).encode()).hexdigest(),
            ))
            if len(site.files) > MAX_FILES:
                raise SiteError(
                    f"That's more photos than the free website can hold (about {MAX_FILES // 2:,} photos "
                    "across all shared albums). Share fewer photos, or turn off “include originals”."
                )
    return site


def estimate(archive: Archive, album_id: int, include_originals: bool) -> dict[str, int]:
    """How many photos, and roughly how many bytes, one album puts online
    (to ask before uploading). Files already online count too: it's a ceiling."""
    site = Site()
    with archive.db() as conn:
        ids = albums.photo_ids(conn, album_id)
        for pid in ids:
            photo = conn.execute("SELECT * FROM photos WHERE id = ?", (pid,)).fetchone()
            _photo_entry(archive, conn, site, "estimate", photo, include_originals)
    return {"photos": len(ids), "bytes": site.bytes}


def content_hashes(archive: Archive, title: str) -> dict[int, str]:
    """What each online album would look like if put online now, to tell
    whether it changed since it was last put online."""
    return {a.album_id: a.content_hash for a in build(archive, title).albums}


def write_to(site: Site, folder: Path) -> None:
    """Write the site to a folder exactly as it would be uploaded (for tests and previews)."""
    for f in site.files.values():
        dest = folder / f.path.lstrip("/")
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(f.read())

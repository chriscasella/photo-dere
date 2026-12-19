"""Sharing albums online: connecting to Cloudflare, putting albums on the
family website, taking them down, and fetching what relatives wrote back.

Where things live:
* the archive (originals, edits, archive.db) stays on this computer;
* web-size copies of shared photos go to Cloudflare as the website's files;
* who may see which album is written into the website's script;
* relatives' answers, and editors' changes, wait in a small Cloudflare D1
  database until the app fetches them into archive.db and deletes them there;
* photos editors upload wait in R2 storage (when it's turned on) until the
  app has downloaded them, and are then deleted there;
* the Cloudflare token stays on this computer (see secret_store).

Nothing here runs unless the person has connected sharing and asked to
publish, take down or fetch: the app never contacts Cloudflare on its own."""

from __future__ import annotations

import hashlib
import json
import logging
import re
import secrets
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from .. import albums, archive_settings
from ..archive import Archive
from ..jobs import JobCancelled, JobContext, handler
from . import secret_store
from . import site as S
from .cloudflare import Cloudflare, CloudflareError, NeedsSetup, Transport

log = logging.getLogger(__name__)

SETTINGS_KEY = "share_site"
WORKER_JS = Path(__file__).with_name("worker.js")
ACL_MARKER = "const DEPLOYED_ACL = null;"
D1_SCHEMA = Path(__file__).with_name("d1_schema.sql")

# Tests swap in a fake Cloudflare here.
transport_factory: Callable[[], Transport | None] = lambda: None


class NotConnected(Exception):
    """Sharing isn't set up on this computer (or the token was forgotten)."""


def now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


# --- Settings -----------------------------------------------------------------------------


def config(archive: Archive) -> dict[str, Any] | None:
    with archive.db() as conn:
        value = archive_settings.get(conn, SETTINGS_KEY)
    return value if isinstance(value, dict) else None


def save_config(archive: Archive, cfg: dict[str, Any] | None) -> None:
    with archive.db() as conn:
        if cfg is None:
            conn.execute("DELETE FROM settings WHERE key = ?", (SETTINGS_KEY,))
        else:
            archive_settings.put(conn, SETTINGS_KEY, cfg)


def client() -> Cloudflare:
    token = secret_store.load()
    if not token:
        raise NotConnected("Sharing online isn't connected on this computer. Open Settings → Sharing online.")
    return Cloudflare(token, transport_factory())


def names_for(archive: Archive) -> tuple[str, str]:
    """This archive's website and answers-database names in Cloudflare."""
    short = archive_settings.archive_id(archive)[:6]
    return f"family-photos-{short}", f"family-photos-answers-{short}"


def bucket_name(archive: Archive) -> str:
    return f"family-photos-uploads-{archive_settings.archive_id(archive)[:6]}"


def setup_r2(cf: Cloudflare, cfg: dict[str, Any], archive: Archive) -> str:
    """Storage for photos editors upload, if the account allows it. Returns
    the state ("ok", "not_enabled", "no_permission"); never fails setup."""
    try:
        state = cf.r2_state(cfg["account_id"])
        if state == "ok":
            cfg["r2_bucket"] = cf.ensure_bucket(cfg["account_id"], bucket_name(archive))
            cf.set_lifecycle(cfg["account_id"], cfg["r2_bucket"])
    except CloudflareError as e:
        log.warning("Couldn't set up R2: %s", e)
        state = "no_permission" if e.status in (401, 403) else "error"
    cfg["r2_state"] = state
    if state != "ok":
        cfg.pop("r2_bucket", None)
    return state


def check_uploads(archive: Archive) -> tuple[str, bool]:
    """Try again to set up storage for uploads (after the person turned R2
    on, or gave the token the permission). Returns (state, newly ready)."""
    cfg = config(archive)
    if not cfg or not cfg.get("account_id"):
        raise NotConnected("Sharing online isn't set up yet.")
    was = cfg.get("r2_state")
    state = setup_r2(client(), cfg, archive)
    save_config(archive, cfg)
    return state, state == "ok" and was != "ok"


def uploads_bucket(cfg: dict[str, Any]) -> str | None:
    """The R2 bucket the website may put uploads in, when it's ready."""
    return cfg.get("r2_bucket") if cfg.get("r2_state") == "ok" else None


def d1_statements() -> list[str]:
    text = re.sub(r"^--.*$", "", D1_SCHEMA.read_text(encoding="utf-8"), flags=re.M)
    return [sql.strip() for sql in text.split(";") if sql.strip()]


def ensure_d1_schema(cf: Cloudflare, cfg: dict[str, Any]) -> bool:
    """Make the database's tables, when they're missing or this app has new
    ones. True if anything was run."""
    if not cfg.get("d1_id"):
        return False
    version = hashlib.sha256(D1_SCHEMA.read_bytes()).hexdigest()[:12]
    if cfg.get("d1_schema") == version:
        return False
    for sql in d1_statements():
        cf.query(cfg["account_id"], cfg["d1_id"], sql)
    cfg["d1_schema"] = version
    return True


def clean_owners(raw: list[str]) -> list[str]:
    owners = []
    for e in raw:
        if e and e.strip():
            owners.append(albums.clean_email(e))
    if not owners:
        raise albums.AlbumError("Please enter your email address, so you can see every album you share.")
    return sorted(set(owners))


# --- Status for the app ----------------------------------------------------------------------


def status(archive: Archive) -> dict[str, Any]:
    cfg = config(archive)
    with archive.db() as conn:
        rows = conn.execute(
            "SELECT ap.*, (SELECT COUNT(*) FROM album_people pe WHERE pe.album_id = ap.album_id) AS people "
            "FROM album_publish ap"
        ).fetchall()
        new_answers = conn.execute("SELECT COUNT(*) FROM family_answers WHERE status = 'new'").fetchone()[0]
        new_conflicts = conn.execute("SELECT COUNT(*) FROM web_conflicts WHERE status = 'new'").fetchone()[0]
        has_editors = conn.execute(
            "SELECT 1 FROM album_people pe JOIN album_publish ap ON ap.album_id = pe.album_id "
            "WHERE pe.role = 'editor' AND ap.wanted = 1 LIMIT 1"
        ).fetchone() is not None
        busy = conn.execute(
            "SELECT params_json FROM jobs WHERE type IN ('share_publish', 'share_setup', 'share_remove') "
            "AND status IN ('queued', 'running')"
        ).fetchall()
    publishing = bool(busy)
    current: dict[int, str] = {}
    if cfg and rows:
        try:
            current = S.content_hashes(archive, cfg.get("title", "Family Photos"))
        except Exception:  # noqa: BLE001  (status must always answer)
            log.exception("Couldn't check shared albums for changes")
    shared = {}
    for r in rows:
        if not r["wanted"]:
            state = "removing"
        elif not r["published_at"]:
            state = "publishing" if publishing else "not_published"
        elif current.get(r["album_id"]) not in (None, r["content_hash"]):
            state = "changed"
        else:
            state = "online"
        shared[r["album_id"]] = {
            "state": state,
            "url": f"{cfg['url']}/albums/{r['slug']}/" if cfg and cfg.get("url") else None,
            "published_at": r["published_at"],
            "photo_count": r["photo_count"],
            "people": r["people"],
            "include_originals": bool(r["include_originals"]),
        }
    return {
        "connected": bool(cfg and cfg.get("url")),
        "has_token": secret_store.load() is not None,
        "url": cfg.get("url") if cfg else None,
        "title": cfg.get("title") if cfg else None,
        "owners": cfg.get("owners", []) if cfg else [],
        "account": cfg.get("account_name") if cfg else None,
        "address_created_at": cfg.get("address_created_at") if cfg else None,
        # Check the website when the app opens (and every 10 minutes): on by
        # default once someone can change albums there, until turned off.
        "check_on_open": bool(cfg and cfg.get("check_on_open", has_editors)),
        "uploads": (cfg.get("r2_state") or "unknown") if cfg else "unknown",  # ok, not_enabled, no_permission
        "publishing": publishing,
        "albums": shared,
        "new_answers": new_answers,
        "new_conflicts": new_conflicts,
        "has_editors": has_editors,  # someone can change albums on the website: sync now and then
        "synced_at": cfg.get("synced_at") if cfg else None,
    }


# --- Setting up ------------------------------------------------------------------------------


@handler("share_setup")
def run_setup(ctx: JobContext) -> dict:
    """Make the family website: sign-in by email code, the answers inbox, and
    an empty site protected by sign-in. Safe to run again after a failure."""
    archive = ctx.archive
    cf = client()
    script, db_name = names_for(archive)
    cfg = config(archive) or {}
    cfg.update(title=ctx.params.get("title") or cfg.get("title") or "Family Photos",
               owners=ctx.params.get("owners") or cfg.get("owners") or [])

    ctx.progress(0.05, "Checking the Cloudflare account…", force=True)
    accounts = cf.accounts()
    account = next((a for a in accounts if a["id"] == cfg.get("account_id")), accounts[0])
    cfg.update(account_id=account["id"], account_name=account["name"], script=script)

    ctx.progress(0.15, "Checking the website address…", force=True)
    sub = cf.workers_subdomain(account["id"])
    if not sub:
        sub = choose_address(cf, account["id"], cfg["title"])
        cfg["address_created_at"] = now_iso()
    cfg["url"] = f"https://{script}.{sub}.workers.dev"

    ctx.progress(0.25, "Turning on sign-in with an email code…", force=True)
    team = cf.access_team_domain(account["id"])
    if not team:
        raise NeedsSetup(
            "Zero Trust isn't turned on in this Cloudflare account yet. In the Cloudflare dashboard, open "
            "Zero Trust, choose a team name and the Free plan, then try again."
        )
    cfg["team_domain"] = team
    cfg["idp_id"] = cf.ensure_email_code_login(account["id"])

    ctx.progress(0.35, "Making the inbox for answers from family…", force=True)
    cfg["d1_id"] = cf.ensure_database(account["id"], db_name)
    cfg.pop("d1_schema", None)  # a database made again needs its tables again
    ensure_d1_schema(cf, cfg)
    save_config(archive, cfg)

    ctx.progress(0.4, "Checking storage for photos the family uploads…", force=True)
    setup_r2(cf, cfg, archive)
    save_config(archive, cfg)

    publish(ctx, cfg, cf, start=0.45)
    return {"url": cfg["url"]}


def choose_address(cf: Cloudflare, account: str, title: str) -> str:
    """The account's workers.dev address, named after the website
    ("Casella Family Photos" → casella-family-photos.workers.dev). These are
    shared by everyone on Cloudflare, so a taken name gets a short ending."""
    base = S.slug_for(title, set())[:40].strip("-")
    if base in ("", "album"):
        base = "family-photos"
    last: CloudflareError | None = None
    for name in (base, f"{base}-{secrets.token_hex(2)}", f"{base}-{secrets.token_hex(3)}"):
        try:
            return cf.set_workers_subdomain(account, name)
        except CloudflareError as e:
            if e.status in (401, 403):
                raise
            last = e
    raise NeedsSetup(
        "Cloudflare needs a workers.dev address first. In the Cloudflare dashboard, open "
        "Workers & Pages once and choose an address, then try again."
    ) from last


# --- Publishing ---------------------------------------------------------------------------------


def worker_code(acl: dict[str, Any]) -> str:
    code = WORKER_JS.read_text(encoding="utf-8")
    if code.count(ACL_MARKER) != 1:
        raise RuntimeError("worker.js is missing its album list marker")
    # json is valid JavaScript; keep </script>-like text and line separators harmless anyway.
    text = json.dumps(acl, ensure_ascii=True, separators=(",", ":"))
    return code.replace(ACL_MARKER, f"const DEPLOYED_ACL = {text};")


def protect_first(ctx: JobContext, cfg: dict[str, Any], cf: Cloudflare) -> None:
    """The very first version: the website with no albums at all, then
    sign-in in front of it, and only then its address turned on."""
    account, script = cfg["account_id"], cfg["script"]
    site = S.build(ctx.archive, cfg.get("title", "Family Photos"), with_albums=False)
    jwt = cf.upload_files(account, script, list(site.files.values()))
    code = worker_code({})
    vars_ = {"SITE_TITLE": cfg.get("title", "Family Photos"), "TEAM_DOMAIN": cfg["team_domain"],
             "ACCESS_AUD": "not-yet-protected"}
    cf.deploy(account, script, code, jwt, vars=vars_, database=cfg.get("d1_id"))
    cfg["policy_id"] = cf.save_policy(account, cfg.get("policy_id"), f"{script} family", cfg.get("owners", []))
    worker_id = cf.script_id(account, script)
    app = cf.save_app(account, cfg.get("app_id"), name=cfg.get("title", "Family Photos"), worker_id=worker_id,
                      idp_id=cfg["idp_id"], policy_id=cfg["policy_id"])
    cfg.update(app_id=app["id"], aud=app["aud"], worker_id=worker_id)
    save_config(ctx.archive, cfg)
    vars_["ACCESS_AUD"] = app["aud"]
    cf.deploy(account, script, code, None, vars=vars_, database=cfg.get("d1_id"))
    cf.enable_address(account, script)


def publish(ctx: JobContext, cfg: dict[str, Any], cf: Cloudflare, start: float = 0.0) -> dict[str, Any]:
    """Put every album that should be online on the website, as one new
    version, and take down any that shouldn't be."""
    archive = ctx.archive
    span = 1.0 - start
    step = lambda f, msg: ctx.progress(start + span * f, msg, force=True)  # noqa: E731
    account, script = cfg["account_id"], cfg["script"]
    # The address may have been renamed in Cloudflare's dashboard since.
    sub = cf.workers_subdomain(account)
    if sub and cfg.get("url") != f"https://{script}.{sub}.workers.dev":
        cfg["url"] = f"https://{script}.{sub}.workers.dev"
        cfg["address_created_at"] = now_iso()
        save_config(archive, cfg)
    if not cfg.get("app_id") or not cfg.get("aud"):
        step(0.0, "Protecting the website with sign-in…")
        protect_first(ctx, cfg, cf)
    if ensure_d1_schema(cf, cfg):  # a website made by an older version of the app
        save_config(archive, cfg)

    step(0.0, "Getting the photos ready…")
    site = S.build(archive, cfg.get("title", "Family Photos"))
    ctx.raise_if_cancelled()

    def uploaded(done: int, total: int) -> None:
        if total:
            mb = lambda n: f"{n / 1_000_000:,.0f} MB" if n >= 1_000_000 else f"{max(1, n // 1000):,} KB"  # noqa: E731
            ctx.progress(start + span * (0.1 + 0.7 * done / total), f"Uploading photos… {mb(done)} of {mb(total)}")

    step(0.1, "Uploading photos…")
    try:
        jwt = cf.upload_files(account, script, list(site.files.values()), uploaded, ctx.cancelled)
    except InterruptedError:
        raise JobCancelled()

    owners = cfg.get("owners", [])
    step(0.82, "Putting the albums online…")
    code = worker_code(site.acl(owners))
    vars_ = {"SITE_TITLE": cfg.get("title", "Family Photos"), "TEAM_DOMAIN": cfg["team_domain"], "ACCESS_AUD": cfg["aud"]}
    cf.deploy(account, script, code, jwt, vars=vars_, database=cfg.get("d1_id"), bucket=uploads_bucket(cfg))

    step(0.9, "Updating who can sign in…")
    cfg["policy_id"] = cf.save_policy(account, cfg.get("policy_id"), f"{script} family", site.everyone(owners))
    save_config(archive, cfg)

    when = now_iso()
    with archive.db() as conn:
        for a in site.albums:
            conn.execute("UPDATE album_publish SET published_at = ?, content_hash = ?, photo_count = ? WHERE album_id = ?",
                         (when, a.content_hash, a.photo_count, a.album_id))
        removed = conn.execute("DELETE FROM album_publish WHERE wanted = 0").rowcount
    step(1.0, "The family website is up to date")
    return {"url": cfg["url"], "albums": len(site.albums), "removed": removed,
            "photos": sum(a.photo_count for a in site.albums), "bytes": site.bytes}


@handler("share_publish")
def run_publish(ctx: JobContext) -> dict:
    cfg = config(ctx.archive)
    if not cfg or not cfg.get("app_id"):
        raise NotConnected("Sharing online isn't set up yet. Open Settings → Sharing online.")
    return publish(ctx, cfg, client())


def want_online(archive: Archive, album_id: int, include_originals: bool = True) -> None:
    """Mark an album to go online (or stay online) at the next publish."""
    with archive.db() as conn:
        albums.get_album(conn, album_id)  # raises if it's gone
        row = conn.execute("SELECT 1 FROM album_publish WHERE album_id = ?", (album_id,)).fetchone()
        if row:
            conn.execute("UPDATE album_publish SET wanted = 1, include_originals = ? WHERE album_id = ?",
                         (int(include_originals), album_id))
        else:
            name = conn.execute("SELECT name FROM albums WHERE id = ?", (album_id,)).fetchone()[0]
            taken = {r[0] for r in conn.execute("SELECT slug FROM album_publish")}
            conn.execute("INSERT INTO album_publish (album_id, slug, secret, include_originals) VALUES (?, ?, ?, ?)",
                         (album_id, S.slug_for(name, taken), S.new_secret(), int(include_originals)))


def take_down(archive: Archive, album_id: int) -> bool:
    """Mark an album to come off the website at the next publish. False if it wasn't online."""
    with archive.db() as conn:
        row = conn.execute("SELECT published_at FROM album_publish WHERE album_id = ?", (album_id,)).fetchone()
        if row is None:
            return False
        if row["published_at"] is None:
            conn.execute("DELETE FROM album_publish WHERE album_id = ?", (album_id,))
            return False
        conn.execute("UPDATE album_publish SET wanted = 0 WHERE album_id = ?", (album_id,))
        return True


# --- Taking the whole website down -----------------------------------------------------------------


@handler("share_remove")
def run_remove(ctx: JobContext) -> dict:
    cfg = config(ctx.archive) or {}
    cf = client()
    account = cfg.get("account_id")
    if account:
        ctx.progress(0.2, "Taking the family website down…", force=True)
        if cfg.get("app_id"):
            cf.delete_app(account, cfg["app_id"])
        if cfg.get("policy_id"):
            cf.delete_policy(account, cfg["policy_id"])
        if cfg.get("script"):
            cf.delete_script(account, cfg["script"])
        ctx.progress(0.8, "Removing the answers inbox…", force=True)
        if cfg.get("d1_id"):
            cf.delete_database(account, cfg["d1_id"])
        if cfg.get("r2_bucket"):
            try:  # only possible once it's empty; its 30-day rule empties it anyway
                cf.delete_bucket(account, cfg["r2_bucket"])
            except CloudflareError as e:
                log.warning("Couldn't remove the uploads storage: %s", e)
    with ctx.archive.db() as conn:
        conn.execute("DELETE FROM album_publish")
    save_config(ctx.archive, None)
    if ctx.params.get("forget_token"):
        secret_store.forget()
    return {"removed": True}


# --- Answers from family ---------------------------------------------------------------------------

_UUID = re.compile(r"^[0-9a-f-]{32,36}$")


def fetch_answers(archive: Archive) -> int:
    """Bring new answers into the archive, then delete them from Cloudflare.
    Returns how many new answers arrived."""
    cfg = config(archive)
    if not cfg or not cfg.get("d1_id"):
        raise NotConnected("Sharing online isn't set up yet.")
    cf = client()
    account, db = cfg["account_id"], cfg["d1_id"]
    rows = cf.query(account, db, "SELECT * FROM answers ORDER BY created_at LIMIT 500")
    new = 0
    with archive.db() as conn:
        slugs = {r["slug"]: r["album_id"] for r in conn.execute("SELECT slug, album_id FROM album_publish")}
        for r in rows:
            photo = conn.execute("SELECT id FROM photos WHERE uuid = ?", (str(r.get("photo", "")).lower(),)).fetchone() \
                if _UUID.match(str(r.get("photo", "")).lower()) else None
            album_id = slugs.get(r.get("album"))
            email = str(r.get("email", "")).lower()
            name_row = conn.execute("SELECT name FROM album_people WHERE email = ? AND name != '' LIMIT 1", (email,)).fetchone()
            cur = conn.execute(
                "INSERT OR IGNORE INTO family_answers (remote_id, album_id, photo_id, email, name, who, when_text, place, "
                "story, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (str(r["id"]), album_id, photo["id"] if photo else None, email, name_row[0] if name_row else "",
                 _cut(r.get("who")), _cut(r.get("when_text")), _cut(r.get("place")), _cut(r.get("story")),
                 str(r.get("created_at") or now_iso())),
            )
            new += cur.rowcount
    # Only once they're safely in the archive: remove them from Cloudflare.
    ids = [str(r["id"]) for r in rows]
    for i in range(0, len(ids), 50):
        chunk = ids[i:i + 50]
        cf.query(account, db, f"DELETE FROM answers WHERE id IN ({','.join('?' * len(chunk))})", chunk)
    return new


def _cut(value: Any) -> str:
    return str(value or "").strip()[:2000]


def list_answers(conn: sqlite3.Connection, include_done: bool = False) -> list[dict[str, Any]]:
    where = "" if include_done else "WHERE fa.status = 'new'"
    rows = conn.execute(
        "SELECT fa.*, a.name AS album_name, p.sha256, p.primary_derivative_id, p.title AS photo_title, "
        "p.trashed_at FROM family_answers fa LEFT JOIN albums a ON a.id = fa.album_id "
        f"LEFT JOIN photos p ON p.id = fa.photo_id {where} ORDER BY fa.created_at DESC, fa.id DESC LIMIT 500"
    ).fetchall()
    return [
        {
            "id": r["id"],
            "status": r["status"],
            "from": r["name"] or r["email"],
            "email": r["email"],
            "album": {"id": r["album_id"], "name": r["album_name"]} if r["album_id"] else None,
            "photo": {"id": r["photo_id"], "v": albums.version_tag(r["sha256"], r["primary_derivative_id"]),
                      "title": r["photo_title"], "trashed": bool(r["trashed_at"])} if r["photo_id"] else None,
            "who": r["who"],
            "when": r["when_text"],
            "place": r["place"],
            "story": r["story"],
            "created_at": r["created_at"],
        }
        for r in rows
    ]


def mark_answer(conn: sqlite3.Connection, answer_id: int, status: str) -> None:
    if status not in ("new", "used", "dismissed"):
        raise ValueError(status)
    conn.execute("UPDATE family_answers SET status = ? WHERE id = ?", (status, answer_id))

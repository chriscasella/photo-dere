"""A small client for the parts of Cloudflare's API the family website needs:
Workers (the site and its files), Access (sign-in with an email code), and
D1 (the inbox for answers from family).

Every call goes through a Transport, so tests use a fake Cloudflare and never
touch the network. Only https://api.cloudflare.com is ever contacted, and
only when the person has set up sharing and asked to publish or fetch."""

from __future__ import annotations

import base64
import json
import logging
import secrets
import urllib.error
import urllib.request
from dataclasses import dataclass
from typing import Any, Callable, Iterable, Protocol

from .. import __version__

log = logging.getLogger(__name__)

API = "https://api.cloudflare.com/client/v4"
USER_AGENT = f"FamilyPhotoArchive/{__version__}"
COMPATIBILITY_DATE = "2025-09-01"
SESSION = "720h"  # relatives sign in with an email code about once a month
UPLOAD_BATCH_BYTES = 30 * 1024 * 1024

# What the API token must be allowed to do, and the link that fills in the
# token form with exactly these (the person still has to press Create).
TOKEN_PERMISSIONS = [
    {"key": "workers_scripts", "type": "edit"},
    {"key": "d1", "type": "edit"},
    {"key": "access", "type": "edit"},
    {"key": "access_acct", "type": "edit"},
]
TOKEN_URL = (
    "https://dash.cloudflare.com/profile/api-tokens?permissionGroupKeys="
    + urllib.request.quote(json.dumps(TOKEN_PERMISSIONS, separators=(",", ":")))
    + "&accountId=*&zoneId=all&name=" + urllib.request.quote("Family Photo Archive website")
)


class CloudflareError(Exception):
    """Cloudflare said no; the message says what to do, in plain words."""

    def __init__(self, message: str, status: int = 0, codes: Iterable[int] = ()):
        super().__init__(message)
        self.status = status
        self.codes = set(codes)


class NeedsSetup(CloudflareError):
    """Something has to be done once in Cloudflare's dashboard first."""


class Transport(Protocol):
    def request(self, method: str, url: str, headers: dict[str, str], body: bytes | None,
                timeout: float) -> tuple[int, bytes]: ...


class UrllibTransport:
    def request(self, method: str, url: str, headers: dict[str, str], body: bytes | None,
                timeout: float) -> tuple[int, bytes]:
        if not url.startswith(API + "/"):
            raise CloudflareError("The app tried to reach somewhere other than Cloudflare. Nothing was sent.")
        req = urllib.request.Request(url, data=body, method=method, headers={"User-Agent": USER_AGENT, **headers})
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return resp.status, resp.read()
        except urllib.error.HTTPError as e:
            return e.code, e.read()
        except (urllib.error.URLError, TimeoutError, OSError) as e:
            raise CloudflareError(
                "Couldn't reach Cloudflare. Check this computer is connected to the Internet and try again."
            ) from e


@dataclass
class Part:
    name: str
    data: bytes
    content_type: str = "text/plain"
    filename: str | None = None


def multipart(parts: list[Part]) -> tuple[bytes, str]:
    boundary = "----FamilyPhotos" + secrets.token_hex(12)
    out = bytearray()
    for p in parts:
        out += f"--{boundary}\r\n".encode()
        disp = f'form-data; name="{p.name}"' + (f'; filename="{p.filename}"' if p.filename else "")
        out += f"Content-Disposition: {disp}\r\nContent-Type: {p.content_type}\r\n\r\n".encode()
        out += p.data + b"\r\n"
    out += f"--{boundary}--\r\n".encode()
    return bytes(out), f"multipart/form-data; boundary={boundary}"


# Plain words for the problems people can actually fix.
def _explain(status: int, errors: list[dict[str, Any]], what: str) -> str:
    text = "; ".join(str(e.get("message", "")) for e in errors if e.get("message"))
    if status in (401, 403) or any(e.get("code") in (10000, 9109, 6003, 6111) for e in errors):
        return (f"Cloudflare didn't allow the app to {what}. The token may be missing a permission, or it may "
                "have been deleted. Make a new token with the link in Settings → Sharing online, and paste it in.")
    if status == 429:
        return "Cloudflare asked the app to slow down. Please wait a minute and try again."
    if status >= 500:
        return "Cloudflare is having trouble right now. Please try again in a few minutes."
    return f"Cloudflare couldn't {what}: {text or f'error {status}'}."


class Cloudflare:
    def __init__(self, token: str, transport: Transport | None = None):
        self.token = token.strip()
        self.transport = transport or UrllibTransport()

    # --- plumbing -------------------------------------------------------------------

    def _call(self, method: str, path: str, what: str, *, json_body: Any = None, body: bytes | None = None,
              content_type: str | None = None, bearer: str | None = None, timeout: float = 60,
              ok_missing: bool = False) -> Any:
        headers = {"Authorization": f"Bearer {bearer or self.token}"}
        if json_body is not None:
            body = json.dumps(json_body).encode()
            content_type = "application/json"
        if content_type:
            headers["Content-Type"] = content_type
        status, raw = self.transport.request(method, API + path, headers, body, timeout)
        try:
            data = json.loads(raw or b"{}")
        except ValueError:
            data = {}
        errors = data.get("errors") or []
        if ok_missing and status == 404:
            return None
        if status >= 400 or data.get("success") is False:
            log.warning("Cloudflare %s %s → %s %s", method, path, status, errors)
            raise CloudflareError(_explain(status, errors, what), status, [e.get("code", 0) for e in errors])
        return data.get("result")

    # --- the account --------------------------------------------------------------------

    def accounts(self) -> list[dict[str, str]]:
        result = self._call("GET", "/accounts?per_page=50", "check the token") or []
        if not result:
            raise CloudflareError("That token works, but it isn't allowed to use any Cloudflare account. "
                                  "When making the token, choose your account under Account Resources.")
        return [{"id": a["id"], "name": a.get("name", "")} for a in result]

    def workers_subdomain(self, account: str) -> str | None:
        try:
            result = self._call("GET", f"/accounts/{account}/workers/subdomain", "look up your workers.dev address")
        except CloudflareError as e:
            if e.status == 404 or 10007 in e.codes:
                return None
            raise
        return (result or {}).get("subdomain") or None

    def set_workers_subdomain(self, account: str, name: str) -> str:
        result = self._call("PUT", f"/accounts/{account}/workers/subdomain", "choose a workers.dev address",
                            json_body={"subdomain": name})
        return result["subdomain"]

    # --- Access: sign-in with a code sent by email ---------------------------------------------

    def access_team_domain(self, account: str) -> str | None:
        try:
            result = self._call("GET", f"/accounts/{account}/access/organizations", "look up your Zero Trust team")
        except CloudflareError as e:
            if e.status == 404 or e.status == 400:
                return None
            raise
        return (result or {}).get("auth_domain") or None

    def ensure_email_code_login(self, account: str) -> str:
        """The id of the "one-time PIN" sign-in method, adding it if it's missing."""
        found = self._call("GET", f"/accounts/{account}/access/identity_providers", "look up sign-in methods") or []
        for idp in found:
            if idp.get("type") == "onetimepin":
                return idp["id"]
        made = self._call("POST", f"/accounts/{account}/access/identity_providers", "turn on sign-in with an email code",
                          json_body={"name": "Email code", "type": "onetimepin", "config": {}})
        return made["id"]

    def save_policy(self, account: str, policy_id: str | None, name: str, emails: list[str]) -> str:
        body = {
            "name": name,
            "decision": "allow",
            "include": [{"email": {"email": e}} for e in emails] or [{"email": {"email": "nobody@invalid"}}],
            "session_duration": SESSION,
        }
        what = "update who can sign in"
        if policy_id:
            try:
                return self._call("PUT", f"/accounts/{account}/access/policies/{policy_id}", what, json_body=body)["id"]
            except CloudflareError as e:
                if e.status != 404:
                    raise
        return self._call("POST", f"/accounts/{account}/access/policies", what, json_body=body)["id"]

    def save_app(self, account: str, app_id: str | None, *, name: str, worker_id: str, idp_id: str,
                 policy_id: str) -> dict[str, str]:
        body = {
            "type": "self_hosted",
            "name": name,
            "destinations": [{"type": "worker", "worker_id": worker_id}],
            "policies": [{"id": policy_id, "precedence": 1}],
            "allowed_idps": [idp_id],
            "auto_redirect_to_identity": True,
            "app_launcher_visible": False,
            "session_duration": SESSION,
        }
        what = "protect the website with sign-in"
        if app_id:
            try:
                r = self._call("PUT", f"/accounts/{account}/access/apps/{app_id}", what, json_body=body)
                return {"id": r["id"], "aud": r["aud"]}
            except CloudflareError as e:
                if e.status != 404:
                    raise
        r = self._call("POST", f"/accounts/{account}/access/apps", what, json_body=body)
        return {"id": r["id"], "aud": r["aud"]}

    def delete_app(self, account: str, app_id: str) -> None:
        self._call("DELETE", f"/accounts/{account}/access/apps/{app_id}", "remove the sign-in protection", ok_missing=True)

    def delete_policy(self, account: str, policy_id: str) -> None:
        self._call("DELETE", f"/accounts/{account}/access/policies/{policy_id}", "remove the sign-in list", ok_missing=True)

    # --- D1: the answers inbox ------------------------------------------------------------------

    def ensure_database(self, account: str, name: str) -> str:
        found = self._call("GET", f"/accounts/{account}/d1/database?name={urllib.request.quote(name)}",
                           "look up the answers database") or []
        for db in found:
            if db.get("name") == name:
                return db["uuid"]
        return self._call("POST", f"/accounts/{account}/d1/database", "make the answers database",
                          json_body={"name": name})["uuid"]

    def query(self, account: str, database: str, sql: str, params: list[Any] | None = None) -> list[dict[str, Any]]:
        result = self._call("POST", f"/accounts/{account}/d1/database/{database}/query", "read answers from family",
                            json_body={"sql": sql, "params": params or []})
        return (result or [{}])[0].get("results") or []

    def delete_database(self, account: str, database: str) -> None:
        self._call("DELETE", f"/accounts/{account}/d1/database/{database}", "remove the answers database", ok_missing=True)

    # --- Workers: the website ---------------------------------------------------------------------

    def upload_files(self, account: str, script: str, files: list[Any],
                     progress: Callable[[int, int], None] = lambda done, total: None,
                     cancelled: Callable[[], bool] = lambda: False) -> str:
        """Upload what Cloudflare doesn't have yet. Returns the token that
        attaches this set of files to the next version of the site."""
        manifest = {f.path: {"hash": f.hash, "size": f.size} for f in files}
        session = self._call("POST", f"/accounts/{account}/workers/scripts/{script}/assets-upload-session",
                             "start uploading photos", json_body={"manifest": manifest})
        jwt = session["jwt"]
        buckets: list[list[str]] = session.get("buckets") or []
        by_hash = {f.hash: f for f in files}
        total = sum(by_hash[h].size for bucket in buckets for h in bucket)
        done = 0
        progress(0, total)
        for bucket in buckets:
            batch: list[Part] = []
            batch_bytes = 0

            def send() -> None:
                nonlocal jwt, batch, batch_bytes, done
                if not batch:
                    return
                body, ctype = multipart(batch)
                result = self._call("POST", f"/accounts/{account}/workers/assets/upload?base64=true",
                                    "upload photos", body=body, content_type=ctype, bearer=jwt, timeout=300)
                if result and result.get("jwt"):
                    jwt = result["jwt"]
                done += batch_bytes
                progress(done, total)
                batch, batch_bytes = [], 0

            for h in bucket:
                if cancelled():
                    raise InterruptedError()
                f = by_hash[h]
                # Cloudflare serves each file with the type it was uploaded with.
                batch.append(Part(h, base64.b64encode(f.read()), f.content_type, h))
                batch_bytes += f.size
                if batch_bytes >= UPLOAD_BATCH_BYTES:
                    send()
            send()
        return jwt

    def deploy(self, account: str, script: str, code: str, assets_jwt: str | None, *, vars: dict[str, str],
               database: str | None) -> None:
        """A new version of the website. Without an upload token it keeps the files it has."""
        bindings: list[dict[str, Any]] = [{"type": "assets", "name": "ASSETS"}]
        bindings += [{"type": "plain_text", "name": k, "text": v} for k, v in vars.items()]
        if database:
            bindings.append({"type": "d1", "name": "DB", "id": database})
        assets: dict[str, Any] = {"config": {"html_handling": "none", "not_found_handling": "none"}}
        metadata: dict[str, Any] = {
            "main_module": "worker.js",
            "compatibility_date": COMPATIBILITY_DATE,
            "assets": assets,
            "bindings": bindings,
        }
        if assets_jwt:
            assets["jwt"] = assets_jwt
        else:
            metadata["keep_assets"] = True
        body, ctype = multipart([
            Part("metadata", json.dumps(metadata).encode(), "application/json"),
            Part("worker.js", code.encode(), "application/javascript+module", "worker.js"),
        ])
        self._call("PUT", f"/accounts/{account}/workers/scripts/{script}", "put the website online",
                   body=body, content_type=ctype, timeout=300)

    def script_id(self, account: str, script: str) -> str:
        """The website's permanent id (its "tag"), which Access protects."""
        for s in self._call("GET", f"/accounts/{account}/workers/scripts", "look up the website") or []:
            if s.get("id") == script:
                return s["tag"]
        raise CloudflareError("The website was put online but Cloudflare can't find it. Please try again.")

    def enable_address(self, account: str, script: str) -> None:
        self._call("POST", f"/accounts/{account}/workers/scripts/{script}/subdomain", "turn on the website's address",
                   json_body={"enabled": True, "previews_enabled": False})

    def delete_script(self, account: str, script: str) -> None:
        self._call("DELETE", f"/accounts/{account}/workers/scripts/{script}?force=true", "take the website down",
                   ok_missing=True)

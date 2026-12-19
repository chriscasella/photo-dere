// The family website's gatekeeper, run by Cloudflare in front of the
// uploaded files.
//
// Cloudflare Access has already asked every visitor to sign in with a code
// sent to their email before a request gets here. This script checks the
// sign-in token again (in case Access was ever switched off by mistake), then
// decides which albums that person may see. Photos live under a random folder
// name per album that only people the album is shared with are ever told.
//
// Settings (from the Family Photo Archive app when it publishes):
//   ACL          JSON: { slug: { secret, name, count, cover, emails[], editors[], names{} } };
//                written into this file as DEPLOYED_ACL (settings are limited to 5 KB each).
//                editors may also change the album here; names are editors' names.
//   SITE_TITLE   shown at the top of every page
//   TEAM_DOMAIN  <team>.cloudflareaccess.com, where Access's signing keys are
//   ACCESS_AUD   this site's Access application tag
//   DB           D1 database for answers and editors' changes from family (optional)
//   BUCKET       R2 storage for photos editors upload, until the app collects them (optional)
//   ASSETS       the uploaded files

const MAX_FIELD = 2000;
const MAX_BODY = 16 * 1024;
const ANSWERS_PER_DAY = 200;
const MAX_WAITING = 5000; // answers not yet fetched by the app, all together
const EDITS_PER_DAY = 500; // per editor
const MAX_WAITING_EDITS = 20000;
const MAX_NAME = 120;
const MAX_DATE = 100;
const SPOT_DECIMALS = 2; // places are shown to about a kilometre, never to the spot
const EDIT_FIELDS = ["title", "description", "date_text", "place", "people_add", "people_remove", "face_name", "remove_from_album"];
const PHOTO_ID = /^[0-9a-f-]{32,36}$/i;
const UPLOAD_ID = /^u[0-9a-f]{24}$/;
const VERSION_KINDS = ["restore", "colorize", "cleanup", "upscale", "edit"]; // like the app's own versions
const UPLOADS_PER_DAY = 200; // per editor
const MAX_UPLOAD = 100 * 1024 * 1024; // the most a Worker request can carry on the free plan
const MAX_WAITING_BYTES = 2 * 1024 * 1024 * 1024; // keeps R2 well inside its free 10 GB between syncs
const MAX_PREVIEW = 8 * 1024 * 1024;
// What the family archive can read (app/imaging.py SUPPORTED_EXTENSIONS).
const UPLOAD_TYPES = ["image/jpeg", "image/png", "image/tiff", "image/webp", "image/bmp"];
const CERT_TTL_MS = 60 * 60 * 1000;
const DEPLOYED_ACL = null; // filled in when the app publishes

let certCache = { at: 0, url: "", keys: null };
let aclCache = { raw: null, acl: {} };

const SECURITY_HEADERS = {
  "Content-Security-Policy":
    "default-src 'self'; img-src 'self' data:; style-src 'self' 'unsafe-inline'; script-src 'self'; " +
    "connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'",
  "X-Content-Type-Options": "nosniff",
  "Referrer-Policy": "same-origin",
  "X-Frame-Options": "DENY",
  "X-Robots-Tag": "noindex, nofollow",
};

// What each kind of file is served as, whatever it was stored with.
const TYPES = {
  html: "text/html; charset=utf-8", css: "text/css; charset=utf-8", js: "text/javascript; charset=utf-8",
  json: "application/json; charset=utf-8", svg: "image/svg+xml", webp: "image/webp", jpg: "image/jpeg",
  png: "image/png", woff2: "font/woff2", txt: "text/plain; charset=utf-8",
};

function typeFor(path) {
  const m = path.match(/\.([a-z0-9]+)$/i);
  return (m && TYPES[m[1].toLowerCase()]) || null;
}

function json(data, status = 200) {
  return new Response(JSON.stringify(data), {
    status,
    headers: { "Content-Type": "application/json; charset=utf-8", "Cache-Control": "no-store", ...SECURITY_HEADERS },
  });
}

function notFound(env) {
  const title = escapeHtml(env.SITE_TITLE || "Family Photos");
  const body = `<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>Not found · ${title}</title><link rel="stylesheet" href="/assets/theme.css"><link rel="stylesheet" href="/assets/site.css"></head>
<body><div class="site"><header class="site-head"><a class="brand" href="/"><span class="brand-mark"><svg class="icon" viewBox="0 0 24 24" aria-hidden="true"><path d="m22 11-1.296-1.296a2.4 2.4 0 0 0-3.408 0L11 16"/><path d="M4 8a2 2 0 0 0-2 2v10a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2"/><circle cx="13" cy="7" r="1" fill="currentColor"/><rect x="8" y="2" width="14" height="14" rx="2"/></svg></span>${title}</a></header>
<main class="main"><div class="center-fill"><div class="empty">
<h2>This album isn't here</h2><p class="lead">It may have been taken down, or it hasn't been shared with the email address you signed in with.</p>
<a class="btn primary" href="/">See your albums</a></div></div></main></div></body></html>`;
  return new Response(body, {
    status: 404,
    headers: { "Content-Type": "text/html; charset=utf-8", "Cache-Control": "no-store", ...SECURITY_HEADERS },
  });
}

function escapeHtml(s) {
  return String(s).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]);
}

function acl(env) {
  if (DEPLOYED_ACL) return DEPLOYED_ACL;
  if (aclCache.raw !== env.ACL) {
    let parsed = {};
    try {
      parsed = JSON.parse(env.ACL || "{}");
    } catch {
      parsed = {};
    }
    aclCache = { raw: env.ACL, acl: parsed };
  }
  return aclCache.acl;
}

function mayView(album, email) {
  return !!album && !!email && Array.isArray(album.emails) && album.emails.includes(email);
}

function mayEdit(album, email) {
  return mayView(album, email) && Array.isArray(album.editors) && album.editors.includes(email);
}

// --- Checking the Access sign-in token (RS256 JWT) ----------------------------------

function b64urlToBytes(s) {
  const b64 = s.replace(/-/g, "+").replace(/_/g, "/") + "===".slice((s.length + 3) % 4);
  const bin = atob(b64);
  const out = new Uint8Array(bin.length);
  for (let i = 0; i < bin.length; i++) out[i] = bin.charCodeAt(i);
  return out;
}

async function signingKeys(env) {
  if (env.ACCESS_CERTS) return JSON.parse(env.ACCESS_CERTS).keys; // tests only
  if (!env.TEAM_DOMAIN) return null;
  const url = `https://${env.TEAM_DOMAIN}/cdn-cgi/access/certs`;
  const now = Date.now();
  if (certCache.keys && certCache.url === url && now - certCache.at < CERT_TTL_MS) return certCache.keys;
  const res = await fetch(url, { cf: { cacheTtl: 3600 } });
  if (!res.ok) return certCache.url === url ? certCache.keys : null;
  const keys = (await res.json()).keys;
  certCache = { at: now, url, keys };
  return keys;
}

/** The signed-in visitor's email, or null if the token is missing or not genuine. */
export async function visitor(request, env) {
  const token = request.headers.get("Cf-Access-Jwt-Assertion");
  if (!token || !env.ACCESS_AUD) return null;
  const parts = token.split(".");
  if (parts.length !== 3) return null;
  let header, payload;
  try {
    header = JSON.parse(new TextDecoder().decode(b64urlToBytes(parts[0])));
    payload = JSON.parse(new TextDecoder().decode(b64urlToBytes(parts[1])));
  } catch {
    return null;
  }
  if (header.alg !== "RS256") return null;
  const keys = await signingKeys(env);
  const jwk = keys && keys.find((k) => k.kid === header.kid);
  if (!jwk) return null;
  const key = await crypto.subtle.importKey("jwk", jwk, { name: "RSASSA-PKCS1-v1_5", hash: "SHA-256" }, false, ["verify"]);
  const ok = await crypto.subtle.verify(
    "RSASSA-PKCS1-v1_5", key, b64urlToBytes(parts[2]), new TextEncoder().encode(`${parts[0]}.${parts[1]}`),
  );
  if (!ok) return null;
  const now = Math.floor(Date.now() / 1000);
  const aud = Array.isArray(payload.aud) ? payload.aud : [payload.aud];
  if (!aud.includes(env.ACCESS_AUD)) return null;
  if (typeof payload.exp !== "number" || payload.exp < now - 30) return null;
  if (typeof payload.nbf === "number" && payload.nbf > now + 30) return null;
  if (env.TEAM_DOMAIN && payload.iss !== `https://${env.TEAM_DOMAIN}`) return null;
  return typeof payload.email === "string" ? payload.email.trim().toLowerCase() : null;
}

// --- Pages ------------------------------------------------------------------------------

async function asset(request, env, path, cache = "no-store") {
  const res = await env.ASSETS.fetch(new Request(new URL(path, request.url), { headers: request.headers }));
  if (!res.ok && res.status !== 304) return res;
  const out = new Response(res.body, res);
  const type = typeFor(path);
  if (type) out.headers.set("Content-Type", type);
  if (cache) out.headers.set("Cache-Control", cache);
  for (const [k, v] of Object.entries(SECURITY_HEADERS)) out.headers.set(k, v);
  return out;
}

function albumList(env, email) {
  return Object.entries(acl(env))
    .filter(([, a]) => mayView(a, email))
    .map(([slug, a]) => ({ slug, name: a.name, count: a.count, cover: a.cover || null }))
    .sort((x, y) => x.name.localeCompare(y.name));
}

// --- Answers from family ----------------------------------------------------------------

function clean(value) {
  return typeof value === "string" ? value.replace(/\u0000/g, "").trim().slice(0, MAX_FIELD) : "";
}

function sameSite(request) {
  const origin = request.headers.get("Origin");
  return !origin || origin === new URL(request.url).origin;
}

/** The request's JSON body, or a Response saying why not. */
async function readJson(request) {
  if (!sameSite(request)) return json({ error: "Not allowed." }, 403);
  if (!(request.headers.get("Content-Type") || "").startsWith("application/json")) {
    return json({ error: "Not allowed." }, 415);
  }
  const text = await request.text();
  if (text.length > MAX_BODY) return json({ error: "That's too long to send. Please shorten it." }, 413);
  try {
    const body = JSON.parse(text);
    if (body && typeof body === "object" && !Array.isArray(body)) return body;
  } catch {
    // fall through
  }
  return json({ error: "Something went wrong. Please try again." }, 400);
}

async function saveAnswer(request, env, email) {
  if (!sameSite(request)) return json({ error: "Not allowed." }, 403);
  if (!env.DB) return json({ error: "Answers can't be sent from this website." }, 503);
  const body = await readJson(request);
  if (body instanceof Response) return body;
  const slug = clean(body.album);
  const album = acl(env)[slug];
  if (!mayView(album, email)) return json({ error: "This album isn't shared with you." }, 404);
  const photo = clean(body.photo);
  if (!/^[0-9a-f-]{32,36}$/i.test(photo)) return json({ error: "Something went wrong. Please try again." }, 400);
  const answer = { who: clean(body.who), when: clean(body.when), place: clean(body.place), story: clean(body.story) };
  if (!Object.values(answer).some(Boolean)) return json({ error: "Write something first." }, 400);

  const [{ results: mine }, { results: all }] = await env.DB.batch([
    env.DB.prepare("SELECT COUNT(*) AS n FROM answers WHERE email = ?1 AND created_at > ?2")
      .bind(email, new Date(Date.now() - 86400_000).toISOString()),
    env.DB.prepare("SELECT COUNT(*) AS n FROM answers"),
  ]);
  if (mine[0].n >= ANSWERS_PER_DAY) return json({ error: "That's a lot for one day! Please send more tomorrow." }, 429);
  if (all[0].n >= MAX_WAITING) return json({ error: "Too many answers are waiting to be read. Please try again later." }, 429);

  await env.DB.prepare(
    "INSERT INTO answers (id, album, photo, email, who, when_text, place, story, created_at) VALUES (?1, ?2, ?3, ?4, ?5, ?6, ?7, ?8, ?9)",
  ).bind(crypto.randomUUID(), slug, photo, email, answer.who, answer.when, answer.place, answer.story, new Date().toISOString()).run();
  return json({ ok: true });
}

// --- Editors' changes ------------------------------------------------------------------
// Editors change an album here; their changes wait in D1 until the app syncs
// them into the archive, and meanwhile everyone sees them, laid over the
// album as it was last put online.

/** The album as last put online (its photos and captions), or null. */
async function publishedAlbum(request, env, album) {
  const res = await env.ASSETS.fetch(new Request(new URL(`/s/${album.secret}/album.json`, request.url)));
  if (!res.ok) return null;
  try {
    return await res.json();
  } catch {
    return null;
  }
}

function round(n) {
  const f = 10 ** SPOT_DECIMALS;
  return Math.round(n * f) / f;
}

function editorName(album, email) {
  return (album.names && album.names[email]) || email.split("@")[0];
}

/** Check one change; returns the text to store, or an error message. */
function cleanEdit(field, value) {
  if (field === "title" || field === "description") {
    if (typeof value !== "string") return { error: "Something went wrong. Please try again." };
    return { value: clean(value) };
  }
  if (field === "date_text") {
    if (typeof value !== "string") return { error: "Something went wrong. Please try again." };
    const v = clean(value);
    return v.length > MAX_DATE ? { error: "Please write the date more briefly." } : { value: v };
  }
  if (field === "people_add" || field === "people_remove") {
    const v = typeof value === "string" ? clean(value).replace(/\s+/g, " ") : "";
    if (!v) return { error: "Type a name first." };
    return v.length > MAX_NAME ? { error: "That name is too long." } : { value: v };
  }
  if (field === "face_name") {
    if (!value || typeof value !== "object" || !Number.isSafeInteger(value.face) || value.face < 1) {
      return { error: "Something went wrong. Please try again." };
    }
    const name = typeof value.name === "string" ? clean(value.name).replace(/\s+/g, " ") : "";
    if (!name) return { error: "Type a name first." };
    if (name.length > MAX_NAME) return { error: "That name is too long." };
    return { value: JSON.stringify({ face: value.face, name }), face: value.face };
  }
  if (field === "remove_from_album") return { value: "" };
  if (field === "place") {
    if (!value || typeof value !== "object" || Array.isArray(value)) return { error: "Something went wrong. Please try again." };
    const out = {};
    if (value.name !== undefined && value.name !== null) {
      if (typeof value.name !== "string") return { error: "Something went wrong. Please try again." };
      out.name = clean(value.name).slice(0, 200);
    }
    const hasSpot = value.lat !== undefined && value.lat !== null;
    if (hasSpot) {
      const { lat, lon } = value;
      if (typeof lat !== "number" || typeof lon !== "number" || !Number.isFinite(lat) || !Number.isFinite(lon) ||
          Math.abs(lat) > 90 || Math.abs(lon) > 180) {
        return { error: "That place isn't on the map." };
      }
      out.lat = Math.round(lat * 1e6) / 1e6;
      out.lon = Math.round(lon * 1e6) / 1e6;
      out.precision = ["exact", "town", "region"].includes(value.precision) ? value.precision : "town";
    }
    if (out.name === undefined && !hasSpot) return { error: "Type a place or pick it on the map first." };
    return { value: JSON.stringify(out) };
  }
  return { error: "That can't be changed here." };
}

async function saveEdit(request, env, email, slug) {
  const album = acl(env)[slug];
  if (!mayView(album, email)) return json({ error: "This album isn't shared with you." }, 404);
  if (!mayEdit(album, email)) return json({ error: "You can see this album, but not change it." }, 403);
  if (!env.DB) return json({ error: "Changes can't be made on this website." }, 503);
  const body = await readJson(request);
  if (body instanceof Response) return body;

  const field = typeof body.field === "string" ? body.field : "";
  if (!EDIT_FIELDS.includes(field)) return json({ error: "That can't be changed here." }, 400);
  const photo = typeof body.photo === "string" ? body.photo.toLowerCase() : "";
  const checked = cleanEdit(field, body.value);
  if (checked.error) return json({ error: checked.error }, 400);
  const base = field === "place" && body.base && typeof body.base === "object" ? JSON.stringify(body.base) : body.base;
  if (base !== undefined && base !== null && typeof base !== "string") return json({ error: "Something went wrong. Please try again." }, 400);
  if ((base || "").length > MAX_FIELD) return json({ error: "Something went wrong. Please try again." }, 400);

  // The photo must be in this album: as it was put online, or uploaded to it here since.
  let found = false;
  if (PHOTO_ID.test(photo)) {
    const data = await publishedAlbum(request, env, album);
    const p = data && Array.isArray(data.photos) ? data.photos.find((x) => x.id === photo) : null;
    found = !!p;
    // A face to name must be one put online with the photo.
    if (p && field === "face_name" && !(p.faces || []).some((f) => f.id === checked.face)) {
      return json({ error: "That face isn't in this photo any more." }, 404);
    }
  } else if (UPLOAD_ID.test(photo) && field !== "face_name") { // no one has looked for faces in it yet
    found = !!(await env.DB.prepare(
      "SELECT 1 AS x FROM uploads WHERE id = ?1 AND album = ?2 AND id NOT IN (SELECT id FROM upload_versions)",
    ).bind(photo, slug).first());
  }
  if (!found) return json({ error: "That photo isn't in this album any more." }, 404);

  const [{ results: mine }, { results: all }] = await env.DB.batch([
    env.DB.prepare("SELECT COUNT(*) AS n FROM edits WHERE email = ?1 AND created_at > ?2")
      .bind(email, new Date(Date.now() - 86400_000).toISOString()),
    env.DB.prepare("SELECT COUNT(*) AS n FROM edits"),
  ]);
  if (mine[0].n >= EDITS_PER_DAY) return json({ error: "That's a lot of changes for one day! Please make more tomorrow." }, 429);
  if (all[0].n >= MAX_WAITING_EDITS) {
    return json({ error: "Too many changes are waiting to go into the archive. Please try again later." }, 429);
  }
  const row = await env.DB.prepare(
    "INSERT INTO edits (album, photo, field, value, base, email, created_at) VALUES (?1, ?2, ?3, ?4, ?5, ?6, ?7) RETURNING id",
  ).bind(slug, photo, field, checked.value, clean(base || ""), email, new Date().toISOString()).first();
  return json({ ok: true, id: row.id });
}

async function withdrawEdit(request, env, email, slug, id) {
  if (!sameSite(request)) return json({ error: "Not allowed." }, 403);
  const album = acl(env)[slug];
  if (!mayEdit(album, email)) return json({ error: "You can't change this album." }, 403);
  if (!env.DB) return json({ error: "Changes can't be made on this website." }, 503);
  const r = await env.DB.prepare("DELETE FROM edits WHERE id = ?1 AND album = ?2 AND email = ?3")
    .bind(Number(id), slug, email).run();
  if (!r.meta || !r.meta.changes) {
    return json({ error: "That change has already gone into the archive, so it can't be undone here." }, 404);
  }
  return json({ ok: true });
}

/** Lay one change over a photo as it was put online. */
function applyEdit(photo, edit) {
  const v = edit.value;
  if (edit.field === "title") photo.title = v;
  else if (edit.field === "description") photo.story = v;
  else if (edit.field === "date_text") {
    photo.date = v;
    photo.dateAbout = "";
    const year = v.match(/\b(1[0-9]{3}|20[0-9]{2})\b/);
    photo.year = year ? Number(year[1]) : null;
  } else if (edit.field === "place") {
    let p = {};
    try {
      p = JSON.parse(v);
    } catch {
      return;
    }
    if (typeof p.name === "string") photo.place = p.name;
    if (typeof p.lat === "number" && typeof p.lon === "number") {
      photo.lat = round(p.lat);
      photo.lon = round(p.lon);
    }
  } else if (edit.field === "people_add") {
    const people = Array.isArray(photo.people) ? photo.people : [];
    if (!people.some((n) => n.toLowerCase() === v.toLowerCase())) people.push(v);
    photo.people = people;
  } else if (edit.field === "people_remove") {
    photo.people = (photo.people || []).filter((n) => n.toLowerCase() !== v.toLowerCase());
    // Taking someone off a photo un-names their face in it, as in the app.
    for (const f of photo.faces || []) if (f.name && f.name.toLowerCase() === v.toLowerCase()) f.name = null;
  } else if (edit.field === "face_name") {
    let n = {};
    try {
      n = JSON.parse(v);
    } catch {
      return;
    }
    const face = (photo.faces || []).find((f) => f.id === n.face);
    if (!face || face.name || typeof n.name !== "string") return;
    face.name = n.name;
    const people = Array.isArray(photo.people) ? photo.people : [];
    if (!people.some((x) => x.toLowerCase() === n.name.toLowerCase())) people.push(n.name);
    photo.people = people;
  }
}

// --- Photos editors upload ---------------------------------------------------------------
// The original goes straight into R2 and is never served to anyone: it may
// carry GPS details. The browser then sends web copies it made (a canvas
// drops every hidden detail), which are what the website shows.

function hex(bytes) {
  return Array.from(crypto.getRandomValues(new Uint8Array(bytes)), (b) => b.toString(16).padStart(2, "0")).join("");
}

async function saveUpload(request, env, email, slug) {
  if (!sameSite(request)) return json({ error: "Not allowed." }, 403);
  const album = acl(env)[slug];
  if (!mayView(album, email)) return json({ error: "This album isn't shared with you." }, 404);
  if (!mayEdit(album, email)) return json({ error: "You can see this album, but not add to it." }, 403);
  if (!env.DB || !env.BUCKET) return json({ error: "Photos can't be added on this website yet." }, 503);
  const type = (request.headers.get("Content-Type") || "").split(";")[0].trim().toLowerCase();
  if (!UPLOAD_TYPES.includes(type)) {
    return json({ error: "The family archive can take JPEG, PNG, TIFF, WebP and BMP photos." }, 415);
  }
  const size = Number(request.headers.get("Content-Length") || 0);
  if (!size || !request.body) return json({ error: "Something went wrong. Please try again." }, 411);
  if (size > MAX_UPLOAD) return json({ error: "That photo is too big to add here (the most is 100 MB)." }, 413);
  let name = "";
  try {
    name = decodeURIComponent(request.headers.get("X-File-Name") || "");
  } catch {
    name = "";
  }
  name = clean(name).replace(/[\\/:*?"<>|\u0000-\u001f]/g, "_").slice(0, 200) || "photo";

  // A new version of a photo that's in the album, or a new photo.
  const version = (request.headers.get("X-Version-Of") || "").toLowerCase();
  const kind = request.headers.get("X-Version-Kind") || "edit";
  let model = "";
  if (version) {
    const data = PHOTO_ID.test(version) && (await publishedAlbum(request, env, album));
    if (!data || !Array.isArray(data.photos) || !data.photos.some((p) => p.id === version)) {
      return json({ error: "That photo isn't in this album any more." }, 404);
    }
    if (!VERSION_KINDS.includes(kind)) return json({ error: "Something went wrong. Please try again." }, 400);
    try {
      model = clean(decodeURIComponent(request.headers.get("X-Version-Model") || "")).slice(0, 100);
    } catch {
      model = "";
    }
  }

  const [{ results: mine }, { results: all }] = await env.DB.batch([
    env.DB.prepare("SELECT COUNT(*) AS n FROM uploads WHERE email = ?1 AND created_at > ?2")
      .bind(email, new Date(Date.now() - 86400_000).toISOString()),
    env.DB.prepare("SELECT COALESCE(SUM(size), 0) AS n FROM uploads"),
  ]);
  if (mine[0].n >= UPLOADS_PER_DAY) return json({ error: "That's a lot of photos for one day! Please add more tomorrow." }, 429);
  if (all[0].n + size > MAX_WAITING_BYTES) {
    return json({ error: "Lots of photos are waiting to go into the family archive. Please try again in a day or two." }, 429);
  }
  const id = `u${hex(12)}`;
  const stored = await env.BUCKET.put(`u/${id}/original`, request.body, { httpMetadata: { contentType: type } });
  if (!stored || stored.size > MAX_UPLOAD) {
    await env.BUCKET.delete(`u/${id}/original`);
    return json({ error: "That photo is too big to add here (the most is 100 MB)." }, 413);
  }
  // Together, so the app never takes a version for a new photo.
  await env.DB.batch([
    ...(version ? [env.DB.prepare("INSERT INTO upload_versions (id, photo, kind, model) VALUES (?1, ?2, ?3, ?4)")
      .bind(id, version, kind, model)] : []),
    env.DB.prepare(
      "INSERT INTO uploads (id, album, email, filename, type, size, created_at) VALUES (?1, ?2, ?3, ?4, ?5, ?6, ?7)",
    ).bind(id, slug, email, name, type, stored.size, new Date().toISOString()),
  ]);
  return json({ ok: true, id, by: editorName(album, email) });
}

/** Take back a version you sent, while it's still waiting for the app. */
async function withdrawVersion(request, env, email, slug, id) {
  if (!sameSite(request)) return json({ error: "Not allowed." }, 403);
  const album = acl(env)[slug];
  if (!mayEdit(album, email)) return json({ error: "You can't change this album." }, 403);
  if (!env.DB || !env.BUCKET) return json({ error: "Changes can't be made on this website." }, 503);
  const row = await env.DB.prepare(
    "SELECT u.id FROM uploads u JOIN upload_versions v ON v.id = u.id WHERE u.id = ?1 AND u.album = ?2 AND u.email = ?3",
  ).bind(id, slug, email).first();
  if (!row) return json({ error: "That version has already gone into the archive, so it can't be taken back here." }, 404);
  await env.DB.batch([
    env.DB.prepare("DELETE FROM uploads WHERE id = ?1").bind(id),
    env.DB.prepare("DELETE FROM upload_versions WHERE id = ?1").bind(id),
  ]);
  await env.BUCKET.delete([`u/${id}/original`, `u/${id}/p.jpg`, `u/${id}/t.jpg`]);
  return json({ ok: true });
}

async function savePreview(request, env, email, slug, id, which) {
  if (!sameSite(request)) return json({ error: "Not allowed." }, 403);
  const album = acl(env)[slug];
  if (!mayEdit(album, email)) return json({ error: "You can't add to this album." }, 403);
  if (!env.DB || !env.BUCKET) return json({ error: "Photos can't be added on this website yet." }, 503);
  const row = await env.DB.prepare("SELECT id FROM uploads WHERE id = ?1 AND album = ?2 AND email = ?3")
    .bind(id, slug, email).first();
  if (!row) return json({ error: "That photo isn't waiting any more." }, 404);
  if ((request.headers.get("Content-Type") || "").split(";")[0].trim().toLowerCase() !== "image/jpeg") {
    return json({ error: "Not allowed." }, 415);
  }
  const size = Number(request.headers.get("Content-Length") || 0);
  if (!size || !request.body) return json({ error: "Something went wrong. Please try again." }, 411);
  if (size > MAX_PREVIEW) return json({ error: "That's too big." }, 413);
  await env.BUCKET.put(`u/${id}/${which}.jpg`, request.body, { httpMetadata: { contentType: "image/jpeg" } });
  if (which === "p") {
    const dim = (k) => Math.max(0, Math.min(20000, Math.round(Number(request.headers.get(k)) || 0)));
    await env.DB.prepare("UPDATE uploads SET has_preview = has_preview | 1, w = ?1, h = ?2 WHERE id = ?3")
      .bind(dim("X-Width"), dim("X-Height"), id).run();
  } else {
    await env.DB.prepare("UPDATE uploads SET has_preview = has_preview | 2 WHERE id = ?1").bind(id).run();
  }
  return json({ ok: true });
}

/** An uploaded photo's web copy, for anyone who may see the album. Never the original. */
async function servePreview(env, email, slug, id, which) {
  const album = acl(env)[slug];
  if (!mayView(album, email) || !env.DB || !env.BUCKET) return notFound(env);
  const row = await env.DB.prepare("SELECT id FROM uploads WHERE id = ?1 AND album = ?2").bind(id, slug).first();
  const obj = row && (await env.BUCKET.get(`u/${id}/${which}.jpg`));
  if (!obj) return notFound(env);
  return new Response(obj.body, {
    headers: { "Content-Type": "image/jpeg", "Cache-Control": "private, max-age=86400", ...SECURITY_HEADERS },
  });
}

function uploadedPhoto(album, slug, email, u) {
  const base = `/albums/${slug}/u/${u.id}`;
  const p = u.has_preview & 1 ? `${base}/p.jpg` : null;
  return {
    id: u.id, title: "", date: "", dateAbout: "", year: null, place: "", people: [], story: "", lat: null, lon: null,
    ai: null, original: null, src: p, thumb: u.has_preview & 2 ? `${base}/t.jpg` : p, w: u.w || null, h: u.h || null,
    uploaded: true, uploadedBy: editorName(album, u.email), mine: u.email === email, pending: true,
  };
}

/** Show a version an editor sent in place of the photo as it was put online. */
function applyVersion(album, slug, photo, u, email) {
  if (!(u.has_preview & 1)) return; // its web copy hasn't arrived
  const base = `/albums/${slug}/u/${u.id}`;
  if (!photo.original) {
    Object.assign(photo, { original: photo.src, ow: photo.w, oh: photo.h, originalLabel: "Before" });
  }
  Object.assign(photo, {
    src: `${base}/p.jpg`, thumb: u.has_preview & 2 ? `${base}/t.jpg` : `${base}/p.jpg`, w: u.w || photo.w, h: u.h || photo.h,
  });
  const made = { restore: "restored", colorize: "colorized", cleanup: "cleaned up", upscale: "enlarged" }[u.kind] || (u.model && "changed");
  photo.ai = made ? `This version was ${made} by a computer. Its colors and details are the computer's guess, not the original photograph.` : null;
  photo.version = { id: u.id, kind: u.kind, by: editorName(album, u.email), mine: u.email === email };
  photo.pending = true;
}

/** The album with everything editors changed since it was put online, for this visitor. */
async function albumWithEdits(request, env, email, slug, album) {
  const data = await publishedAlbum(request, env, album);
  if (!data) return json({ error: "Not found." }, 404);
  if (!Array.isArray(data.photos)) data.photos = [];
  data.editable = mayEdit(album, email) && !!env.DB;
  data.canUpload = data.editable && !!env.BUCKET;
  data.me = email;
  data.myEdits = [];
  if (!env.DB) return json(data);
  let edits = [];
  try {
    if (env.BUCKET) {
      const uploads = (await env.DB.prepare(
        "SELECT u.id, u.email, u.has_preview, u.w, u.h, v.photo, v.kind, v.model FROM uploads u " +
        "LEFT JOIN upload_versions v ON v.id = u.id WHERE u.album = ?1 ORDER BY u.created_at, u.id LIMIT 2000",
      ).bind(slug).all()).results || [];
      const online = new Map(data.photos.map((p) => [p.id, p]));
      for (const u of uploads) {
        if (!u.photo) data.photos.push(uploadedPhoto(album, slug, email, u));
        else if (online.has(u.photo)) applyVersion(album, slug, online.get(u.photo), u, email);
      }
    }
    edits = (await env.DB.prepare(
      "SELECT id, photo, field, value, email, created_at FROM edits WHERE album = ?1 ORDER BY id LIMIT 5000",
    ).bind(slug).all()).results || [];
  } catch {
    return json(data); // the tables aren't there yet: show the album as published
  }
  const byId = new Map(data.photos.map((p) => [p.id, p]));
  const removed = new Set();
  for (const e of edits) {
    const photo = byId.get(e.photo);
    if (!photo) continue;
    if (e.field === "remove_from_album") removed.add(e.photo);
    else applyEdit(photo, e);
    photo.pending = true;
    const who = editorName(album, e.email);
    photo.changedBy = Array.from(new Set([...(photo.changedBy || []), who]));
    if (e.email === email) {
      data.myEdits.push({ id: e.id, photo: e.photo, field: e.field, value: e.value, created_at: e.created_at });
    }
  }
  data.photos = data.photos.filter((p) => !removed.has(p.id));
  return json(data);
}

// --- Routing ------------------------------------------------------------------------------

export default {
  async fetch(request, env) {
    const url = new URL(request.url);
    const path = url.pathname;
    const email = await visitor(request, env);
    if (!email) return new Response("Please sign in.", { status: 403, headers: { "Cache-Control": "no-store", ...SECURITY_HEADERS } });

    if (path === "/" || path === "/index.html") return asset(request, env, "/assets/home.html");

    if (path === "/api/albums" && request.method === "GET") {
      return json({ title: env.SITE_TITLE || "Family Photos", email, albums: albumList(env, email) });
    }
    if (path === "/api/answers") {
      return request.method === "POST" ? saveAnswer(request, env, email) : json({ error: "Not allowed." }, 405);
    }
    const edit = path.match(/^\/api\/albums\/([a-z0-9-]{1,60})\/edits(?:\/([0-9]{1,15}))?$/);
    if (edit) {
      if (!edit[2] && request.method === "POST") return saveEdit(request, env, email, edit[1]);
      if (edit[2] && request.method === "DELETE") return withdrawEdit(request, env, email, edit[1], edit[2]);
      return json({ error: "Not allowed." }, 405);
    }
    const up = path.match(/^\/api\/albums\/([a-z0-9-]{1,60})\/uploads(?:\/(u[0-9a-f]{24})(?:\/(p|t)\.jpg)?)?$/);
    if (up) {
      if (!up[2] && request.method === "POST") return saveUpload(request, env, email, up[1]);
      if (up[2] && !up[3] && request.method === "DELETE") return withdrawVersion(request, env, email, up[1], up[2]);
      if (up[3] && request.method === "PUT") return savePreview(request, env, email, up[1], up[2], up[3]);
      return json({ error: "Not allowed." }, 405);
    }
    if (path.startsWith("/api/")) return json({ error: "Not found." }, 404);

    const m = path.match(/^\/albums\/([a-z0-9-]{1,60})(\/?)(index\.html|album\.json)?$/);
    if (m) {
      const album = acl(env)[m[1]];
      if (m[3] === "album.json") {
        // An album's photos and captions, for searching and mapping every album from the list of albums.
        // Editors' changes are laid over it, so everyone sees them straight away.
        return mayView(album, email) ? albumWithEdits(request, env, email, m[1], album) : json({ error: "Not found." }, 404);
      }
      if (!mayView(album, email)) return notFound(env);
      if (!m[2]) return Response.redirect(new URL(`/albums/${m[1]}/`, url).toString() + url.search, 301);
      return asset(request, env, `/s/${album.secret}/index.html`);
    }
    const copy = path.match(/^\/albums\/([a-z0-9-]{1,60})\/u\/(u[0-9a-f]{24})\/(p|t)\.jpg$/);
    if (copy && request.method === "GET") return servePreview(env, email, copy[1], copy[2], copy[3]);
    if (path.startsWith("/albums/")) return notFound(env);

    return asset(request, env, path + url.search, null);
  },
};

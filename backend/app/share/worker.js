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
//   ACL          JSON: { slug: { secret, name, count, cover, emails[] } }; written into
//                this file as DEPLOYED_ACL (settings are limited to 5 KB each)
//   SITE_TITLE   shown at the top of every page
//   TEAM_DOMAIN  <team>.cloudflareaccess.com, where Access's signing keys are
//   ACCESS_AUD   this site's Access application tag
//   DB           D1 database for answers from family (optional)
//   ASSETS       the uploaded files

const MAX_FIELD = 2000;
const MAX_BODY = 16 * 1024;
const ANSWERS_PER_DAY = 200;
const MAX_WAITING = 5000; // answers not yet fetched by the app, all together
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

async function saveAnswer(request, env, email) {
  const origin = request.headers.get("Origin");
  if (origin && origin !== new URL(request.url).origin) return json({ error: "Not allowed." }, 403);
  if (!(request.headers.get("Content-Type") || "").startsWith("application/json")) {
    return json({ error: "Not allowed." }, 415);
  }
  if (!env.DB) return json({ error: "Answers can't be sent from this website." }, 503);
  const text = await request.text();
  if (text.length > MAX_BODY) return json({ error: "That's too long to send. Please shorten it." }, 413);
  let body;
  try {
    body = JSON.parse(text);
  } catch {
    return json({ error: "Something went wrong. Please try again." }, 400);
  }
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
    if (path.startsWith("/api/")) return json({ error: "Not found." }, 404);

    const m = path.match(/^\/albums\/([a-z0-9-]{1,60})(\/?)(index\.html|album\.json)?$/);
    if (m) {
      const album = acl(env)[m[1]];
      if (m[3] === "album.json") {
        // An album's photos and captions, for searching and mapping every album from the list of albums.
        return mayView(album, email) ? asset(request, env, `/s/${album.secret}/album.json`) : json({ error: "Not found." }, 404);
      }
      if (!mayView(album, email)) return notFound(env);
      if (!m[2]) return Response.redirect(new URL(`/albums/${m[1]}/`, url).toString() + url.search, 301);
      return asset(request, env, `/s/${album.secret}/index.html`);
    }
    if (path.startsWith("/albums/")) return notFound(env);

    return asset(request, env, path + url.search, null);
  },
};

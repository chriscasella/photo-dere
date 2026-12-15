// Runs the family website's Worker (app/share/worker.js) on this computer,
// for tests: a stand-in for Cloudflare's uploaded files, its D1 database, and
// Access sign-in tokens signed with a key made up for the test.
//
//   node tests/worker_harness.mjs <site-folder> <port> <acl.json> [email]
//
// serves a site written by app.share.site.write_to() at http://127.0.0.1:<port>,
// signed in as <email> (or as whoever the "as" cookie names).
import { createServer } from "node:http";
import { readFileSync } from "node:fs";
import { readFile } from "node:fs/promises";
import { DatabaseSync } from "node:sqlite";
import { join, normalize, extname } from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";

const here = fileURLToPath(new URL(".", import.meta.url));
const worker = (await import(pathToFileURL(join(here, "..", "app", "share", "worker.js")).href)).default;

export const AUD = "test-aud";

const b64url = (bytes) => Buffer.from(bytes).toString("base64url");

/** A key pair, and the public half the way Access publishes it. */
export async function makeKeys() {
  const pair = await crypto.subtle.generateKey(
    { name: "RSASSA-PKCS1-v1_5", modulusLength: 2048, publicExponent: new Uint8Array([1, 0, 1]), hash: "SHA-256" },
    true, ["sign", "verify"],
  );
  const jwk = await crypto.subtle.exportKey("jwk", pair.publicKey);
  return { pair, certs: JSON.stringify({ keys: [{ ...jwk, kid: "k1", alg: "RS256" }] }) };
}

export async function signToken(keys, claims) {
  const now = Math.floor(Date.now() / 1000);
  const header = b64url(JSON.stringify({ alg: "RS256", kid: "k1", typ: "JWT" }));
  const payload = b64url(JSON.stringify({ aud: [AUD], exp: now + 3600, iat: now, ...claims }));
  const sig = await crypto.subtle.sign("RSASSA-PKCS1-v1_5", keys.pair.privateKey, new TextEncoder().encode(`${header}.${payload}`));
  return `${header}.${payload}.${b64url(new Uint8Array(sig))}`;
}

/** D1, in memory: real SQLite (node:sqlite) with the website's own tables
 * (app/share/d1_schema.sql), behind D1's prepare/bind/all/run/first/batch. */
export class FakeD1 {
  constructor() {
    this.db = new DatabaseSync(":memory:");
    const schema = readFileSync(join(here, "..", "app", "share", "d1_schema.sql"), "utf8");
    for (const sql of schema.replace(/^--.*$/gm, "").split(";").map((x) => x.trim()).filter(Boolean)) this.db.exec(sql);
  }
  /** Rows of a table, for tests to look at. */
  table(name) {
    return this.db.prepare(`SELECT * FROM ${name} ORDER BY rowid`).all().map((r) => ({ ...r }));
  }
  get rows() {
    return this.table("answers");
  }
  exec(sql, ...args) {
    return this.db.prepare(sql).run(...args);
  }
  prepare(text) {
    const db = this.db;
    let args = [];
    // D1 numbers its parameters (?1, ?2); node:sqlite only takes plain ones, in order.
    const order = [...text.matchAll(/\?(\d+)/g)].map((m) => Number(m[1]) - 1);
    const sql = order.length ? text.replace(/\?\d+/g, "?") : text;
    const check = (a) => {
      for (const v of a) if (v === undefined) throw new Error("D1_TYPE_ERROR: undefined can't be bound");
      return order.length ? order.map((i) => a[i]) : a;
    };
    const stmt = {
      bind(...a) {
        args = check(a);
        return stmt;
      },
      async all() {
        return { results: db.prepare(sql).all(...args).map((r) => ({ ...r })), success: true, meta: {} };
      },
      async first() {
        const r = db.prepare(sql).all(...args)[0];
        return r ? { ...r } : null;
      },
      async run() {
        if (/\bRETURNING\b/i.test(sql)) return { success: true, results: db.prepare(sql).all(...args), meta: {} };
        const r = db.prepare(sql).run(...args);
        return { success: true, meta: { changes: Number(r.changes), last_row_id: Number(r.lastInsertRowid) } };
      },
    };
    return stmt;
  }
  async batch(stmts) {
    return Promise.all(stmts.map((s) => s.all()));
  }
}

/** R2, in memory: put (streams too), get, delete. */
export class FakeR2 {
  constructor() {
    this.objects = new Map();
  }
  async put(key, body, opts = {}) {
    const bytes = new Uint8Array(await new Response(body).arrayBuffer());
    const obj = { key, size: bytes.length, bytes, httpMetadata: opts.httpMetadata || {} };
    this.objects.set(key, obj);
    return { key, size: obj.size, httpMetadata: obj.httpMetadata };
  }
  async get(key) {
    const obj = this.objects.get(key);
    return obj ? { key, size: obj.size, httpMetadata: obj.httpMetadata, body: new Response(obj.bytes).body } : null;
  }
  async delete(keys) {
    for (const k of Array.isArray(keys) ? keys : [keys]) this.objects.delete(k);
  }
}

const TYPES = { ".html": "text/html; charset=utf-8", ".css": "text/css", ".js": "text/javascript", ".json": "application/json",
  ".webp": "image/webp", ".svg": "image/svg+xml", ".woff2": "font/woff2", ".txt": "text/plain" };

/** Cloudflare's uploaded files, from a folder (or a map of path → text). */
export function assetsFrom(source) {
  return {
    async fetch(request) {
      const path = decodeURIComponent(new URL(request.url).pathname);
      if (typeof source !== "string") {
        return path in source ? new Response(source[path], { headers: { "Content-Type": TYPES[extname(path)] || "application/octet-stream" } })
          : new Response("Not found", { status: 404 });
      }
      const file = normalize(join(source, path));
      if (!file.startsWith(normalize(source))) return new Response("Not found", { status: 404 });
      try {
        return new Response(await readFile(file), { headers: { "Content-Type": TYPES[extname(file)] || "application/octet-stream" } });
      } catch {
        return new Response("Not found", { status: 404 });
      }
    },
  };
}

export function makeEnv({ keys, acl, assets, db = new FakeD1(), bucket = new FakeR2(), title = "Family Photos" }) {
  return { ACL: JSON.stringify(acl), SITE_TITLE: title, ACCESS_AUD: AUD, ACCESS_CERTS: keys.certs, ASSETS: assets, DB: db, BUCKET: bucket };
}

export async function call(env, keys, path, { email, method = "GET", body, raw, headers = {}, token } = {}) {
  const h = new Headers(headers);
  if (token !== undefined) h.set("Cf-Access-Jwt-Assertion", token);
  else if (email) h.set("Cf-Access-Jwt-Assertion", await signToken(keys, { email }));
  if (body !== undefined && !h.has("Content-Type")) h.set("Content-Type", "application/json");
  // raw: bytes sent as they are (a file), with their length, the way a browser sends a file.
  if (raw !== undefined && !h.has("Content-Length")) h.set("Content-Length", String(raw.length));
  const payload = raw !== undefined ? raw : body === undefined ? undefined : JSON.stringify(body);
  const req = new Request(`http://site.test${path}`, { method, headers: h, body: payload });
  if (raw !== undefined) {
    // Node's Request drops a Content-Length set by hand; Cloudflare passes the browser's on.
    const len = h.get("Content-Length");
    const get = req.headers.get.bind(req.headers);
    req.headers.get = (k) => (k.toLowerCase() === "content-length" ? len : get(k));
  }
  return worker.fetch(req, env);
}

// --- Run as a little web server, for the UI tour ------------------------------------------

if (process.argv[1] && fileURLToPath(import.meta.url) === normalize(process.argv[1])) {
  const [folder, port, aclPath, email] = process.argv.slice(2);
  const keys = await makeKeys();
  const env = makeEnv({ keys, acl: JSON.parse(await readFile(aclPath, "utf8")), assets: assetsFrom(folder) });
  env.SITE_TITLE = process.env.SITE_TITLE || "Family Photos";
  createServer(async (req, res) => {
    const chunks = [];
    for await (const c of req) chunks.push(c);
    const who = /(?:^|;\s*)as=([^;]+)/.exec(req.headers.cookie || "")?.[1];
    const headers = new Headers();
    for (const [k, v] of Object.entries(req.headers)) if (typeof v === "string") headers.set(k, v);
    headers.set("Cf-Access-Jwt-Assertion", await signToken(keys, { email: decodeURIComponent(who || email || "") }));
    const request = new Request(`http://${req.headers.host}${req.url}`, {
      method: req.method, headers, body: ["GET", "HEAD"].includes(req.method) ? undefined : Buffer.concat(chunks),
    });
    const out = await worker.fetch(request, env);
    res.writeHead(out.status, Object.fromEntries(out.headers));
    res.end(Buffer.from(await out.arrayBuffer()));
  }).listen(Number(port), "127.0.0.1", () => console.log(`listening on ${port}`));
  process.on("SIGTERM", () => process.exit(0));
}

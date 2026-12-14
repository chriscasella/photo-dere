// Runs the family website's Worker (app/share/worker.js) on this computer,
// for tests: a stand-in for Cloudflare's uploaded files, its D1 database, and
// Access sign-in tokens signed with a key made up for the test.
//
//   node tests/worker_harness.mjs <site-folder> <port> <acl.json> [email]
//
// serves a site written by app.share.site.write_to() at http://127.0.0.1:<port>,
// signed in as <email> (or as whoever the "as" cookie names).
import { createServer } from "node:http";
import { readFile } from "node:fs/promises";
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

/** Enough of D1 for the Worker: the answers table, in memory. */
export class FakeD1 {
  constructor() {
    this.rows = [];
  }
  prepare(sql) {
    const db = this;
    let args = [];
    const stmt = {
      bind(...a) {
        args = a;
        return stmt;
      },
      async all() {
        if (/COUNT\(\*\) AS n FROM answers WHERE email/.test(sql)) {
          return { results: [{ n: db.rows.filter((r) => r.email === args[0] && r.created_at > args[1]).length }] };
        }
        if (/COUNT\(\*\) AS n FROM answers/.test(sql)) return { results: [{ n: db.rows.length }] };
        throw new Error(`FakeD1: unexpected query ${sql}`);
      },
      async run() {
        if (/^INSERT INTO answers/.test(sql)) {
          const [id, album, photo, email, who, when_text, place, story, created_at] = args;
          db.rows.push({ id, album, photo, email, who, when_text, place, story, created_at });
          return { success: true };
        }
        throw new Error(`FakeD1: unexpected statement ${sql}`);
      },
    };
    return stmt;
  }
  async batch(stmts) {
    return Promise.all(stmts.map((s) => s.all()));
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

export function makeEnv({ keys, acl, assets, db = new FakeD1(), title = "Family Photos" }) {
  return { ACL: JSON.stringify(acl), SITE_TITLE: title, ACCESS_AUD: AUD, ACCESS_CERTS: keys.certs, ASSETS: assets, DB: db };
}

export async function call(env, keys, path, { email, method = "GET", body, headers = {}, token } = {}) {
  const h = new Headers(headers);
  if (token !== undefined) h.set("Cf-Access-Jwt-Assertion", token);
  else if (email) h.set("Cf-Access-Jwt-Assertion", await signToken(keys, { email }));
  if (body !== undefined && !h.has("Content-Type")) h.set("Content-Type", "application/json");
  const req = new Request(`http://site.test${path}`, { method, headers: h, body: body === undefined ? undefined : JSON.stringify(body) });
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

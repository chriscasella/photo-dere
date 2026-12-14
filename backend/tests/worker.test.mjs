// Tests for the family website's Worker: who may see what, and answers.
//   node --test backend/tests/worker.test.mjs
import { test } from "node:test";
import assert from "node:assert/strict";
import { assetsFrom, call, FakeD1, makeEnv, makeKeys, signToken, AUD } from "./worker_harness.mjs";

const keys = await makeKeys();
const otherKeys = await makeKeys();
const ACL = {
  lake: { secret: "a".repeat(32), name: "Lake house", count: 2, cover: "/s/aaa/t/1.webp", emails: ["ruth@example.com", "me@example.com"] },
  wedding: { secret: "b".repeat(32), name: "Wedding", count: 5, cover: null, emails: ["joe@example.com", "me@example.com"] },
};
const PHOTO = "1b4e28ba-2fa1-11d2-883f-0016d3cca427";
const files = {
  "/assets/home.html": "<p>home</p>",
  [`/s/${"a".repeat(32)}/index.html`]: "<p>lake album</p>",
  [`/s/${"b".repeat(32)}/index.html`]: "<p>wedding album</p>",
  [`/s/${"a".repeat(32)}/album.json`]: '{"album":{"slug":"lake"}}',
  [`/s/${"b".repeat(32)}/album.json`]: '{"album":{"slug":"wedding"}}',
  "/assets/site.css": "body{}",
};
const env = () => makeEnv({ keys, acl: ACL, assets: assetsFrom(files), db: new FakeD1() });

test("no sign-in token, or a forged one, gets nothing", async () => {
  const e = env();
  assert.equal((await call(e, keys, "/")).status, 403);
  assert.equal((await call(e, keys, "/albums/lake/", { token: "nonsense" })).status, 403);
  const forged = await signToken(otherKeys, { email: "ruth@example.com" });
  assert.equal((await call(e, keys, "/albums/lake/", { token: forged })).status, 403);
  const wrongAud = await signToken(keys, { email: "ruth@example.com", aud: ["someone-else"] });
  assert.equal((await call(e, keys, "/albums/lake/", { token: wrongAud })).status, 403);
  const expired = await signToken(keys, { email: "ruth@example.com", exp: Math.floor(Date.now() / 1000) - 600 });
  assert.equal((await call(e, keys, "/albums/lake/", { token: expired })).status, 403);
  assert.ok(AUD);
});

test("each person sees only the albums shared with them", async () => {
  const e = env();
  const list = await (await call(e, keys, "/api/albums", { email: "Ruth@Example.com" })).json();
  assert.equal(list.email, "ruth@example.com");
  assert.deepEqual(list.albums.map((a) => a.slug), ["lake"]);
  assert.ok(!JSON.stringify(list).includes("b".repeat(32)), "another album's secret folder is never revealed");

  const mine = await (await call(e, keys, "/api/albums", { email: "me@example.com" })).json();
  assert.deepEqual(mine.albums.map((a) => a.slug), ["lake", "wedding"]);

  const ok = await call(e, keys, "/albums/lake/", { email: "ruth@example.com" });
  assert.equal(ok.status, 200);
  assert.equal(await ok.text(), "<p>lake album</p>");
  assert.equal(ok.headers.get("Cache-Control"), "no-store");
  assert.match(ok.headers.get("Content-Security-Policy"), /frame-ancestors 'none'/);

  assert.equal((await call(e, keys, "/albums/wedding/", { email: "ruth@example.com" })).status, 404);
  assert.equal((await call(e, keys, "/albums/nope/", { email: "ruth@example.com" })).status, 404);
  assert.equal((await call(e, keys, "/albums/lake/", { email: "stranger@example.com" })).status, 404);

  const redirect = await call(e, keys, "/albums/lake", { email: "ruth@example.com" });
  assert.equal(redirect.status, 301);
  assert.equal(new URL(redirect.headers.get("Location")).pathname, "/albums/lake/");

  const home = await call(e, keys, "/", { email: "stranger@example.com" });
  assert.equal(await home.text(), "<p>home</p>");
  assert.deepEqual((await (await call(e, keys, "/api/albums", { email: "stranger@example.com" })).json()).albums, []);
});

test("an album's details, for searching every album, only go to people it's shared with", async () => {
  const e = env();
  const ok = await call(e, keys, "/albums/lake/album.json", { email: "ruth@example.com" });
  assert.equal(ok.status, 200);
  assert.deepEqual(await ok.json(), { album: { slug: "lake" } });
  assert.match(ok.headers.get("Content-Type"), /^application\/json/);
  const no = await call(e, keys, "/albums/wedding/album.json", { email: "ruth@example.com" });
  assert.equal(no.status, 404);
  assert.ok(!(await no.text()).includes("wedding"));
  assert.equal((await call(e, keys, "/albums/nope/album.json", { email: "ruth@example.com" })).status, 404);
});

test("answers are saved with the signed-in email, not one from the form", async () => {
  const e = env();
  const r = await call(e, keys, "/api/answers", {
    email: "ruth@example.com", method: "POST",
    body: { album: "lake", photo: PHOTO, who: "  Aunt Ruth ", when: "1958", place: "", story: "x".repeat(5000), email: "boss@example.com" },
  });
  assert.equal(r.status, 200, await r.clone().text());
  assert.equal(e.DB.rows.length, 1);
  const row = e.DB.rows[0];
  assert.equal(row.email, "ruth@example.com");
  assert.equal(row.who, "Aunt Ruth");
  assert.equal(row.story.length, 2000);
  assert.equal(row.album, "lake");
  assert.equal(row.photo, PHOTO);
});

test("answers are refused for albums not shared, bad input, other sites, and floods", async () => {
  const e = env();
  const post = (body, opts = {}) => call(e, keys, "/api/answers", { email: "ruth@example.com", method: "POST", body, ...opts });
  assert.equal((await post({ album: "wedding", photo: PHOTO, who: "x" })).status, 404);
  assert.equal((await post({ album: "lake", photo: "../../etc", who: "x" })).status, 400);
  assert.equal((await post({ album: "lake", photo: PHOTO })).status, 400);
  assert.equal((await post({ album: "lake", photo: PHOTO, who: "x" }, { headers: { Origin: "https://evil.example" } })).status, 403);
  assert.equal((await post({ album: "lake", photo: PHOTO, who: "x" }, { headers: { "Content-Type": "text/plain" } })).status, 415);
  assert.equal((await call(e, keys, "/api/answers", { email: "ruth@example.com" })).status, 405);
  assert.equal(e.DB.rows.length, 0);

  for (let i = 0; i < 200; i++) e.DB.rows.push({ email: "ruth@example.com", created_at: new Date().toISOString() });
  assert.equal((await post({ album: "lake", photo: PHOTO, who: "x" })).status, 429);
  const joe = await call(e, keys, "/api/answers", { email: "joe@example.com", method: "POST", body: { album: "wedding", photo: PHOTO, who: "x" } });
  assert.equal(joe.status, 200);
});

test("other files are served as uploaded", async () => {
  const e = env();
  const css = await call(e, keys, "/assets/site.css", { email: "ruth@example.com" });
  assert.equal(css.status, 200);
  assert.equal((await call(e, keys, "/api/whatever", { email: "ruth@example.com" })).status, 404);
});

test("pages are served as web pages, whatever type the files were stored with", async () => {
  const untyped = { fetch: async (req) => {
    const r = await assetsFrom(files).fetch(req);
    return new Response(r.body, { status: r.status, headers: { "Content-Type": "application/octet-stream" } });
  } };
  const e = makeEnv({ keys, acl: ACL, assets: untyped, db: new FakeD1() });
  for (const path of ["/", "/albums/lake/"]) {
    const r = await call(e, keys, path, { email: "ruth@example.com" });
    assert.equal(r.status, 200);
    assert.equal(r.headers.get("Content-Type"), "text/html; charset=utf-8", path);
  }
  const css = await call(e, keys, "/assets/site.css", { email: "ruth@example.com" });
  assert.equal(css.headers.get("Content-Type"), "text/css; charset=utf-8");
});

// Tests for the family website's Worker: who may see what, and answers.
//   node --test backend/tests/worker.test.mjs
import { test } from "node:test";
import assert from "node:assert/strict";
import { assetsFrom, call, FakeD1, makeEnv, makeKeys, signToken, AUD } from "./worker_harness.mjs";

const keys = await makeKeys();
const otherKeys = await makeKeys();
const ACL = {
  lake: { secret: "a".repeat(32), name: "Lake house", count: 2, cover: "/s/aaa/t/1.webp",
    emails: ["ruth@example.com", "amy@example.com", "me@example.com"], editors: ["amy@example.com"], names: { "amy@example.com": "Aunt Amy" } },
  wedding: { secret: "b".repeat(32), name: "Wedding", count: 5, cover: null, emails: ["joe@example.com", "me@example.com"] },
};
const PHOTO = "1b4e28ba-2fa1-11d2-883f-0016d3cca427";
const PHOTO2 = "2b4e28ba-2fa1-11d2-883f-0016d3cca427";
const LAKE = {
  title: "Family Photos",
  album: { slug: "lake", name: "Lake house", description: "" },
  photos: [
    { id: PHOTO, title: "Dock", date: "1958", year: 1958, place: "Lake George", people: ["Joe"], story: "", lat: 43.42, lon: -73.71,
      faces: [{ id: 11, src: "/s/aaa/f/1.webp", name: null }, { id: 12, src: "/s/aaa/f/2.webp", name: "Joe" }] },
    { id: PHOTO2, title: "Boat", date: "", year: null, place: "", people: [], story: "", lat: null, lon: null },
  ],
};
const files = {
  "/assets/home.html": "<p>home</p>",
  [`/s/${"a".repeat(32)}/index.html`]: "<p>lake album</p>",
  [`/s/${"b".repeat(32)}/index.html`]: "<p>wedding album</p>",
  [`/s/${"a".repeat(32)}/album.json`]: JSON.stringify(LAKE),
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
  const data = await ok.json();
  assert.equal(data.album.slug, "lake");
  assert.equal(data.photos.length, 2);
  assert.equal(data.editable, false, "Ruth can view, not edit");
  assert.deepEqual(data.myEdits, []);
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

  for (let i = 0; i < 200; i++) {
    e.DB.exec("INSERT INTO answers (id, album, photo, email, created_at) VALUES (?, 'lake', ?, 'ruth@example.com', ?)",
      `r${i}`, PHOTO, new Date().toISOString());
  }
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

// --- Editors' changes --------------------------------------------------------------------

const edit = (e, email, body, opts = {}) => call(e, keys, "/api/albums/lake/edits", { email, method: "POST", body, ...opts });
const albumJson = async (e, email) => (await call(e, keys, "/albums/lake/album.json", { email })).json();

test("only editors can change an album", async () => {
  const e = env();
  const change = { photo: PHOTO, field: "title", value: "On the dock", base: "Dock" };
  assert.equal((await edit(e, "ruth@example.com", change)).status, 403, "a viewer can't");
  assert.equal((await edit(e, "joe@example.com", change)).status, 404, "nor someone it isn't shared with");
  assert.equal((await edit(e, "me@example.com", change)).status, 403, "the owner edits on the computer");
  assert.equal((await call(e, keys, "/api/albums/wedding/edits", { email: "amy@example.com", method: "POST", body: change })).status, 404);
  assert.equal(e.DB.table("edits").length, 0);

  const ok = await edit(e, "amy@example.com", { ...change, email: "boss@example.com" });
  assert.equal(ok.status, 200, await ok.clone().text());
  const [row] = e.DB.table("edits");
  assert.equal(row.email, "amy@example.com", "the signed-in email, never one from the body");
  assert.deepEqual([row.album, row.photo, row.field, row.value, row.base], ["lake", PHOTO, "title", "On the dock", "Dock"]);
  assert.equal((await albumJson(e, "amy@example.com")).editable, true);
});

test("changes are checked", async () => {
  const e = env();
  const bad = async (body, status = 400, opts = {}) =>
    assert.equal((await edit(e, "amy@example.com", body, opts)).status, status, JSON.stringify(body));
  await bad({ photo: PHOTO, field: "tags", value: "x" });
  await bad({ photo: PHOTO, field: "title", value: 5 });
  await bad({ photo: PHOTO, field: "people_add", value: "   " });
  await bad({ photo: PHOTO, field: "people_add", value: "x".repeat(121) });
  await bad({ photo: PHOTO, field: "date_text", value: "x".repeat(101) });
  await bad({ photo: PHOTO, field: "place", value: { lat: 91, lon: 0 } });
  await bad({ photo: PHOTO, field: "place", value: { lat: "43", lon: 0 } });
  await bad({ photo: PHOTO, field: "place", value: {} });
  await bad({ photo: "9b4e28ba-2fa1-11d2-883f-0016d3cca427", field: "title", value: "x" }, 404);
  await bad({ photo: "../etc", field: "title", value: "x" }, 404);
  await bad({ photo: PHOTO, field: "title", value: "x" }, 403, { headers: { Origin: "https://evil.example" } });
  await bad({ photo: PHOTO, field: "title", value: "x" }, 415, { headers: { "Content-Type": "text/plain" } });
  assert.equal(e.DB.table("edits").length, 0);
  assert.equal((await call(e, keys, "/api/albums/lake/edits", { email: "amy@example.com" })).status, 405);
});

test("everyone sees editors' changes straight away, in the order they were made", async () => {
  const e = env();
  const ok = async (body) => assert.equal((await edit(e, "amy@example.com", body)).status, 200);
  await ok({ photo: PHOTO, field: "title", value: "On the dock", base: "Dock" });
  await ok({ photo: PHOTO, field: "title", value: "Grandpa on the dock", base: "On the dock" });
  await ok({ photo: PHOTO, field: "description", value: "Summer of '58" });
  await ok({ photo: PHOTO, field: "date_text", value: "about 1957" });
  await ok({ photo: PHOTO, field: "people_add", value: "Grandma Rose" });
  await ok({ photo: PHOTO, field: "people_add", value: "grandma rose" });
  await ok({ photo: PHOTO, field: "people_remove", value: "JOE" });
  await ok({ photo: PHOTO2, field: "remove_from_album" });

  for (const who of ["ruth@example.com", "amy@example.com"]) {
    const data = await albumJson(e, who);
    assert.equal(data.photos.length, 1, "the photo taken out is gone for everyone");
    const [p] = data.photos;
    assert.equal(p.title, "Grandpa on the dock");
    assert.equal(p.story, "Summer of '58");
    assert.equal(p.date, "about 1957");
    assert.equal(p.year, 1957);
    assert.deepEqual(p.people, ["Grandma Rose"]);
    assert.equal(p.pending, true);
    assert.deepEqual(p.changedBy, ["Aunt Amy"]);
    assert.equal(data.myEdits.length, who === "amy@example.com" ? 8 : 0);
  }
});

test("a face with no name can be named, and everyone sees it straight away", async () => {
  const e = env();
  const bad = async (body, status = 400) =>
    assert.equal((await edit(e, "amy@example.com", body)).status, status, JSON.stringify(body));
  await bad({ photo: PHOTO, field: "face_name", value: { face: 11, name: "  " } });
  await bad({ photo: PHOTO, field: "face_name", value: { face: "11", name: "Rose" } });
  await bad({ photo: PHOTO, field: "face_name", value: { face: 11, name: "x".repeat(121) } });
  await bad({ photo: PHOTO, field: "face_name", value: { face: 99, name: "Rose" } }, 404);
  await bad({ photo: PHOTO2, field: "face_name", value: { face: 11, name: "Rose" } }, 404);
  assert.equal(e.DB.table("edits").length, 0);

  assert.equal((await edit(e, "amy@example.com", { photo: PHOTO, field: "face_name", value: { face: 11, name: "Aunt  Rose" } })).status, 200);
  assert.deepEqual(JSON.parse(e.DB.table("edits")[0].value), { face: 11, name: "Aunt Rose" });
  // A name for a face someone already named waits for the archive to decide.
  assert.equal((await edit(e, "amy@example.com", { photo: PHOTO, field: "face_name", value: { face: 12, name: "Bob" } })).status, 200);
  let p = (await albumJson(e, "ruth@example.com")).photos.find((x) => x.id === PHOTO);
  assert.deepEqual(p.faces.map((f) => f.name), ["Aunt Rose", "Joe"]);
  assert.deepEqual(p.people, ["Joe", "Aunt Rose"]);

  // Taking someone off the photo un-names their face, as in the app.
  await edit(e, "amy@example.com", { photo: PHOTO, field: "people_remove", value: "joe" });
  p = (await albumJson(e, "ruth@example.com")).photos.find((x) => x.id === PHOTO);
  assert.deepEqual(p.faces.map((f) => f.name), ["Aunt Rose", null]);
});

test("a place picked on the map is shown only roughly", async () => {
  const e = env();
  const r = await edit(e, "amy@example.com", { photo: PHOTO2, field: "place", value: { name: "The cabin", lat: 43.123456789, lon: -73.987654321, precision: "exact" },
    base: { name: "", lat: null, lon: null } });
  assert.equal(r.status, 200);
  const stored = JSON.parse(e.DB.table("edits")[0].value);
  assert.deepEqual(stored, { name: "The cabin", lat: 43.123457, lon: -73.987654, precision: "exact" });
  const p = (await albumJson(e, "ruth@example.com")).photos.find((x) => x.id === PHOTO2);
  assert.deepEqual([p.place, p.lat, p.lon], ["The cabin", 43.12, -73.99]);
  assert.ok(!JSON.stringify(await albumJson(e, "ruth@example.com")).includes("43.1234"), "the exact spot is never sent");

  // A name alone leaves the spot on the map as it was.
  await edit(e, "amy@example.com", { photo: PHOTO, field: "place", value: { name: "Bolton Landing" } });
  const q = (await albumJson(e, "ruth@example.com")).photos.find((x) => x.id === PHOTO);
  assert.deepEqual([q.place, q.lat, q.lon], ["Bolton Landing", 43.42, -73.71]);
});

test("an editor can take back their own change before it goes into the archive", async () => {
  const e = makeEnv({ keys, acl: { ...ACL, lake: { ...ACL.lake, editors: ["amy@example.com", "ruth@example.com"] } },
    assets: assetsFrom(files), db: new FakeD1() });
  const { id } = await (await edit(e, "amy@example.com", { photo: PHOTO, field: "title", value: "Mine" })).json();
  const del = (who, n = id, opts = {}) => call(e, keys, `/api/albums/lake/edits/${n}`, { email: who, method: "DELETE", ...opts });
  assert.equal((await del("ruth@example.com")).status, 404, "not someone else's");
  assert.equal((await del("amy@example.com", id, { headers: { Origin: "https://evil.example" } })).status, 403);
  assert.equal((await del("amy@example.com")).status, 200);
  assert.equal((await del("amy@example.com")).status, 404);
  assert.equal((await albumJson(e, "amy@example.com")).photos[0].title, "Dock");
});

test("editors can't flood the inbox", async () => {
  const e = env();
  const day = new Date().toISOString();
  for (let i = 0; i < 500; i++) {
    e.DB.exec("INSERT INTO edits (album, photo, field, value, email, created_at) VALUES ('lake', ?, 'title', 'x', 'amy@example.com', ?)", PHOTO, day);
  }
  assert.equal((await edit(e, "amy@example.com", { photo: PHOTO, field: "title", value: "y" })).status, 429);
  const old = new Date(Date.now() - 2 * 86400_000).toISOString();
  e.DB.exec("UPDATE edits SET created_at = ?", old);
  assert.equal((await edit(e, "amy@example.com", { photo: PHOTO, field: "title", value: "y" })).status, 200);
  for (let i = 0; i < 19500; i++) {
    e.DB.exec("INSERT INTO edits (album, photo, field, value, email, created_at) VALUES ('lake', ?, 'title', 'x', 'zed@example.com', ?)", PHOTO, old);
  }
  assert.equal((await edit(e, "amy@example.com", { photo: PHOTO, field: "title", value: "z" })).status, 429);
});

// --- Photos editors upload ---------------------------------------------------------------

const JPEG = new Uint8Array([0xff, 0xd8, 0xff, 0xe0, 1, 2, 3, 4, 5, 6]);
const upload = (e, email, opts = {}) => call(e, keys, "/api/albums/lake/uploads", {
  email, method: "POST", raw: opts.raw ?? JPEG,
  headers: { "Content-Type": "image/jpeg", "X-File-Name": encodeURIComponent("Grandpa's boat.jpg"), ...(opts.headers || {}) },
});

test("editors upload photos; the original is kept, never shown", async () => {
  const e = env();
  assert.equal((await upload(e, "ruth@example.com")).status, 403, "a viewer can't");
  assert.equal((await upload(e, "joe@example.com")).status, 404);
  assert.equal((await upload(e, "amy@example.com", { headers: { "Content-Type": "image/heic" } })).status, 415);
  assert.equal((await upload(e, "amy@example.com", { headers: { "Content-Type": "text/html" } })).status, 415);
  assert.equal((await upload(e, "amy@example.com", { headers: { "Content-Length": String(101 * 1024 * 1024) } })).status, 413);
  assert.equal((await upload(e, "amy@example.com", { headers: { Origin: "https://evil.example" } })).status, 403);
  assert.equal(e.BUCKET.objects.size, 0);

  const r = await upload(e, "amy@example.com");
  assert.equal(r.status, 200, await r.clone().text());
  const { id, by } = await r.json();
  assert.match(id, /^u[0-9a-f]{24}$/);
  assert.equal(by, "Aunt Amy");
  assert.deepEqual([...e.BUCKET.objects.keys()], [`u/${id}/original`]);
  const [row] = e.DB.table("uploads");
  assert.deepEqual([row.album, row.email, row.filename, row.type, row.size, row.has_preview], ["lake", "amy@example.com", "Grandpa's boat.jpg", "image/jpeg", 10, 0]);

  // Before its web copies arrive it shows as waiting, with nothing to load.
  let p = (await albumJson(e, "ruth@example.com")).photos.find((x) => x.id === id);
  assert.deepEqual([p.src, p.thumb, p.uploaded, p.uploadedBy, p.pending], [null, null, true, "Aunt Amy", true]);

  const copy = (which, email = "amy@example.com", extra = {}) => call(e, keys, `/api/albums/lake/uploads/${id}/${which}.jpg`, {
    email, method: "PUT", raw: JPEG, headers: { "Content-Type": "image/jpeg", "X-Width": "2048", "X-Height": "1536", ...extra },
  });
  assert.equal((await copy("p", "ruth@example.com")).status, 403);
  assert.equal((await copy("p", "amy@example.com", { "Content-Type": "image/png" })).status, 415);
  assert.equal((await copy("p")).status, 200);
  assert.equal((await copy("t")).status, 200);
  p = (await albumJson(e, "ruth@example.com")).photos.find((x) => x.id === id);
  assert.equal(p.src, `/albums/lake/u/${id}/p.jpg`);
  assert.equal(p.thumb, `/albums/lake/u/${id}/t.jpg`);
  assert.deepEqual([p.w, p.h], [2048, 1536]);

  const shown = await call(e, keys, p.src, { email: "ruth@example.com" });
  assert.equal(shown.status, 200);
  assert.equal(shown.headers.get("Content-Type"), "image/jpeg");
  assert.deepEqual(new Uint8Array(await shown.arrayBuffer()), JPEG);
  assert.equal((await call(e, keys, p.src, { email: "joe@example.com" })).status, 404, "not to someone it isn't shared with");
  assert.equal((await call(e, keys, `/albums/wedding/u/${id}/p.jpg`, { email: "joe@example.com" })).status, 404, "nor through another album");
  assert.equal((await call(e, keys, `/albums/lake/u/${id}/original`, { email: "amy@example.com" })).status, 404, "the original, never");

  // Details for the new photo are changes aimed at it, like any other.
  assert.equal((await edit(e, "amy@example.com", { photo: id, field: "title", value: "Grandpa's boat" })).status, 200);
  assert.equal((await albumJson(e, "ruth@example.com")).photos.find((x) => x.id === id).title, "Grandpa's boat");
  assert.equal((await edit(e, "amy@example.com", { photo: `u${"0".repeat(24)}`, field: "title", value: "x" })).status, 404);
});

test("editors send a restored or colorized version of a photo", async () => {
  const e = env();
  const send = (email, headers = {}) => upload(e, email, { headers: { "X-Version-Of": PHOTO, "X-Version-Kind": "colorize", ...headers } });
  const photo = async (email = "ruth@example.com") => (await albumJson(e, email)).photos.find((x) => x.id === PHOTO);
  const before = await photo();
  const count = (await albumJson(e, "ruth@example.com")).photos.length;
  assert.equal((await send("ruth@example.com")).status, 403, "a viewer can't");
  assert.equal((await send("amy@example.com", { "X-Version-Of": "0".repeat(32) })).status, 404, "not a photo in this album");
  assert.equal((await send("amy@example.com", { "X-Version-Kind": "nonsense" })).status, 400);
  assert.equal(e.BUCKET.objects.size, 0);

  const r = await send("amy@example.com");
  assert.equal(r.status, 200, await r.clone().text());
  const { id } = await r.json();
  assert.equal((await photo()).src, before.src, "unchanged until there's something to show");
  for (const which of ["p", "t"]) {
    assert.equal((await call(e, keys, `/api/albums/lake/uploads/${id}/${which}.jpg`, {
      email: "amy@example.com", method: "PUT", raw: JPEG, headers: { "Content-Type": "image/jpeg", "X-Width": "2048", "X-Height": "1536" },
    })).status, 200);
  }
  const after = await photo();
  assert.equal(after.src, `/albums/lake/u/${id}/p.jpg`);
  assert.equal(after.original, before.original || before.src, "before and after");
  assert.match(after.ai, /colorized by a computer/);
  assert.deepEqual(after.version, { id, kind: "colorize", by: "Aunt Amy", mine: false });
  assert.equal((await photo("amy@example.com")).version.mine, true);
  assert.equal((await albumJson(e, "ruth@example.com")).photos.length, count, "not a new photo");
  assert.equal((await edit(e, "amy@example.com", { photo: id, field: "title", value: "x" })).status, 404, "a version has no details of its own");

  const takeBack = (email) => call(e, keys, `/api/albums/lake/uploads/${id}`, { email, method: "DELETE" });
  assert.equal((await takeBack("ruth@example.com")).status, 403);
  assert.equal((await takeBack("amy@example.com")).status, 200);
  assert.equal((await takeBack("amy@example.com")).status, 404);
  assert.equal((await photo()).src, before.src);
  assert.equal(e.BUCKET.objects.size, 0);
  assert.deepEqual([e.DB.table("uploads"), e.DB.table("upload_versions")], [[], []]);
});

test("uploads can't fill up the storage", async () => {
  const e = env();
  const now = new Date().toISOString();
  for (let i = 0; i < 200; i++) {
    e.DB.exec("INSERT INTO uploads (id, album, email, size, created_at) VALUES (?, 'lake', 'amy@example.com', 1, ?)", `u${String(i).padStart(24, "0")}`, now);
  }
  assert.equal((await upload(e, "amy@example.com")).status, 429);
  e.DB.exec("DELETE FROM uploads");
  e.DB.exec("INSERT INTO uploads (id, album, email, size, created_at) VALUES ('ubig', 'lake', 'zed@example.com', ?, ?)", 2 * 1024 ** 3 - 5, now);
  assert.equal((await upload(e, "amy@example.com")).status, 429, "2 GB waiting at most");
});

test("without R2, nobody is offered uploads", async () => {
  const e = env();
  delete e.BUCKET;
  assert.equal((await upload(e, "amy@example.com")).status, 503);
  const data = await albumJson(e, "amy@example.com");
  assert.equal(data.editable, true);
  assert.equal(data.canUpload, false);
});

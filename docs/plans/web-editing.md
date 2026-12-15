# Plan: Shared editing on the family website

Status: **planned, not started.** Builds on branch `albums-share-online`, where albums are published to Cloudflare through `backend/app/share/` (commits 7c659d2 to dd7267d). Start a new branch `web-editing` from it.

## Goal
Relatives can do most of what the desktop app does, from the browser, on albums they are **editors** of:
- edit a photo's title, story, date, place (including on the map), and people;
- upload new photos into the album;
- take photos out of the album.

Anything that needs Python or AI stays desktop-only: face finding, restore and colorize, duplicates, folder import, backup.

## Decisions already made (by Chris, 2026-12-14)
1. **Only people marked as editors can edit.** The role is set per album. Everyone else keeps today's view-and-send-answers access.
2. **Editors' changes go live straight away** on the website. Dad doesn't approve them first; he can undo any of them on the desktop.
3. **Web uploads are allowed.** They are held in R2 only until the desktop has downloaded them, then deleted, so nothing is stored twice and costs stay low.

## Architecture: the desktop archive stays the master copy
- **Web edits are an edit log in D1.** Each entry holds the photo uuid, the field, the new value, the value it replaced (`base`), the editor's email and the time.
- **The Worker overlays the log**, so everyone sees edits immediately. It merges pending edits into `album.json` when serving it, and serves uploaded photos' web copies from R2.
- **The desktop syncs:**
  - it pulls the log and the uploads;
  - it applies them through the normal edit path, so they land in the undo history and XMP sidecars;
  - it republishes;
  - then it clears what was applied from D1 and R2.
- **Order matters.** Delete from R2 and D1 only *after* the republish that includes the change has deployed. Otherwise the change would vanish from the site for a moment.

## Facts checked (Context7, Cloudflare docs)
- **R2 needs an R2 subscription**, set up through a checkout flow in the dashboard, and that **needs a payment method on the account**, even though usage within the free tier costs nothing.
  - This reverses the earlier advice to "add no payment method".
  - The setup screen must say so plainly. It should also suggest billing notifications, or a budget alert if Cloudflare offers one.
  - Free tier: 10 GB-month of storage, 1M Class A and 10M Class B operations a month, free egress. Past that: $0.015/GB-month, $4.50 per million Class A, $0.36 per million Class B.
  - Because uploads are deleted after sync, storage stays far below 10 GB.
- **Static assets can't be written at runtime**, so uploads must go to R2. A Worker gets R2 through a binding in the script-upload `metadata.bindings` (type `r2_bucket`). `deploy_worker` in `cloudflare.py` already sends bindings.
- **Desktop access to R2 with the same token:**
  - R2's S3 API accepts Access Key ID = the API token's `id`, and Secret = the SHA-256 of the token value.
  - The token id comes from `GET /user/tokens/verify`.
  - This needs AWS SigV4 signing in urllib (about 60 lines, no new dependency).
  - Fallback: give the Worker `/api/sync/*` endpoints, called with an Access service token.
- **New token permissions:** Workers R2 Storage Edit (to create the bucket) and Workers R2 Storage Bucket Item Write. Existing connections lack them. The app must detect this and show "add these permissions to your token".
- **Free plan limits that still apply:** Worker requests 100k a day with 10 ms CPU each, and a request body of at most 100 MB.
  - Uploads stream through the Worker into R2 (`env.BUCKET.put(key, request.body)`). Streaming uses almost no CPU.
  - Each uploaded web copy that is viewed costs one Worker request (it is served through the Worker, not as a static asset). That is fine for a family.
- Things still to verify while building, against the live API:
  - **whether the R2 subscription can be checked through the API.** Try listing buckets and look for a "not enabled" error code;
  - **the exact `r2_bucket` binding JSON** (`{"type":"r2_bucket","name":"BUCKET","bucket_name":…}`).

## Current code this builds on
- `backend/app/migrations/0007_albums_sharing.sql`: `album_people(album_id, email, name, added_at)`. Add a `role` column.
- `backend/app/albums.py`: `people()`, `set_people()`, `known_people()`.
- `backend/app/metadata.py`:
  - `EDITABLE = TEXT_FIELDS + ("date_text","needs_info","place") + LIST_FIELDS`, with `LIST_FIELDS = ("people","tags")`;
  - `normalize_changes()` validates and converts values, and `apply_edit(conn, ids, changes, add, remove, batch_id)` records `metadata_history` (with `batch_id`);
  - the history-text form of `place` is JSON `{lat, lon, precision}`. Dates go through `fuzzydate.parse_date`.
- `backend/app/main.py`: `_run_edit()` wraps `metadata.apply_edit`, then `xmp.write_sidecars`. Reuse it, minus the HTTPException.
- `backend/app/importer.py`: `import_file(archive, src) -> str` imports one file. Use it for downloaded uploads.
- `backend/app/share/service.py`:
  - `run_setup`, `publish`, and `run_publish` (the `@handler("share_publish")` job);
  - `fetch_answers` pulls D1 rows, stores them, then deletes them remotely. **This is the pattern to copy for sync.**
- `backend/app/share/site.py`: photos are keyed by **`uuid`** on the site (`"id": photo["uuid"]`), and each album has `/s/<secret>/album.json`. Spots are rounded to 2 decimals (`SPOT_DECIMALS`).
- `backend/app/share/worker.js`:
  - the ACL (`{slug:{secret,name,count,cover,emails[]}}`) is embedded as `DEPLOYED_ACL`;
  - `mayView` checks access, and the JWT is verified with RS256;
  - D1 `answers` uses rate limits: 200 per day per email, 5,000 waiting.
- `backend/app/share/site/app.js`: `browse()`, `makeViewer()`, `askForm`, and the search, filters and map (`/assets/map.js`).
- Frontend: `ShareAlbumDialog.tsx` (people list), `ShareSettings.tsx` (setup), the answers inbox, and `api.ts`.

## Design

### Roles
- Migration `0008_web_editing.sql`:
  - `ALTER TABLE album_people ADD COLUMN role TEXT NOT NULL DEFAULT 'viewer' CHECK (role IN ('viewer','editor'))`;
  - `web_edits_applied(remote_id PRIMARY KEY, applied_at, history_batch)`, so a sync that is cut short and re-run never applies an edit twice;
  - `web_conflicts(id, photo_id, field, web_value, base_value, desktop_value, email, created_at, status)`.
- ACL entries gain `editors[]`. The Worker's `mayEdit(email, slug)` checks it.
- ShareAlbumDialog: each person gets a **Can view / Can edit** choice, and the consent text explains what editors can do.

### D1 (existing database, new tables, created by setup/upgrade)
- `edits(id INTEGER PK, album TEXT, photo TEXT /*uuid or upload id*/, field TEXT, value TEXT, base TEXT, email TEXT, created_at TEXT)`.
  - Field values: `title`, `description`, `date_text` (raw text as typed), `place` (`{name?, lat, lon}`), `people_add`, `people_remove`, `remove_from_album`.
- `uploads(id TEXT PK /*random*/, album TEXT, email TEXT, filename TEXT, size INT, has_preview INT, created_at TEXT, title, description, date_text, place)`.
- Rate limits, in the same style as answers:
  - 500 edits per editor per day;
  - 200 uploads per editor per day;
  - a cap of 2 GB of waiting uploads, so an editor can't push R2 past its free tier between syncs;
  - 20,000 waiting edits.

### Worker endpoints (editors only, with the email taken from the JWT, never the body)
- `POST /api/albums/<slug>/edits`: `{photo, field, value, base}`.
  - Validates the field, sizes (2,000 characters) and the photo's membership in the album.
  - For `people_*`, the value is one name. For `place`, lat/lon are checked for range.
- `POST /api/albums/<slug>/uploads`: the original as the body, plus headers for its name and type. It streams to R2 at `u/<id>/original`.
  - Then a second request sends `preview.jpg` and `thumb.jpg`, made by the browser, to `u/<id>/p` and `u/<id>/t`. JPEG is used because Safari can't encode WebP from a canvas.
- `GET /albums/<slug>/u/<id>/{p,t}.jpg`: serves the web copies from R2 to anyone who may view the album.
  - **The original is never served to the web.** Before deletion it may still hold GPS data.
- `GET /albums/<slug>/album.json`: now = the static album.json + pending uploads as photos + pending edits applied in order (by `created_at`), plus `editable: true/false` for this visitor.
  - The overlay must round any edited place to `SPOT_DECIMALS` before sending it, keeping the privacy rule.
- `DELETE /api/albums/<slug>/edits/<id>`: an editor can withdraw their own pending edit (a small "undo" on the web).

### Website (app.js / site.css)
- The viewer's details panel becomes editable for editors:
  - title and story: inline text fields;
  - date: a free-text field, the same as the desktop's fuzzy input. The website shows the text as typed, and the desktop parses it;
  - people: chips with ×, plus "Add person", which suggests names already in the album;
  - place: a name field, plus "Pick on map" using the existing site map (click to drop a pin).
- Grid selection for editors: **Remove from album**.
- **Add photos** button: a file picker (`accept="image/*"`, multiple). For each file:
  - `createImageBitmap(file)` (it honors EXIF orientation), then a canvas makes a 2048 px preview and a 400 px thumbnail as JPEG;
  - the original is uploaded, then the previews, with a progress bar.
  - If the browser can't decode a file (for example HEIC on desktop Chrome), the original is still uploaded and a "Processing on the family computer" placeholder is shown.
- Pending items carry a small "Waiting to be added to the archive" note. A photo that was just uploaded shows the uploader's name.

### Desktop sync (`backend/app/share/sync.py`, job `share_sync`)
1. Pull `edits` and `uploads` from D1, the same way as `fetch_answers`.
2. For each upload:
   - download `u/<id>/original` from R2 with SigV4 into a temp folder, then `importer.import_file`;
   - add the photo to the album, and apply the details given at upload as a web edit;
   - record the mapping upload id → new photo uuid, so later edits aimed at the upload id resolve to the new photo.
3. For each edit, in order:
   - Resolve the uuid to a photo, and skip it if `remote_id` is already in `web_edits_applied`.
   - **Conflict check:** compare the photo's current value with `base`, using the same text form.
     - If they are equal, apply it through `metadata.apply_edit` with `batch_id = "web:<email>:<sync id>"`.
     - If they differ, write a `web_conflicts` row and leave the desktop value in place.
   - `date_text` goes through `parse_date`. If the text can't be read, it also goes to conflicts, as "couldn't read this date".
   - `place` from the web map maps to `{lat, lon, precision}`. A name typed without a pin goes to `location` text.
   - `people_add` and `people_remove` go to `add`/`remove`, which doesn't conflict.
   - `remove_from_album` calls `albums.remove_photos`, which never deletes the photo.
4. Write the XMP sidecars, then run `publish()` for the albums that changed.
5. **Only after the deploy succeeds:** delete the applied D1 rows and the R2 objects for imported uploads.
6. Run sync when the user clicks **Sync now** (Albums view), and every 10 minutes while the app is open. Also "check on open", reusing the answers setting and turning it on by default for sites with editors. Show a badge for new conflicts.

### Desktop UI
- **History / undo:** web edits show "Changed on the website by Aunt Sue". Undo works as it does today, and the next publish puts the old value back on the site.
- **Conflicts inbox**, next to the answers inbox: it shows the photo, the field, "On the website: X / In the archive: Y", and **Use website / Keep archive**.
- **Settings → Sharing online:** an "Allow uploads from the family (needs R2)" section. It has a step list (enable R2 in the dashboard with a payment method; add the R2 permissions to the token; set a billing notification) and a **Check again** button. Uploads stay off on the website until this check passes.

### Setup / upgrade (`service.py`)
- On connect or upgrade:
  - check the token's permissions;
  - create the R2 bucket `family-photos-uploads-<hex>` if missing, and a lifecycle rule that deletes objects after 30 days, as a safety net if the desktop is away;
  - create the new D1 tables;
  - add the `BUCKET` binding on the next deploy.
- If R2 isn't enabled, everything except uploads still works.

## Security notes
- The edit and upload endpoints require `mayEdit`, and checking it against the JWT email is the only authority. The Content-Security-Policy stays the same (same-origin `connect-src`).
- Uploads:
  - check the content type against an image allowlist and require size ≤ 100 MB;
  - store originals under unguessable ids, never serve them, and delete them after import;
  - the 30-day lifecycle rule is the backstop.
- Web copies are made by a canvas, which drops EXIF, so no GPS is served.
- The desktop treats every web value as untrusted: it runs `normalize_changes` and the length caps, and the importer opens images through the normal path.
- An editor can only touch photos in albums they edit. A photo in two albums can be edited from either, and that's acceptable.

## Out of scope (say so in the UI text)
- New albums from the web, sharing or role changes from the web, and deleting photos (trash) from the web.
- Face boxes. The web adds names to a photo, not to a face.
- Tags editing. Easy to add later, through the same edit path.

## Build order (commit after each step)
1. Migration 0008, roles in albums.py, the API and ShareAlbumDialog, and ACL `editors[]`. Tests.
2. Worker: the D1 tables, edit endpoints, the album.json overlay and withdraw. `node --test` covers:
   - a non-editor gets 403;
   - the overlay applies edits in order;
   - edited places are rounded;
   - rate limits.
3. Website editing UI (fields, people chips, place picker, remove from album). Extend `ui_tests/site_tour.py` with an editor and a viewer.
4. `sync.py` for edits: conflict check, history batch, publish-then-clear order, idempotent. pytest with FakeCloudflare and a fake D1.
5. R2:
   - `cloudflare.py` gets a bucket, a lifecycle rule and SigV4 get/delete, plus an `r2_bucket` binding;
   - the upload endpoints and R2 serving;
   - browser previews and the upload UI;
   - sync imports the uploads.
   - Fakes for R2 in both test suites.
6. Desktop UI: Sync now, the timer, the conflicts inbox, the web attribution in history, and the R2 section in Settings. Add the screens to `ui_tests/tour.py`.
7. Build the installer (`scripts\build.ps1`) and install it. Chris then runs a live test:
   - mark his second address as an editor;
   - from a phone: edit a date, a person and a place, and upload 2 photos (one from an iPhone);
   - check that a viewer can't edit;
   - sync, and check the history and undo;
   - cause a conflict on purpose and resolve it;
   - check that R2 is empty after sync.

## Verification
- pytest: the full suite, plus `test_web_sync.py` and `test_share_roles.py`.
- `node --test backend/tests/worker.test.mjs`.
- `ui_tests/site_tour.py` and `ui_tests/tour.py`, with screenshots reviewed.
- `npm run build`.

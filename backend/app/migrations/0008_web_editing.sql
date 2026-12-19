-- Editing on the family website. People an album is shared with are either
-- viewers (see it, send answers) or editors (also change details, add and
-- take out photos). Editors' changes wait in Cloudflare until the app syncs
-- them into the archive through the normal edit path.
ALTER TABLE album_people ADD COLUMN role TEXT NOT NULL DEFAULT 'viewer' CHECK (role IN ('viewer', 'editor'));

-- Website edits already applied, so a sync that was cut short and runs again
-- never applies one twice.
CREATE TABLE web_edits_applied (
    remote_id     TEXT PRIMARY KEY,
    applied_at    TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now')),
    history_batch TEXT            -- metadata_history.batch_id, when it changed something
);

-- Photos uploaded on the website and imported, by their upload id, so later
-- edits aimed at the upload find the photo, and an import is never repeated.
CREATE TABLE web_uploads (
    remote_id   TEXT PRIMARY KEY,
    photo_id    INTEGER REFERENCES photos(id) ON DELETE SET NULL,
    album_id    INTEGER REFERENCES albums(id) ON DELETE SET NULL,
    email       TEXT NOT NULL DEFAULT '',
    imported_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now'))
);

-- A website edit that disagreed with a change made in the archive since the
-- editor looked (or that the app couldn't read). The archive's value stays
-- until someone chooses.
CREATE TABLE web_conflicts (
    id            INTEGER PRIMARY KEY,
    remote_id     TEXT NOT NULL UNIQUE,
    photo_id      INTEGER REFERENCES photos(id) ON DELETE CASCADE,
    album_id      INTEGER REFERENCES albums(id) ON DELETE SET NULL,
    field         TEXT NOT NULL,
    web_value     TEXT NOT NULL DEFAULT '',
    base_value    TEXT NOT NULL DEFAULT '',
    desktop_value TEXT NOT NULL DEFAULT '',
    reason        TEXT NOT NULL DEFAULT 'changed' CHECK (reason IN ('changed', 'unreadable')),
    email         TEXT NOT NULL,
    name          TEXT NOT NULL DEFAULT '',
    created_at    TEXT NOT NULL,
    status        TEXT NOT NULL DEFAULT 'new' CHECK (status IN ('new', 'used_web', 'kept_archive'))
);
CREATE INDEX idx_web_conflicts_status ON web_conflicts(status);

-- Who made each batch of changes, when it wasn't the person at this computer.
CREATE TABLE history_authors (
    batch_id TEXT PRIMARY KEY,
    email    TEXT NOT NULL,
    name     TEXT NOT NULL DEFAULT ''
);

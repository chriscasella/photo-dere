-- Albums: hand-picked sets of photos ("Lake house summers"). A photo can be in
-- any number of albums; collections (from 0001) stay what they were, the one
-- physical box or album a print came from.
CREATE TABLE albums (
    id             INTEGER PRIMARY KEY,
    name           TEXT NOT NULL,
    description    TEXT NOT NULL DEFAULT '',
    cover_photo_id INTEGER REFERENCES photos(id) ON DELETE SET NULL,
    created_at     TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now')),
    updated_at     TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now'))
);

CREATE TABLE album_photos (
    album_id INTEGER NOT NULL REFERENCES albums(id) ON DELETE CASCADE,
    photo_id INTEGER NOT NULL REFERENCES photos(id) ON DELETE CASCADE,
    added_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now')),
    PRIMARY KEY (album_id, photo_id)
);
CREATE INDEX idx_album_photos_photo ON album_photos(photo_id);

-- Who may see an album on the family website (their sign-in email).
CREATE TABLE album_people (
    album_id INTEGER NOT NULL REFERENCES albums(id) ON DELETE CASCADE,
    email    TEXT NOT NULL,          -- lower case
    name     TEXT NOT NULL DEFAULT '',
    added_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now')),
    PRIMARY KEY (album_id, email)
);

-- An album that is on the family website. secret names the folder its files
-- are served from; content_hash is what was uploaded, so the app can tell
-- when the album has changed since.
CREATE TABLE album_publish (
    album_id          INTEGER PRIMARY KEY REFERENCES albums(id) ON DELETE CASCADE,
    slug              TEXT NOT NULL UNIQUE,
    secret            TEXT NOT NULL UNIQUE,
    include_originals INTEGER NOT NULL DEFAULT 1,
    wanted            INTEGER NOT NULL DEFAULT 1,  -- 0: being taken down
    published_at      TEXT,
    content_hash      TEXT,
    photo_count       INTEGER NOT NULL DEFAULT 0
);

-- What relatives told us on the family website, fetched into the archive.
CREATE TABLE family_answers (
    id          INTEGER PRIMARY KEY,
    remote_id   TEXT NOT NULL UNIQUE,
    album_id    INTEGER REFERENCES albums(id) ON DELETE SET NULL,
    photo_id    INTEGER REFERENCES photos(id) ON DELETE CASCADE,
    email       TEXT NOT NULL,
    name        TEXT NOT NULL DEFAULT '',
    who         TEXT NOT NULL DEFAULT '',
    when_text   TEXT NOT NULL DEFAULT '',
    place       TEXT NOT NULL DEFAULT '',
    story       TEXT NOT NULL DEFAULT '',
    created_at  TEXT NOT NULL,
    received_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now')),
    status      TEXT NOT NULL DEFAULT 'new' CHECK (status IN ('new','used','dismissed'))
);
CREATE INDEX idx_family_answers_status ON family_answers(status);

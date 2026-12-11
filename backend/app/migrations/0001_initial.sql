-- Initial schema. All file paths are stored relative to the archive root,
-- with forward slashes. Timestamps are ISO-8601 UTC strings.

CREATE TABLE collections (
    id          INTEGER PRIMARY KEY,
    name        TEXT NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    created_at  TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now'))
);

CREATE TABLE photos (
    id                    INTEGER PRIMARY KEY,
    uuid                  TEXT NOT NULL UNIQUE,
    sha256                TEXT NOT NULL UNIQUE,
    original_path         TEXT NOT NULL,
    original_filename     TEXT NOT NULL,
    source_folder         TEXT NOT NULL DEFAULT '',
    file_size             INTEGER NOT NULL,
    width                 INTEGER,
    height                INTEGER,
    phash                 TEXT,
    is_back_scan          INTEGER NOT NULL DEFAULT 0,
    back_photo_id         INTEGER REFERENCES photos(id) ON DELETE SET NULL,
    primary_derivative_id INTEGER,  -- references derivatives(id); not enforced (circular)
    title                 TEXT NOT NULL DEFAULT '',
    description           TEXT NOT NULL DEFAULT '',
    location              TEXT NOT NULL DEFAULT '',
    fuzzy_date_display    TEXT NOT NULL DEFAULT '',
    sort_date_start       TEXT,
    sort_date_end         TEXT,
    date_precision        TEXT NOT NULL DEFAULT 'unknown'
        CHECK (date_precision IN ('day','month','season','year','decade','range','unknown')),
    date_source           TEXT NOT NULL DEFAULT '',
    needs_info            INTEGER NOT NULL DEFAULT 0,
    collection_id         INTEGER REFERENCES collections(id) ON DELETE SET NULL,
    trashed_at            TEXT,
    imported_at           TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now')),
    updated_at            TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now'))
);
CREATE INDEX idx_photos_sort_date ON photos(sort_date_start, sort_date_end);
CREATE INDEX idx_photos_collection ON photos(collection_id);

CREATE TABLE derivatives (
    id                   INTEGER PRIMARY KEY,
    photo_id             INTEGER NOT NULL REFERENCES photos(id) ON DELETE CASCADE,
    parent_derivative_id INTEGER REFERENCES derivatives(id) ON DELETE SET NULL,
    file_path            TEXT NOT NULL,
    operation_type       TEXT NOT NULL
        CHECK (operation_type IN ('edit','restore','colorize','cleanup','upscale')),
    parameters_json      TEXT NOT NULL DEFAULT '{}',
    is_ai_generated      INTEGER NOT NULL DEFAULT 0,
    model_name           TEXT,
    model_version        TEXT,
    width                INTEGER,
    height               INTEGER,
    created_at           TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now'))
);
CREATE INDEX idx_derivatives_photo ON derivatives(photo_id);

CREATE TABLE persons (
    id                INTEGER PRIMARY KEY,
    name              TEXT NOT NULL,
    birth_year        INTEGER,
    death_year        INTEGER,
    relationship_note TEXT NOT NULL DEFAULT '',
    cover_face_id     INTEGER,
    created_at        TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now'))
);

CREATE TABLE photo_persons (
    photo_id  INTEGER NOT NULL REFERENCES photos(id) ON DELETE CASCADE,
    person_id INTEGER NOT NULL REFERENCES persons(id) ON DELETE CASCADE,
    source    TEXT NOT NULL DEFAULT 'manual' CHECK (source IN ('manual','face')),
    PRIMARY KEY (photo_id, person_id)
);
CREATE INDEX idx_photo_persons_person ON photo_persons(person_id);

CREATE TABLE face_tags (
    id             INTEGER PRIMARY KEY,
    photo_id       INTEGER NOT NULL REFERENCES photos(id) ON DELETE CASCADE,
    person_id      INTEGER REFERENCES persons(id) ON DELETE SET NULL,
    bbox_json      TEXT NOT NULL,
    embedding_blob BLOB,
    confirmed      INTEGER NOT NULL DEFAULT 0,
    created_at     TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now'))
);
CREATE INDEX idx_face_tags_photo ON face_tags(photo_id);
CREATE INDEX idx_face_tags_person ON face_tags(person_id);

CREATE TABLE tags (
    id   INTEGER PRIMARY KEY,
    name TEXT NOT NULL UNIQUE COLLATE NOCASE
);

CREATE TABLE photo_tags (
    photo_id INTEGER NOT NULL REFERENCES photos(id) ON DELETE CASCADE,
    tag_id   INTEGER NOT NULL REFERENCES tags(id) ON DELETE CASCADE,
    PRIMARY KEY (photo_id, tag_id)
);
CREATE INDEX idx_photo_tags_tag ON photo_tags(tag_id);

CREATE TABLE voice_memos (
    id               INTEGER PRIMARY KEY,
    photo_id         INTEGER NOT NULL REFERENCES photos(id) ON DELETE CASCADE,
    audio_path       TEXT NOT NULL,
    transcript       TEXT NOT NULL DEFAULT '',
    duration_seconds REAL,
    created_at       TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now'))
);
CREATE INDEX idx_voice_memos_photo ON voice_memos(photo_id);

CREATE TABLE jobs (
    id               INTEGER PRIMARY KEY,
    type             TEXT NOT NULL,
    photo_id         INTEGER REFERENCES photos(id) ON DELETE SET NULL,
    params_json      TEXT NOT NULL DEFAULT '{}',
    status           TEXT NOT NULL DEFAULT 'queued'
        CHECK (status IN ('queued','running','done','failed','cancelled')),
    progress         REAL NOT NULL DEFAULT 0,
    message          TEXT NOT NULL DEFAULT '',
    result_json      TEXT,
    error            TEXT,
    cancel_requested INTEGER NOT NULL DEFAULT 0,
    dismissed        INTEGER NOT NULL DEFAULT 0,
    created_at       TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now')),
    started_at       TEXT,
    finished_at      TEXT
);
CREATE INDEX idx_jobs_status ON jobs(status);

CREATE TABLE metadata_history (
    id         INTEGER PRIMARY KEY,
    photo_id   INTEGER NOT NULL REFERENCES photos(id) ON DELETE CASCADE,
    field      TEXT NOT NULL,
    old_value  TEXT,
    new_value  TEXT,
    batch_id   TEXT,  -- groups changes from one bulk edit so they undo together
    changed_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now'))
);
CREATE INDEX idx_metadata_history_photo ON metadata_history(photo_id);

CREATE TABLE settings (
    key   TEXT PRIMARY KEY,
    value TEXT
);

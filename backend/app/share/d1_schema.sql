-- The family website's Cloudflare D1 database: what relatives send in, waiting
-- for the Family Photo Archive app to fetch it into the archive and delete it
-- here. The app runs each statement on setup and whenever this file changes;
-- every statement must be safe to run again.

-- Answers to "Do you know something about this photo?"
CREATE TABLE IF NOT EXISTS answers (id TEXT PRIMARY KEY, album TEXT NOT NULL, photo TEXT NOT NULL, email TEXT NOT NULL, who TEXT NOT NULL DEFAULT '', when_text TEXT NOT NULL DEFAULT '', place TEXT NOT NULL DEFAULT '', story TEXT NOT NULL DEFAULT '', created_at TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS answers_by_email ON answers (email, created_at);

-- Editors' changes, in the order they were made. photo is a photo's uuid, or
-- an upload's id; base is the value the editor saw before changing it.
CREATE TABLE IF NOT EXISTS edits (id INTEGER PRIMARY KEY AUTOINCREMENT, album TEXT NOT NULL, photo TEXT NOT NULL, field TEXT NOT NULL, value TEXT NOT NULL DEFAULT '', base TEXT NOT NULL DEFAULT '', email TEXT NOT NULL, created_at TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS edits_by_album ON edits (album, id);
CREATE INDEX IF NOT EXISTS edits_by_email ON edits (email, created_at);

-- Photos editors uploaded. The files wait in R2 under u/<id>/: the original,
-- and the web copies (p.jpg, t.jpg) the browser made, when it could.
CREATE TABLE IF NOT EXISTS uploads (id TEXT PRIMARY KEY, album TEXT NOT NULL, email TEXT NOT NULL, filename TEXT NOT NULL DEFAULT '', type TEXT NOT NULL DEFAULT '', size INTEGER NOT NULL DEFAULT 0, has_preview INTEGER NOT NULL DEFAULT 0, w INTEGER NOT NULL DEFAULT 0, h INTEGER NOT NULL DEFAULT 0, created_at TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS uploads_by_album ON uploads (album, created_at);
CREATE INDEX IF NOT EXISTS uploads_by_email ON uploads (email, created_at);

-- Uploads that are a new version (restored, colorized) of a photo already in
-- the album, rather than a new photo: which photo, and how it was made.
CREATE TABLE IF NOT EXISTS upload_versions (id TEXT PRIMARY KEY, photo TEXT NOT NULL, kind TEXT NOT NULL, model TEXT NOT NULL DEFAULT '');

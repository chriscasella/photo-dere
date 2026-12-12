-- Versions can be removed from view without deleting their files.
ALTER TABLE derivatives ADD COLUMN trashed_at TEXT;
ALTER TABLE derivatives ADD COLUMN label TEXT NOT NULL DEFAULT '';

-- Undo support, unique names for people, and full-text search.

ALTER TABLE metadata_history ADD COLUMN undone INTEGER NOT NULL DEFAULT 0;
CREATE INDEX idx_metadata_history_batch ON metadata_history(batch_id);

CREATE UNIQUE INDEX idx_persons_name ON persons(name COLLATE NOCASE);

CREATE VIRTUAL TABLE photos_fts USING fts5(
    title, description, location, people, tags, filename, date_text,
    tokenize = 'unicode61 remove_diacritics 2'
);

INSERT INTO photos_fts (rowid, title, description, location, people, tags, filename, date_text)
SELECT p.id, p.title, p.description, p.location,
       COALESCE((SELECT group_concat(pe.name, ' ') FROM photo_persons pp
                 JOIN persons pe ON pe.id = pp.person_id WHERE pp.photo_id = p.id), ''),
       COALESCE((SELECT group_concat(t.name, ' ') FROM photo_tags pt
                 JOIN tags t ON t.id = pt.tag_id WHERE pt.photo_id = p.id), ''),
       p.original_filename, p.fuzzy_date_display
FROM photos p;

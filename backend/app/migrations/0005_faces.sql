-- Faces found by the Faces pack. face_tags (from 0001) holds each face: its box
-- (fractions of the original picture, x/y/w/h), its 512 recognition numbers
-- (float32) and, once someone names it, who it is.

ALTER TABLE face_tags ADD COLUMN score REAL NOT NULL DEFAULT 0;       -- how sure the finder was
ALTER TABLE face_tags ADD COLUMN ignored INTEGER NOT NULL DEFAULT 0;  -- "don't ask about this face"

-- Which photos have been looked at, so each is scanned once.
CREATE TABLE face_scans (
    photo_id   INTEGER PRIMARY KEY REFERENCES photos(id) ON DELETE CASCADE,
    model      TEXT NOT NULL,
    faces      INTEGER NOT NULL,
    scanned_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now'))
);

-- "This isn't Joe": never suggest that person for that face again.
CREATE TABLE face_rejections (
    face_id   INTEGER NOT NULL REFERENCES face_tags(id) ON DELETE CASCADE,
    person_id INTEGER NOT NULL REFERENCES persons(id) ON DELETE CASCADE,
    PRIMARY KEY (face_id, person_id)
);

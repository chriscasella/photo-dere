-- Hints for suggesting where photos were taken. photos.phash (from 0001) now
-- holds a 64-bit difference hash of the thumbnail, as 16 hex digits: two
-- scans or copies of the same picture have nearly the same hash.

-- What each photo looks like to the Places pack (768 float32 numbers), so
-- photos of the same house or beach can be found. One row per photo looked at;
-- embedding is NULL when the photo couldn't be read.
CREATE TABLE photo_scenes (
    photo_id   INTEGER PRIMARY KEY REFERENCES photos(id) ON DELETE CASCADE,
    model      TEXT NOT NULL,
    embedding  BLOB,
    scanned_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now'))
);

-- "This wasn't taken at Lake Erie": never suggest that place for that photo again.
-- place_key is the place's name in search form (lower case, no accents).
CREATE TABLE place_rejections (
    photo_id  INTEGER NOT NULL REFERENCES photos(id) ON DELETE CASCADE,
    place_key TEXT NOT NULL,
    PRIMARY KEY (photo_id, place_key)
);

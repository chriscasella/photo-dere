-- Albums on someone else's family website that this person works on too.
-- Photos copied from one into this archive remember which photo they are
-- there, so a restored or colorized version can be sent back to it.
CREATE TABLE joined_photos (
    host         TEXT NOT NULL,          -- the website
    remote_photo TEXT NOT NULL,          -- the photo's id there
    slug         TEXT NOT NULL,          -- the album it was copied from
    photo_id     INTEGER NOT NULL REFERENCES photos(id) ON DELETE CASCADE,
    added_at     TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now')),
    PRIMARY KEY (host, remote_photo)
);
CREATE INDEX idx_joined_photos_photo ON joined_photos(photo_id);

-- The album here that holds the copies from each shared album.
CREATE TABLE joined_albums (
    host     TEXT NOT NULL,
    slug     TEXT NOT NULL,
    album_id INTEGER NOT NULL REFERENCES albums(id) ON DELETE CASCADE,
    PRIMARY KEY (host, slug)
);

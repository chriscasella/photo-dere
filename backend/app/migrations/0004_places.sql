-- Where a photo was taken, on the map. `location` stays the place's name as
-- shown to people; these say where it is and how exactly it is known.
-- precision: 'exact' (a spot), 'town' or 'region' (a state, province or country).

ALTER TABLE photos ADD COLUMN place_lat REAL;
ALTER TABLE photos ADD COLUMN place_lon REAL;
ALTER TABLE photos ADD COLUMN place_precision TEXT;
CREATE INDEX idx_photos_place ON photos(place_lat, place_lon) WHERE place_lat IS NOT NULL;

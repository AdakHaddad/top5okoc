CREATE TABLE videos (id TEXT PRIMARY KEY, title TEXT NOT NULL, published_at TIMESTAMPTZ);
CREATE TABLE lists (
  id SERIAL PRIMARY KEY,
  video_id TEXT NOT NULL REFERENCES videos(id) ON DELETE CASCADE,
  topic TEXT NOT NULL, speaker TEXT);
CREATE TABLE items (
  list_id INT NOT NULL REFERENCES lists(id) ON DELETE CASCADE,
  rank INT, raw_name TEXT NOT NULL, canonical_name TEXT NOT NULL, timestamp_s INT);

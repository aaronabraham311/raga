CREATE TABLE audio (
    sha256 TEXT PRIMARY KEY CHECK(length(sha256) = 64),
    sample_rate INTEGER NOT NULL CHECK(sample_rate > 0),
    frame_count INTEGER NOT NULL CHECK(frame_count > 0),
    byte_count INTEGER NOT NULL CHECK(byte_count > 0)
);
CREATE TABLE songs (
    id TEXT PRIMARY KEY CHECK(length(id) = 32),
    audio_sha256 TEXT NOT NULL UNIQUE REFERENCES audio(sha256) ON DELETE RESTRICT,
    title TEXT NOT NULL CHECK(length(trim(title)) BETWEEN 1 AND 200),
    created_at TEXT NOT NULL
);
CREATE TABLE results (
    id TEXT PRIMARY KEY CHECK(length(id) = 32),
    song_id TEXT NOT NULL REFERENCES songs(id) ON DELETE CASCADE,
    created_at TEXT NOT NULL,
    bundle_sha256 TEXT NOT NULL CHECK(length(bundle_sha256) = 64),
    configuration_id TEXT CHECK(configuration_id IS NULL OR length(configuration_id) = 64)
);
CREATE INDEX result_song ON results(song_id, created_at, id);
CREATE INDEX result_import ON results(song_id, bundle_sha256);
PRAGMA user_version=1;

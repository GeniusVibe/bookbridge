-- BookBridge Cloudflare D1 schema.
-- Auth tables follow the Better Auth core schema (drizzle sqlite adapter).
-- App tables mirror the local server's SQLite model (progress, annotations,
-- bookmarks, trainer) scoped by user_id so one deployment can serve one or
-- many users; deletes are tombstones (deleted_at) so sync can propagate them.

CREATE TABLE IF NOT EXISTS user (
  id TEXT PRIMARY KEY,
  name TEXT NOT NULL,
  email TEXT NOT NULL UNIQUE,
  email_verified INTEGER NOT NULL DEFAULT 0,
  image TEXT,
  created_at INTEGER NOT NULL,
  updated_at INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS session (
  id TEXT PRIMARY KEY,
  expires_at INTEGER NOT NULL,
  token TEXT NOT NULL UNIQUE,
  created_at INTEGER NOT NULL,
  updated_at INTEGER NOT NULL,
  ip_address TEXT,
  user_agent TEXT,
  user_id TEXT NOT NULL REFERENCES user(id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS session_user_id_idx ON session(user_id);

CREATE TABLE IF NOT EXISTS account (
  id TEXT PRIMARY KEY,
  account_id TEXT NOT NULL,
  provider_id TEXT NOT NULL,
  user_id TEXT NOT NULL REFERENCES user(id) ON DELETE CASCADE,
  access_token TEXT,
  refresh_token TEXT,
  id_token TEXT,
  access_token_expires_at INTEGER,
  refresh_token_expires_at INTEGER,
  scope TEXT,
  password TEXT,
  created_at INTEGER NOT NULL,
  updated_at INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS account_user_id_idx ON account(user_id);

CREATE TABLE IF NOT EXISTS verification (
  id TEXT PRIMARY KEY,
  identifier TEXT NOT NULL,
  value TEXT NOT NULL,
  expires_at INTEGER NOT NULL,
  created_at INTEGER NOT NULL,
  updated_at INTEGER NOT NULL
);

-- ---------------------------------------------------------------------------
-- App data (one row set per user; book files themselves live in R2)

CREATE TABLE IF NOT EXISTS books (
  id TEXT NOT NULL,
  user_id TEXT NOT NULL REFERENCES user(id) ON DELETE CASCADE,
  sha256 TEXT NOT NULL,
  title TEXT NOT NULL DEFAULT '',
  author TEXT NOT NULL DEFAULT '',
  name TEXT NOT NULL,
  format TEXT NOT NULL,
  pages INTEGER,
  characters INTEGER,
  r2_key TEXT,
  size_bytes INTEGER,
  created_at INTEGER NOT NULL,
  updated_at INTEGER NOT NULL,
  PRIMARY KEY (user_id, id),
  UNIQUE (user_id, sha256)
);

-- Reading position: mirrors the local server's location_writers design.
-- seq is a per-writer monotonic counter; the highest (seq, updated_at) wins.
CREATE TABLE IF NOT EXISTS reading_state (
  user_id TEXT NOT NULL REFERENCES user(id) ON DELETE CASCADE,
  book_id TEXT NOT NULL,
  location TEXT,
  progress REAL NOT NULL DEFAULT 0,
  writer TEXT NOT NULL,
  seq INTEGER NOT NULL,
  updated_at INTEGER NOT NULL,
  PRIMARY KEY (user_id, book_id),
  FOREIGN KEY (user_id, book_id) REFERENCES books(user_id, id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS annotations (
  id TEXT NOT NULL,
  user_id TEXT NOT NULL REFERENCES user(id) ON DELETE CASCADE,
  book_id TEXT NOT NULL,
  anchor_json TEXT NOT NULL,
  color TEXT NOT NULL DEFAULT '',
  note TEXT NOT NULL DEFAULT '',
  created_at INTEGER NOT NULL,
  updated_at INTEGER NOT NULL,
  deleted_at INTEGER,
  PRIMARY KEY (user_id, id)
);
CREATE INDEX IF NOT EXISTS annotations_user_book_idx ON annotations(user_id, book_id);

CREATE TABLE IF NOT EXISTS bookmarks (
  id TEXT NOT NULL,
  user_id TEXT NOT NULL REFERENCES user(id) ON DELETE CASCADE,
  book_id TEXT NOT NULL,
  location_json TEXT NOT NULL,
  label TEXT NOT NULL DEFAULT '',
  created_at INTEGER NOT NULL,
  deleted_at INTEGER,
  PRIMARY KEY (user_id, id)
);
CREATE INDEX IF NOT EXISTS bookmarks_user_book_idx ON bookmarks(user_id, book_id);

CREATE TABLE IF NOT EXISTS trainer_cards (
  id TEXT NOT NULL,
  user_id TEXT NOT NULL REFERENCES user(id) ON DELETE CASCADE,
  term TEXT NOT NULL,
  context TEXT NOT NULL DEFAULT '',
  state INTEGER NOT NULL DEFAULT 0,
  step INTEGER NOT NULL DEFAULT 0,
  stability REAL,
  difficulty REAL,
  due_at INTEGER,
  last_review_at INTEGER,
  created_at INTEGER NOT NULL,
  updated_at INTEGER NOT NULL,
  PRIMARY KEY (user_id, id)
);
CREATE INDEX IF NOT EXISTS trainer_cards_user_idx ON trainer_cards(user_id);

CREATE TABLE IF NOT EXISTS trainer_reviews (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  user_id TEXT NOT NULL REFERENCES user(id) ON DELETE CASCADE,
  card_id TEXT NOT NULL,
  rating INTEGER NOT NULL,
  reviewed_at INTEGER NOT NULL,
  mode TEXT NOT NULL DEFAULT '',
  FOREIGN KEY (user_id, card_id) REFERENCES trainer_cards(user_id, id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS trainer_reviews_user_idx ON trainer_reviews(user_id);

-- Per-writer receipts for reading positions, mirroring the local server's
-- location_writers design: seq is monotonic PER WRITER, the applied row in
-- reading_state is whichever valid write arrived last.
CREATE TABLE IF NOT EXISTS location_writers (
  user_id TEXT NOT NULL REFERENCES user(id) ON DELETE CASCADE,
  book_id TEXT NOT NULL,
  writer TEXT NOT NULL,
  seq INTEGER NOT NULL,
  location TEXT,
  progress REAL NOT NULL DEFAULT 0,
  updated_at INTEGER NOT NULL,
  PRIMARY KEY (user_id, book_id, writer)
);

-- Settings documents (mirrors the local config-revision flow).
CREATE TABLE IF NOT EXISTS user_settings (
  user_id TEXT NOT NULL REFERENCES user(id) ON DELETE CASCADE,
  key TEXT NOT NULL,
  value_json TEXT NOT NULL,
  revision INTEGER NOT NULL DEFAULT 0,
  updated_at INTEGER NOT NULL,
  PRIMARY KEY (user_id, key)
);

import json
import sqlite3
import threading

from . import config

SCHEMA = """
CREATE TABLE IF NOT EXISTS files(
  path TEXT PRIMARY KEY, size INTEGER, mtime REAL, photo_id INTEGER, error TEXT);
CREATE TABLE IF NOT EXISTS photos(
  id INTEGER PRIMARY KEY, hash TEXT UNIQUE, path TEXT, width INTEGER, height INTEGER,
  taken TEXT, camera TEXT, clip BLOB, aesthetic REAL, n_faces INTEGER DEFAULT 0, preview INTEGER DEFAULT 0);
CREATE TABLE IF NOT EXISTS faces(
  id INTEGER PRIMARY KEY, photo_id INTEGER REFERENCES photos(id) ON DELETE CASCADE,
  x REAL, y REAL, w REAL, h REAL, det REAL, emb BLOB, native INTEGER, sharp REAL, lum REAL,
  smile REAL, blink REAL, away REAL, yaw REAL, cluster INTEGER);
CREATE INDEX IF NOT EXISTS faces_photo ON faces(photo_id);
CREATE INDEX IF NOT EXISTS files_photo ON files(photo_id);
CREATE TABLE IF NOT EXISTS reviews(photo_id INTEGER PRIMARY KEY, model TEXT, data TEXT);
-- Your own say on a photo, by content so it survives rescans. 0: never show. 1: show even if it looks empty.
CREATE TABLE IF NOT EXISTS choices(hash TEXT PRIMARY KEY, show INTEGER);
-- Favourites, also by content. `at` is when the star was given.
CREATE TABLE IF NOT EXISTS stars(hash TEXT PRIMARY KEY, at REAL);
CREATE TABLE IF NOT EXISTS ratings(key TEXT PRIMARY KEY, model TEXT, data TEXT);
CREATE TABLE IF NOT EXISTS kv(key TEXT PRIMARY KEY, value TEXT);
"""


class DB:
    """One connection behind a lock. The app has a single user and tiny write rates."""

    def __init__(self, path=None):
        path = path or config.DB
        path.parent.mkdir(parents=True, exist_ok=True)
        self.lock = threading.RLock()
        self.con = sqlite3.connect(path, check_same_thread=False)
        self.con.row_factory = sqlite3.Row
        self.con.execute("PRAGMA journal_mode=WAL")
        self.con.execute("PRAGMA foreign_keys=ON")
        self.con.executescript(SCHEMA)

    def all(self, sql, args=()):
        with self.lock:
            return self.con.execute(sql, args).fetchall()

    def one(self, sql, args=()):
        with self.lock:
            return self.con.execute(sql, args).fetchone()

    def run(self, sql, args=()):
        with self.lock, self.con:
            return self.con.execute(sql, args)

    def many(self, sql, rows):
        with self.lock, self.con:
            self.con.executemany(sql, rows)

    def get(self, key, default=None):
        row = self.one("SELECT value FROM kv WHERE key=?", (key,))
        return json.loads(row["value"]) if row else default

    def set(self, key, value):
        self.run("INSERT INTO kv VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                 (key, json.dumps(value, ensure_ascii=False)))
